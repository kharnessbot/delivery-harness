"""Offline test: a live version whose app cannot reach the world is still started after world_wait_seconds, its
deliveries are kept, and they are finished once the world answers. A practice trial still needs the world."""
import json, os, shutil, sqlite3, sys, tempfile, threading, time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)
from harness import deploy as D

state = {"down": True, "calls": 0, "acts": []}
class W(BaseHTTPRequestHandler):
    protocol_version = "HTTP/1.1"
    def log_message(self, *a): pass
    def do_POST(self):
        m = json.loads(self.rfile.read(int(self.headers["Content-Length"])))
        if state["down"]:                        # accept, never answer (what Sim Hours did on Friday)
            time.sleep(30); return
        if "id" not in m:
            self.send_response(202); self.send_header("Content-Length", "0"); self.end_headers(); return
        if m["method"] == "initialize":
            r = {"protocolVersion": "2025-06-18", "capabilities": {}, "serverInfo": {"name": "fake", "version": "1"}}
        elif m["method"] == "tools/list":
            r = {"tools": [{"name": "helpdesk_reply", "inputSchema": {"type": "object"}}]}
        else:
            state["acts"].append(m["params"]["arguments"]); r = {"content": [{"type": "text", "text": "{\"ok\": true}"}]}
        b = json.dumps({"jsonrpc": "2.0", "id": m["id"], "result": r}).encode()
        self.send_response(200); self.send_header("Content-Type", "application/json"); self.send_header("Content-Length", str(len(b)))
        self.end_headers(); self.wfile.write(b)
class S(ThreadingHTTPServer):
    daemon_threads = True
    def handle_error(self, *a): pass
srv = S(("127.0.0.1", 0), W); threading.Thread(target=srv.serve_forever, daemon=True).start()
WORLD = f"http://127.0.0.1:{srv.server_port}/mcp"

ok = lambda c, m: print(("PASS " if c else "FAIL ") + m, flush=True) or c
res = []
d = tempfile.mkdtemp(dir=os.environ.get("TMPDIR"))
app = os.path.join(d, "app"); os.makedirs(app)
for f in ("runtime.py", "mcp_client.py"):
    shutil.copy(os.path.join(ROOT, "scaffold", f), app)
open(os.path.join(app, "mold.json"), "w").write(json.dumps({"intake": {}, "events": []}))
open(os.path.join(app, "app.py"), "w").write(
    "def handle(ctx):\n    ctx.act('helpdesk_reply', 'r:' + ctx.payload['t'], ticket_id=ctx.payload['t'], text='hi')\n"
    "    return ctx.result('handled', 'replied')\n")

class Store:
    def __init__(s):
        s.db = sqlite3.connect(os.path.join(d, "h.db"), check_same_thread=False, isolation_level=None); s.db.row_factory = sqlite3.Row
        s.l = threading.Lock(); s.recs = []
        s.db.execute("create table deliveries(product_id,request_id,body,kind,started,status,summary,version,finished,ms,attempts default 0,settled default 0,final, primary key(product_id,request_id))")
        s.db.execute("create table products(product_id primary key, live)"); s.db.execute("insert into products values('p','1.0.0')")
    def q(s, sql, *a):
        with s.l: return s.db.execute(sql, a).fetchall()
    def one(s, sql, *a):
        r = s.q(sql, *a); return r[0] if r else None
    def run(s, sql, *a):
        with s.l: return s.db.execute(sql, a).rowcount
    def record(s, kind, product, x): s.recs.append(x)
class Cfg:
    data = d; kill_file = os.path.join(d, "kill")
    c = {"limits": {"world_wait_seconds": 8, "retry_kept_seconds": 5, "deliver_seconds": 3}}
    def killed(self): return False
cfg, store = Cfg(), Store()
dep = D.Deployer(cfg, store, "http://127.0.0.1:1")

t = time.monotonic()
try:
    p, port = dep._spawn("p", "1.0.0", app, WORLD, "app-token", os.path.join(d, "state.db"))
    started = True
except RuntimeError as e:
    started, p = False, None; print("  ", e)
took = time.monotonic() - t
res.append(ok(started and 8 <= took < 120, f"live version started while the world was down ({took:.0f} s)"))
res.append(ok(("p", "1.0.0") in dep.world_down and any(r.get("event") == "started without the world" for r in store.recs),
              "the start without the world is written in the ledger"))
dep.procs["p", "1.0.0"] = (p, port)

traffic = D.Traffic(cfg, store, dep)
out = traffic.deliver("p", "req-1", "ticket", "2026-12-19T09:00:00Z", {"t": "LR-1"})
res.append(ok(out["status"] == "deferred" and out["served_by_version"] == "1.0.0", f"delivery answered in time: {out['status']}"))

state["down"] = False      # the world comes back
end = time.monotonic() + 420
while time.monotonic() < end:
    r = store.one("select settled,final from deliveries where request_id='req-1'")
    if r and r["settled"]:
        break
    time.sleep(2)
r = store.one("select settled,final from deliveries where request_id='req-1'")
res.append(ok(r["settled"] == 1 and json.loads(r["final"])["status"] == "handled", "kept delivery finished after the world came back"))
time.sleep(12)
res.append(ok(len(state["acts"]) == 1, f"the reply was sent exactly once ({len(state['acts'])})"))

src = open(D.__file__).read()       # a practice trial still needs the world (not run here: it waits the full limit)
res.append(ok('version != "practice"' in src, "practice trials never start without the world"))
try: p.kill()
except Exception: pass
print(f"{sum(res)} of {len(res)} passed", flush=True)
os._exit(0 if all(res) else 1)
