#!/usr/bin/env python3
"""Stand-in for `julia src/run.jl serve`, so the wrapper an enabled original calls can be tested where
Julia is not installed. It speaks the same lines: one case in, one answer out. Like a real port it takes
positional arguments only. FAKE_SERVE=noise prints a line while "loading", as a port with a stray
println would; FAKE_SERVE=stale prints a well-formed answer nobody asked for."""
import json
import os
import sys

mark = os.environ.get("FAKE_SERVE_ONCE")  # misbehave on the first start only, so the restart can be seen to work
if not (mark and os.path.exists(mark)):
    if mark:
        open(mark, "w").close()
    if os.environ.get("FAKE_SERVE") == "noise":
        print("loaded", flush=True)
    if os.environ.get("FAKE_SERVE") == "stale":  # a well-formed answer, but to no call that was made
        print(json.dumps({"id": 0, "ok": -1}), flush=True)
for line in sys.stdin:
    c = json.loads(line)
    a, r = c["args"], {"id": c["id"]}
    if "kwargs" in c:
        r["throw"] = {"class": "MethodError", "message": "no method matching %s(; ...)" % c["fn"]}
    elif c["fn"] == "sort_in_place":
        r.update(ok=len(a[0]), stdout="sorted\n")
        if sorted(a[0]) != a[0]:
            r["args_after"] = [sorted(a[0])]
    elif c["fn"] == "fill":
        r.update(ok=None, args_after=[{"rows": [a[0]["rows"][0] + [a[1]]], "n": a[1]}, a[1]])
    elif c["fn"] == "drop_first":
        r.update(ok=None, args_after=[a[0][1:]])
    elif c["fn"] == "push":
        r.update(ok=None, args_after=[a[0] + a[1], a[1]])
    elif c["fn"] == "note":  # changes only the log; the rest comes back the way Julia would hand it back
        r.update(ok=None, args_after=[[int(x) for x in a[0]], {"$set": [1]}, 3, a[3] + ["seen"]])
    elif c["fn"] == "double":
        r["ok"] = a[0] * 2
    elif c["fn"] == "pop_or_fail":
        r.update(throw={"class": "ValueError", "message": "empty now"}, args_after=[[]], stdout="popping\n")
    print(json.dumps(r), flush=True)
