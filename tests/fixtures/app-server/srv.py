"""A tiny HTTP original: GET /hello -> text; POST /sum -> JSON sum; unknown -> 404 with text."""
import http.server
import json
import os


class H(http.server.BaseHTTPRequestHandler):
    def log_message(self, *a):
        pass

    def _send(self, status, body, ctype="text/plain"):
        data = body.encode()
        self.send_response(status)
        self.send_header("Content-Type", ctype)
        self.send_header("Content-Length", str(len(data)))
        self.end_headers()
        self.wfile.write(data)

    def do_GET(self):
        if self.path == "/hello":
            self._send(200, "hello from the original\n")
        else:
            self._send(404, "no such route: %s\n" % self.path)

    def do_POST(self):
        n = int(self.headers.get("Content-Length") or 0)
        body = json.loads(self.rfile.read(n) or b"{}")
        if self.path == "/sum":
            self._send(200, json.dumps({"sum": sum(body.get("xs", []))}), "application/json")
        else:
            self._send(404, "no such route: %s\n" % self.path)


http.server.ThreadingHTTPServer(("127.0.0.1", int(os.environ["PORT"])), H).serve_forever()
