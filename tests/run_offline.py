"""The internet goes away for a few seconds during a model call: the call must wait and then succeed.
  python3 -m tests.run_offline"""
import json, os, socket, tempfile, threading, time
from http.server import BaseHTTPRequestHandler, HTTPServer
from harness import models as hm
from harness.core import Config, Store


class H(BaseHTTPRequestHandler):
    def log_message(self, *a):
        pass

    def do_POST(self):
        b = json.dumps({"choices": [{"message": {"content": "hello"}}]}).encode()
        self.send_response(200); self.send_header("Content-Type", "application/json"); self.send_header("Content-Length", str(len(b))); self.end_headers()
        self.wfile.write(b)


def main():
    real = time.sleep
    c = Config()
    c.data = c.records = tempfile.mkdtemp()
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0)); port = s.getsockname()[1]
    os.environ["TK"] = "x"
    c.c["providers"]["t"] = {"base_url": f"http://127.0.0.1:{port}", "key_env": "TK"}
    c.c["routes"], c.c["limits"]["model_attempts"] = {"default": ["t/m"]}, 2

    def later():
        real(3)
        HTTPServer(("127.0.0.1", port), H).serve_forever()
    threading.Thread(target=later, daemon=True).start()
    m = hm.Models(c, Store(c))
    hm.time.sleep = lambda s: real(0.3)
    t = time.time()
    out = m.call("x", [{}], "p", "o")
    assert out == "hello" and time.time() - t >= 2.5 and m.spent["o"][0] == 1, (out, m.spent)
    print(f"PASS waited {time.time() - t:.1f}s for the connection, then answered; counted calls: {m.spent['o'][0]}")


if __name__ == "__main__":
    main()
