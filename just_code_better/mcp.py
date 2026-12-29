"""`mcp`: a Model Context Protocol server over stdio (JSON-RPC 2.0), exposing the loop to agents.
Standard library only. Read-only tools plus the loop commands; enable/disable stay on the CLI,
because switching callers is the user's move."""
import io
import json
import sys

TOOLS = [
    {"name": "analyze", "description": "What to port first, and what is risky.",
     "inputSchema": {"type": "object", "properties": {"path": {"type": "string"}},
                     "required": ["path"]}},
    {"name": "bridge", "description": "Create the Julia crate for one source file.",
     "inputSchema": {"type": "object", "properties": {"source": {"type": "string"},
                                                      "out": {"type": "string"},
                                                      "just": {"type": "boolean"},
                                                      "float_tolerance": {"type": "number"}},
                     "required": ["source"]}},
    {"name": "record", "description": "Run the original on edge cases and save what it does.",
     "inputSchema": {"type": "object", "properties": {"crate": {"type": "string"},
                                                      "count": {"type": "integer"}},
                     "required": ["crate"]}},
    {"name": "cases", "description": "What the recording holds.",
     "inputSchema": {"type": "object", "properties": {"crate": {"type": "string"}}, "required": ["crate"]}},
    {"name": "diff", "description": "Replay every recorded case against the port.",
     "inputSchema": {"type": "object", "properties": {"crate": {"type": "string"},
                                                      "engine": {"type": "string"}},
                     "required": ["crate"]}},
    {"name": "gate", "description": "Done means this passes.",
     "inputSchema": {"type": "object", "properties": {"crate": {"type": "string"},
                                                      "held_out_cases": {"type": "integer"}},
                     "required": ["crate"]}},
    {"name": "map", "description": "One line per unit: recording, last gate, switch state, drift.",
     "inputSchema": {"type": "object", "properties": {"out": {"type": "string"}}, "required": []}},
    {"name": "next", "description": "Diagnose the next migration step; never executes it.",
     "inputSchema": {"type": "object", "properties": {"crate": {"type": "string"}}, "required": ["crate"]}},
    {"name": "explain", "description": "Read a unit's last verdict in plain words.",
     "inputSchema": {"type": "object", "properties": {"crate": {"type": "string"}}, "required": ["crate"]}},
]


def _call(name, args):
    out = io.StringIO()
    w = lambda *a: print(*a, file=out)  # noqa: E731
    ok = True
    if name == "analyze":
        from . import analyze as an
        an.plan(args["path"], write=w)
    elif name == "bridge":
        from . import bridge as br
        br.bridge(args["source"], args.get("out", "julia"), just=args.get("just", False),
                  float_tolerance=args.get("float_tolerance", 0.0), write=w)
    elif name == "record":
        from . import record as rc
        rc.record(args["crate"], count=args.get("count", 200), write=w)
    elif name == "cases":
        from . import evidence
        evidence.coverage(args["crate"], write=w)
    elif name == "diff":
        from . import diff as df
        engines = ["julia", "just"] if args.get("engine") == "both" else [args.get("engine", "julia")]
        res = df.run(args["crate"], engines, write=w)
        ok = all(not r["mismatches"] for r in res)
    elif name == "gate":
        from . import gate as gt
        ok = gt.gate(args["crate"], held_out=args.get("held_out_cases", 200), write=w)
    elif name == "map":
        from . import status
        status.map_cmd(args.get("out", "julia"), write=w)
    elif name == "next":
        from . import evidence
        evidence.next_step(args["crate"], write=w)
    elif name == "explain":
        from . import explain as ex
        ex.explain(args["crate"], write=w)
    else:
        raise KeyError(name)
    return ok, out.getvalue()


def serve(stdin=None, stdout=None):
    """One JSON-RPC message per line on stdin; answers on stdout. Errors never kill the server."""
    stdin = stdin or sys.stdin
    stdout = stdout or sys.stdout

    def send(msg):
        stdout.write(json.dumps(msg) + "\n")
        stdout.flush()

    for line in stdin:
        if not line.strip():
            continue
        try:
            req = json.loads(line)
        except ValueError:
            send({"jsonrpc": "2.0", "id": None,
                  "error": {"code": -32700, "message": "parse error"}})
            continue
        rid = req.get("id")
        method = req.get("method", "")
        try:
            if method == "initialize":
                send({"jsonrpc": "2.0", "id": rid, "result": {
                    "protocolVersion": req.get("params", {}).get("protocolVersion", "2024-11-05"),
                    "capabilities": {"tools": {}},
                    "serverInfo": {"name": "just-code-better", "version": "1.0"}}})
            elif method == "notifications/initialized":
                continue
            elif method == "tools/list":
                send({"jsonrpc": "2.0", "id": rid, "result": {"tools": TOOLS}})
            elif method == "tools/call":
                name = req["params"]["name"]
                ok, text = _call(name, req["params"].get("arguments", {}))
                send({"jsonrpc": "2.0", "id": rid, "result": {
                    "content": [{"type": "text", "text": text or "(no output)"}],
                    "isError": not ok}})
            elif rid is not None:
                send({"jsonrpc": "2.0", "id": rid,
                      "error": {"code": -32601, "message": "no such method: %s" % method}})
        except SystemExit as e:  # a refusal is an answer, not a crash
            send({"jsonrpc": "2.0", "id": rid, "result": {
                "content": [{"type": "text", "text": str(e)}], "isError": True}})
        except Exception as e:  # noqa: BLE001 - the server must outlive a bad call
            send({"jsonrpc": "2.0", "id": rid,
                  "error": {"code": -32000, "message": "%s: %s" % (type(e).__name__, e)}})
