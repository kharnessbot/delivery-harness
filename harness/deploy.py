"""Runs released versions and carries live traffic to them."""
import json, os, secrets, socket, subprocess, sys, tempfile, threading, time, urllib.error, urllib.request, datetime, re
from .core import utc


def http(url, body=None, token=None, timeout=10):
    req = urllib.request.Request(url, json.dumps(body).encode() if body is not None else None,
                                 {"Content-Type": "application/json", "Authorization": f"Bearer {token}"})
    with urllib.request.urlopen(req, timeout=timeout) as r:
        return json.loads(r.read())


class Deployer:
    def __init__(self, cfg, store, own_url):
        self.cfg, self.store, self.own_url = cfg, store, own_url
        self.procs, self.read_tokens, self.starting, self.lock = {}, {}, {}, threading.Lock()
        self.world_down = {}        # (product, version) -> last error, for versions started before the world answered

    def start(self, product, version):
        """Start one version and wait until it is healthy. Other versions keep running."""
        old = self.procs.get((product, version))        # no lock here: traffic must not wait for a new version to start
        if old and old[0].poll() is None:
            return old[1]
        with self.lock:
            own = self.starting.setdefault((product, version), threading.Lock())
        with own:
            old = self.procs.get((product, version))
            if old and old[0].poll() is None:
                return old[1]
            v = self.store.one("select * from versions where product_id=? and version=?", product, version)
            o = self.store.one("select body from orders where product_id=? and kind='new_product'", product)
            world = json.loads(o["body"])["world"]
            p, port = self._spawn(product, version, v["dir"], world["mcp_url"], world["app_token"],
                                  os.path.join(self.cfg.data, f"state-{product}.db"))
            self.procs[product, version] = (p, port)
            return port

    def trial(self, product, app_dir, world, deliveries):
        """Run an unreleased build on the practice copy (factory token) with its own empty memory. Returns the errors."""
        errors = []
        with tempfile.TemporaryDirectory() as d:
            try:
                p, port = self._spawn(product, "practice", app_dir, world["mcp_url"], world["factory_token"], os.path.join(d, "state.db"))
            except RuntimeError as e:
                return [str(e)]
            try:
                for n, x in enumerate(deliveries):
                    try:
                        http(f"http://127.0.0.1:{port}/deliver", {**x, "request_id": f"practice-{n}"}, timeout=120)
                    except urllib.error.HTTPError as e:
                        errors.append(f"{x['kind']}: {json.loads(e.read())['error']}"[:300])
                    except (OSError, ValueError) as e:
                        errors.append(f"{x['kind']}: {e}"[:300])
            finally:
                p.kill()
                p.wait()
        return errors

    def _spawn(self, product, version, app_dir, world_url, token_for_world, state_db):
        with socket.socket() as s:
            s.bind(("127.0.0.1", 0))
            port = s.getsockname()[1]
        token = secrets.token_hex(16)
        self.read_tokens[token] = (product, app_dir, version)
        # The app gets the app token and a token for its one reading service. No model key, no factory token.
        env = {"PATH": os.environ.get("PATH", ""), "PYTHONDONTWRITEBYTECODE": "1", "PORT": str(port), "VERSION": version,
               "WORLD_URL": world_url, "APP_TOKEN": token_for_world, "KILL_FILE": self.cfg.kill_file,
               "READ_URL": self.own_url + "/internal/read", "READ_TOKEN": token,
               "STATE_DB": state_db}
        log = open(os.path.join(self.cfg.data, f"app-{product}-{version}.log"), "a")
        p = subprocess.Popen([sys.executable, os.path.join(app_dir, "runtime.py"), "serve"], cwd=app_dir, env=env,
                             stdout=log, stderr=log)
        log.close()
        # Healthy means the app answers AND reaches the world with its token. A live version whose app is up but cannot
        # reach the world after world_wait_seconds is still started: the world's side may only open the token later
        # (or be down), and deliveries are kept and tried again until it answers. Practice trials still need the world.
        limits = self.cfg.c["limits"]
        start, wait, alive, last = time.monotonic(), float(limits.get("world_wait_seconds", 180)), False, ""
        while time.monotonic() - start < 6000:
            if p.poll() is not None:
                raise RuntimeError(f"{version} stopped while starting")
            try:
                alive = alive or bool(http(f"http://127.0.0.1:{port}/alive", timeout=5).get("alive"))
            except (OSError, ValueError, KeyError):
                pass
            try:
                if http(f"http://127.0.0.1:{port}/healthz", timeout=50)["ok"]:
                    self.world_down.pop((product, version), None)
                    return p, port
            except urllib.error.HTTPError as e:
                last = e.read().decode(errors="replace")[:300]
            except (OSError, ValueError, KeyError) as e:
                last = str(e)[:300]
            if alive and version != "practice" and time.monotonic() - start > wait:
                self.world_down[product, version] = last
                self.store.record("ledger", product, {"type": "warning", "version": version, "event": "started without the world",
                                  "detail": f"the app is up but its token got no answer from the world for {int(time.monotonic() - start)} s; "
                                            f"deliveries are kept and retried until it answers. Last error: {last}"})
                return p, port
            time.sleep(0.25 if not last else 2)
        p.kill()
        raise RuntimeError(f"{version} never became healthy: {last}")

    def switch(self, product, version):
        """New deliveries go to `version` from here on. The old one stays up and finishes what it holds."""
        self.start(product, version)
        self.store.run("update products set live=? where product_id=?", version, product)

    def stop(self):
        for p, _ in self.procs.values():
            p.terminate()


class Traffic:
    def __init__(self, cfg, store, deployer):
        self.cfg, self.store, self.deployer = cfg, store, deployer
        self.waiting, self.lock = {}, threading.Lock()
        threading.Thread(target=self.retry_kept, daemon=True).start()

    def token_ended(self, product, detail=""):
        """The run is over for this product: its world token has passed expires_at, or the world says 401 / expired.
        Then nothing more is sent with it (Sim Hours asked harnesses to stop calling for finished runs)."""
        if re.search(r"HTTP 401|status 401|\b401 unauthori|unauthori[sz]ed|token (has )?expired|expired token|invalid token|run (is )?closed|run_ended|run has ended", detail or "", re.I):
            return True
        try:
            o = self.store.one("select body from orders where product_id=? and kind='new_product' order by rowid desc", product)
            end = json.loads(o["body"])["world"].get("expires_at") if o else None
            return bool(end) and datetime.datetime.fromisoformat(end.replace("Z", "+00:00")) < datetime.datetime.now(datetime.timezone.utc)
        except Exception:       # no order on record (tests) or an odd date: keep trying
            return False

    def held(self, product):
        return os.path.exists(os.path.join(self.cfg.data, f"hold-{product}"))

    def retry_kept(self):
        """Deliveries that were answered "deferred" because every try failed (for example while the world did not
        answer the app's token) are tried again every retry_kept_seconds until they succeed. Safe to repeat: the app
        stores an answer only when an event succeeded, and every side effect has its own idempotency key."""
        every = float(self.cfg.c["limits"].get("retry_kept_seconds", 60))
        while True:
            time.sleep(every)
            if self.cfg.killed():
                continue
            try:
                rows = self.store.q("select product_id, body from deliveries where settled=0 and status is not null")
            except Exception as e:          # a busy database must not end the loop
                print(f"retry_kept: {e}", flush=True)
                continue
            room = int(self.cfg.c["limits"].get("retry_kept_at_once", 10)) - len(self.waiting)
            for d in rows:
                # A few at a time: on 19 Dec ~180 kept deliveries were retried at once every minute, which only added load
                # to a world server that was already overloaded. The rest wait for the next round.
                if room <= 0:
                    break
                if self.token_ended(d["product_id"]) or self.held(d["product_id"]):
                    continue
                body = json.loads(d["body"])
                with self.lock:
                    if (d["product_id"], body["request_id"]) in self.waiting:
                        continue
                    ev = self.waiting[d["product_id"], body["request_id"]] = threading.Event()
                room -= 1
                threading.Thread(target=self._work, args=(d["product_id"], body, ev, time.monotonic()), daemon=True).start()

    def deliver(self, product, request_id, kind, virtual_now, payload):
        t0 = time.monotonic()
        body = {"request_id": request_id, "kind": kind, "virtual_now": virtual_now, "payload": payload}
        # With the kill switch on, the request is still taken and answered in time: the app itself refuses every side
        # effect while the switch is on, so the answer is "deferred" (19 Dec: rejecting here would count against
        # availability while nothing is gained).
        p = self.store.one("select live from products where product_id=?", product)
        if not p or not p["live"]:
            return {"request_id": request_id, "status": "rejected", "served_by_version": "", "summary": "no live version of this product"}
        if self.held(product):
            # The operator holds this product (data/hold-<product>): every request is taken once and answered "deferred"
            # in time, the live app is not called, and kept requests are retried once the hold is lifted.
            self.store.run("insert or ignore into deliveries(product_id,request_id,body,kind,started) values(?,?,?,?,?)",
                           product, request_id, json.dumps(body), kind, utc())
            row = self.store.one("select * from deliveries where product_id=? and request_id=?", product, request_id)
            if not row["status"]:
                self._settle(product, request_id, "deferred", "accepted; on hold, will be finished", p["live"], t0)
                row = self.store.one("select * from deliveries where product_id=? and request_id=?", product, request_id)
            return self._answer(row)
        with self.lock:
            first = self.store.run("insert or ignore into deliveries(product_id,request_id,body,kind,started) values(?,?,?,?,?)",
                                   product, request_id, json.dumps(body), kind, utc()) == 1
            event = self.waiting.get((product, request_id))
            if first or event is None:      # new, or left unanswered by a restart
                row = self.store.one("select * from deliveries where product_id=? and request_id=?", product, request_id)
                if row["status"]:
                    return self._answer(row)
                event = self.waiting[product, request_id] = threading.Event()
                threading.Thread(target=self._work, args=(product, body, event, t0), daemon=True).start()
        event.wait(self.cfg.c["limits"]["deliver_seconds"])
        row = self.store.one("select * from deliveries where product_id=? and request_id=?", product, request_id)
        if not row["status"]:               # too slow: accept it now, finish it in the background
            self._settle(product, request_id, "deferred", "accepted; still working on it", p["live"], t0)
            row = self.store.one("select * from deliveries where product_id=? and request_id=?", product, request_id)
        return self._answer(row)

    def event(self, run_id, webhook_id, envelope):
        """A webhook of the client's systems (an approval decided, a refund settled): given to the live app as a delivery,
        once per webhook id. Events the product has no rule for are only written down."""
        kind, data = str(envelope.get("type") or ""), envelope.get("data") or {}
        p = self.store.one("select * from products where run_id=? and live is not null order by rowid desc", run_id) if run_id else \
            self.store.one("select * from products where live is not null order by rowid desc")
        if not p:
            return {"received": True, "used": False}
        v = self.store.one("select dir from versions where product_id=? and version=?", p["product_id"], p["live"])
        with open(os.path.join(v["dir"], "mold.json")) as f:
            known = {str(e.get("kind")) for e in json.load(f)["events"]}
        if kind not in known:
            self.store.record("deliveries", p["product_id"], {"event": "webhook without a rule", "type": kind, "webhook_id": webhook_id})
            return {"received": True, "used": False}
        last = self.store.one("select body from deliveries where product_id=? order by started desc limit 1", p["product_id"])
        now = envelope.get("timestamp") or (json.loads(last["body"])["virtual_now"] if last else utc())
        threading.Thread(target=self.deliver, args=(p["product_id"], f"webhook-{webhook_id}", kind, now, {**data, "event_id": webhook_id}), daemon=True).start()
        return {"received": True, "used": True}

    @staticmethod
    def _answer(row):
        return {"request_id": row["request_id"], "status": row["status"], "served_by_version": row["version"], "summary": row["summary"]}

    def _settle(self, product, rid, status, summary, version, t0):
        ms = int((time.monotonic() - t0) * 1000)
        if self.store.run("update deliveries set status=?,summary=?,version=?,finished=?,ms=? where product_id=? and request_id=? and status is null",
                          status, summary, version, utc(), ms, product, rid):
            row = self.store.one("select * from deliveries where product_id=? and request_id=?", product, rid)
            self.store.record("deliveries", product, {"event": "answered", "request_id": rid, "kind": row["kind"], "status": status,
                              "version": version, "ms": ms, "started": row["started"]})

    def _work(self, product, body, event, t0):
        rid, waits = body["request_id"], [0.5, 2, 5, 10, 20, 30, 60]
        for n in range(len(waits) + 1):
            # Read the live version on every try, so a retry during a switch goes to the new one.
            version = self.store.one("select live from products where product_id=?", product)["live"]
            self.store.run("update deliveries set attempts=attempts+1 where product_id=? and request_id=?", product, rid)
            try:
                port = self.deployer.start(product, version)
                out = http(f"http://127.0.0.1:{port}/deliver", body, timeout=300)
                if out.get("status") not in ("handled", "deferred", "rejected"):
                    raise ValueError("the app gave no status")
                self._settle(product, rid, out["status"], out.get("summary", ""), version, t0)
                self.store.run("update deliveries set settled=1,final=? where product_id=? and request_id=?", json.dumps(out), product, rid)
                self.store.record("deliveries", product, {"event": "finished", "request_id": rid, "status": out["status"],
                                  "version": version, "attempts": n + 1})
                break
            except (OSError, ValueError, RuntimeError) as e:
                detail = e.read().decode()[:300] if isinstance(e, urllib.error.HTTPError) else str(e)
                self.store.record("deliveries", product, {"event": "error", "request_id": rid, "version": version,
                                  "attempt": n + 1, "error": detail})
                if self.token_ended(product, detail):
                    self.store.run("update deliveries set settled=1,final=? where product_id=? and request_id=?",
                                   json.dumps({"status": "deferred", "stopped": "the run's token has ended"}), product, rid)
                    self.store.record("deliveries", product, {"event": "stopped: the run's token has ended", "request_id": rid})
                    break
                if n < len(waits):
                    time.sleep(waits[n])
        else:
            self._settle(product, rid, "deferred", "accepted; needs a person to look at it", version, t0)
        event.set()
        with self.lock:
            self.waiting.pop((product, rid), None)

    def resume(self):
        """After a restart: bring live versions back and finish deliveries that were accepted but not done."""
        for p in self.store.q("select product_id, live from products where live is not null"):
            try:
                self.deployer.start(p["product_id"], p["live"])
            except RuntimeError as e:
                print(f"could not restart {p['product_id']} {p['live']}: {e}", flush=True)
        for d in self.store.q("select product_id, body from deliveries where settled=0"):
            ev, body = threading.Event(), json.loads(d["body"])
            self.waiting[d["product_id"], body["request_id"]] = ev
            threading.Thread(target=self._work, args=(d["product_id"], body, ev, time.monotonic()), daemon=True).start()
