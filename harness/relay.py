"""The relay way in: this laptop calls Sim Hours and asks for its messages, so no public address is needed.

It only answers what Sim Hours sends. Nothing here can register an endpoint or start a run: a person does that.
"""
import concurrent.futures as cf, json, os, re, sys, threading, time, traceback, random
sys.path.insert(0, os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "scaffold"))
from mcp_client import McpClient, WorldError  # noqa: E402
from .core import utc                         # noqa: E402

URL = "https://simhours.10academy.org/api/mcp/relay"
CALLS = ("describe", "submit_order", "order_status", "deliver")
SECRET = re.compile(r"token|secret|key|authorization", re.I)


def hide(x):
    """A copy that is safe to write down."""
    if isinstance(x, dict):
        return {k: "(hidden)" if SECRET.search(k) and isinstance(v, str) else hide(v) for k, v in x.items()}
    return [hide(v) for v in x] if isinstance(x, list) else x


def walk(x, depth=4):
    if isinstance(x, dict):
        yield x
        if depth:
            for v in x.values():
                yield from walk(v, depth - 1)


def read_call(item):
    """The tool and its arguments. The guide does not print the item's fields, so the usual names are all tried."""
    for d in walk(item):
        tool = next((d[k] for k in ("tool", "name", "tool_name", "method") if d.get(k) in CALLS), None)
        if tool:
            return tool, next((d[k] for k in ("arguments", "args", "input", "params", "payload", "body", "data") if isinstance(d.get(k), dict)), {})
    return None, {}


def read_event(item):
    """(run id, webhook id, {type, timestamp, data})"""
    env = next((d for d in walk(item) if isinstance(d.get("type"), str) and isinstance(d.get("data"), dict)), {})
    first = lambda *names: next((d[n] for n in names for d in walk(item) if isinstance(d.get(n), str)), None)
    return first("run_id"), first("webhook_id", "webhook-id", "event_id") or item.get("message_id"), env


class Relay:
    def __init__(self, harness, key):
        self.h = harness
        self.client = McpClient(os.environ.get("SIMHOURS_RELAY_URL") or URL, key, timeout=40, retry_for=20)
        self.pool = cf.ThreadPoolExecutor(64)       # a delivery may wait for a minute; the next ones must not
        self.seen, self.lock = {}, threading.Lock()
        self.log = os.path.join(harness.cfg.data, "relay.jsonl")

    def start(self):
        for _ in range(3):      # of the 4 polls allowed at once
            threading.Thread(target=self.poll, daemon=True).start()
        for _ in range(3):      # open connections for the answers: health and status must be answered within 5 seconds
            threading.Thread(target=self.warm, daemon=True).start()

    def warm(self):
        while True:
            self.client.ping()
            time.sleep(10)

    def note(self, what, **kw):
        with self.lock, open(self.log, "a") as f:
            f.write(json.dumps({"at": utc(), "what": what, **kw}) + "\n")

    def poll(self):
        said, wait = None, 1.0
        while True:
            try:
                got = self.client.call("endpoint_inbox_next", {"wait_s": 20})
                wait = 1.0
                if said != "ok":
                    said = "ok"
                    print("relay: connected, waiting for Sim Hours", flush=True)
                item = got.get("item") if isinstance(got, dict) else None
                if item:
                    # These two must be answered within 5 seconds and one call to Sim Hours can take 2: confirm while answering.
                    # Every item is answered while it is being confirmed: when Sim Hours is slow, confirming first and answering
                    # after took two round trips in a row and a 10-second submit_order expired (19 Dec, 09:21 UTC).
                    quick = True
                    if quick:
                        self.pool.submit(self.handle, item)
                    self.client.call("endpoint_inbox_ack", {"message_id": item["message_id"]})
                    if not quick:
                        self.pool.submit(self.handle, item)
            except Exception as e:
                why = str(e)[:200]
                if why != said:
                    said = why
                    print(f"relay: {why}", flush=True)
                # Growing waits with a little randomness (1, 2, 4, 8 ... 30 s), as Sim Hours asked on 19 Dec: instant
                # retries from many harnesses made their overload worse. A "retry after N" in the error is respected.
                after = re.search(r"retry[- _]?after\D{0,5}(\d+)", why, re.I)
                time.sleep(max(wait, float(after[1]) if after else 0) * random.uniform(0.8, 1.2))
                wait = min(wait * 2, 30)

    def handle(self, item):
        mid, t0 = item["message_id"], time.monotonic()
        with self.lock:
            again = mid in self.seen
            if not again:
                self.seen[mid] = None
        if again:
            if self.seen[mid] is None:      # still being answered
                return
        else:
            self.note("item", item=hide(item))
            self.seen[mid] = self.answer(item)
        out = self.seen[mid]
        try:
            r = self.client.call("endpoint_reply", {"message_id": mid, **out})
            if isinstance(r, dict) and r.get("status") == "unknown":       # the answer overtook the confirmation
                time.sleep(0.5)
                r = self.client.call("endpoint_reply", {"message_id": mid, **out})
        except WorldError as e:
            r = {"status": f"not sent: {e.message[:200]}"}
        self.note("reply", message_id=mid, kind=item.get("kind"), sent=hide(out), result=r, seconds=round(time.monotonic() - t0, 2))

    def answer(self, item):
        kind = item.get("kind")
        try:
            if kind == "webhook":
                run, wid, env = read_event(item)
                return {"output": self.h.traffic.event(run, wid, env)}
            tool, args = read_call(item)
            if tool:
                return {"output": self.h.use(tool, args)}
            if kind == "health":
                return {"output": self.h.describe()}
            return {"output": {"ok": True}} if kind == "probe" else {"error": {"code": "unknown_tool"}}
        except Exception as e:
            traceback.print_exc()
            return {"error": {"code": "bad_request" if isinstance(e, (KeyError, TypeError)) else "internal_error"}}
