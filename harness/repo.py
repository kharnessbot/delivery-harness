"""One git repository per client, written only by the harness, under its own name."""
import base64, json, os, shutil, subprocess, time, urllib.error, urllib.request
from .core import ROOT, slug


class GitHub:
    """The harness's own GitHub identity (a bot account). Its token comes from GITHUB_BOT_TOKEN and only goes to
    api.github.com and to git through the environment: never into argv, files, logs, the apps or the builders."""
    API = "https://api.github.com"

    def __init__(self, token, owner, private=False):
        self.token, self.owner, self.private = token, owner, private

    def call(self, method, path, body=None):
        data = json.dumps(body).encode() if body is not None else None
        for n in range(4):
            req = urllib.request.Request(self.API + path, data=data, method=method, headers={
                "Authorization": "Bearer " + self.token, "Accept": "application/vnd.github+json",
                "X-GitHub-Api-Version": "2022-11-28", "User-Agent": "delivery-harness"})
            try:
                with urllib.request.urlopen(req, timeout=30) as r:
                    return r.status, json.loads(r.read() or b"{}")
            except urllib.error.HTTPError as e:
                if e.code < 500 or n == 3:
                    return e.code, json.loads(e.read() or b"{}")
            except OSError:
                if n == 3:
                    raise
            time.sleep(2 * (n + 1))

    def ensure_repo(self, name, description):
        st, _ = self.call("GET", f"/repos/{self.owner}/{name}")
        if st == 200:
            return
        st, out = self.call("POST", "/user/repos", {"name": name, "description": description[:300], "private": self.private,
                                                     "has_issues": True, "has_wiki": False, "auto_init": False})
        if st != 201:
            raise RuntimeError(f"GitHub would not create {self.owner}/{name}: {st} {out.get('message', '')}")

    def open_issue(self, name, title, body):
        st, out = self.call("POST", f"/repos/{self.owner}/{name}/issues", {"title": title[:250], "body": body[:60000]})
        if st != 201:
            raise RuntimeError(f"GitHub would not open the issue: {st} {out.get('message', '')}")
        return out["number"]

    def git_env(self):
        auth = base64.b64encode(f"x-access-token:{self.token}".encode()).decode()
        return {**os.environ, "GIT_TERMINAL_PROMPT": "0", "GIT_CONFIG_COUNT": "1",
                "GIT_CONFIG_KEY_0": "http.https://github.com/.extraheader", "GIT_CONFIG_VALUE_0": "AUTHORIZATION: basic " + auth}


class ProductRepo:
    def __init__(self, cfg, client):
        self.cfg, self.name = cfg, slug(client)
        self.dir = os.path.join(cfg.data, "products", self.name)
        r = cfg.c["repos"]
        base = os.environ.get("SIMHOURS_GIT_REMOTE") or r.get("remote") or ""
        self.gh, self.gh_name, self.gh_ready = None, None, False
        token, owner = os.environ.get("GITHUB_BOT_TOKEN", "").strip(), r.get("github_owner", "")
        if not base and token and owner:     # the harness's own GitHub account: repository and issues made by the harness
            self.gh = GitHub(token, owner, bool(r.get("github_private", False)))
            self.gh_name = r.get("github_repo", "{name}").replace("{name}", self.name)
            base = f"https://github.com/{owner}/{self.gh_name}.git"
            r = {**r, "public_url": f"https://github.com/{owner}/{self.gh_name}"}
        self.remote = base.replace("{name}", self.name)
        self.url = r.get("public_url", "").replace("{name}", self.name) or self.remote or "file://" + self.dir
        self.push_error, self.gh_issues = "", set()
        if not os.path.isdir(os.path.join(self.dir, ".git")):
            os.makedirs(self.dir, exist_ok=True)
            self.git("init", "-q", "-b", "main")
        self.git("config", "user.name", r["bot_name"])
        self.git("config", "user.email", r["bot_email"])

    def git(self, *a, env=None):
        return subprocess.run(["git", "-C", self.dir, *a], check=True, capture_output=True, text=True, env=env).stdout.strip()

    def _github(self):
        if self.gh and not self.gh_ready:
            self.gh.ensure_repo(self.gh_name, f"Made by the delivery harness for {self.name}")
            self.gh_ready = True
        return self.gh

    def open_issue(self, title, body):
        """Each build or change gets an issue on GitHub when the harness has its account there, and always a copy as a
        file in the repository (so issues also exist where there is no issue tracker). The file takes GitHub's number."""
        d = os.path.join(self.dir, "issues")
        os.makedirs(d, exist_ok=True)
        n = None
        if self.gh:
            try:
                n = self._github().open_issue(self.gh_name, title, body)
                self.gh_issues.add(n)
            except (OSError, RuntimeError) as e:
                self.push_error = f"issue not opened on GitHub: {e}"[:300]
        if n is None:
            n = max([int(f[:4]) for f in os.listdir(d) if f[:4].isdigit()] + [0]) + 1
        with open(os.path.join(d, f"{n:04d}.md"), "w") as f:
            f.write(f"# #{n} {title}\n\n{body}\n")
        return n

    def next_version(self):
        """1.0.0, then 1.1.0, 1.2.0... (git tags carry a v)."""
        return f"1.{len(self.git('tag', '-l', 'v*').split())}.0"

    def write(self, files):
        for name, text in files.items():
            with open(os.path.join(self.dir, name), "w") as f:
                f.write(text)
        for name in ("runtime.py", "mcp_client.py"):
            shutil.copy(os.path.join(ROOT, "scaffold", name), self.dir)

    def commit(self, message, issue, run_id, order_id, tag=None):
        self.git("add", "-A")
        self.git("commit", "-q", "--allow-empty", "-m",
                 f"{message} (#{issue})\n\nIssue: #{issue}\nRun: {run_id}\nOrder: {order_id}"
                 + (f"\n\nCloses #{issue}" if issue in self.gh_issues else ""))
        if tag:
            self.git("tag", tag)
        return self.git("rev-parse", "HEAD")

    def push(self):
        """Push everything (the release commit and all tags). A failed push is retried here and again with the next
        release; it never stops the release itself, and the reason is kept in push_error for the ledger."""
        if not self.remote:
            return False
        for n in range(3):
            try:
                env = self._github().git_env() if self.gh else None
                self.git("push", "-q", self.remote, "HEAD:main", "--tags", env=env)
                self.push_error = ""
                return True
            except (OSError, RuntimeError, subprocess.CalledProcessError) as e:
                err = (e.stderr or "") if isinstance(e, subprocess.CalledProcessError) else str(e)
                self.push_error = ("push failed: " + err.replace(self.gh.token if self.gh else "\0", "***"))[:300]
                time.sleep(5 * (n + 1))
        return False

    def checkout(self, sha, dest):
        os.makedirs(dest, exist_ok=True)
        tar = subprocess.run(["git", "-C", self.dir, "archive", sha], check=True, capture_output=True).stdout
        subprocess.run(["tar", "-x", "-C", dest], input=tar, check=True)
        return dest


def mold_markdown(m, version):
    out = [f"# Mold: {m['name']} ({version})", "", m["summary"], "", f"Dates are counted in: {m.get('timezone') or 'the time zone of each delivery'}", "", "## Rules", ""]
    for r in m["rules"]:
        src = r["source"]
        tag = "**DEFAULT (nobody answered this)**" if src == "default" else f"source: {src}"
        out.append(f"- **{r['id']}** {r['text']}  \n  {tag}. Why: {r['reason']}")
    out += ["", "## Facts read from people's words", "", "```json", json.dumps(m["intake"], indent=2), "```",
            "", "## Events", "", *[f"- `{e['kind']}`: {e['meaning']}" for e in m["events"]],
            "", "## Success", "", m["success"], "", "## Replies", "", m["reply_style"], ""]
    return "\n".join(out)
