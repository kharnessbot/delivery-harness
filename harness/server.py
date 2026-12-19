"""The front door: an MCP server (streamable HTTP, JSON answers) with Factory contract v1.

  python3 -m harness.server            start
"""
import hashlib, hmac, json, os, signal, sys, threading, time, traceback
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from . import prompts
from .core import ROOT, Config, Store
from .deploy import Deployer, Traffic
from .models import ModelError, Models
from .pipeline import Pipeline
from .relay import Relay

VERSION = "0.1.0"
S = {"type": "string"}
O = {"type": "object"}


def schema(required, optional=None):
    return {"type": "object", "properties": {**required, **(optional or {})}, "required": list(required)}


TOOLS = [
    {"name": "describe", "description": "What this harness is.", "inputSchema": schema({})},
    {"name": "submit_order", "description": "Order a new product, or a change to one.", "inputSchema": schema(
        {"order_id": S, "run_id": S, "kind": {"type": "string", "enum": ["new_product", "change"]}, "client_name": S, "request_text": S, "world": O},
        {"product_id": {}, "virtual_now": {}, "model_gateway": {}})},
    {"name": "order_status", "description": "How far an order is.", "inputSchema": schema({"order_id": S})},
    {"name": "deliver", "description": "Pass one live request or event to a product.", "inputSchema": schema(
        {"product_id": S, "request_id": S, "kind": S, "virtual_now": {}, "payload": {}})},
]


class Harness:
    def __init__(self, port):
        self.cfg = Config()
        self.store = Store(self.cfg)
        self.models = Models(self.cfg, self.store)
        self.deployer = Deployer(self.cfg, self.store, f"http://127.0.0.1:{port}")
        self.traffic = Traffic(self.cfg, self.store, self.deployer)
        self.pipeline = Pipeline(self.cfg, self.store, self.models, self.deployer)

    def describe(self):
        c = self.cfg.c
        names = sorted({m for r in (c["routes"], c.get("gateway_routes", {})) for ms in r.values() for m in ms})
        return {"contract_version": "1", "name": c["about"]["name"], "version": VERSION, "harnesses": ["direct-api"], "models": names,
                **({"repo_url": c["about"]["repo_url"]} if c["about"]["repo_url"] else {})}

    def use(self, name, args):
        """One contract tool, whichever way the call came in (HTTPS or relay)."""
        need = next(t for t in TOOLS if t["name"] == name)["inputSchema"]
        missing = [k for k in need["required"] if k not in args]
        if missing:
            raise KeyError(f"missing {missing}")
        if name != "submit_order":      # ignore fields added later by Sim Hours
            args = {k: v for k, v in args.items() if k in need["properties"]}
        return getattr(self, name)(**args)

    def submit_order(self, **a):
        return self.pipeline.submit(a)

    def order_status(self, order_id):
        o = self.store.order(order_id)
        if not o:
            raise KeyError("unknown order_id")
        return {"order_id": order_id, "state": o["state"], "stage": o["stage"], "note": o["note"],
                "release": json.loads(o["release"])["version"] if o["release"] else ""}

    def deliver(self, product_id, request_id, kind, virtual_now, payload):
        return self.traffic.deliver(product_id, request_id, kind, virtual_now, payload)

    def read(self, token, text):
        """The reading service for apps: the model key stays here, and every call is in the ledger."""
        product, app_dir, version = self.deployer.read_tokens[token]
        with open(os.path.join(app_dir, "mold.json")) as f:
            intake = json.load(f)["intake"]
        order = self.store.one("select order_id from orders where product_id=? and kind='new_product'", product)["order_id"]

        def valid(x):
            if not isinstance(x, dict):
                return "send one JSON object"
            for k, f in intake.items():
                v = x.get(k)
                if f["type"] == "enum" and v is not None and v not in f["values"]:
                    return f"{k} must be one of {f['values']} or null"
                if f["type"] == "boolean" and not isinstance(v, (bool, type(None))):
                    return f"{k} must be true or false"
        out = self.models.ask("read", prompts.READ, f"FIELDS\n{json.dumps(intake)}\n\nMESSAGE\n<message>\n{text}\n</message>", product, order,
                              valid=valid, version=version)
        return {k: (bool(out.get(k)) if f["type"] == "boolean" else out.get(k)) for k, f in intake.items()}


def signature_ok(secret, headers, raw):
    """Came from Sim Hours, unchanged, and within five minutes."""
    if not hmac.compare_digest((headers.get("Authorization") or "").encode(), f"Bearer {secret}".encode()):
        return "bad bearer token"
    parts = dict(p.strip().split("=", 1) for p in (headers.get("X-SimHours-Signature") or "").split(",") if "=" in p)
    t, sig = parts.get("t", ""), parts.get("v1", "")
    if not t.isdigit() or abs(time.time() - int(t)) > 300:
        return "missing or stale signature"
    good = hmac.new(secret.encode(), t.encode() + b"." + raw, hashlib.sha256).hexdigest()
    return None if hmac.compare_digest(good.encode(), sig.encode()) else "bad signature"


def make_handler(h):
    class Handler(BaseHTTPRequestHandler):
        protocol_version = "HTTP/1.1"
        timeout = 330

        def log_message(self, *a):
            pass

        def out(self, code, obj=None):
            b = json.dumps(obj).encode() if obj is not None else b""
            self.send_response(code)
            self.send_header("Content-Type", "application/json")
            self.send_header("Content-Length", str(len(b)))
            self.end_headers()
            self.wfile.write(b)

        def do_GET(self):
            self.out(200, {"ok": True}) if self.path == "/healthz" else self.out(405, {"error": "use POST /mcp"})

        def do_POST(self):
            size = int(self.headers.get("Content-Length") or 0)
            if size > 5_000_000:
                self.close_connection = True
                return self.out(413, {"error": "too large"})
            raw = self.rfile.read(size)
            try:
                if self.path == "/internal/read":
                    return self.internal(raw)
                if self.path.split("?")[0].rstrip("/") not in ("", "/mcp"):
                    return self.out(404, {"error": "not found"})
                msg = json.loads(raw)
            except ValueError:
                return self.out(400, {"jsonrpc": "2.0", "id": None, "error": {"code": -32700, "message": "not JSON"}})
            if not isinstance(msg, dict):
                return self.out(400, {"jsonrpc": "2.0", "id": None, "error": {"code": -32600, "message": "one message per request"}})
            secret = h.cfg.secret()
            if secret:
                why = signature_ok(secret, self.headers, raw)
            else:   # before registration only the harmless part is open
                tool = (msg.get("params") or {}).get("name")
                why = None if msg.get("method") != "tools/call" or tool == "describe" else "no registration secret is set"
            if why:
                print(f"refused {msg.get('method')}: {why}", flush=True)
                return self.out(401, {"jsonrpc": "2.0", "id": msg.get("id"), "error": {"code": -32001, "message": why}})
            if "id" not in msg:
                return self.out(202)
            self.out(200, {"jsonrpc": "2.0", "id": msg["id"], **self.rpc(msg.get("method"), msg.get("params") or {})})

        def internal(self, raw):
            token = (self.headers.get("Authorization") or "").removeprefix("Bearer ")
            if self.client_address[0] != "127.0.0.1" or token not in h.deployer.read_tokens:
                return self.out(404, {"error": "not found"})
            try:
                self.out(200, h.read(token, json.loads(raw)["text"]))
            except ModelError as e:
                self.out(503, {"error": str(e)})

        def rpc(self, method, params):
            if method == "initialize":
                return {"result": {"protocolVersion": params.get("protocolVersion") or "2025-06-18", "capabilities": {"tools": {}},
                                   "serverInfo": {"name": h.cfg.c["about"]["name"], "version": VERSION}}}
            if method == "ping":
                return {"result": {}}
            if method == "tools/list":
                return {"result": {"tools": TOOLS}}
            if method != "tools/call":
                return {"error": {"code": -32601, "message": "unknown method"}}
            tool = next((t for t in TOOLS if t["name"] == params.get("name")), None)
            if not tool:
                return {"error": {"code": -32602, "message": "unknown tool"}}
            try:
                r = h.use(tool["name"], params.get("arguments") or {})
                return {"result": {"content": [{"type": "text", "text": json.dumps(r)}], "structuredContent": r, "isError": False}}
            except Exception as e:
                traceback.print_exc()
                return {"result": {"content": [{"type": "text", "text": f"{type(e).__name__}: {e}"}], "isError": True}}
    return Handler


class Server(ThreadingHTTPServer):
    daemon_threads, request_queue_size = True, 512


def main():
    port = int(os.environ.get("PORT") or 8080)
    h = Harness(port)
    host = os.environ.get("HARNESS_HOST") or ("0.0.0.0" if os.environ.get("SIMHOURS_WORKDIR") else "127.0.0.1")
    server = Server((host, port), make_handler(h))
    signal.signal(signal.SIGTERM, lambda *a: sys.exit(0))
    threading.Thread(target=lambda: (h.traffic.resume(), h.pipeline.resume()), daemon=True).start()
    threading.Thread(target=h.pipeline.watch, daemon=True).start()
    key = os.environ.pop("SIMHOURS_RELAY_KEY", "").strip()      # taken out of the environment: no child process gets it
    if key:
        Relay(h, key).start()
    print(f"front door on http://{host}:{port}/mcp (secret {'set' if h.cfg.secret() else 'NOT set'})", flush=True)
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        pass
    finally:
        h.deployer.stop()


if __name__ == "__main__":
    main()
