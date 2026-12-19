"""Model calls: each stage is routed to a list of models, tried in order. Every call goes in the ledger."""
import http.client, json, os, re, threading, time, urllib.error, urllib.request
from . import codex


class ModelError(Exception):
    pass


class Cancelled(ModelError):
    """Another builder's app already passed, so this answer is no longer needed."""


def parse_json(text):
    m = re.search(r"```(?:json)?\s*\n(.*?)```", text, re.S)
    body = m.group(1) if m else text
    starts = [i for i in (body.find("{"), body.find("[")) if i >= 0]
    if not starts:
        raise ValueError("no JSON in the answer")
    return json.JSONDecoder().raw_decode(body[min(starts):])[0]


class Models:
    def __init__(self, cfg, store):
        self.cfg, self.store, self.c = cfg, store, cfg.c
        self.spent, self.lock, self.gateways = {}, threading.Lock(), {}
        self.local = threading.local()      # the stage run this thread is working for, so its calls can be added up

    def use_gateway(self, order_id, gw):
        """Use the metered service offered in an order. Its exact field names are not documented, so look for them."""
        flat = {}

        def walk(o, p=""):
            if isinstance(o, dict):
                for k, v in o.items():
                    walk(v, p + "." + k.lower())
            elif isinstance(o, (str, int, float)):
                flat[p] = o
        walk(gw or {})
        urls = [(k, v) for k, v in flat.items() if str(v).startswith("http")]
        url = next((v for k, v in urls if "openai" in k), None)
        key = next((v for k, v in flat.items() if "key" in k or "token" in k), None)
        if url and key:
            self.gateways[order_id] = {"base_url": url, "key": key}

    def routes(self, stage, order_id):
        if os.environ.get("SIMHOURS_MODEL_OPENAI_BASE_URL"):
            gw = {"base_url": os.environ["SIMHOURS_MODEL_OPENAI_BASE_URL"], "key": os.environ["SIMHOURS_MODEL_API_KEY"]}
        else:
            gw = self.gateways.get(order_id)
        names = self.c["routes"].get(stage) or self.c["routes"]["default"]
        if gw:
            for m in self.c.get("gateway_routes", {}).get(stage) or self.c.get("gateway_routes", {}).get("default", []):
                yield "gateway", m, gw["base_url"], gw["key"]
            if os.environ.get("SIMHOURS_MODEL_OPENAI_BASE_URL"):
                return
        for n in names:
            provider, model = n.split("/", 1)
            p = self.c["providers"][provider]
            if provider == "codex":     # a program signed in with an account, not a service with a key; it only builds
                if stage == "build" and codex.ready(p):
                    yield provider, model, None, None
                continue
            key = os.environ.get(p["key_env"])
            if key:
                yield provider, model, p["base_url"], key

    def cost(self, model, tin, tout):
        p = self.c.get("prices", {}).get(model)
        return None if not p else round((tin * p["input"] + tout * p["output"]) / 1e6, 6)

    def lanes(self, stage, order_id):
        """The names of the models that can do this stage now; the builder stage runs them side by side."""
        return [f"{p}/{m}" for p, m, _, _ in self.routes(stage, order_id)]

    def _stream(self, provider, base, key, model, messages, first, total, cancel, extra=None):
        """One answer, read as it is written. Silence for `first` seconds ends the call, so a dead server costs little time."""
        t0, text, finish, usage, started = time.monotonic(), [], None, {}, False
        body = {"model": model, "messages": messages, "temperature": 0, "stream": True, "stream_options": {"include_usage": True}, **(extra or {})}
        if self.c["providers"].get(provider, {}).get("max_tokens"):
            body["max_tokens"] = self.c["providers"][provider]["max_tokens"]
        req = urllib.request.Request(base.rstrip("/") + "/chat/completions", json.dumps(body).encode(),
                                     {"Content-Type": "application/json", "Accept": "text/event-stream", "Authorization": "Bearer " + key})
        with urllib.request.urlopen(req, timeout=first) as r:
            if "event-stream" not in (r.headers.get("Content-Type") or ""):      # a service that does not stream
                out = json.loads(r.read())
                return out["choices"][0]["message"].get("content") or "", out.get("usage") or {}, out["choices"][0].get("finish_reason")
            for raw in r:
                if cancel is not None and cancel.is_set():
                    raise Cancelled("another builder was first")
                spent = time.monotonic() - t0
                if spent > total or not started and spent > first:
                    raise TimeoutError(f"stopped after {spent:.0f}s")
                line = raw.decode("utf-8", "replace").strip()
                if not line.startswith("data:") or line == "data: [DONE]":
                    continue
                o = json.loads(line[5:])
                if o.get("error"):
                    raise OSError(str(o["error"])[:200])
                usage = o.get("usage") or usage
                for c in o.get("choices") or []:
                    if not started:
                        started = True
                        try:        # once it is writing, allow longer pauses
                            r.fp.raw._sock.settimeout(min(max(first, 90), total))
                        except AttributeError:
                            pass
                    text.append((c.get("delta") or {}).get("content") or "")
                    finish = c.get("finish_reason") or finish
        return "".join(text), usage, finish

    def call(self, stage, messages, product, order_id, only=None, cancel=None, seconds=None, first=None, attempts=None, options=None, **tags):
        """`options` names a [options.*] block of config.toml; `seconds` shortens the longest answer for work that cannot wait."""
        limits, errors = self.c["limits"], []
        reading = stage == "read"       # a live delivery is waiting for this answer
        attempts = 2 if reading or (only or "").startswith("codex/") else attempts or limits["model_attempts"]
        first, total = (limits["read_seconds"],) * 2 if reading else (first or limits["first_answer_seconds"], seconds or limits["answer_seconds"])
        round_no, offline_until = 0, time.monotonic() + limits["wait_for_internet_seconds"]
        while round_no < attempts:
            offline = True
            routes = [r for r in self.routes(stage, order_id) if only in (None, f"{r[0]}/{r[1]}")]
            if not routes:
                raise ModelError(f"no model key is set for stage '{stage}'")
            for provider, model, base, key in routes:
                with self.lock:
                    n, usd = self.spent.get(order_id, (0, 0.0))
                    if self.cfg.killed():
                        raise ModelError("kill switch is on")
                    budget = float(os.environ.get("SIMHOURS_BUDGET_USD") or limits["usd_per_order"])
                    if n >= limits["model_calls_per_order"] or usd >= budget:
                        raise ModelError(f"order budget reached ({n} calls, ${usd:.4f})")
                    self.spent[order_id] = (n + 1, usd)
                if cancel is not None and cancel.is_set():
                    raise Cancelled("another builder was first")
                t0, entry = time.time(), {"product": product, "order": order_id, "stage": stage, "harness": "codex-cli" if provider == "codex" else "direct-api",
                                          "provider": provider, "model": model, "stage_run": (getattr(self.local, "run", None) or {}).get("id"), **tags}
                try:
                    if provider == "codex":
                        p = self.c["providers"][provider]
                        text, u, finish = codex.build(p, self.cfg.data, model, messages, p.get("seconds", 300), lambda: cancel is not None and cancel.is_set())
                        if text is None:
                            raise Cancelled("another builder was first")
                    else:
                        text, u, finish = self._stream(provider, base, key, model, messages, first, total, cancel, (self.c.get("options") or {}).get(options or stage, {}).get(provider))
                    tin, tout = u.get("prompt_tokens") or 0, u.get("completion_tokens") or 0
                    usd = self.cost(model, tin, tout)
                    outcome = "empty" if not text.strip() else "cut off" if finish == "length" else "ok"
                    with self.lock:
                        n, s = self.spent.get(order_id, (0, 0.0))
                        self.spent[order_id] = (n, s + (usd or 0))
                        run = getattr(self.local, "run", None)
                        if run is not None:
                            run["calls"] += 1
                            run.setdefault("harnesses", set()).add(entry["harness"])
                            run["tokens_in"] += tin
                            run["tokens_out"] += tout
                            run["reference_usd"] = round(run["reference_usd"] + (usd or 0), 6)
                            if model not in run["models"]:
                                run["models"].append(model)
                    self.store.record("ledger", product, {"type": "model_call", **entry, "tokens_in": tin, "tokens_out": tout,
                                      "reference_usd": usd, "seconds": round(time.time() - t0, 2), "outcome": outcome})
                    if outcome == "ok":
                        return text
                    offline = False
                    errors.append(f"{model}: {outcome} answer")
                except Cancelled as e:
                    self._failed(product, entry, t0, str(e), "cancelled")
                    raise
                except urllib.error.HTTPError as e:
                    offline = False
                    errors.append(f"{model}: HTTP {e.code}")
                    self._failed(product, entry, t0, f"{errors[-1]} {e.read().decode('utf-8', 'replace')[:200]}")
                except (OSError, ValueError, KeyError, IndexError, http.client.HTTPException) as e:
                    offline = offline and isinstance(e, urllib.error.URLError) and not isinstance(e.reason, TimeoutError)
                    errors.append(f"{model}: {type(e).__name__}")
                    self._failed(product, entry, t0, f"{errors[-1]} {e}"[:250])
            if offline and not reading and time.monotonic() < offline_until:    # no connection at all: wait for it, this is no model's fault
                with self.lock:
                    n, usd = self.spent[order_id]
                    self.spent[order_id] = (n - len(routes), usd)
                cancel.wait(10) if cancel is not None else time.sleep(10)
                continue
            round_no += 1
            if round_no < attempts:
                wait = 1 if reading else limits["backoff_seconds"] * round_no
                cancel.wait(wait) if cancel is not None else time.sleep(wait)
        raise ModelError(f"{stage}: every model failed: " + "; ".join(errors[-6:]))

    def _failed(self, product, entry, t0, why, outcome="error"):
        self.store.record("ledger", product, {"type": "model_call", **entry, "tokens_in": 0, "tokens_out": 0,
                          "reference_usd": 0, "seconds": round(time.time() - t0, 2), "outcome": outcome, "error": why})

    def ask(self, stage, system, user, product, order_id, parse=parse_json, valid=lambda x: None, tries=3, **tags):
        """Call, parse, validate; on a bad answer show the model what was wrong and ask again."""
        messages = [{"role": "system", "content": system}, {"role": "user", "content": user}]
        for i in range(tries):
            text = self.call(stage, messages, product, order_id, **tags)
            try:
                out = parse(text)
                problem = valid(out)
            except Exception as e:
                problem = f"{type(e).__name__}: {e}"
            if not problem:
                return out
            self.store.record("ledger", product, {"type": "unusable answer", "order": order_id, "stage": stage, "try": i + 1, "problem": str(problem)[:300], "wanted_from": tags.get("only")})
            if os.environ.get("KEEP_BAD"):
                with open(os.environ["KEEP_BAD"], "a") as f:
                    f.write(json.dumps({"stage": stage, "problem": str(problem), "text": text}) + "\n")
            messages = messages[:2] + [{"role": "assistant", "content": text},
                                       {"role": "user", "content": f"That answer cannot be used: {problem}\nSend the whole corrected answer."}]
        raise ModelError(f"{stage}: no usable answer after {tries} tries: {problem}")
