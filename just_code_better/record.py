"""`record`: run the original on generated edge cases, traps and your inputs; save what it did."""
import collections
import datetime
import json
import os
import subprocess
import sys

from . import crate as cr
from . import gen
from .codec import dumps
from .diff import comp as df_comp


def build_cases(cfg, count, inputs_path=None, extra_seed=0):
    cases = []
    for fn in cfg["functions"]:
        cases += gen.cases_for(fn, count, extra_seed)
    if inputs_path:
        names = {f["name"] for f in cfg["functions"]}
        for n, line in enumerate(open(inputs_path, encoding="utf-8"), 1):
            if not line.strip():
                continue
            c = json.loads(line)
            if c["fn"] not in names:
                raise SystemExit("%s:%d: no bridged function named %s" % (inputs_path, n, c["fn"]))
            c.setdefault("args", [])
            c["from"] = "inputs %s:%d" % (os.path.basename(inputs_path), n)
            cases.append(c)
    for i, c in enumerate(cases, 1):
        c["id"] = i
    return cases


def runtime_versions(lang):
    if lang == "python":
        return {"python": sys.version.split()[0]}
    if lang == "rust":
        import os as _os
        v = subprocess.run([_os.environ.get("RUSTC", "rustc"), "--version"],
                           capture_output=True, text=True).stdout.strip()
        return {"rustc": v}
    v = subprocess.run(["node", "--version"], capture_output=True, text=True).stdout.strip()
    return {"node": v}


def harvest_from_tests(crate, cfg, write=print):
    """Inputs the original's own test suite feeds its functions (Python originals)."""
    if cfg["lang"] != "python":
        raise SystemExit("record --from-tests reads a Python original's unittest suite so far; "
                         "%s originals are recorded from generated cases and --inputs" % cfg["lang"])
    import tempfile
    here = os.path.dirname(os.path.abspath(__file__))
    src = cr.source_path(crate, cfg)
    names = json.dumps([f["name"] for f in cfg["functions"]])
    with tempfile.TemporaryDirectory() as tmp:
        out = os.path.join(tmp, "harvest.jsonl")
        p = subprocess.run([sys.executable, os.path.join(here, "harness_from_tests.py"), src, names, out],
                           capture_output=True, text=True, timeout=900)
        if p.returncode != 0 or not os.path.isfile(out):
            raise SystemExit("running the original's tests failed:\n" + (p.stderr or p.stdout)[-1500:])
        if p.stderr.strip():
            write(p.stderr.strip().splitlines()[-1])
        return cr.read_jsonl(out)


def record(crate, count=200, inputs=None, pin_clock=False, from_tests=False, argv=None, write=print):
    cfg = cr.load_config(crate)
    cases = build_cases(cfg, count, inputs)
    if from_tests:
        seen = {dumps([c["fn"], c["args"]]) for c in cases}
        for h in harvest_from_tests(crate, cfg, write):
            if dumps([h["fn"], h["args"]]) not in seen:
                cases.append({"fn": h["fn"], "args": h["args"], "from": "tests"})
        for i, c in enumerate(cases, 1):
            c["id"] = i
    results = cr.run_original(crate, cfg, cases, pin_clock=pin_clock)
    kept, dropped = [], collections.Counter()
    for c in cases:
        r = results.get(c["id"], {"unrecordable": "no answer"})
        if r.get("unstable"):
            dropped["unstable (differs between two runs)"] += 1
            continue
        if "unrecordable" in r:
            dropped["unrecordable: " + r["unrecordable"][:60]] += 1
            continue
        row = dict(c)
        row.update({k: r[k] for k in ("ok", "throw", "args_after", "stdout") if k in r})
        if "args_canon" in r:  # kwargs were bound to positions by the harness
            row["args"] = r["args_canon"]
            row.pop("kwargs", None)
        kept.append(row)
    for i, row in enumerate(kept, 1):
        row["id"] = i
    crate_cases = os.path.join(crate, "cases.jsonl")
    cr.write_jsonl(crate_cases, kept)
    by_fn = collections.OrderedDict()
    for row in kept:
        s = by_fn.setdefault(row["fn"], {"cases": 0, "threw": 0, "errors": collections.Counter()})
        s["cases"] += 1
        if "throw" in row:
            s["threw"] += 1
            s["errors"][row["throw"]["class"]] += 1
    meta = {
        "invocation": argv or sys.argv,
        "folder": os.getcwd(),
        "runtime": runtime_versions(cfg["lang"]),
        "tz": os.environ.get("TZ", ""),
        "pin_clock": pin_clock,
        "float_tolerance": cfg.get("float_tolerance", 0.0),
        "comparison": df_comp(cfg),
        "source": cr.dependencies(crate, cfg),
        "cases": {"count": len(kept), "sha256": cr.sha256_file(crate_cases),
                  "by_fn": {k: {"cases": v["cases"], "threw": v["threw"]} for k, v in by_fn.items()}},
        "dropped": dict(dropped),
        "recorded_on": datetime.date.today().isoformat(),
    }
    json.dump(meta, open(os.path.join(crate, "recorded-from.json"), "w", encoding="utf-8"), indent=2)
    for name, s in by_fn.items():
        top = ", ".join("%s x%d" % kv for kv in s["errors"].most_common(3))
        write("%-28s %4d cases, %3d threw%s" % (name, s["cases"], s["threw"], (" (" + top + ")") if top else ""))
        if s["threw"] * 3 > s["cases"]:
            write("  warning: %s threw on more than a third of its cases; check its input types" % name)
    unrecorded = [f["name"] for f in cfg["functions"] if f["name"] not in by_fn]
    for n in unrecorded:
        write("warning: no case of %s could be recorded" % n)
    for k, v in dropped.items():
        write("dropped %d cases: %s" % (v, k))
    write("recorded %d cases into %s" % (len(kept), crate_cases))
    return meta
