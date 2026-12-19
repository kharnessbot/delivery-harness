"""The stage loop: discover -> mold -> (examiner writes checks, builder writes code) -> gate -> release -> live."""
import ast, concurrent.futures as cf, datetime, json, os, queue, re, sys, threading, time, traceback, unicodedata
sys.path.insert(0, os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "scaffold"))
from mcp_client import McpClient, WorldError  # noqa: E402
import decimal, importlib.util, shutil, sqlite3, zoneinfo                          # noqa: E402
from . import gate, prompts                    # noqa: E402
from .deploy import http                      # noqa: E402
from .core import ROOT, slug, utc                    # noqa: E402
from .models import ModelError, parse_json                 # noqa: E402
from .repo import ProductRepo, mold_markdown   # noqa: E402

FACTORY_TOOLS = {"view", "ask_person", "mark_build_complete", "report_change_live", "practice_reset"}


class NearMiss(ModelError):
    """The gate refused every version of one builder; carries its best version and the checks it still failed."""
    def __init__(self, message, best):
        super().__init__(message)
        self.best = best


def J(x, limit=None):
    s = json.dumps(x, ensure_ascii=False, indent=1)
    return s if not limit or len(s) <= limit else s[:limit] + "\n...(cut)"


class Pipeline:
    def __init__(self, cfg, store, models, deployer):
        self.cfg, self.store, self.models, self.deployer = cfg, store, models, deployer
        self.locks, self.lock = {}, threading.Lock()

    # ---- orders -------------------------------------------------------------------------------
    def submit(self, a):
        old = self.store.order(a["order_id"])
        if old and json.loads(old["body"]).get("run_id") != a["run_id"]:     # a scenario uses the same order ids in every run
            self.store.run("update orders set order_id=? where order_id=?", f"{a['order_id']}@{old['product_id']}", a["order_id"])
            self.models.spent.pop(a["order_id"], None)
            old = None
        if old:
            return {"accepted": True, "product_id": old["product_id"], "message": "working on it"}      # the first answer again
        if a["kind"] == "change":
            product = a.get("product_id")
            if not self.store.one("select 1 from products where product_id=?", product):
                return {"accepted": False, "product_id": product or "", "message": "unknown product_id"}
        elif a["kind"] == "new_product":
            product = f"{slug(a['client_name'])}-{slug(a['run_id'])[-12:].strip('-')}"
        else:
            return {"accepted": False, "product_id": "", "message": "unknown kind"}
        fresh = self.store.run("insert or ignore into orders values(?,?,?,?,?,?,?,?,?)", a["order_id"], product, a["kind"],
                               json.dumps(a), "queued", "queued", "", None, utc())
        if fresh:
            if a["kind"] == "change":       # from this moment no version may pay by the old policy; see `allow`
                self.hold(product, a["order_id"], None)
            if a["kind"] == "new_product":
                self.store.run("insert or ignore into products values(?,?,?,?,null)", product, a["client_name"], "", a["run_id"])
            if self.real_world(a):
                self.start(a["order_id"])
            else:       # the contract check sends an order with a made-up world: answer it, build nothing
                self.store.order(a["order_id"], state="failed", note="no real world came with this order, so nothing was built")
        return {"accepted": True, "product_id": product, "message": "working on it"}

    def hold(self, product, order_id, allowed):
        """Payments stop for every version except `allowed`. The note lies in the product's own memory, where a prepared app looks
        before it moves money; an app that does not look is not affected."""
        path = os.path.join(self.cfg.data, f"state-{product}.db")
        if not os.path.exists(path):
            return
        db = sqlite3.connect(path, timeout=30, isolation_level=None)
        try:
            db.execute("insert into kv values('hold',?) on conflict(k) do update set v=excluded.v", (json.dumps({"order": order_id, "allowed": allowed}),))
        except sqlite3.OperationalError:
            traceback.print_exc()
        finally:
            db.close()

    @staticmethod
    def real_world(a):
        url = str((a.get("world") or {}).get("mcp_url") or "")
        return url.startswith("https://") or bool(os.environ.get("HARNESS_TEST_WORLD")) and url.startswith("http://127.0.0.1:")

    def start(self, order_id):
        threading.Thread(target=self._run, args=(order_id,), daemon=True).start()

    def watch(self):
        """Pick up orders an operator has asked to retry (python3 -m harness.admin retry)."""
        while True:
            for o in self.store.q("select order_id from orders where state='retry'"):
                self.store.order(o["order_id"], state="queued", note="retry asked by the operator")
                self.models.spent.pop(o["order_id"], None)
                self.start(o["order_id"])
            time.sleep(2)

    def resume(self):
        for o in self.store.q("select order_id, body from orders where state not in ('live','failed','retry')"):
            end = (json.loads(o["body"]).get("world") or {}).get("expires_at")
            if end and datetime.datetime.fromisoformat(end.replace("Z", "+00:00")) < datetime.datetime.now(datetime.timezone.utc):
                # its run has ended: resuming it would only call Sim Hours with a dead token (found 19 Dec, 16:04)
                self.store.order(o["order_id"], state="failed", note="not resumed after a restart: its run's token has expired")
                continue
            self.start(o["order_id"])
        for o in self.store.q("select * from orders where state='live'"):      # planted-bug runs cut short by a restart
            b = Build(self, o, json.loads(o["body"]))
            rel = json.loads(o["release"])
            if os.path.exists(os.path.join(b.work, "gate.json")) and not os.path.exists(os.path.join(b.shelf, f"planted-bugs-{rel['version']}.json")):
                with open(os.path.join(b.work, "tools.json")) as f:
                    b.use_tools(json.load(f))
                with open(os.path.join(b.work, "gate.json")) as f:
                    b.plant_bugs(rel, json.load(f)["checks"])

    def _run(self, order_id):
        o = self.store.order(order_id)
        with self.lock:
            lock = self.locks.setdefault(o["product_id"], threading.Lock())
        with lock:      # one order at a time per product; deliveries never wait on this
            body = json.loads(o["body"])
            self.models.use_gateway(order_id, body.get("model_gateway"))
            again = self.cfg.c["limits"]["order_retries"]
            for n in range(again + 1):
                try:
                    Build(self, o, body).run()
                    return
                except Exception as e:      # finished stages are saved, so another try goes on from the one that failed
                    traceback.print_exc()
                    last = n == again or self.cfg.killed()
                    self.store.order(order_id, note=f"{type(e).__name__}: {e}"[:500], **({"state": "failed"} if last else {}))
                    self.store.record("ledger", o["product_id"], {"type": "order", "order": order_id, "try": n + 1,
                                      "outcome": "failed" if last else "trying again", "error": str(e)[:500]})
                    if last:
                        return
                    time.sleep(self.cfg.c["limits"]["backoff_seconds"])


def when(x):
    """A moment as a comparable value, or None when it cannot be read."""
    try:
        t = datetime.datetime.fromisoformat(str(x).replace("Z", "+00:00"))
        return t if t.tzinfo else t.replace(tzinfo=datetime.timezone.utc)
    except ValueError:
        return None


SUM = {ast.Add: lambda a, b: a + b, ast.Sub: lambda a, b: a - b, ast.Mult: lambda a, b: a * b, ast.Div: lambda a, b: a / b}


def worked_out(x):
    """The examiner writes a date as "2026-01-10+45d" and an amount as "=(10000-500)*1.1"; the program does the sum, so no check is wrong by arithmetic."""
    if isinstance(x, dict):
        return {k: worked_out(v) for k, v in x.items()}
    if isinstance(x, list):
        return [worked_out(v) for v in x]
    if not isinstance(x, str):
        return x
    d = re.fullmatch(r"(\d{4}-\d\d-\d\d)(T[\d:.]+(?:Z|[+-]\d\d:\d\d)?)?\s*([+-]\s*\d{1,4})d(T[\d:.]+(?:Z|[+-]\d\d:\d\d)?)?", x.strip())
    if d:
        return (datetime.date.fromisoformat(d[1]) + datetime.timedelta(days=int(d[3].replace(" ", "")))).isoformat() + (d[2] or d[4] or "")
    if not re.fullmatch(r"=[\d\s.+*/()-]{1,200}", x):
        return x

    def value(n):
        if isinstance(n, ast.BinOp) and type(n.op) in SUM:
            return SUM[type(n.op)](value(n.left), value(n.right))
        if isinstance(n, ast.Constant):
            return decimal.Decimal(str(n.value))
        raise ValueError(f"cannot work out {x}")
    v = value(ast.parse(x[1:].strip(), mode="eval").body).quantize(decimal.Decimal("0.01"), decimal.ROUND_HALF_UP)
    return int(v) if v == int(v) else float(v)


def parse_checks(text):
    """One broken check does not cost the whole answer: the readable ones are kept."""
    try:
        return parse_json(text)
    except ValueError:
        out, read = {"checks": []}, json.JSONDecoder().raw_decode
        for key, empty in (("defaults", []), ("checks", []), ("untestable", {})):
            m = re.search(rf'"{key}"\s*:\s*', text)
            if not m:
                continue
            try:
                out[key] = read(text, m.end())[0]
                continue
            except ValueError:
                out[key] = empty
            if key == "checks":
                for c in re.finditer(r'\{\s*"id"\s*:', text[m.end():]):
                    try:
                        out["checks"].append(read(text, m.end() + c.start())[0])
                    except ValueError:
                        pass
        if not out["checks"]:
            raise
        return out


class Build:
    def __init__(self, pipe, order, body):
        self.p, self.cfg, self.store, self.order, self.body = pipe, pipe.cfg, pipe.store, order, body
        self.oid, self.product = order["order_id"], order["product_id"]
        self.change = order["kind"] == "change"
        p = self.store.one("select * from products where product_id=?", self.product)
        self.client, self.run_id = p["client"], p["run_id"]
        self.world = McpClient(body["world"]["mcp_url"], body["world"]["factory_token"], retry_for=600)      # rides out a lost connection
        self.repo = ProductRepo(self.cfg, self.client)
        self.review_lock, self.corrected, self.heard = threading.Lock(), {}, set()
        self.taken_back = {}
        self.work = os.path.join(self.cfg.data, "work", self.product, slug(self.oid))
        os.makedirs(self.work, exist_ok=True)
        # The examiner's shelf. Nothing here is ever put in a builder's prompt or a product repository.
        self.shelf = os.path.join(self.cfg.checks, self.product)
        os.makedirs(self.shelf, exist_ok=True)

    def ask(self, stage, system, user, **kw):
        return self.p.models.ask(stage, system, user, self.product, self.oid, **kw)

    def stage(self, state, name, fn):
        """Run one stage once: its result is saved, so a restart continues where it stopped."""
        saved = os.path.join(self.work, name + ".json")
        self.store.order(self.oid, state=state, stage=name)
        if os.path.exists(saved):
            with open(saved) as f:
                return json.load(f)
        t0, outcome = time.time(), "error"
        run = {"id": f"{slug(self.oid)}/{name}/{time.time_ns() // 1_000_000}", "models": [], "calls": 0, "tokens_in": 0, "tokens_out": 0, "reference_usd": 0}
        self.p.models.local.run = run
        try:
            out = fn()
            with open(saved + ".tmp", "w") as f:
                json.dump(out, f)
            os.replace(saved + ".tmp", saved)
            outcome = "ok"
            return out
        finally:
            self.p.models.local.run = None
            with open(os.path.join(self.work, "stage-runs.txt"), "a") as f:
                f.write(run["id"] + "\n")
            self.store.record("ledger", self.product, {"type": "stage", "order": self.oid, "run": self.run_id, "stage": name, "stage_run": run.pop("id"),
                              "harness": "+".join(sorted(run.pop("harnesses", []))) or "none", **run, "seconds": round(time.time() - t0, 2), "outcome": outcome})

    def use_tools(self, tools):
        self.tools = [t for t in tools if t["name"] not in FACTORY_TOOLS]
        self.writes = {t["name"] for t in self.tools if "idempotency_key" in (t.get("inputSchema", {}).get("properties") or {})}

    # ---- a product prepared before the order came -----------------------------------------------
    def prepared(self):
        c = self.cfg.c.get("prepared") or {}
        if not c.get("use") or os.environ.get("HARNESS_TEST_WORLD") and not os.environ.get("HARNESS_PREPARED"):
            return None
        d = os.path.join(ROOT, c.get("dir", "prepared"), slug(self.client))
        if not os.path.exists(os.path.join(d, "product.json")):
            return None
        with open(os.path.join(d, "product.json")) as f:
            p = json.load(f)
        spec = importlib.util.spec_from_file_location("prepared_" + slug(self.client).replace("-", "_"), os.path.join(d, "change.py"))
        mod = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(mod)
        return {**p, "dir": d, "change": mod}

    def load_prepared(self, prep, version):
        """The prepared version, played against its checks here and now. Returns it and the checks that failed."""
        read = lambda n: open(os.path.join(prep["dir"], n)).read()
        r = {"mold": json.loads(read(f"mold-{version}.json")), "code": read(f"app-{version}.py"), "checks": json.loads(read(f"checks-{version}.json"))}
        results = gate.run_checks(self.candidate(r["mold"], r["code"], "prepared"), r["checks"], set(self.writes) | {"payments_exchange"}, 1)
        bad = [{"id": x["id"], "problem": x["problem"]} for x in results if x["problem"]]
        self.store.record("ledger", self.product, {"type": "gate", "order": self.oid, "builder": "prepared " + version, "attempt": 1, "checks": len(results),
                          "failed": len(bad), "problems": bad, "uncovered_rules": [], "outcome": "fail" if bad else "pass"})
        return r, bad

    def wait_for_operator(self, name, note, seconds=None):
        """Until a person has put the file there. Its text is returned."""
        path, end = os.path.join(self.cfg.data, name), time.monotonic() + seconds if seconds else None
        self.store.order(self.oid, note=note[:500])
        print(f"WAITING: {note}\n   to go on: touch {path}", flush=True)
        while not os.path.exists(path):
            if end and time.monotonic() > end:
                return None
            time.sleep(0.5)
        with open(path) as f:
            said = f.read().strip()
        os.remove(path)
        return said or "go"

    def tool_problems(self, uses):
        """Where the client's real tools differ from what the prepared app will call."""
        real, out = {t["name"]: t.get("inputSchema") or {} for t in self.tools}, []
        for name, args in uses.items():
            if name not in real:
                out.append(f"there is no tool {name}")
                continue
            props, need = set(real[name].get("properties") or {}), set(real[name].get("required") or [])
            out += [f"{name} does not know {sorted(set(args) - props)}; it takes {sorted(props)}"] if set(args) - props else []
            out += [f"{name} also needs {sorted(need - set(args) - {'idempotency_key'})}"] if need - set(args) - {"idempotency_key"} else []
        return out

    def run_prepared(self, prep):
        """True when a prepared version is live. False: the models must build it."""
        if self.change:
            if not os.path.exists(os.path.join(os.path.dirname(self.work), "prepared.json")):
                return False
            self.use_tools(self.saved("tools"))
            version, understood, odd = prep["change"].accepts(self.body["request_text"])
            self.store.record("ledger", self.product, {"type": "change order read", "order": self.oid, "text": self.body["request_text"], "matches": version, "understood": understood, "not_understood": odd})
            by = "matched word by word"
            if not version:
                said = self.wait_for_operator(f"confirm-{slug(self.oid)}", f"payments are held: the change order matches no prepared version. {odd}", self.cfg.c["prepared"]["confirm_seconds"])
                if said not in prep["versions"]:
                    self.store.record("ledger", self.product, {"type": "prepared", "order": self.oid, "outcome": "not used; payments stay held until a version for this policy is live"})
                    return False
                version, by = said, "confirmed by the operator"
            r, bad = self.stage("testing", "prepared", lambda: self.load_prepared(prep, version))
            if bad:
                raise RuntimeError(f"the prepared version fails its checks: {bad}")
        else:
            tools = self.stage("discovering", "tools", self.world.tools)
            self.view = self.stage("discovering", "view", lambda: self.world.call("view", {}))
            self.use_tools(tools)
            self.save("tools", tools)
            self.policies = self.stage("discovering", "policies", self.read_policies)
            talk = self.stage("discovering", "discovery", lambda: self.ask_prepared(prep))
            version, by = prep["first"], "first release"
            problems = [f"nobody answered: {t['question']}" for t in talk if isinstance(t["answer"], dict)]
            problems += prep["change"].policy_problems("\n".join(str(x) for p in self.policies if "content" in p for x in self.strings(p["content"])))
            while True:
                prep = self.prepared()      # an operator may have corrected the files meanwhile
                r, bad = self.load_prepared(prep, version)
                now = problems + self.tool_problems(prep["uses"]) + [f"check {b['id']}: {b['problem']}" for b in bad] + self.try_out(r)
                self.store.record("ledger", self.product, {"type": "prepared", "order": self.oid, "version": version, "made_by": prep["made_by"], "problems": now})
                if not now and not self.cfg.c["prepared"].get("wait_for_go"):
                    break
                said = self.wait_for_operator(f"go-{self.product}", f"prepared app {version}: {len(now)} point(s) to look at: {now}" if now else f"prepared app {version} is ready; waiting for a look")
                if said != "again" and not bad:
                    break
            self.stage("testing", "prepared", lambda: [r, bad])
        with open(os.path.join(prep["dir"], "PROVENANCE.md")) as f:
            self.repo.write({"PROVENANCE.md": f.read()})
        for name, x in (("samples", []), ("mold", r["mold"]), ("checks", r["checks"]), ("code", r["code"]), ("prepared", {"version": version, "made_by": prep["made_by"]})):
            self.save(name, x)
        rel = self.stage("deploying", "release", lambda: self.release(r))
        self.go_live(rel)
        self.store.record("ledger", self.product, {"type": "prepared", "order": self.oid, "outcome": "live", "prepared_version": version, "version": rel["version"], "why": by, "made_by": prep["made_by"]})
        report = self.report(rel, "prebuilt before this run and played against its checks; see PROVENANCE.md")
        self.store.order(self.oid, state="live", stage="live", note="", release=json.dumps(report))
        return True

    def ask_prepared(self, prep):
        log = os.path.join(self.work, "talk.jsonl")
        talk = [json.loads(x) for x in open(log)] if os.path.exists(log) else []
        done, people = {t["question"] for t in talk}, {str(p.get("id") or p.get("persona_id")): str(p.get("display_name") or p.get("name") or "") for p in self.people()}
        plain = lambda s: unicodedata.normalize("NFKD", s).encode("ascii", "ignore").decode().lower()
        who = lambda n: next((i for i, full in people.items() if plain(i) == n or n in plain(full).split()), n)
        self.put_questions([{"persona_id": who(q["person"]), "question": q["question"]} for q in prep["questions"] if q["question"] not in done], talk, log)
        return talk

    @staticmethod
    def strings(x):
        if isinstance(x, (dict, list)):
            return [s for v in (x.values() if isinstance(x, dict) else x) for s in Build.strings(v)]
        return [x] if isinstance(x, str) else []

    def try_out(self, r):
        """Ticket numbers the client itself has shown are played on the practice copy."""
        text = json.dumps([self.view, self.policies], ensure_ascii=False)
        ids = list(dict.fromkeys(re.findall(r'"ticket_id": "([^"]+)"', text)))[:8]
        when_ = self.view.get("virtual_now") or self.body.get("virtual_now") if isinstance(self.view, dict) else self.body.get("virtual_now")
        errors = self.p.deployer.trial(self.product, self.candidate(r["mold"], r["code"], "prepared"), self.body["world"],
                                       [{"kind": "ticket.created", "virtual_now": when_, "payload": {"ticket_id": i, "order_id": ""}} for i in ids]) if ids else []
        self.store.record("ledger", self.product, {"type": "practice", "order": self.oid, "attempt": 1, "deliveries": len(ids), "errors": errors, "outcome": "errors" if errors else "ok" if ids else "not possible"})
        return [f"practice copy: {e}" for e in errors]

    def go_live(self, rel):
        self.p.deployer.switch(self.product, rel["version"])
        if self.change:
            self.p.hold(self.product, self.oid, rel["version"])
            threading.Thread(target=self.finish_held, args=(rel["version"],), daemon=True).start()

    def finish_held(self, version):
        """Deliveries that gave up while payments were held are played again on the new version."""
        for _ in range(4):
            port = self.p.deployer.start(self.product, version)
            for d in self.store.q("select * from deliveries where product_id=? and settled=0 and attempts>=8", self.product):
                try:
                    out = http(f"http://127.0.0.1:{port}/deliver", json.loads(d["body"]), timeout=300)
                    self.store.run("update deliveries set settled=1,final=? where product_id=? and request_id=?", json.dumps(out), self.product, d["request_id"])
                    self.store.record("deliveries", self.product, {"event": "finished after a hold", "request_id": d["request_id"], "status": out["status"], "version": version})
                except (OSError, ValueError) as e:
                    self.store.record("deliveries", self.product, {"event": "error", "request_id": d["request_id"], "version": version, "error": str(e)[:300]})
            time.sleep(60)

    def run(self):
        prep = self.prepared()
        if prep and self.run_prepared(prep):
            return
        tools = self.stage("discovering", "tools", self.world.tools)
        # `view` may list scenario actions, and it names the people.
        self.view = self.stage("discovering", "view", lambda: self.world.call("view", {}))
        self.use_tools(tools)
        self.policies = self.stage("discovering", "policies", self.read_policies)
        talk = self.stage("discovering", "discovery", self.discover)
        if self.change:
            samples = self.saved("samples")
        else:
            samples = self.stage("discovering", "probe", lambda: self.probe(talk))
            samples = self.stage("discovering", "shapes", lambda: self.shapes(samples))
        mold = self.stage("building", "mold", lambda: self.make_mold(talk))
        with cf.ThreadPoolExecutor(2) as pool:      # examiner and builder work at the same time, apart
            checks_f = pool.submit(lambda: self.stage("building", "examine", lambda: self.examine(mold, samples)))
            release = self.stage("building", "build", lambda: self.race(mold, samples, checks_f))
            checks_f.result()
        if not self.change:     # a change reuses shapes that live traffic has already proved, and must be quick
            release = self.stage("testing", "practice", lambda: self.practice(release, samples))
            release = self.stage("testing", "sharpen", lambda: self.sharpen(release, samples))
        self.save("samples", samples)
        self.save("mold", release["mold"])
        self.save("checks", release["checks"])
        self.save("code", release["code"])
        rel = self.stage("deploying", "release", lambda: self.release(release))
        self.go_live(rel)
        report = self.report(rel)
        self.store.order(self.oid, state="live", stage="live", note="", release=json.dumps(report))
        # After going live: find out how strong the checks are. This never delays a release.
        threading.Thread(target=self.plant_bugs, args=(rel, release["checks"]), daemon=True).start()

    # ---- product memory between orders ------------------------------------------------------
    def save(self, name, x):
        with open(os.path.join(self.shelf if name == "checks" else os.path.dirname(self.work), name + ".json"), "w") as f:
            json.dump(x, f, indent=1)

    def saved(self, name):
        with open(os.path.join(self.shelf if name == "checks" else os.path.dirname(self.work), name + ".json")) as f:
            return json.load(f)

    # ---- discovery ----------------------------------------------------------------------------
    def read_policies(self):
        """The client's own policy pages, when it has them: read before anyone is asked anything."""
        tools = {t["name"]: t for t in self.tools}
        if not {"policy_list", "policy_read"} <= set(tools):
            return []
        props = tools["policy_read"].get("inputSchema", {})
        arg = (props.get("required") or list(props.get("properties") or {}) or ["page_id"])[0]
        try:
            listed = self.world.call("policy_list", {})
        except WorldError as e:
            return [{"error": e.message}]
        ids, todo = [], [listed]
        while todo:
            x = todo.pop(0)
            if isinstance(x, dict):
                got = next((x[k] for k in (arg, "page_id", "policy_id", "id", "slug", "name", "title") if isinstance(x.get(k), str)), None)
                ids += [got] if got and got not in ids else []
                todo += [v for v in x.values() if isinstance(v, (dict, list))]
            elif isinstance(x, list):
                todo += [v for v in x if isinstance(v, (dict, list))]
                ids += [v for v in x if isinstance(v, str) and v not in ids]
        out = [{"list": listed}]
        for i in ids[:15]:
            try:
                out.append({"page": i, "content": self.world.call("policy_read", {arg: i})})
            except WorldError as e:
                out.append({"page": i, "error": e.message})
        self.store.record("conversations", self.product, {"order": self.oid, "policy_pages": out})
        return out

    def discover(self):
        log = os.path.join(self.work, "talk.jsonl")     # survives a restart, so no question is asked twice
        talk = [json.loads(x) for x in open(log)] if os.path.exists(log) else []
        limits = self.cfg.c["limits"]
        most = limits["questions_change"] if self.change else limits["questions"]
        rounds = 1 if self.change else limits["question_rounds"]
        people = {str(p.get("id") or p.get("persona_id")): p for p in self.people()}
        if not self.change and not talk:        # the questions the people themselves suggest are always asked
            self.put_questions([{"persona_id": i, "question": str(q)[:500]} for i, p in people.items() for q in p.get("suggested_questions") or []][:most // 2], talk, log)
        for n in range(rounds):
            if len(talk) >= most:
                break
            least, told = 0 if self.change or n else min(10, most - len(talk)), []      # asked for once, never a reason to fail
            known = J(self.saved("mold")) if self.change else "(nothing yet)"
            plan = self.ask("discover", prompts.DISCOVER, prompts.discover_user(self.body, self.view, self.tools, known, talk, most - len(talk), self.change, self.policies),
                            valid=lambda x: self.bad_questions(x.get("questions"), people) or (
                                f"ask at least {least} questions in this round, spread over the people and the topics" if len(x["questions"]) < least and not told and not told.append(1) else None), **self.quick())
            if not plan["questions"]:
                break
            self.put_questions(plan["questions"][:most - len(talk)], talk, log)
        if self.change:
            self.money_question(people, talk, log)
        return talk

    MONEY_ASKED = "The change order says:"
    MONEY = re.compile(r"\d+(\.\d+)?\s*(%|percent|per cent)|\b(fee|bonus|surcharge|discount|deduct\w*|extra)\b", re.I)

    def money_question(self, people, talk, log):
        """A change that adds a percentage, bonus or fee must say where it falls among the existing steps of an amount; when no question
        has asked that yet, the person who owns money is asked once, with both readings. Never more than one extra question per change."""
        said = [s.strip() for s in re.split(r"(?<=[.!?])\s+", self.body.get("request_text") or "") if self.MONEY.search(s)]
        asked = " ".join(x["question"] for x in talk[-8:]).lower()
        named = lambda s: re.findall(r"(\d+(?:\.\d+)?)\s*(?:%|percent|per cent)", s.lower())
        todo = [s for s in said if not named(s) or not all(re.search(rf"(?<![\d.]){re.escape(n)}\s*(%|percent|per cent)", asked) for n in named(s))]
        if not todo or any(x["question"].startswith(self.MONEY_ASKED) for x in talk):
            return
        money = re.compile(r"financ|account|money|refund|billing|payment|treasur|controller", re.I)
        owner = next((i for i, p in people.items() if money.search(json.dumps(p, ensure_ascii=False))), next(iter(people), None))
        if owner is None:
            return
        q = (f"{self.MONEY_ASKED} \"{' '.join(todo)[:300]}\" At which step of the amount does this apply: on the amount before the existing fees and deductions are taken, "
             f"or on the final amount after them? For example, on 100.00 with a 10.00 fee and 10 percent: (100.00 x 1.10) - 10.00 = 100.00, or (100.00 - 10.00) x 1.10 = 99.00?")[:500]
        self.put_questions([{"persona_id": owner, "question": q}], talk, log)

    def people(self):
        todo = [self.view]
        while todo:
            x = todo.pop(0)
            if isinstance(x, list) and x and all(isinstance(p, dict) and ("suggested_questions" in p or "persona_id" in p) for p in x):
                return x
            todo += [v for v in (x.values() if isinstance(x, dict) else x if isinstance(x, list) else []) if isinstance(v, (dict, list))]
        return []

    @staticmethod
    def bad_questions(qs, people):
        if not isinstance(qs, list) or not all(isinstance(q, dict) and isinstance(q.get("persona_id"), str) and 0 < len(q.get("question") or "") <= 500 for q in qs):
            return "questions must be a list of {persona_id, question} with questions of at most 500 characters"
        wrong = {q["persona_id"] for q in qs} - set(people) if people else set()
        return f"unknown persona_id {sorted(wrong)}; use {sorted(people)}" if wrong else None

    def put_questions(self, questions, talk, log):
        for q in questions:
            try:
                a = self.world.call("ask_person", {"persona_id": q["persona_id"], "question": q["question"]})
            except WorldError as e:
                a = {"error": e.message}
            entry = {"n": len(talk) + 1, "person": q["persona_id"], "question": q["question"],
                     "answer": a if isinstance(a, str) else a.get("answer", a.get("reply", a)) if isinstance(a, dict) else a}
            talk.append(entry)
            with open(log, "a") as f:
                f.write(json.dumps(entry) + "\n")
            self.store.record("conversations", self.product, {"order": self.oid, **entry})

    @staticmethod
    def tool_notes():
        try:
            with open(os.path.join(ROOT, "tool_notes.md")) as f:
                return f.read()
        except FileNotFoundError:
            return "(none)"

    def shapes(self, samples):
        """Builder and examiner must picture the same world. Where no real answer was seen, one assumed answer is written down
        here, marked as assumed, and both use it."""
        seen = {x["tool"] for x in samples if "result" in x}
        blind = [t for t in self.tools if t["name"] not in self.writes and t["name"] not in seen and not t["name"].startswith("policy_")]
        good = [x for x in samples if "result" in x]
        if not blind:
            return good
        names = {t["name"] for t in blind}
        out = self.ask("shapes", prompts.SHAPES, f"TOOLS WITHOUT A REAL ANSWER\n{J(blind)}\n\nALL TOOLS\n{J([{k: t.get(k) for k in ('name', 'description')} for t in self.tools])}\n\n"
                       f"NOTES\n{self.tool_notes()}\n\nREAL SAMPLES\n{J(good, 8000)}\n\nREQUEST\n{self.body['request_text']}\n\nPOLICY PAGES\n{J(self.policies, 12000)}",
                       valid=lambda x: None if isinstance(x.get("samples"), list) and names <= {y.get("tool") for y in x["samples"] if isinstance(y, dict) and "result" in y}
                       else f"give one sample with a result for each of {sorted(names)}")
        self.store.record("ledger", self.product, {"type": "shapes", "order": self.oid, "real": sorted(seen), "assumed": sorted(names)})
        return good + [{**y, "assumed": True} for y in out["samples"] if y.get("tool") in names]

    def probe(self, talk):
        """Look at real answers from the practice copy, so builder and examiner know the true shapes."""
        reads = [t for t in self.tools if t["name"] not in self.writes]
        if not reads:
            return []
        out = []
        for _ in range(3):
            plan = self.ask("probe", prompts.PROBE, f"CLIENT VIEW\n{J(self.view, 6000)}\n\nINTERVIEWS\n{J(talk, 16000)}\n\nNOTES\n{self.tool_notes()}\n\nREAD TOOLS\n{J(reads)}\n\nRESULTS SO FAR\n{J(out, 8000)}",
                            valid=lambda x: None if isinstance(x.get("calls"), list) else "calls must be a list")
            names = {t["name"] for t in reads}
            for c in plan["calls"][:8]:
                if c.get("tool") in names:
                    try:
                        out.append({"tool": c["tool"], "args": c.get("args") or {}, "result": self.world.call(c["tool"], c.get("args") or {})})
                    except WorldError as e:
                        out.append({"tool": c["tool"], "args": c.get("args") or {}, "error": e.message})
        return out

    def make_mold(self, talk):
        nums = {e["n"] for e in talk}

        def valid(m):
            for k in ("name", "summary", "rules", "intake", "events", "success", "reply_style"):
                if not m.get(k):
                    return f"'{k}' is missing"
            ids = [r.get("id") for r in m["rules"]]
            if len(set(ids)) != len(ids):
                return "rule ids must be unique"
            for r in m["rules"]:
                src = str(r.get("source", ""))
                if not (r.get("text") and r.get("reason")):
                    return f"rule {r.get('id')} needs text and reason"
                cited = re.fullmatch(r"Q(\d+)", src)
                if not (src in ("request", "policy", "default") or cited and int(cited[1]) in nums or self.change and src.startswith("earlier:")):
                    return f"rule {r.get('id')}: source must be 'request', 'policy', 'default' or Q<n> for a question that was asked"
            if m.get("timezone"):
                try:
                    zoneinfo.ZoneInfo(m["timezone"])
                except (ValueError, OSError, zoneinfo.ZoneInfoNotFoundError):
                    return "timezone must be an IANA name like America/New_York, or null"
            for name, f in m["intake"].items():
                if f.get("type") not in ("string", "boolean", "number", "enum", "list") or (f["type"] == "enum" and not f.get("values")):
                    return f"intake field {name} needs a type (string, boolean, number, list, or enum with values)"
        if self.change:
            old = self.saved("mold")
            for r in old["rules"]:
                if not str(r["source"]).startswith("earlier:"):
                    r["source"] = f"earlier:{r['source']}"
            whole = {}

            def patched(x):
                """The small answer laid over the mold that is live now; the result must be a good mold too."""
                if not isinstance(x, dict) or not isinstance(x.get("rules"), list) or not x["rules"] or not all(isinstance(r, dict) and r.get("id") for r in x["rules"]):
                    return "rules must list the rules that change"
                for r in x["rules"]:        # the old source copied along: the reason it changed is this order
                    if str(r.get("source", "")).startswith("earlier"):
                        r["source"] = "request"
                missed = self.not_covered(self.body["request_text"], x)
                if missed:
                    return missed
                new, gone = {r["id"]: r for r in x["rules"]}, set(x.get("remove") or [])
                rules = [new.pop(r["id"], r) for r in old["rules"] if r["id"] not in gone] + list(new.values())
                kinds = {e.get("kind") for e in old["events"]}
                whole.update({**old, "rules": rules, "intake": {**old["intake"], **(x.get("intake") or {})},
                              "events": old["events"] + [e for e in x.get("events") or [] if isinstance(e, dict) and e.get("kind") not in kinds]})
                return valid(whole)
            self.ask("mold", prompts.MOLD_CHANGE, f"THE MOLD NOW\n{J(old)}\n\nCHANGE ORDER\n{self.body['request_text']}\n\n"
                     f"VIRTUAL TIME OF THE ORDER: {self.body.get('virtual_now')}\n\nPOLICY PAGES NOW\n{J(self.policies, 20000)}\n\nQUESTIONS AND ANSWERS\n{J(talk)}", valid=patched, **self.quick())
            return whole
        material = lambda: (f"REQUEST\n{self.body['request_text']}\n\nCLIENT VIEW\n{J(self.view, 8000)}\n\nTOOLS\n{J(self.tools)}\n\nNOTES ON THE TOOLS\n{self.tool_notes()}\n\n"
                        f"POLICY PAGES\n{J(self.policies, 20000)}\n\nQUESTIONS AND ANSWERS\n{J(talk)}")
        mold = self.ask("mold", prompts.MOLD, material(), valid=valid)
        people = {str(p.get("id") or p.get("persona_id")): p for p in self.people()}
        ask, left = mold.pop("open_questions", None) or [], 58 - len(talk)       # the contract allows 60
        if ask and left > 0 and not self.bad_questions(ask, people):     # writing the rules shows what nobody has said yet
            ask = ask[:min(left, 15)]
            self.put_questions(ask, talk, os.path.join(self.work, "talk.jsonl"))
            nums.update(e["n"] for e in talk)
            mold = self.ask("mold", prompts.MOLD, material() + f"\n\nYOUR FIRST DRAFT, written before the last {len(ask)} answers. "
                            f"Correct it with them and send the whole mold, with open_questions empty:\n{J(mold)}", valid=valid)
            mold.pop("open_questions", None)
        gaps = self.uncovered_values(mold)
        if gaps:        # written down only: asking for rules here made the writer choose "ask the customer" (rehearsal 19 Dec)
            self.store.record("ledger", self.product, {"type": "note", "order": self.oid, "event": "values without a rule", "values": gaps})
        return mold

    @staticmethod
    def uncovered_values(mold):
        """Each value of a listed (enum) intake field that no rule names, e.g. "item_condition is 'unknown'"."""
        text = " ".join(str(r.get("text", "")) for r in mold.get("rules") or []).lower()
        out = []
        for name, f in (mold.get("intake") or {}).items():
            if isinstance(f, dict) and f.get("type") == "enum":
                for v in f.get("values") or []:
                    v = str(v).lower()
                    if not re.search(r"(?<![a-z0-9_])" + re.escape(v) + r"(?![a-z0-9_])", text) and not re.search(
                            r"(?<![a-z0-9_])" + re.escape(v.replace("_", " ")) + r"(?![a-z0-9_])", text):
                        out.append(f"{name} is '{v}'")
        return out

    @staticmethod
    def not_covered(order, x):
        """Every demand must reach a rule, and every number of the order must stand in a rule that was sent (or be named as an old value):
        a limit that is forgotten here would be wrong in the app and in the checks alike."""
        demands = [d for d in x.get("demands") or [] if isinstance(d, dict)]
        if not demands:
            return "'demands' must list everything the order asks for"
        sent = {r["id"] for r in x["rules"]} | set(x.get("remove") or [])
        lost = sorted({str(i) for d in demands for i in d.get("rules") or []} - {str(i) for i in sent})
        if lost:
            return f"your demands touch the rules {lost}, but those rules were not sent"
        flat = lambda s: re.sub(r"(?<=\d),(?=\d{3})", "", s)
        # the rule texts count, not their reasons: a reason that names a new value while the text keeps the old one is a lost change
        texts = [{k: v for k, v in r.items() if k != "reason"} for r in x["rules"]]
        known = set(re.findall(r"\d+(?:\.\d+)?", flat(json.dumps([texts, x.get("intake"), x.get("events"), [d.get("old") for d in demands]]))))
        gone = [n for n in dict.fromkeys(re.findall(r"\d+(?:\.\d+)?", flat(order))) if not {n, f"{float(n) * 100:.0f}", f"{float(n) / 100:g}", f"{1 + float(n) / 100:g}", f"{float(n):g}"} & known]
        return f"the order says {', '.join(gone)}, but no rule you sent says it" if gone else None

    # ---- examiner: sees the mold and the tools, never the code -----------------------------------
    def check_problem(self, c, mold):
        tools = {t["name"]: t for t in self.tools}
        if not (c.get("id") and c.get("steps") and c.get("rules")):
            return "needs id, rules and steps"
        bad = set(c["rules"]) - {r["id"] for r in mold["rules"]}
        if bad:
            return f"unknown rules {sorted(bad)}"
        names = {t["name"] for t in self.tools}

        def flat(x):        # a stub written with other tools' answers nested inside it: each becomes a stub of its own
            out = []
            for s in x.get("stubs") or []:
                if not isinstance(s, dict):
                    continue
                for k in [k for k in s if k in names]:
                    for n in (s.pop(k) if isinstance(s[k], list) else [s.pop(k)]):
                        if isinstance(n, dict) and ({"returns", "error", "match"} & set(n)):
                            out.append({**n, "tool": k})
                        else:       # the tool's answer itself
                            out.append({"tool": k, "returns": n})
                out.append(s)
            return out
        first = lambda x: sorted((s for s in flat(x) if isinstance(s, dict) and isinstance(s.get("tool"), str)), key=lambda s: not s.get("match"))      # the exact ones answer first, the general ones after
        if not all(isinstance(s, dict) for s in c["steps"]):
            return "every step must be an object"
        c["stubs"] = first(c)
        for s in c["steps"]:
            if "stubs" in s:
                s["stubs"] = first(s)
        stubs = c["stubs"] + [x for s in c["steps"] for x in s.get("stubs") or []]
        empty = sorted({s["tool"] for s in stubs if s["tool"] not in self.writes and "returns" not in s and "error" not in s})
        if empty:       # it would answer null without anybody noticing
            return f"a stub for {empty} has neither \"returns\" nor \"error\"; put the tool's answer under \"returns\""
        ids = lambda s: {str(v) for k, v in [*(s.get("payload") or {}).items(), *(s.get("facts") or {}).items()] if v and re.search(r"(^|_)id(_|$)", k) and "customer" not in k}
        for i, s in enumerate(c["steps"]):      # the stand-in world does not remember a payment by itself
            paid = [p for p in c["steps"][:i] if p.get("kind") == s.get("kind") and ids(p) & ids(s)
                    and any("amount" in (x.get("args") or {}) for x in (p.get("expect") or {}).get("calls") or [] if isinstance(x, dict) and x.get("tool") in self.writes)]
            if paid and not any(x["tool"] not in self.writes for x in s.get("stubs") or []):
                return "a later step is about an order that an earlier step already paid out on, but the stubs still show it unpaid; give that later step its own \"stubs\" with the order as it is by then"
        if any(self.placeholder(s.get("returns")) for s in stubs):
            return "a stub describes its fields (like \"string\") instead of holding real values"
        bare = [n for n in tools if n not in self.writes and not n.startswith("policy_") and "search" not in n and "approval" not in n
                and not any(s.get("tool") == n for s in stubs)]
        if bare:
            return f"no stub says what {bare} answer; give every read tool a stub in \"defaults\""
        if isinstance(c["steps"][0], dict) and c["steps"][0].get("kind") in ("approval.decided", "refund.settled"):
            return "starts with an event about earlier work; first play the delivery that created that work"
        given = json.dumps([s.get("returns") for s in stubs])
        known = json.dumps([[s.get("returns"), s.get("match")] for s in stubs])
        for s in c["steps"]:
            oid = (s.get("payload") or {}).get("order_id") if isinstance(s, dict) else None
            money = isinstance(s, dict) and any("amount" in (x.get("args") or {}) for x in (s.get("expect") or {}).get("calls") or [] if isinstance(x, dict))
            if oid and money and json.dumps(oid) not in known:
                return f"the step is about order {oid}, but no stub holds that order, so the amount cannot be right"
        for s in c["steps"]:
            aid = (s.get("payload") or {}).get("approval_id") if isinstance(s, dict) else None
            if aid and json.dumps(aid) not in given:
                return f"approval_id {aid} is in a step, but no stub of the approval tool returns it"
        used = [(s.get("tool"), s.get("match") or {}) for s in stubs]
        for s in c["steps"]:
            if not {"kind", "virtual_now", "payload"} <= set(s):
                return "every step needs kind, virtual_now and payload"
            for k, v in (s.get("facts") or {}).items():
                f = mold["intake"].get(k)
                if not f:
                    return f"unknown fact {k}"
                if f["type"] == "enum" and v is not None and v not in f["values"]:
                    return f"fact {k} cannot be {v!r}"
            e = s.get("expect") or {}
            used += [(x.get("tool"), x.get("args") or {}) for x in e.get("calls") or []] + [(t, {}) for t in e.get("forbid") or []]
        for name, args in used:
            if name not in tools:
                return f"unknown tool {name}"
            extra = set(args) - set(tools[name].get("inputSchema", {}).get("properties") or args)
            if extra:
                return f"{name} has no argument {sorted(extra)}"

    def too_early(self, c):
        """New checks of a change must play after it took effect; older checks of unchanged rules may keep their dates."""
        starts = when(self.body.get("virtual_now")) if self.change else None
        if starts and any((when(s["virtual_now"]) or starts) < starts for s in c["steps"]):
            return f"a step plays before the change took effect; every virtual_now must be {self.body['virtual_now']} or later, with the other dates moved along"

    @staticmethod
    def placeholder(x):
        """True when an answer describes its fields ("string | null") instead of filling them in."""
        if isinstance(x, (dict, list)):
            return any(map(Build.placeholder, x.values() if isinstance(x, dict) else x))
        return isinstance(x, str) and bool(re.fullmatch(r"(string|number|integer|boolean|date|datetime|iso ?8601|null)(\s*\|\s*\w+)*", x.strip(), re.I))

    @staticmethod
    def no_words(x):
        if isinstance(x, dict):
            return {k: "(what the customer means is in the facts)" if k in ("text", "subject", "message", "body") and isinstance(v, str) and len(v) > 20 else Build.no_words(v) for k, v in x.items()}
        return [Build.no_words(v) for v in x] if isinstance(x, list) else x

    @staticmethod
    def fill_from_samples(c, samples):
        """A check's stand-in record keeps every value it states, and gains any field the real record of that tool has and
        it left out. Two Larkspur runs (19 Dec) lost builds to checks whose order had no lines or meal prices: the app
        rightly stopped for a missing fact, and the check was about something else."""
        real = {}
        for x in samples:
            if isinstance(x.get("result"), dict) and x["tool"] not in real:
                real[x["tool"]] = x["result"]

        def fill(mine, theirs):
            if not isinstance(mine, dict) or not isinstance(theirs, dict):
                return mine
            for k, v in theirs.items():
                if k not in mine:
                    mine[k] = json.loads(json.dumps(v))
                elif isinstance(mine[k], dict):
                    fill(mine[k], v)
            return mine
        stubs = list(c.get("stubs") or []) + [s for st in c.get("steps") or [] if isinstance(st, dict) for s in st.get("stubs") or []]
        for s in stubs:
            if isinstance(s, dict) and s.get("tool") in real and isinstance(s.get("returns"), dict) \
                    and set(s["returns"]) & set(real[s["tool"]]):        # same shape only: never a second, different record
                fill(s["returns"], real[s["tool"]])

    @staticmethod
    def drop_wording(c, writes):
        """A text expectation without a number in it tests a phrase, not a decision. The call itself is still expected."""
        steps, seen = c.get("steps") or [], []
        for s in [*(c.get("stubs") or []), *(x for p in steps if isinstance(p, dict) for x in p.get("stubs") or [])]:      # the customer's words of a sample would contradict this case's facts
            if isinstance(s, dict) and s.get("tool") not in writes and "returns" in s:
                s["returns"] = Build.no_words(s["returns"])
        for i, s in enumerate(steps):       # the same payload again is the same event, never a new message: what follows tests nothing
            same = (s.get("kind"), json.dumps(s.get("payload"), sort_keys=True)) if isinstance(s, dict) else None
            if i and same in seen:
                c["steps"] = steps[:i]
                break
            seen.append(same)
        for s in c.get("steps") or []:
            want = s.get("expect") if isinstance(s, dict) else None
            if isinstance(want, dict) and want.get("status") not in ("handled", "deferred", "rejected"):
                want.pop("status", None)        # a ticket status written where the delivery's answer belongs
            if isinstance(want, dict):      # only what changes the world can be expected; a look-up may be done in any way
                want["calls"] = [e for e in want.get("calls") or [] if isinstance(e, dict) and isinstance(e.get("tool"), str) and e["tool"] in writes]
                want["forbid"] = [t for t in want.get("forbid") or [] if isinstance(t, str) and t in writes]
            for e in ((s.get("expect") or {}).get("calls") or []) if isinstance(s, dict) else []:
                for k, v in list((e.get("args") or {}).items()):
                    if k == "idempotency_key" or isinstance(v, str) and len(v) > 12 and " " in v.strip() or Build.placeholder(v) and v is not None or isinstance(v, dict) and not re.search(r"(?<![A-Za-z\d])\d{2,}", str(v.get("$contains", ""))):
                        del e["args"][k]

    def quick(self):
        """Questions and rules of a change: the order is short and the old rules are known, so the model answers without long thinking."""
        s = self.cfg.c["limits"]["quick_seconds_change"]
        return {"options": "quick_change", "seconds": s, "first": s // 2} if self.change else {}

    def hurry(self, always=False):
        """A change is made while customers are being served, so the examiner thinks shorter. Reading one check again never needs long."""
        return {"options": "examine_change", "seconds": self.cfg.c["limits"]["examine_seconds_change"], **({"attempts": 1} if self.change else {})} if self.change or always else {"seconds": self.cfg.c["limits"]["examine_seconds"]}

    def examine(self, mold, samples):
        old = self.saved("checks") if self.change else []
        good, want, notes, untestable = [], [r["id"] for r in mold["rules"]], {}, {}
        if self.change:
            want = [r["id"] for r in mold["rules"] if not str(r["source"]).startswith("earlier:")]

        def batch(rules):
            user = (f"MOLD\n{J(mold)}\n\nTOOLS\n{J(self.tools)}\n\nREAL SAMPLES FROM THE PRACTICE COPY\n{J(samples, 12000)}\n\n"
                    + (f"THE CHANGE TOOK EFFECT AT {self.body.get('virtual_now')}. Play every step after that moment, and choose delivery dates to fit. Check each amount against EVERY limit as it is now.\n" if self.change else "")
                    + f"WRITE CHECKS FOR THESE RULES: {rules}\n" + "\n".join(notes[r] for r in rules if r in notes))
            try:
                return self.ask("examine", prompts.EXAMINE, user, parse=lambda t: worked_out(parse_checks(t)), valid=lambda x: None if isinstance(x.get("checks"), list) else "checks must be a list", **self.hurry())
            except ModelError:
                if not self.change:
                    raise
                return {"checks": []}       # the next round asks again for the rules that still have none

        def in_run(*a):     # a helper thread works for the same stage run
            self.p.models.local.run = run
            return batch(*a)

        def retired(some):      # small groups, asked at the same time as the new checks
            self.p.models.local.run = run
            changed = [r for r in mold["rules"] if r["id"] in want0]
            small = [{"id": c["id"], "rules": c["rules"], "stubs": [x for x in c["stubs"] if x["tool"] not in self.writes][:6], "steps": c["steps"]} for c in some]
            try:
                return self.ask("examine", prompts.RETIRE, f"RULES THAT CHANGED\n{J(changed)}\n\nCHANGE ORDER\n{self.body['request_text']}\n\nCHECKS\n{json.dumps(small, ensure_ascii=False)}",
                            parse=lambda t: worked_out(parse_json(t)), valid=lambda x: None if isinstance(x.get("retire"), list) and isinstance(x.get("update") or [], list) else "retire and update must be lists", **self.hurry())
            except ModelError:      # nobody could say: leave out those that touch a changed rule
                return {"retire": [c["id"] for c in some if want0 & set(c["rules"])]}

        def updated(c, want):
            """The same case with the result it must have now; None when the answer does not fit the case."""
            if not isinstance(want, list) or len(want) != len(c["steps"]) or not all(isinstance(e, dict) for e in want):
                return None
            new = {**c, "steps": [{**s, "expect": e} for s, e in zip(c["steps"], want)]}
            self.drop_wording(new, self.writes)
            return None if self.check_problem(new, mold) else new
        run, want0 = getattr(self.p.models.local, "run", None), set(want)
        began = time.monotonic()
        size = self.cfg.c["limits"]["rules_per_exam_call_change" if self.change else "rules_per_exam_call"]
        for n in range(2 if self.change else 5):
            parts = [want[i:i + size] for i in range(0, len(want), size)] or [[]]
            with cf.ThreadPoolExecutor(16) as pool:
                unsure = [c for c in old if not set(c["rules"]) <= want0]
                drop = [pool.submit(retired, unsure[i:i + 8]) for i in range(0, len(unsure), 8)] if n == 0 else []
                outs = list(pool.map(in_run, parts))
                if old and n == 0:
                    said = [d.result() for d in drop]
                    gone = {i for x in said for i in x["retire"] if isinstance(i, str)}
                    now = {u["id"]: u.get("expect") for x in said for u in x.get("update") or [] if isinstance(u, dict) and isinstance(u.get("id"), str)}
                    old = [updated(c, now[c["id"]]) or {**c, "id": "unusable"} if c["id"] in now else c for c in old]
                    gone.add("unusable")
                    gone |= {c["id"] for c in old if set(c["rules"]) <= want0}      # new checks take the place of those on changed rules
                    old = [c for c in old if c["id"] not in gone and not self.check_problem(c, mold)]
            for out in outs:
                if isinstance(out.get("untestable"), dict):
                    untestable.update({k: str(v) for k, v in out["untestable"].items() if k in want})
            for out in outs:        # a check's own stubs come first; the batch's normal world answers the rest
                usual = [s for s in out.get("defaults") or [] if isinstance(s, dict) and s.get("tool") and not self.placeholder(s.get("returns"))]
                usual += [{"tool": x["tool"], "returns": x["result"]} for x in samples if "result" in x and x["tool"] not in {s["tool"] for s in usual}]
                for c in (c for c in out["checks"] if isinstance(c, dict)):
                    c["stubs"] = [s for s in c.get("stubs") or [] if isinstance(s, dict)] + usual
                    self.fill_from_samples(c, samples)
            for c in (c for out in outs for c in out["checks"] if isinstance(c, dict)):
                self.drop_wording(c, self.writes)
                why = self.check_problem(c, mold) or self.too_early(c)
                if why:
                    for r in c.get("rules") or []:
                        notes[str(r)] = f"An earlier check for {r} could not be used: {why}"
                else:
                    if any(g["id"] == c["id"] for g in good + old):
                        c["id"] += f"-{len(good)}"
                    good.append(c)
            have = {r for c in good for r in c["rules"]}
            want = [r for r in want if r not in have and not (n and r in untestable)]
            if not want or self.change and good and time.monotonic() - began > 0.6 * self.cfg.c["limits"]["examine_seconds_change"]:     # a second round would keep customers waiting
                break
        if not good and not old:
            raise ModelError("the examiner produced no usable check")
        if self.change and good and len(want) < len(want0):      # live customers are waiting: go on with what there is, and say what is missing
            want = []
        if len(want) > self.cfg.c["limits"]["rules_without_check_allowed"] * len(mold["rules"]):
            raise ModelError(f"no usable check for rules {want}")
        have = {r for c in good + old for r in c["rules"]}
        return {"checks": old + good, "uncovered": [r["id"] for r in mold["rules"] if r["id"] not in have], "untestable": untestable}

    # ---- builder: sees the mold, the tools and symptoms, never the checks ---------------------------
    def race(self, mold, samples, checks_f):
        """Every builder model writes its own app and repairs it at the gate. The first app that passes is released, so
        one model that is down or weak does not hold up the order. Builders never see each other's work or the checks."""
        models = self.p.models
        lanes, run = models.lanes("build", self.oid), models.local.run
        if not lanes:
            raise ModelError("no model key is set for stage 'build'")
        cancel, done, passed, errors = threading.Event(), queue.Queue(), {}, []
        accepted = self.operator_accept(mold)
        if accepted:
            return accepted

        def lane(name):
            models.local.run = run
            saved = os.path.join(self.work, f"first-{slug(name)}.py")     # kept when a later stage fails, so it is not paid for twice
            try:
                if os.path.exists(saved):
                    with open(saved) as f:
                        code = f.read()
                else:
                    code = self.build(mold, samples, only=name, cancel=cancel)
                    with open(saved, "w") as f:
                        f.write(code)
                exam = checks_f.result()
                try:
                    done.put((name, {**self.gate(mold, samples, code, exam, only=name, cancel=cancel), "builder": name}, None))
                except ModelError:
                    os.remove(saved)        # refused every time: the next try starts afresh
                    raise
            except Exception as e:
                if isinstance(e, NearMiss):
                    near_misses.append({**e.best, "builder": name})
                elif not isinstance(e, ModelError):
                    traceback.print_exc()
                done.put((name, None, e))

        near_misses = []
        for name in lanes:
            threading.Thread(target=lane, args=(name,), daemon=True).start()
        left, until = len(lanes), None
        while left and lanes[0] not in passed:
            try:
                name, release, error = done.get(timeout=None if until is None else max(0.01, until - time.monotonic()))
            except queue.Empty:
                break
            left -= 1
            if error:
                errors.append(f"{name}: {error}")
                self.store.record("ledger", self.product, {"type": "builder out", "order": self.oid, "builder": name, "error": str(error)[:400]})
                if name == lanes[0] and passed:
                    break
                continue
            passed[name] = release
            wait = 0 if self.change or any(x.startswith(lanes[0]) for x in errors) else self.cfg.c["limits"]["prefer_first_builder_seconds"]
            until = until or time.monotonic() + wait
        cancel.set()
        if not passed and near_misses:
            pick = self.set_aside(mold, near_misses)
            if pick:
                passed[pick["builder"]] = pick
        if not passed:
            self.keep_corrections(mold)
            raise ModelError("no builder passed the gate: " + " | ".join(errors)[:400])
        winner = next(n for n in lanes if n in passed)
        self.store.record("ledger", self.product, {"type": "race", "order": self.oid, "builders": lanes, "passed": list(passed), "released": winner, "errors": errors})
        return passed[winner]

    def operator_accept(self, mold):
        """A person running the harness may accept a builder's last app when they judge the checks it fails to be wrong
        (operator-accept.json in the order's work folder: builder, check ids, reason). The gate still runs every check on
        that exact code once; the app is released only if what fails is within the accepted ids and none moves money.
        Recorded in the ledger as the operator's decision. Added during the Larkspur run of 19 Dec (see CLAIMS.md)."""
        path = os.path.join(self.work, "operator-accept.json")
        if not os.path.exists(path):
            return None
        with open(path) as f:
            a = json.load(f)
        name = a["builder"]
        with open(os.path.join(self.work, f"candidate-{slug(name)}", "app.py")) as f:
            code = f.read()
        with open(os.path.join(self.shelf, f"checks-in-use-{slug(self.oid)}-{slug(name)}.json")) as f:
            checks = json.load(f)["checks"]
        limits = self.cfg.c["limits"]
        results = gate.run_checks(self.candidate(mold, code, name), checks, self.writes, limits["money_check_repeats"])
        failing = [r["id"] for r in results if r["problem"]]
        byid = {c["id"]: c for c in checks}
        with open(os.path.join(self.shelf, "gate.jsonl"), "a") as f:
            f.write(json.dumps({"at": utc(), "order": self.oid, "builder": name, "attempt": "operator", "results": results}) + "\n")
        why = ("fails checks the operator did not accept: " + ", ".join(sorted(set(failing) - set(a["checks"]))) if set(failing) - set(a["checks"]) else
               "a money check fails" if any(byid.get(i, {}).get("moves_money") for i in failing) else "")
        self.store.record("ledger", self.product, {"type": "gate", "order": self.oid, "builder": name, "checks": len(checks), "failed": len(failing),
                          "failing": failing, "operator_accepted": a["checks"], "reason": a["reason"],
                          "outcome": "refused" if why else "pass with checks set aside by the operator", "refused": why or None})
        if why:
            raise ModelError("operator accept refused: " + why)
        with open(os.path.join(self.shelf, "set-aside.jsonl"), "a") as f:
            f.write(json.dumps({"at": utc(), "order": self.oid, "builder": name, "by": "operator", "reason": a["reason"],
                                "set_aside": [c for c in checks if c["id"] in failing]}) + "\n")
        self.store.record("ledger", self.product, {"type": "race", "order": self.oid, "builders": [name], "passed": [name], "released": name,
                          "errors": [], "operator_accept": True})
        return {"mold": mold, "code": code, "checks": [c for c in checks if c["id"] not in failing], "builder": name, "set_aside": failing}

    def set_aside(self, mold, near_misses):
        """No app passed every check. The best one is released only when what it still fails is small, moves no money and
        has resisted repair and review: at most gate_set_aside_max checks and no more than rules_without_check_allowed of
        the rules, none of them a money check, each failed in at least gate_set_aside_after attempts. The checks set
        aside and the reason are written in the ledger. Every money check must pass."""
        limits = self.cfg.c["limits"]
        most = min(int(limits.get("gate_set_aside_max", 2)), int(limits["rules_without_check_allowed"] * len(mold["rules"])))
        after = int(limits.get("gate_set_aside_after", 3))
        ok = []
        for n in near_misses:
            byid = {c["id"]: c for c in n["checks"]}
            bad = n["failing"]
            why = ("too many" if len(bad) > most else
                   "a money check fails" if any(byid.get(i, {}).get("moves_money") for i in bad) else
                   "not tried enough" if any(n["fails"].get(i, 0) < after for i in bad) else "")
            self.store.record("ledger", self.product, {"type": "set aside considered", "order": self.oid, "builder": n["builder"], "failing": bad,
                              "failed_attempts": {i: n["fails"].get(i, 0) for i in bad}, "limit": most, "refused": why or None})
            if bad and not why:
                ok.append(n)
        if not ok:
            return None
        lanes = self.p.models.lanes("build", self.oid)
        n = min(ok, key=lambda x: (len(x["failing"]), lanes.index(x["builder"]) if x["builder"] in lanes else 99))
        gone = set(n["failing"])
        checks = [c for c in n["checks"] if c["id"] not in gone]
        self.store.record("ledger", self.product, {"type": "gate", "order": self.oid, "builder": n["builder"], "checks": len(checks), "failed": 0,
                          "set_aside": sorted(gone), "set_aside_reason": f"no app passed them after repair and review "
                          f"(failed in {', '.join(str(n['fails'][i]) for i in sorted(gone))} attempts); they move no money", "outcome": "pass with checks set aside"})
        with open(os.path.join(self.shelf, "set-aside.jsonl"), "a") as f:
            f.write(json.dumps({"at": utc(), "order": self.oid, "builder": n["builder"], "set_aside": [c for c in n["checks"] if c["id"] in gone]}) + "\n")
        return {"mold": n["mold"], "code": n["code"], "checks": checks, "builder": n["builder"], "set_aside": sorted(gone)}

    def keep_corrections(self, mold):
        """The next try starts from the checks as the examiner corrected them, not from the faulty ones again."""
        path = os.path.join(self.work, "examine.json")
        if not os.path.exists(path) or not (self.corrected or self.taken_back):
            return
        with open(path) as f:
            exam = json.load(f)
        exam["checks"] = [self.corrected.get(c["id"], c) for c in exam["checks"] if c["id"] in self.corrected or c["id"] not in self.taken_back]
        have = {r for c in exam["checks"] for r in c["rules"]}
        exam["uncovered"] = [r["id"] for r in mold["rules"] if r["id"] not in have]
        with open(path + ".tmp", "w") as f:
            json.dump(exam, f)
        os.replace(path + ".tmp", path)

    def build(self, mold, samples, before=None, symptoms=None, only=None, cancel=None):
        user = f"MOLD\n{J(mold)}\n\nTOOLS\n{J(self.tools)}\n\nREAL SAMPLES FROM THE PRACTICE COPY\n{J(samples, 12000)}"
        if before is None and self.change:
            before = self.saved("code")
            user += f"\n\nCHANGE ORDER\n{self.body['request_text']}"
        if before:
            user += f"\n\nAPP.PY NOW\n```python\n{before}\n```\nSend the whole new app.py."
        if symptoms:
            user += "\n\nTHE EXAMINER FOUND PROBLEMS (you are told only the rules and what your app did; read those rules again and find the branch that is wrong)\n" + "\n".join(symptoms)
        prompt_log = os.path.join(self.work, "builder-prompts.jsonl")   # proof of what the builder saw
        with open(prompt_log, "a") as f:
            f.write(json.dumps({"at": utc(), "builder": only, "prompt": user}) + "\n")

        def parse(text):
            blocks = re.findall(r"```(?:python)?\s*\n(.*?)```", text, re.S)
            return max(blocks, key=len) if blocks else text

        def valid(code):
            tree = ast.parse(code)
            if not any(isinstance(n, ast.FunctionDef) and n.name == "handle" for n in tree.body):
                return "app.py must define handle(ctx)"
            allowed = {"re", "math", "json", "datetime", "decimal", "collections", "itertools", "functools", "runtime", "hashlib", "string", "typing", "__future__", "zoneinfo", "dataclasses", "enum", "operator", "copy", "textwrap", "unicodedata", "calendar", "time", "fractions"}
            for n in ast.walk(tree):
                names = [a.name for a in n.names] if isinstance(n, ast.Import) else [n.module or ""] if isinstance(n, ast.ImportFrom) else []
                if any(x.split(".")[0] not in allowed for x in names):
                    return f"app.py may import only {sorted(allowed)}"
                if isinstance(n, ast.Call) and isinstance(n.func, ast.Name) and n.func.id in ("open", "eval", "exec", "__import__"):
                    return f"app.py may not call {n.func.id}"
        return self.ask("build", prompts.BUILD, user, parse=parse, valid=valid, only=only, cancel=cancel)

    # ---- gate -----------------------------------------------------------------------------------
    def candidate(self, mold, code, name=None):
        d = os.path.join(self.work, "candidate" + ("-" + slug(name) if name else ""))
        shutil.rmtree(d, ignore_errors=True)
        os.makedirs(d)
        root = os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "scaffold")
        for n in ("runtime.py", "mcp_client.py"):
            shutil.copy(os.path.join(root, n), d)
        with open(os.path.join(d, "app.py"), "w") as f:
            f.write(code)
        with open(os.path.join(d, "mold.json"), "w") as f:
            json.dump(mold, f)
        return d

    def gate(self, mold, samples, code, exam, only=None, cancel=None):
        self.store.order(self.oid, state="testing")
        checks, seen, limits = exam["checks"], {}, self.cfg.c["limits"]
        best = None     # (failures, code, symptoms) of the best version so far
        near = None     # (failures, code, checks, failing check ids) of the version with the fewest failures, for NearMiss
        fails = {}      # check id -> attempts it failed in
        for attempt in range(1, limits["build_attempts"] + 1):
            results = gate.run_checks(self.candidate(mold, code, only), checks, self.writes, limits["money_check_repeats"])
            failed = [r for r in results if r["problem"]]
            for r in failed:
                fails[r["id"]] = fails.get(r["id"], 0) + 1
            if near is None or len(failed) <= near[0]:
                near = (len(failed), code, checks, [r["id"] for r in failed])
            with open(os.path.join(self.shelf, f"checks-in-use-{slug(self.oid)}-{slug(only or 'any')}.json"), "w") as f:       # the exact set this attempt was judged by
                json.dump({"at": utc(), "attempt": attempt, "checks": checks}, f)
            with open(os.path.join(self.shelf, "gate.jsonl"), "a") as f:
                f.write(json.dumps({"at": utc(), "order": self.oid, "builder": only, "attempt": attempt, "results": results}) + "\n")
            self.store.record("ledger", self.product, {"type": "gate", "order": self.oid, "builder": only, "attempt": attempt, "checks": len(checks),
                              "failed": len(failed), "uncovered_rules": exam["uncovered"], "outcome": "fail" if failed else "pass"})
            self.store.order(self.oid, note=f"gate attempt {attempt}: {len(checks) - len(failed)} of {len(checks)} checks pass")
            if not failed:
                return {"mold": mold, "code": code, "checks": checks}
            if attempt == limits["build_attempts"]:
                break
            # A failing check may itself be wrong. Before a builder is told anything, the examiner looks at it again, from the mold alone.
            for r in failed:
                seen[r["id"]] = seen.get(r["id"], 0) + 1
            doubt = [r for r in failed if seen[r["id"]] in (1, 3)]
            if doubt:
                before = {c["id"]: c for c in checks}
                checks = self.review(mold, checks, doubt)
                changed = [c for c in checks if c is not before[c["id"]]]
                if changed:
                    again = gate.run_checks(self.candidate(mold, code, only), changed, self.writes, limits["money_check_repeats"])
                    failed = [r for r in failed if r["id"] not in {c["id"] for c in changed}] + [r for r in again if r["problem"]]
                    self.store.record("ledger", self.product, {"type": "gate", "order": self.oid, "builder": only, "attempt": attempt, "checks": len(checks), "failed": len(failed),
                                      "uncovered_rules": exam["uncovered"], "corrected_checks": len(changed), "outcome": "fail" if failed else "pass"})
                    if not failed:
                        return {"mold": mold, "code": code, "checks": checks}
            dispute = [r for r in failed if seen[r["id"]] >= 2 and r["id"] not in self.heard]
            if dispute:     # repaired, reviewed, and still no agreement: somebody else judges, without seeing what the check expects
                out = self.second_opinion(mold, checks, dispute)
                if out:
                    checks = [c for c in checks if c["id"] not in out]
                    failed = [r for r in failed if r["id"] not in out]
                    have = {x for c in checks for x in c["rules"]}
                    exam = {**exam, "uncovered": [r["id"] for r in mold["rules"] if r["id"] not in have]}
                    if not failed:
                        self.store.record("ledger", self.product, {"type": "gate", "order": self.oid, "builder": only, "attempt": attempt, "checks": len(checks), "failed": 0,
                                          "uncovered_rules": exam["uncovered"], "set_aside": sorted(out), "outcome": "pass"})
                        return {"mold": mold, "code": code, "checks": checks}
            gone = {r["id"] for r in failed if r["id"] in self.taken_back}
            if gone:        # on record, and the rule counts as uncovered when no other check is left for it
                self.store.record("ledger", self.product, {"type": "checks taken back by the examiner", "order": self.oid, "count": len(gone), "rules": sorted({x for r in failed if r["id"] in gone for x in r["rules"]})})
                checks, failed = [c for c in checks if c["id"] not in gone], [r for r in failed if r["id"] not in gone]
                have = {x for c in checks for x in c["rules"]}
                exam = {**exam, "uncovered": [r["id"] for r in mold["rules"] if r["id"] not in have]}
                if not failed:
                    self.store.record("ledger", self.product, {"type": "gate", "order": self.oid, "builder": only, "attempt": attempt, "checks": len(checks), "failed": 0,
                                      "uncovered_rules": exam["uncovered"], "outcome": "pass"})
                    return {"mold": mold, "code": code, "checks": checks}
            symptoms = sorted({f"- rules {', '.join(r['rules'])}: {r['problem']}.{self.what_it_did(r)}" for r in failed})
            if best is None or len(failed) <= best[0]:
                best = (len(failed), code, symptoms)
            else:       # the repair broke more than it fixed: go on from the better version
                _, code, symptoms = best
            code = self.build(mold, samples, before=code, symptoms=symptoms, only=only, cancel=cancel)
        raise NearMiss(f"the gate refused every build after {limits['build_attempts']} attempts",
                       {"mold": mold, "code": near[1], "checks": near[2], "failing": near[3], "fails": fails})

    @staticmethod
    def what_it_did(r):
        """The app's own behaviour in the failing case, so the builder can find the branch. Never the case or what was expected."""
        steps = [x for x in r["observed"] if "calls" in x]
        if not steps or "crashed" in r["problem"]:
            return ""
        did = [c["tool"] + (f"({c['args']['status']})" if c["tool"].endswith("set_status") else "") + ("" if c["ok"] else " (refused by the system)") for c in steps[-1]["calls"]]
        said = (steps[-1]["answer"].get("done") or {}) if isinstance(steps[-1]["answer"], dict) else {}
        return f" Your app did: {', '.join(did) or 'nothing'}, and answered {said.get('status')!r} with the summary {str(said.get('summary'))[:160]!r}. That is not what these rules say for that case."

    def practice(self, r, samples):
        """Run the gated app against the client's practice copy. This finds what a stand-in world cannot: wrong argument
        names, unexpected shapes, refused calls. It must pass the gate again after any repair."""
        real = [x for x in samples if not x.get("assumed") and not x["tool"].startswith("policy_")]      # made-up ids would only prove that they do not exist
        plan = {"deliveries": []} if not real else self.ask("probe", prompts.PRACTICE, f"MOLD\n{J(r['mold'])}\n\nCLIENT VIEW\n{J(self.view, 6000)}\n\nREAL SAMPLES\n{J(real, 12000)}",
                        valid=lambda x: None if isinstance(x.get("deliveries"), list) and all(
                            {"kind", "virtual_now", "payload"} <= set(d) for d in x["deliveries"]) else "deliveries must be a list of {kind, virtual_now, payload}")
        seen = json.dumps([x["result"] for x in real if "result" in x] + [self.view], ensure_ascii=False)
        ids = lambda d: [(k, v) for k, v in (d["payload"] if isinstance(d["payload"], dict) else {}).items() if k.endswith("_id") and v]

        def exists(k, v):
            """Seen in a real answer, or the client's own system finds it when asked."""
            if json.dumps(v, ensure_ascii=False) in seen:
                return True
            for t in self.tools:
                if t["name"] not in self.writes and (t.get("inputSchema") or {}).get("required") == [k]:
                    try:
                        self.world.call(t["name"], {k: v})
                        return True
                    except WorldError:
                        pass
            return False
        plan["deliveries"] = [d for d in plan["deliveries"][:8] if ids(d) and all(exists(*x) for x in ids(d))]
        for attempt in (1, 2, 3):
            errors = self.p.deployer.trial(self.product, self.candidate(r["mold"], r["code"]), self.body["world"], plan["deliveries"][:8]) if plan["deliveries"] else []
            self.store.record("ledger", self.product, {"type": "practice", "order": self.oid, "attempt": attempt, "deliveries": len(plan["deliveries"][:8]),
                              "errors": errors, "outcome": "not possible" if not plan["deliveries"] else "errors" if errors else "ok"})
            try:
                self.world.call("practice_reset", {})
            except WorldError:
                pass
            if not errors or attempt == 3:      # errors left here may be the made-up delivery's fault: they are recorded, not hidden
                return r
            try:
                code = self.build(r["mold"], samples, before=r["code"], symptoms=[f"- in the practice copy: {e}" for e in errors], only=r["builder"])
                r = {**r, **self.gate(r["mold"], samples, code, {"checks": r["checks"], "uncovered": []}, only=r["builder"]), "builder": r["builder"]}
            except ModelError as e:     # the app that passed the gate stays; the practice errors are on record above
                self.store.record("ledger", self.product, {"type": "practice", "order": self.oid, "outcome": "repair not gated, gated version kept", "error": str(e)[:300]})
                return r

    def second_opinion(self, mold, checks, dispute):
        """Ids of the checks to set aside: a second examiner, who is not told what was expected, finds what the app did right.
        A check that says "no money here" while the app paid is never set aside this way. Every case is on record."""
        route = [x for x in self.p.models.lanes("second", self.oid)][:1]
        by, run, out = {c["id"]: c for c in checks}, self.p.models.local.run, set()
        if not route:
            return out

        def look(r):
            self.p.models.local.run = run
            c = by[r["id"]]
            case = [{k: s.get(k) for k in ("kind", "virtual_now", "payload", "facts", "stubs") if k != "stubs" or s.get(k)} for s in c["steps"][:1 + max((o["step"] for o in r["observed"]), default=0)]]      # later steps were never played
            world = [s for s in c["stubs"] if s["tool"] not in self.writes or s.get("error") or s.get("returns")]
            user = f"MOLD\n{J(mold)}\n\nTOOLS\n{J([{k: t.get(k) for k in ('name', 'description')} for t in self.tools])}\n\nTHE WORLD OF THIS CASE (first match answers)\n{J(world, 9000)}\n\nTHE STEPS\n{J(case)}\n\nWHAT THE PROGRAM DID, WITH WHAT EACH LOOK-UP REALLY ANSWERED (\"reads\")\n{J(r['observed'], 12000)}"
            try:
                return r, self.ask("second", prompts.SECOND, user, valid=lambda x: None if x.get("program_is") in ("right", "wrong", "unclear") else "program_is must be right, wrong or unclear", only=route[0], seconds=90, attempts=2)
            except ModelError as e:
                return r, {"program_is": "unclear", "trace": str(e)[:200]}
        with cf.ThreadPoolExecutor(4) as pool:
            said = list(pool.map(look, dispute))
        for r, v in said:
            self.heard.add(r["id"])
            paid = any(x["ok"] and "amount" in x["args"] and x["tool"] in (s.get("expect") or {}).get("forbid", []) for s, o in zip(by[r["id"]]["steps"], [o for o in r["observed"] if "calls" in o]) for x in o["calls"])
            aside = v["program_is"] == "right" and not paid and "crashed" not in r["problem"] and "repeated event" not in r["problem"]
            if aside:
                out.add(r["id"])
            self.store.record("ledger", self.product, {"type": "second opinion", "order": self.oid, "rules": r["rules"], "program_is": v["program_is"], "set_aside": aside})
            with open(os.path.join(self.shelf, "second-opinions.jsonl"), "a") as f:
                f.write(json.dumps({"at": utc(), "order": self.oid, "id": r["id"], "problem": r["problem"], **v, "set_aside": aside}) + "\n")
        return out

    @staticmethod
    def same_case(old, new):
        """A correction may change what is expected and add what was missing, never what happened to the customer: that would
        turn a check that found a bug into an easier one."""
        said = lambda c: [(s.get("kind"), k, v) for s in c.get("steps") or [] if isinstance(s, dict) for k, v in (s.get("facts") or {}).items() if v not in (None, False, "unknown", "")]
        now = said(new)
        return all(x in now for x in said(old))

    def review(self, mold, checks, doubt):
        by, run = {c["id"]: c for c in checks}, self.p.models.local.run

        def look(some):
            self.p.models.local.run = run
            user = f"MOLD\n{J(mold)}\n\nTOOLS\n{J(self.tools)}\n\nFAILING CHECKS WITH WHAT THE APP DID (\"reads\" is what each look-up really answered in the stand-in world)\n" + J(
                [{"check": by[r["id"]], "problem": r["problem"], "observed": r["observed"]} for r in some])
            try:
                return self.ask("examine", prompts.REVIEW, user, parse=lambda t: worked_out(parse_json(t)), valid=lambda x: None if isinstance(x.get("verdicts"), list) else "verdicts must be a list", **self.hurry(always=True))["verdicts"]
            except ModelError:
                return []       # no second opinion: the checks stay as they are
        with self.review_lock:      # what was corrected for one builder holds for the other
            for r in doubt:
                if r["id"] in self.corrected and self.corrected[r["id"]] is not by[r["id"]]:
                    by[r["id"]] = self.corrected[r["id"]]
            todo = [r for r in doubt if r["id"] not in self.corrected]
            with cf.ThreadPoolExecutor(6) as pool:
                verdicts = [v for vs in pool.map(look, [[r] for r in todo]) for v in vs if isinstance(v, dict)]
            for v in verdicts:
                fixed = v.get("fixed_check")
                if v.get("id") in by and v.get("check_is_wrong") and isinstance(fixed, dict):
                    old = by[v["id"]]
                    fixed = {**fixed, "id": v["id"], "stubs": [s for s in fixed.get("stubs") or [] if isinstance(s, dict)] + (old.get("stubs") or [])}
                    if isinstance(fixed.get("steps"), list) and len(fixed["steps"]) == len(old["steps"]):
                        fixed["steps"] = [{**n, "stubs": [*(n.get("stubs") or []), *o["stubs"]]} if isinstance(n, dict) and o.get("stubs") else n for n, o in zip(fixed["steps"], old["steps"])]
                    self.drop_wording(fixed, self.writes)
                    if self.same_case(old, fixed) and not self.check_problem(fixed, mold):     # a check can be corrected, never simply dropped
                        by[v["id"]] = self.corrected[v["id"]] = fixed
                        with open(os.path.join(self.shelf, "corrected-checks.jsonl"), "a") as f:      # on disk, so every correction can be replayed
                            f.write(json.dumps({"at": utc(), "order": self.oid, "id": v["id"], "why": str(v.get("why"))[:500], "before": old, "after": fixed}) + "\n")
                        continue
                if v.get("id") in by and v.get("check_is_wrong"):       # the examiner takes it back, but its correction cannot be used
                    self.taken_back[v["id"]] = str(v.get("why"))[:300]
        with open(os.path.join(self.shelf, "reviews.jsonl"), "a") as f:
            f.write(json.dumps({"at": utc(), "order": self.oid, "verdicts": verdicts}) + "\n")
        return list(by.values())

    # ---- release ---------------------------------------------------------------------------------
    def release(self, r):
        version = self.repo.next_version()
        rules = "\n".join(f"- {x['id']}: {x['text']}" for x in r["mold"]["rules"])
        issue = self.repo.open_issue("Change: " + self.body["request_text"][:60] if self.change else "Build: " + r["mold"]["name"],
                                     f"Order: {self.oid}\nRun: {self.run_id}\n\n{self.body['request_text']}\n\nRules to meet:\n{rules}")
        self.repo.write({"app.py": r["code"], "mold.json": json.dumps(r["mold"], indent=1), "MOLD.md": mold_markdown(r["mold"], version)})
        sha = self.repo.commit(f"{version}: {'change' if self.change else 'first release'}", issue, self.run_id, self.oid, tag="v" + version)
        pushed = self.repo.push()
        d = self.repo.checkout(sha, os.path.join(self.cfg.data, "releases", self.product, version))
        self.store.run("insert or replace into versions values(?,?,?,?,?)", self.product, version, sha, d, utc())
        self.store.run("update products set repo=? where product_id=?", self.repo.url, self.product)
        with open(os.path.join(self.work, "stage-runs.txt")) as f:
            made_by = f.read().split()      # ties every stage run to the commit it led to
        self.store.record("ledger", self.product, {"type": "release", "order": self.oid, "stage_runs": made_by, "run": self.run_id, "version": version,
                          "commit": sha, "issue": issue, "repo": self.repo.url, "pushed": pushed,
                          **({"push_problem": self.repo.push_error} if self.repo.push_error else {})})
        return {"version": version, "commit_sha": sha}

    def report(self, rel, notes="passed the gate"):
        if self.change:
            args = {"order_id": self.oid, **rel}
            tool = "report_change_live"
        else:
            args = {"order_id": self.oid, "release": {"product_id": self.product, **rel, "notes": notes}}
            if self.repo.url.startswith("https://"):
                args["release"]["repo_url"] = self.repo.url
            tool = "mark_build_complete"
        self.world.call(tool, args)
        self.store.record("ledger", self.product, {"type": "reported", "order": self.oid, "tool": tool, **rel})
        return {"product_id": self.product, "repo_url": self.repo.url, **rel}

    def sharpen(self, r, samples):
        """Small bugs are planted in the finished app. A changed limit that no check notices means that limit is not tested on both sides:
        the examiner is told only the rule and the number, writes the missing checks, and the app must pass the gate with them too."""
        mold, checks = r["mold"], r["checks"]
        found = gate.mutation_run(self.candidate(mold, r["code"], "sharpen"), checks, self.writes)
        numbers = {m[1] for x in found if not x["caught_by"] and (m := re.match(r"number (\S+) changed", x["bug"]))}
        flat = lambda s: re.sub(r"(?<=\d),(?=\d{3})", "", s)
        weak = {x["id"]: sorted(n for n in numbers if re.search(rf"(?<![\d.]){re.escape(n)}(?![\d]|\.\d)", flat(x["text"]))) for x in mold["rules"]}
        weak = {k: v for k, v in weak.items() if v}
        note = {"type": "sharpen", "order": self.oid, "planted": len(found), "caught": sum(1 for x in found if x["caught_by"]), "weak": weak}
        if not weak:
            self.store.record("ledger", self.product, note)
            return r
        run = self.p.models.local.run

        def more(item):
            self.p.models.local.run = run
            user = (f"MOLD\n{J(mold)}\n\nTOOLS\n{J(self.tools)}\n\nREAL SAMPLES FROM THE PRACTICE COPY\n{J(samples, 12000)}\n\nWRITE CHECKS FOR THESE RULES: {[item[0]]}\n"
                    f"Only one thing is missing: nothing yet tells the number {' or '.join(item[1])} in this rule from a number one higher. Write the pair of cases for it, one exactly on it and one a single step past it.")
            try:
                return self.ask("examine", prompts.EXAMINE, user, parse=lambda t: worked_out(parse_checks(t)), valid=lambda x: None if isinstance(x.get("checks"), list) else "checks must be a list", **self.hurry(always=True))
            except ModelError:
                return {"checks": []}
        with cf.ThreadPoolExecutor(8) as pool:
            outs = list(pool.map(more, list(weak.items())[:8]))
        new, taken = [], {c["id"] for c in checks}
        for out in outs:
            usual = [s for s in out.get("defaults") or [] if isinstance(s, dict) and s.get("tool") and not self.placeholder(s.get("returns"))]
            usual += [{"tool": x["tool"], "returns": x["result"]} for x in samples if "result" in x and x["tool"] not in {s["tool"] for s in usual}]
            for c in out["checks"]:
                if isinstance(c, dict):
                    c["stubs"] = [s for s in c.get("stubs") or [] if isinstance(s, dict)] + usual
                    self.fill_from_samples(c, samples)
                    self.drop_wording(c, self.writes)
                    if not self.check_problem(c, mold):
                        c["id"] = f"{c['id']}-edge{len(new)}" if c["id"] in taken else c["id"]
                        taken.add(c["id"])
                        new.append(c)
        self.store.record("ledger", self.product, {**note, "new_checks": len(new)})
        if not new:
            return r
        try:
            return {**self.gate(mold, samples, r["code"], {"checks": checks + new, "uncovered": []}, only=r["builder"]), "builder": r["builder"]}
        except ModelError as e:     # the app that passed the first checks stays; the open question is on record
            self.store.record("ledger", self.product, {"type": "sharpen", "order": self.oid, "outcome": "new checks not met, first version kept", "error": str(e)[:300]})
            return r

    def plant_bugs(self, rel, checks):
        try:
            v = self.store.one("select dir from versions where product_id=? and version=?", self.product, rel["version"])
            found = gate.mutation_run(v["dir"], checks, self.writes)
            with open(os.path.join(self.shelf, f"planted-bugs-{rel['version']}.json"), "w") as f:
                json.dump(found, f, indent=1)
            self.store.record("ledger", self.product, {"type": "planted_bugs", "order": self.oid, "version": rel["version"],
                              "planted": len(found), "caught": sum(1 for x in found if x["caught_by"])})
        except Exception:
            traceback.print_exc()
