"""Offline test of the harness's GitHub path: a fake GitHub API on localhost and a bare local repository stand in."""
import json, os, subprocess, sys, tempfile, threading
from http.server import BaseHTTPRequestHandler, HTTPServer
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
from harness import repo as R

seen, repos, issues = [], set(), {}
class Fake(BaseHTTPRequestHandler):
    def log_message(self, *a): pass
    def reply(self, code, body):
        b = json.dumps(body).encode(); self.send_response(code); self.send_header("Content-Length", str(len(b))); self.end_headers(); self.wfile.write(b)
    def do_GET(self):
        seen.append(("GET", self.path, self.headers["Authorization"]))
        self.reply(200 if self.path.split("/")[-1] in repos else 404, {})
    def do_POST(self):
        body = json.loads(self.rfile.read(int(self.headers["Content-Length"])))
        seen.append(("POST", self.path, self.headers["Authorization"]))
        if self.path == "/user/repos":
            repos.add(body["name"]); return self.reply(201, {"name": body["name"], "private": body["private"]})
        n = len(issues) + 1; issues[n] = body; self.reply(201, {"number": n})

srv = HTTPServer(("127.0.0.1", 0), Fake); threading.Thread(target=srv.serve_forever, daemon=True).start()
R.GitHub.API = f"http://127.0.0.1:{srv.server_port}"
TOKEN = "ghp_TESTTOKEN_never_shown"
ok = lambda c, m: print(("PASS " if c else "FAIL ") + m) or c
res = []
with tempfile.TemporaryDirectory() as d:
    bare = os.path.join(d, "remote.git"); subprocess.run(["git", "init", "-q", "--bare", bare], check=True)
    class Cfg: data = d; c = {"repos": {"bot_name": "delivery-harness[bot]", "bot_email": "bot@example.invalid", "remote": "",
                                         "public_url": "", "github_owner": "harness-bot", "github_repo": "{name}"}}
    os.environ["GITHUB_BOT_TOKEN"] = TOKEN
    os.environ.pop("SIMHOURS_GIT_REMOTE", None)
    p = R.ProductRepo(Cfg, "Larkspur Pantry")
    res.append(ok(p.url == "https://github.com/harness-bot/larkspur-pantry", "public repo url " + p.url))
    p.remote = bare                       # push to a local bare repo instead of github.com
    n = p.open_issue("Build: Larkspur", "Order: o1\nRun: r1")
    res.append(ok(n == 1 and "larkspur-pantry" in repos, "repository created and GitHub issue #1 opened"))
    res.append(ok(os.path.exists(os.path.join(d, "products", "larkspur-pantry", "issues", "0001.md")), "issue file copy kept"))
    p.write({"app.py": "x=1\n"}); sha = p.commit("1.0.0: first release", n, "r1", "o1", tag="v1.0.0")
    msg = p.git("log", "-1", "--format=%B")
    res.append(ok("Issue: #1" in msg and "Run: r1" in msg and "Closes #1" in msg, "commit names issue and run, closes issue"))
    res.append(ok(p.push() is True, "push works"))
    res.append(ok(subprocess.run(["git", "-C", bare, "rev-parse", "main"], capture_output=True, text=True).stdout.strip() == sha
                  and "v1.0.0" in subprocess.run(["git", "-C", bare, "tag"], capture_output=True, text=True).stdout, "remote holds the same commit and tag"))
    res.append(ok(all(a == "Bearer " + TOKEN for _, _, a in seen), "GitHub calls carry the bot token"))
    # a failed push: never raises, reason recorded without the token
    p.remote = os.path.join(d, "missing.git"); R.time.sleep = lambda s: None
    res.append(ok(p.push() is False and p.push_error and TOKEN not in p.push_error, "failed push is reported, token hidden"))
    # GitHub down: issue falls back to a file number and the commit does not claim to close it
    R.GitHub.API = "http://127.0.0.1:9"
    n2 = p.open_issue("Change: x", "y")
    m2 = (p.write({"app.py": "x=2\n"}), p.commit("1.1.0: change", n2, "r1", "o2"), p.git("log", "-1", "--format=%B"))[2]
    res.append(ok(n2 == 2 and "Closes" not in m2 and "issue not opened" in p.push_error, "GitHub down: local issue #2, no false Closes"))
    # no token: products stay local exactly as before
    os.environ.pop("GITHUB_BOT_TOKEN")
    q = R.ProductRepo(type("C", (), {"data": d, "c": {"repos": {**Cfg.c["repos"], "github_owner": "harness-bot"}}}), "Other Client")
    res.append(ok(q.gh is None and q.remote == "" and q.push() is False, "no token: stays local"))
    # the app and builder environments never get the token
    src = open(os.path.join(os.path.dirname(R.__file__), "deploy.py")).read() + open(os.path.join(os.path.dirname(R.__file__), "gate.py")).read()
    res.append(ok("GITHUB" not in src and "env = {\"PATH\"" in src, "apps get a clean environment (no token)"))
print(f"{sum(res)} of {len(res)} passed")
sys.exit(0 if all(res) else 1)
