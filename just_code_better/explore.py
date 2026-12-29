"""`explore`: every state a class of the original reaches (Python): from the constructor, call
every method on small shared arguments in every state found, breadth first, within bounds, and list
each state by its shortest call sequence. Changes nothing."""
import json
import os
import subprocess
import sys


def explore(source, class_name=None, write=print):
    if not source.endswith(".py"):
        raise SystemExit("explore reads a Python original's classes so far; for %s pass the unit to "
                         "`analyze` instead" % os.path.basename(source))
    here = os.path.dirname(os.path.abspath(__file__))
    cmd = [sys.executable, os.path.join(here, "harness_explore.py"), os.path.abspath(source)] + (
        [class_name] if class_name else [])
    p = subprocess.run(cmd, capture_output=True, text=True, timeout=300,
                       cwd=os.path.dirname(os.path.abspath(source)))
    if p.returncode != 0:
        raise SystemExit("explore failed:\n" + (p.stderr or p.stdout)[-1500:])
    res = json.loads(p.stdout)
    if "error" in res:
        raise SystemExit("explore: " + res["error"])
    write("%s: %d state(s) reached from the constructor%s" % (
        res["class"], len(res["states"]), " (bounded; more may exist)" if res["bounded"] else ""))
    for st in res["states"]:
        seq = " -> ".join("%s(%s)" % (n, ", ".join(repr(a) for a in args)) for n, args in st["seq"]) or "(new)"
        write("  %s" % seq)
        write("    fields: %s" % json.dumps(st["fields"], ensure_ascii=False))
    write("transitions found per method: " + ", ".join(
        "%s x%d" % kv for kv in sorted(res["transitions"].items())))
    write("explore changes nothing; `record` is where behavior gets recorded")
    return res
