"""Codex CLI as a builder, signed in with a ChatGPT account. It works in a closed box (bubblewrap): its own empty work folder, its
login folder and the system's programs. The home folder, keys, harness data, examiner's checks, /tmp and Docker do not exist in there."""
import glob, json, os, re, shutil, signal, subprocess, time, uuid
from .core import ROOT

TASK = ("Read TASK.md and do what it says, with one difference: write the finished program to the file app.py in this folder instead of answering with it. "
        "runtime.py is what the program will run in; do not change it. You may try your program out quickly, but work fast: customers are waiting. Finish with one short sentence.")


def place(p, key):
    return os.path.realpath(os.path.join(ROOT, os.path.expanduser(p.get(key) or "")))


def used(p):
    """Share of the 5-hour allowance already used, as Codex itself last noted it; 0 when that window is over."""
    newest = sorted(glob.glob(os.path.join(place(p, "home"), "sessions", "**", "*.jsonl"), recursive=True), key=os.path.getmtime)[-1:]
    for name in newest:
        with open(name) as f:
            seen = re.findall(r'"primary":\{"used_percent":([\d.]+),"window_minutes":\d+,"resets_at":(\d+)', f.read())
        if seen and int(seen[-1][1]) > time.time():
            return float(seen[-1][0])
    return 0.0


def ready(p):
    """Installed, signed in, allowance left, and the box can be made. Otherwise the other builders do the work."""
    return used(p) < p.get("stop_at_percent", 80) and bool(p.get("bin") and p.get("home")) and os.access(place(p, "bin"), os.X_OK) and os.path.exists(os.path.join(place(p, "home"), "auth.json")) and bool(shutil.which("bwrap"))


def box(work, p):
    ro = lambda *paths: [x for f in paths if os.path.exists(f) for x in ("--ro-bind", f, f)]
    return ["bwrap", "--unshare-user", "--unshare-pid", "--unshare-ipc", "--unshare-uts", "--die-with-parent", "--new-session", "--clearenv",
            "--ro-bind", "/usr", "/usr", "--symlink", "usr/bin", "/bin", "--symlink", "usr/lib", "/lib", "--symlink", "usr/lib64", "/lib64", "--dir", "/etc",
            *ro("/etc/ssl", "/etc/resolv.conf", "/etc/hosts", "/etc/nsswitch.conf", "/etc/passwd", "/etc/group"), "--proc", "/proc", "--dev", "/dev", "--tmpfs", "/tmp",
            "--bind", work, "/box/work", "--bind", place(p, "home"), "/box/login", "--ro-bind", os.path.dirname(place(p, "bin")), "/box/bin",
            "--setenv", "PATH", "/box/bin:/usr/bin", "--setenv", "HOME", "/box/work", "--setenv", "CODEX_HOME", "/box/login", "--setenv", "LANG", "C.UTF-8", "--chdir", "/box/work"]


def build(p, data, model, messages, seconds, cancelled=lambda: False):
    """Returns (app.py as a code block, usage, finish), like an answer of any other model. The whole session is kept in <data>/codex/."""
    d = os.path.join(data, "codex", f"{time.strftime('%Y%m%d-%H%M%S')}-{uuid.uuid4().hex[:6]}")
    work = os.path.join(d, "work")
    os.makedirs(work)
    for n in ("runtime.py", "mcp_client.py"):
        shutil.copy(os.path.join(ROOT, "scaffold", n), work)
    with open(os.path.join(work, "TASK.md"), "w") as f:
        f.write("\n\n".join(m["content"] for m in messages))
    # The box is the wall, so Codex's own sandbox (which cannot start inside another one) is off.
    cmd = [*box(work, p), "codex", "exec", "--json", "--skip-git-repo-check", "--ignore-user-config", "--dangerously-bypass-approvals-and-sandbox",
           "-c", 'web_search="disabled"', "-c", f'model_reasoning_effort="{p.get("effort", "low")}"', "-m", model, "-"]
    log, end = os.path.join(d, "session.jsonl"), time.monotonic() + seconds
    size, moved = 0, time.monotonic()
    with open(log, "w") as out, open(os.path.join(d, "errors.log"), "w") as err:
        run = subprocess.Popen(cmd, stdin=subprocess.PIPE, stdout=out, stderr=err, text=True, start_new_session=True)
        try:
            run.stdin.write(TASK)
            run.stdin.close()
            while run.poll() is None:
                if cancelled():
                    return None, {}, None
                if time.monotonic() > end:
                    raise TimeoutError(f"codex stopped after {seconds}s")
                if os.path.getsize(log) != size:
                    size, moved = os.path.getsize(log), time.monotonic()
                if time.monotonic() - moved > p.get("silent_seconds", 120):     # a dropped connection: better to start again than to wait
                    raise TimeoutError(f"codex was silent for {time.monotonic() - moved:.0f}s")
                time.sleep(0.2)
        finally:
            if run.poll() is None:
                os.killpg(run.pid, signal.SIGKILL)
            run.wait()
    events = []
    with open(log) as f:
        for line in f:
            try:
                events.append(json.loads(line))
            except ValueError:
                pass
    used = [e["usage"] for e in events if e.get("type") == "turn.completed" and e.get("usage")]
    usage = {"prompt_tokens": sum(u.get("input_tokens", 0) for u in used), "completion_tokens": sum(u.get("output_tokens", 0) for u in used)}
    app = os.path.join(work, "app.py")
    if run.returncode or not used or os.path.islink(app) or not os.path.isfile(app):
        why = [str(e.get("message") or e.get("error")) for e in events if e.get("type") in ("error", "turn.failed")]
        raise OSError(f"codex gave no app (exit {run.returncode}): {' '.join(why)[-300:]}")
    with open(app) as f:
        return f"```python\n{f.read()}\n```", usage, "stop"
