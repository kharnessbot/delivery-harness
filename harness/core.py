"""Settings, storage and records shared by every part of the harness."""
import datetime as dt, json, os, re, sqlite3, threading, tomllib

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))


def utc():
    return dt.datetime.now(dt.timezone.utc).isoformat(timespec="milliseconds")


def slug(s):
    return re.sub(r"[^a-z0-9]+", "-", s.lower()).strip("-")[:40] or "client"


class Config:
    def __init__(self, path=None):
        with open(path or os.environ.get("HARNESS_CONFIG") or os.path.join(ROOT, "config.toml"), "rb") as f:
            self.c = tomllib.load(f)
        self.data = os.path.abspath(os.environ.get("SIMHOURS_WORKDIR") or os.path.join(ROOT, self.c["paths"]["data"]))
        self.records = os.path.abspath(os.path.join(ROOT, self.c["paths"]["records"]))
        # The examiner's checks: outside the harness repository and every product repository.
        self.checks = os.path.abspath(os.path.join(ROOT, self.c["paths"]["checks"]))
        for d in (self.data, self.records, self.checks):
            os.makedirs(d, exist_ok=True)
        os.chmod(self.data, 0o700)
        os.chmod(self.checks, 0o700)

    def secret(self):
        """Read on every call, so the secret can be set without a restart."""
        if os.environ.get("HARNESS_SECRET"):
            return os.environ["HARNESS_SECRET"].strip()
        try:
            with open(os.path.join(self.data, "registration_secret")) as f:
                return f.read().strip() or None
        except FileNotFoundError:
            return None

    @property
    def kill_file(self):
        return os.path.join(self.data, "KILL")

    def killed(self):
        return os.path.exists(self.kill_file)


class Store:
    def __init__(self, cfg):
        self.cfg, self.lock = cfg, threading.RLock()
        self.db = sqlite3.connect(os.path.join(cfg.data, "harness.db"), check_same_thread=False, isolation_level=None)
        self.db.row_factory = sqlite3.Row
        self.db.executescript("""
        pragma journal_mode=wal;
        create table if not exists orders(order_id text primary key, product_id text, kind text, body text,
            state text, stage text, note text, release text, created text);
        create table if not exists products(product_id text primary key, client text, repo text, run_id text, live text);
        create table if not exists versions(product_id text, version text, commit_sha text, dir text, created text,
            primary key(product_id, version));
        create table if not exists deliveries(product_id text, request_id text, body text, kind text, status text,
            summary text, version text, started text, finished text, ms integer, attempts integer default 0,
            settled integer default 0, final text, primary key(product_id, request_id));
        """)

    def q(self, sql, *a):
        with self.lock:
            return [dict(r) for r in self.db.execute(sql, a).fetchall()]

    def one(self, sql, *a):
        r = self.q(sql, *a)
        return r[0] if r else None

    def run(self, sql, *a):
        with self.lock:
            return self.db.execute(sql, a).rowcount

    def order(self, order_id, **kw):
        if kw:
            self.run(f"update orders set {','.join(k + '=?' for k in kw)} where order_id=?", *kw.values(), order_id)
        return self.one("select * from orders where order_id=?", order_id)

    def record(self, folder, name, entry):
        """Append one line to ledger/, conversations/ or deliveries/."""
        d = os.path.join(self.cfg.records, folder)
        with self.lock:
            os.makedirs(d, exist_ok=True)
            with open(os.path.join(d, name + ".jsonl"), "a") as f:
                f.write(json.dumps({"at": utc(), **entry}, ensure_ascii=False) + "\n")
