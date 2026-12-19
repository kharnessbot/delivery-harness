"""The gate: plays the examiner's checks against a build. The app process sees only deliveries and answers
from a stand-in world. What a check expects stays in this process."""
import ast, concurrent.futures as cf, copy, json, os, queue, re, shutil, subprocess, sys, tempfile, threading
from decimal import Decimal


def matches(want, got):
    if isinstance(want, dict):
        if "$contains" in want:
            word, text = str(want["$contains"]).lower(), str(got).lower().replace(",", "")
            # 14200 cents may be written as $142.00 or $142
            return word in text or word.isdigit() and len(word) > 2 and (f"{int(word) / 100:.2f}" in text or word.endswith("00") and f"${word[:-2]}" in text)
        return isinstance(got, dict) and all(k in got and matches(v, got[k]) for k, v in want.items())
    if isinstance(want, bool) or want is None:
        return want == got
    if isinstance(want, (int, float)):
        try:
            return abs(float(got) - want) < 0.005
        except (TypeError, ValueError):
            return False
    if isinstance(want, list):
        return isinstance(got, list) and len(want) == len(got) and all(map(matches, want, got))
    return str(want).strip().lower() == str(got).strip().lower()


TEMPORARY = re.compile(r"\b5\d\d\b|temporar|unavailable|timed? ?out", re.I)


class StandIn:
    """A world made of the check's stubs. Writes count once per idempotency key."""
    def __init__(self, stubs, writes):
        self.stubs, self.writes, self.calls, self.seen, self.unknown, self.passing = stubs, writes, [], {}, [], []
        self.step = []      # answers that hold during one step only; they come first
        self.reads = []     # what each look-up really answered, for whoever judges a disagreement

    def __call__(self, tool, args):
        key = args.get("idempotency_key")
        if tool in self.writes and not key:
            return {"error": "idempotency_key is required"}
        if key and (tool, key) in self.seen:
            return self.seen[tool, key]
        plain = {k: v for k, v in args.items() if k != "idempotency_key"}
        stub = next((s for s in self.step + self.stubs if s["tool"] == tool and matches(s.get("match") or {}, plain)), None)
        if (stub is None or not any(s is stub for s in self.step)) and re.search(r"search|find", tool):
            # A search answer given for this step holds for any search in it: how an app words its query (by customer or
            # by order) must not decide a check. Found in a check of 19 Dec that only answered a search by customer id.
            stub = next((s for s in self.step if s["tool"] == tool), stub)
        if stub is None:
            if tool not in self.writes:
                self.unknown.append({"tool": tool, "args": plain})
            out = {"result": {"ok": True}} if tool in self.writes else {"error": "not found"}
        elif stub.get("error") and TEMPORARY.search(str(stub["error"])):      # passes by itself: refused once, then it works
            if not any(s is stub for s in self.passing):
                self.passing.append(stub)
                out = {"error": str(stub["error"])}
            else:
                out = {"result": {"ok": True} if stub.get("returns") is None else stub["returns"]}
        elif stub.get("error"):
            out = {"error": str(stub["error"])}
        else:
            out = {"result": stub.get("returns")}
        if tool not in self.writes:
            self.reads.append({"tool": tool, "args": plain, "answer": out.get("result", out)})
        if tool in self.writes:
            self.calls.append({"tool": tool, "args": plain, "ok": "result" in out, **({"never": True} if "error" in out and not TEMPORARY.search(out["error"]) else {})})
            if "result" in out:
                self.seen[tool, key] = out
        return out


class AppProcess:
    def __init__(self, app_dir):
        env = {"PATH": os.environ.get("PATH", ""), "PYTHONDONTWRITEBYTECODE": "1"}
        self.p = subprocess.Popen([sys.executable, os.path.join(app_dir, "runtime.py"), "check"], cwd=app_dir, env=env,
                                  stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True)
        self.lines, self.err = queue.Queue(), []
        threading.Thread(target=lambda: ([self.lines.put(x) for x in self.p.stdout], self.lines.put(None)), daemon=True).start()
        threading.Thread(target=lambda: self.err.extend(self.p.stderr), daemon=True).start()

    def deliver(self, delivery, facts, world, seconds=10):
        try:
            self._send({"delivery": delivery, "facts": facts})
            while True:
                line = self.lines.get(timeout=seconds)
                if line is None:
                    return {"crash": "did not start", "message": "".join(self.err)[-300:]}
                msg = json.loads(line)
                if "tool" not in msg:
                    return msg
                self._send(world(msg["tool"], msg["args"]))
        except queue.Empty:
            return {"crash": "timeout", "message": "no answer in time"}
        except OSError:
            return {"crash": "did not start", "message": "".join(self.err)[-300:]}

    def _send(self, o):
        self.p.stdin.write(json.dumps(o) + "\n")
        self.p.stdin.flush()

    def close(self):
        self.p.kill()
        self.p.wait()


def play(app_dir, check, writes):
    """Returns (problem or None, observed). `problem` is a short symptom that says nothing about what was expected."""
    app, world, observed = AppProcess(app_dir), StandIn(check.get("stubs") or [], writes), []
    try:
        for n, step in enumerate(check["steps"]):
            delivery = {"kind": step["kind"], "virtual_now": step["virtual_now"], "payload": step["payload"], "request_id": f"c{n}"}
            world.step = step.get("stubs") or []
            before, looked = len(world.calls), len(world.reads)
            hiccups = len(world.passing)
            out = app.deliver(delivery, step.get("facts") or {}, world)
            while "crash" in out and len(world.passing) > hiccups:      # live, the harness sends the delivery again after a temporary error
                hiccups = len(world.passing)
                out = app.deliver(delivery, step.get("facts") or {}, world)
            calls = world.calls[before:]
            observed.append({"step": n, "answer": out, "calls": calls, "reads": world.reads[looked:], **({"reads the check has no stub for": world.unknown} if world.unknown else {})})
            if "crash" in out:
                return f"app crashed: {out['crash']} at app.py line {out.get('line')}: {out.get('message', '')}", observed
            want = step.get("expect") or {}
            if want.get("status") and (out["done"] or {}).get("status") != want["status"]:
                return "wrong delivery status", observed
            left = [c for c in calls if c["ok"]]
            for w in want.get("calls") or []:
                hit = next((c for c in left if c["tool"] == w["tool"] and matches(w.get("args") or {}, c["args"])), None)
                if not hit and any(c.get("never") and c["tool"] == w["tool"] and matches(w.get("args") or {}, c["args"]) for c in calls):
                    continue        # this world always refuses that call: trying it is all that can be expected
                if not hit and all(any(c["tool"] == w["tool"] and c["ok"] is ok and matches(w.get("args") or {}, c["args"]) for c in calls) for ok in (True, False)):
                    continue        # refused at first, done on the second try: both tries were expected
                if not hit and "set_" in w["tool"]:      # already so from an earlier step: nothing left to set
                    last = next((c for c in reversed(world.calls[:before]) if c["ok"] and c["tool"] == w["tool"]
                                 and all(c["args"].get(k) == v for k, v in (w.get("args") or {}).items() if k.endswith("_id"))), None)
                    if last and matches(w.get("args") or {}, last["args"]) and not any(c["tool"] == w["tool"] for c in calls):
                        continue
                if not hit:
                    same = any(c["tool"] == w["tool"] for c in calls)
                    return ("an action had wrong details" if same else "an expected action was not taken"), observed
                left.remove(hit)
            for tool in want.get("forbid") or []:
                if any(c["tool"] == tool and c["ok"] for c in calls):      # a refused call changed nothing
                    return "took an action the rule does not allow", observed
            # Holds for every product: the same event again, under a new id, must change nothing.
            before = len(world.calls)
            again = app.deliver({**delivery, "request_id": f"c{n}-again"}, step.get("facts") or {}, world)
            if len(world.calls) > before or "crash" in again:
                observed.append({"step": n, "repeat": True, "answer": again, "calls": world.calls[before:]})
                return "a repeated event was not handled safely (it acted again or crashed)", observed
        return None, observed
    finally:
        app.close()


def run_checks(app_dir, checks, writes, money_repeats=3):
    results = []
    for c in checks:
        times = money_repeats if c.get("moves_money") else 1
        problem, observed, passed = None, [], 0
        for _ in range(times):
            problem, observed = play(app_dir, c, writes)
            if problem:
                break
            passed += 1
        results.append({"id": c["id"], "rules": c["rules"], "runs": times, "passed": passed, "problem": problem, "observed": observed})
    return results


def plant_bugs(source, limit=24):
    """Copies of the app with one small bug each: a comparison flipped or a number changed."""
    flip = {ast.Gt: ast.GtE, ast.GtE: ast.Gt, ast.Lt: ast.LtE, ast.LtE: ast.Lt, ast.Eq: ast.NotEq, ast.NotEq: ast.Eq}
    tree, spots = ast.parse(source), []
    for i, node in enumerate(ast.walk(tree)):
        if isinstance(node, ast.Compare) and type(node.ops[0]) in flip:
            spots.append((i, "comparison flipped", node.lineno))
        elif isinstance(node, ast.Constant) and type(node.value) in (int, float) and node.value not in (0, 1):
            spots.append((i, f"number {node.value} changed", node.lineno))
        elif isinstance(node, ast.Constant) and isinstance(node.value, str) and re.fullmatch(r"\d+(\.\d+)?", node.value) and float(node.value):
            spots.append((i, f"number {node.value} changed", node.lineno))      # Decimal("250")
    for i, what, line in spots[::max(1, -(-len(spots) // limit))]:
        t = copy.deepcopy(tree)
        node = list(ast.walk(t))[i]
        if isinstance(node, ast.Compare):
            node.ops[0] = flip[type(node.ops[0])]()
        else:
            node.value = str(Decimal(node.value) + 1) if isinstance(node.value, str) else node.value + 1
        yield {"bug": what, "line": line}, ast.unparse(t)


def mutation_run(app_dir, checks, writes):
    with open(os.path.join(app_dir, "app.py")) as f:
        source = f.read()

    def one(bug):
        info, bad = bug
        with tempfile.TemporaryDirectory() as d:
            copy_dir = shutil.copytree(app_dir, os.path.join(d, "app"), ignore=shutil.ignore_patterns(".git", "__pycache__"))
            with open(os.path.join(copy_dir, "app.py"), "w") as f:
                f.write(bad)
            caught = next((c["id"] for c in checks if play(copy_dir, c, writes)[0]), None)
        return {**info, "caught_by": caught}
    with cf.ThreadPoolExecutor(4) as pool:
        return list(pool.map(one, plant_bugs(source)))
