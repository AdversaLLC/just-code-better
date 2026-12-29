"""`mutate`: plant deliberate changes in private copies of the port and replay the recorded cases.
A mutant every case still matches is a change the recording cannot see: add inputs there. The real
port is never touched."""
import datetime
import json
import os
import re
import shutil
import tempfile

from . import crate as cr
from . import diff as df
from . import gate as gt

MUTATIONS = [
    ("a + 1", re.compile(r"(?<![\w.])(\d+)(?![\w.\"])"), lambda m: str(int(m.group(1)) + 1)),
    ("< to <=", re.compile(r"(?<![<>=])<(?!=)"), lambda m: "<="),
    ("+ to -", re.compile(r"(?<=[\w)\s])\+(?=[\s\w(])"), lambda m: "-"),
    ("* to +", re.compile(r"(?<=[\w)\s])\*(?=[\s\w(])"), lambda m: "+"),
    ("ja_throw dropped", re.compile(r"^.*ja_throw.*$\n", re.M), lambda m: ""),
    ("&& to ||", re.compile(r"&&"), lambda m: "||"),
]


def mutate(crate, limit=8, write=print):
    cfg = cr.load_config(crate)
    cases = cr.read_jsonl(os.path.join(crate, "cases.jsonl"))
    if not cases:
        raise SystemExit("no recording: run `just-code-better record %s` first" % crate)
    port_path = os.path.join(crate, "src", "port.jl")
    port = open(port_path, encoding="utf-8").read()
    code = gt.scan_julia(port)[0]
    known = df.read_known(crate)
    comp = df.comp(cfg)
    del code

    def in_code(m):  # not behind a # and not inside a string on its line
        line_start = port.rfind("\n", 0, m.start()) + 1
        head = port[line_start:m.start()]
        return "#" not in head and head.count('"') % 2 == 0

    mutants = []
    for name, pat, repl in MUTATIONS:
        sites = [m for m in pat.finditer(port) if in_code(m)]
        for m in sites[:2]:
            mutants.append((name, port[:m.start()] + repl(m) + port[m.end():]))
        if len(mutants) >= limit:
            break
    mutants = mutants[:limit]
    if not mutants:
        write("nothing to mutate in src/port.jl")
        return True
    killed = 0
    for name, text in mutants:
        with tempfile.TemporaryDirectory() as tmp:  # a private copy; the real crate is untouched
            copy = os.path.join(tmp, "crate")
            shutil.copytree(crate, copy)
            open(os.path.join(copy, "src", "port.jl"), "w", encoding="utf-8").write(text)
            try:
                res = df.diff_cases(copy, cfg, cases, "julia", comp["messages"], comp["key_order"], known)
                caught = bool(res["mismatches"])
            except cr.PortCrashed:
                caught = True  # a mutant that does not run is a caught mutant
        killed += caught
        write("  %-18s %s" % (name, "caught" if caught else "SURVIVED: the recording cannot see this change"))
    out = {"total": len(mutants), "killed": killed,
           "when": datetime.datetime.now(datetime.timezone.utc).isoformat()}
    json.dump(out, open(os.path.join(cr.state_dir(crate), "mutation.json"), "w"), indent=1)
    write("%d/%d planted changes caught by the recorded cases" % (killed, len(mutants)))
    return killed == len(mutants)
