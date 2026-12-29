"""Whole-app mode for servers: record HTTP cases against the original, replay any build against
them, capture live traffic from one running app, and shadow a build behind the original.

Server cases live under <repo>/julia/app-cases/http/: settings.json and cases/<name>.json
({"name","method","path","body","headers"} in; status, body, content-type out).
"""
import http.client
import http.server
import json
import os
import socket
import subprocess
import threading
import time
import urllib.parse

from . import app as ap
from . import crate as cr


def http_dir(repo):
    return os.path.join(ap.cases_dir(repo), "http")


def free_port():
    s = socket.socket()
    s.bind(("127.0.0.1", 0))
    p = s.getsockname()[1]
    s.close()
    return p


def wait_ready(port, timeout=60, ready_request=None):
    end = time.monotonic() + timeout
    while time.monotonic() < end:
        try:
            if ready_request:
                method, path = ready_request.split(" ", 1)
                c = http.client.HTTPConnection("127.0.0.1", port, timeout=5)
                c.request(method, path)
                if 200 <= c.getresponse().status < 300:
                    return True
            else:
                socket.create_connection(("127.0.0.1", port), timeout=2).close()
                return True
        except OSError:
            time.sleep(0.2)
    return False


class Server:
    """The original or a build, started with PORT in its environment (or {port} in its command)."""

    def __init__(self, cmd, port=None, timeout=60, ready_request=None):
        self.port = port or free_port()
        cmd = [c.replace("{port}", str(self.port)) for c in cmd]
        self.proc = subprocess.Popen(cmd, env=dict(os.environ, PORT=str(self.port)),
                                     stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
        if not wait_ready(self.port, timeout, ready_request):
            self.stop()
            raise SystemExit("the server did not accept connections on port %d within %ds"
                             % (self.port, timeout))

    def stop(self):
        self.proc.kill()
        self.proc.wait()

    def __enter__(self):
        return self

    def __exit__(self, *a):
        self.stop()


def request(port, case, timeout=30):
    c = http.client.HTTPConnection("127.0.0.1", port, timeout=timeout)
    body = case.get("body")
    c.request(case.get("method", "GET"), case["path"], body=body, headers=case.get("headers") or {})
    r = c.getresponse()
    data = r.read()
    try:
        text = data.decode("utf-8")
    except UnicodeDecodeError:
        text = "sha256:" + __import__("hashlib").sha256(data).hexdigest()
    return {"status": r.status, "body": text, "content_type": r.getheader("Content-Type", "")}


def record_http(repo, cmd, inputs, normalize_rules=(), body_policy="exact", timeout=30,
                ready_request=None, write=print):
    repo = os.path.abspath(repo)
    if not inputs:
        raise SystemExit("server recording needs --inputs: JSONL of "
                         '{"name","method","path","body","headers"}')
    cases = []
    for n, line in enumerate(open(inputs, encoding="utf-8"), 1):
        if line.strip():
            c = json.loads(line)
            c.setdefault("name", "request-%d" % n)
            ap.check_name(c["name"])
            cases.append(c)
    d = http_dir(repo)
    os.makedirs(os.path.join(d, "cases"), exist_ok=True)
    kept, dropped = 0, 0
    with Server(cmd, timeout=timeout, ready_request=ready_request) as srv:
        for c in cases:
            a = request(srv.port, c)
            b = request(srv.port, c)
            if not (a["status"] == b["status"]
                    and ap.texts_match(a["body"], b["body"], list(normalize_rules))):
                dropped += 1
                write("  dropped %-18s (differs between two requests)" % c["name"])
                continue
            row = dict(c)
            row["response"] = a
            json.dump(row, open(os.path.join(d, "cases", c["name"] + ".json"), "w",
                                encoding="utf-8"), indent=1, ensure_ascii=False)
            kept += 1
    json.dump({"cmd": cmd, "timeout": timeout, "normalize": list(normalize_rules),
               "body": body_policy, "ready_request": ready_request, "http": True},
              open(os.path.join(d, "settings.json"), "w", encoding="utf-8"), indent=1)
    write("recorded %d HTTP case(s) into %s (%d dropped); every request ran twice" % (kept, d, dropped))
    if kept == 0:
        raise SystemExit("nothing recorded")


def load_http(repo):
    d = http_dir(repo)
    sp = os.path.join(d, "settings.json")
    if not os.path.isfile(sp):
        raise SystemExit("no server recording under %s: run `just-code-better app record %s --http "
                         "--inputs F -- CMD` first" % (d, repo))
    settings = json.load(open(sp, encoding="utf-8"))
    cases = [json.load(open(os.path.join(d, "cases", f), encoding="utf-8"))
             for f in sorted(os.listdir(os.path.join(d, "cases"))) if f.endswith(".json")]
    return settings, cases


def replay_http(repo, build_cmd, write=print):
    repo = os.path.abspath(repo)
    settings, cases = load_http(repo)
    rules = settings["normalize"]
    failures = []
    with Server(build_cmd, timeout=settings.get("timeout", 30),
                ready_request=settings.get("ready_request")) as srv:
        for c in cases:
            got = request(srv.port, c)
            want = c["response"]
            diffs = []
            if got["status"] != want["status"]:
                diffs.append("status: recorded %s, build %s" % (want["status"], got["status"]))
            elif want["status"] >= 400 and settings.get("body") == "status-only":
                if bool(want["body"]) != bool(got["body"]):
                    diffs.append("error body: recorded %s, build %s" % (
                        "some" if want["body"] else "none", "some" if got["body"] else "none"))
            elif not ap.texts_match(got["body"], want["body"], rules):
                diffs.append("body differs")
            if diffs:
                failures.append((c, got, diffs))
                write("  FAIL %-18s %s" % (c["name"], "; ".join(diffs)))
    write("%d/%d HTTP case(s) passed" % (len(cases) - len(failures), len(cases)))
    lines = ["# app replay (server): %d/%d passed\n" % (len(cases) - len(failures), len(cases))]
    for c, got, diffs in failures:
        lines += ["## %s\n" % c["name"]] + ["- %s" % x for x in diffs] + [
            "", "recorded body:", "```", str(c["response"]["body"])[-800:], "```",
            "build body:", "```", str(got["body"])[-800:], "```", ""]
    open(os.path.join(http_dir(repo), "replay-report.md"), "w", encoding="utf-8").write("\n".join(lines))
    return not failures


class _Proxy(http.server.BaseHTTPRequestHandler):
    upstream = None          # port of the app clients talk to
    build = None             # port of the build (shadow only)
    trace = None             # path of trace.jsonl
    mismatches = None        # path of shadow.jsonl
    mirror_unsafe = False    # shadow: mirror more than GET/HEAD/OPTIONS
    protocol_version = "HTTP/1.1"

    def log_message(self, *a):
        pass

    def _forward(self, port, body):
        c = http.client.HTTPConnection("127.0.0.1", port, timeout=60)
        headers = {k: v for k, v in self.headers.items() if k.lower() not in ("host", "connection")}
        c.request(self.command, self.path, body=body or None, headers=headers)
        r = c.getresponse()
        return r.status, r.read(), r.getheader("Content-Type", "")

    def _handle(self):
        t0 = time.monotonic()
        length = int(self.headers.get("Content-Length") or 0)
        body = self.rfile.read(length) if length else b""
        status, data, ctype = self._forward(self.upstream, body)
        ms = round(1000 * (time.monotonic() - t0), 1)
        if self.trace:
            with open(self.trace, "a", encoding="utf-8") as f:
                f.write(json.dumps({"method": self.command, "path": self.path, "status": status,
                                    "request_bytes": length, "response_bytes": len(data),
                                    "ms": ms}) + "\n")
        if self.build and (self.mirror_unsafe or self.command in ("GET", "HEAD", "OPTIONS")):
            try:
                b_status, b_data, _ = self._forward(self.build, body)
                if (b_status, b_data) != (status, data):
                    with open(self.mismatches, "a", encoding="utf-8") as f:
                        f.write(json.dumps({"method": self.command, "path": self.path,
                                            "original": {"status": status, "bytes": len(data)},
                                            "build": {"status": b_status, "bytes": len(b_data)}}) + "\n")
            except OSError as e:
                with open(self.mismatches, "a", encoding="utf-8") as f:
                    f.write(json.dumps({"method": self.command, "path": self.path,
                                        "build_error": str(e)}) + "\n")
        self.send_response(status)
        if ctype:
            self.send_header("Content-Type", ctype)
        self.send_header("Content-Length", str(len(data)))
        self.end_headers()
        if self.command != "HEAD":
            self.wfile.write(data)

    do_GET = do_POST = do_PUT = do_DELETE = do_PATCH = do_HEAD = do_OPTIONS = _handle


def _serve(listen, handler_attrs, write, label):
    cls = type("Proxy", (_Proxy,), handler_attrs)
    srv = http.server.ThreadingHTTPServer(("127.0.0.1", listen), cls)
    write("%s on http://127.0.0.1:%d (Ctrl-C stops it)" % (label, listen))
    return srv


def capture(repo, listen, upstream, write=print, serve_forever=True):
    """An observing proxy in front of ONE running app: method, path, status, sizes and timing go
    to trace.jsonl; bodies are not stored."""
    os.makedirs(ap.cases_dir(os.path.abspath(repo)), exist_ok=True)
    trace = os.path.join(ap.cases_dir(os.path.abspath(repo)), "trace.jsonl")
    srv = _serve(listen, {"upstream": upstream, "trace": trace}, write,
                 "capture: clients -> original (trace to %s)" % trace)
    if serve_forever:
        try:
            srv.serve_forever()
        except KeyboardInterrupt:
            pass
        finally:
            srv.server_close()
    return srv


def shadow(repo, listen, upstream, build, unsafe=False, write=print, serve_forever=True):
    """A comparing proxy: clients always get the ORIGINAL's answer; GET, HEAD and OPTIONS are also
    sent to the build and every difference goes to shadow.jsonl (--unsafe mirrors everything; use
    isolated state)."""
    os.makedirs(ap.cases_dir(os.path.abspath(repo)), exist_ok=True)
    mism = os.path.join(ap.cases_dir(os.path.abspath(repo)), "shadow.jsonl")
    srv = _serve(listen, {"upstream": upstream, "build": build, "mismatches": mism,
                          "mirror_unsafe": unsafe}, write,
                 "shadow: clients -> original, mirrored to the build (mismatches to %s)" % mism)
    if serve_forever:
        try:
            srv.serve_forever()
        except KeyboardInterrupt:
            pass
        finally:
            srv.server_close()
    return srv


def inspect_http(repo, write=print):
    repo = os.path.abspath(repo)
    d = http_dir(repo)
    if os.path.isfile(os.path.join(d, "settings.json")):
        settings, cases = load_http(repo)
        write("server command: %s   cases: %d" % (" ".join(settings["cmd"]), len(cases)))
        for c in cases:
            write("  %-20s %s %s -> %s (%db)" % (c["name"], c.get("method", "GET"), c["path"],
                                                 c["response"]["status"], len(str(c["response"]["body"]))))
    trace = os.path.join(ap.cases_dir(repo), "trace.jsonl")
    if os.path.isfile(trace):
        rows = cr.read_jsonl(trace)
        write("capture: %d request(s) in trace.jsonl" % len(rows))
        for r in rows[-10:]:
            write("  %(method)s %(path)s -> %(status)s (%(response_bytes)db, %(ms)sms)" % r)
