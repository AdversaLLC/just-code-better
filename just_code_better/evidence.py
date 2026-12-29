"""`contract`, `coverage`, `confidence`, `next` and `refresh`: what the recording holds, what the
evidence adds up to, and the next step — none of them execute the port except `contract --check`."""
import json
import os
import shutil

from . import crate as cr


def contract(crate, check=False, write=print):
    """Validate a unit's recording and print its SHA-256. `--check` replays the recorded cases
    without accepted differences (known-failures.txt is ignored), independently of `gate`."""
    cfg = cr.load_config(crate)
    meta_path = os.path.join(crate, "recorded-from.json")
    cases_path = os.path.join(crate, "cases.jsonl")
    if not os.path.isfile(meta_path) or not os.path.isfile(cases_path):
        raise SystemExit("no recording: run `just-code-better record %s` first" % crate)
    meta = json.load(open(meta_path, encoding="utf-8"))
    sha = cr.sha256_file(cases_path)
    cases = cr.read_jsonl(cases_path)
    ok = sha == meta["cases"]["sha256"]
    write("cases.jsonl  %d case(s)  sha256 %s" % (len(cases), sha))
    write("recorded-from pins sha256 %s: %s" % (meta["cases"]["sha256"],
                                                "match" if ok else "THE RECORDING WAS EDITED"))
    stale = [d["path"] for d in meta["source"]
             if not os.path.isfile(os.path.join(crate, d["path"]))
             or cr.sha256_file(os.path.join(crate, d["path"])) != d["sha256"]]
    if stale:
        write("the original moved past the recording: %s" % ", ".join(stale))
    comp = meta.get("comparison")
    if comp:
        write("comparison pinned at record: %s" % json.dumps(comp))
    passed = ok and not stale
    if check:
        from . import diff as df
        for engine in ("julia",):
            res = df.diff_cases(crate, cfg, cases, engine)  # no known failures: the raw contract
            df.report(res, write)
            passed = passed and not res["mismatches"]
    return passed


def refresh(crate, write=print):
    """Regenerate the crate's runtime and wrapper from the current tool, keeping port.jl, the
    recording and the config untouched. Run it after a tool upgrade; then run `gate` again."""
    cfg = cr.load_config(crate)
    here = os.path.dirname(os.path.abspath(__file__))
    for f in ("ja.jl", "run.jl"):
        shutil.copy(os.path.join(here, "rt", f), os.path.join(crate, "src", f))
    if cfg["lang"] == "python":
        shutil.copy(os.path.join(here, "rt", "wrapper_py.py"), os.path.join(crate, cfg["unit"] + "_jl.py"))
        shutil.copy(os.path.join(here, "codec.py"), os.path.join(crate, "ja_codec.py"))
    write("regenerated src/ja.jl, src/run.jl%s; port.jl, the recording and the config are untouched. "
          "Run `just-code-better gate %s` again." % (
              " and the Python wrapper" if cfg["lang"] == "python" else "", crate))


def coverage(crate, write=print):
    """Recorded input variety, boundaries and gaps, without executing the port."""
    cfg = cr.load_config(crate)
    cases = cr.read_jsonl(os.path.join(crate, "cases.jsonl"))
    if not cases:
        raise SystemExit("no recording: run `just-code-better record %s` first" % crate)
    by = {}
    for c in cases:
        by.setdefault(c["fn"], []).append(c)
    gaps = []
    for f in cfg["functions"]:
        rows = by.get(f["name"], [])
        srcs = {k: sum(1 for c in rows if c.get("from", "").split(" ")[0] == k)
                for k in sorted({c.get("from", "").split(" ")[0] for c in rows})}
        write("%s: %d case(s), %d threw, sources %s" % (
            f["name"], len(rows), sum(1 for c in rows if "throw" in c), srcs))
        if not rows:
            gaps.append("%s has no recorded case" % f["name"])
            continue
        for i, p in enumerate(f["params"]):
            vals = [c["args"][i] for c in rows if len(c["args"]) > i]
            nums = [v for v in vals if isinstance(v, (int, float)) and not isinstance(v, bool)]
            strs = [v for v in vals if isinstance(v, str)]
            lists = [v for v in vals if isinstance(v, list)]
            parts = ["%d distinct" % len({json.dumps(v, default=str) for v in vals})]
            if nums:
                parts.append("numbers %g..%g" % (min(nums), max(nums)))
                if 0 not in nums and 0.0 not in nums:
                    gaps.append("%s %s: zero never recorded" % (f["name"], p["name"]))
                if all(n >= 0 for n in nums):
                    gaps.append("%s %s: no negative recorded" % (f["name"], p["name"]))
            if strs:
                parts.append("string lengths %d..%d" % (min(map(len, strs)), max(map(len, strs))))
                if "" not in strs:
                    gaps.append("%s %s: the empty string never recorded" % (f["name"], p["name"]))
            if lists:
                parts.append("list lengths %d..%d" % (min(map(len, lists)), max(map(len, lists))))
                if not any(len(v) == 0 for v in lists) and not p.get("fixed_len"):
                    gaps.append("%s %s: the empty list never recorded" % (f["name"], p["name"]))
            write("  arg %d %-14s %s" % (i + 1, p["name"], "; ".join(parts)))
        if f.get("raises", 0) and not any("throw" in c for c in rows):
            gaps.append("%s can raise but no failing case is recorded" % f["name"])
    if gaps:
        write("gaps (feed them with `record --inputs`):")
        for gp in gaps:
            write("  - " + gp)
    else:
        write("no obvious input gaps")
    return gaps


def confidence(crate, write=print):
    """What the current evidence adds up to: replay, held-out, coverage, mutation. Read-only."""
    sdir = os.path.join(crate, ".just-code-better")

    def load(name):
        p = os.path.join(sdir, name)
        return json.load(open(p)) if os.path.isfile(p) else None

    last = load("last-gate.json")
    diffres = load("last-diff.json")
    bench = load("bench.json")
    mut = load("mutation.json")
    if not last:
        write("no gate has run: there is no evidence yet. `just-code-better next %s` says what to do." % crate)
        return
    write("gate: %s at %s with %d recorded case(s), %d port test(s)%s" % (
        "PASS" if last["passed"] else "FAIL", (last.get("when") or "")[:19], last.get("cases", 0),
        last.get("tests", 0), " (stand-in runner: NOT evidence)" if last.get("runner") else ""))
    if diffres:
        for r in diffres:
            write("replay: %s engine, %d/%d matched, %d known failure(s)" % (
                r["engine"], r["matched"], r["total"], len(r.get("known_failures", []))))
    hist = os.path.join(sdir, "gate-history.jsonl")
    runs = cr.read_jsonl(hist) if os.path.isfile(hist) else []
    write("history: %d gate run(s), %d passed" % (len(runs), sum(1 for r in runs if r["passed"])))
    if bench:
        write("bench: original %.3f ms/case, port %.3f ms/case (crossing included)" % (
            bench["original"]["per_case_ms"], bench["port"]["per_case_ms"]))
    if mut:
        write("mutation: %d/%d planted changes caught by the recording (%s)" % (
            mut["killed"], mut["total"], mut["when"][:19]))
        if mut["killed"] < mut["total"]:
            write("  a surviving mutant means the recording cannot see that change: add inputs")
    else:
        write("mutation: not run (`just-code-better mutate %s` plants changes and checks the recording "
              "catches them)" % crate)
    write("held-out inputs run inside every gate; untested inputs can still behave differently.")


def next_step(crate_or_path, write=print):
    """Diagnose the next migration step. Never executes the suggested command."""
    c = crate_or_path
    if not os.path.isfile(os.path.join(c, "just-code-better.json")):
        write("no crate here: `just-code-better analyze %s` ranks the units, then `bridge <file>` "
              "scaffolds one" % c)
        return
    if not os.path.isfile(os.path.join(c, "recorded-from.json")) or \
            not cr.read_jsonl(os.path.join(c, "cases.jsonl")):
        write("next: `just-code-better record %s` (the recording is what the port is held to)" % c)
        return
    port = open(os.path.join(c, "src", "port.jl"), encoding="utf-8").read() \
        if os.path.isfile(os.path.join(c, "src", "port.jl")) else ""
    from .gate import STUB
    if STUB.search(port):
        write("next: write src/port.jl (stubs remain); the task is in TASK.md if `go` wrote one")
        return
    sdir = os.path.join(c, ".just-code-better")
    last = json.load(open(os.path.join(sdir, "last-gate.json"))) \
        if os.path.isfile(os.path.join(sdir, "last-gate.json")) else None
    if not last:
        write("next: `just-code-better diff %s`, then `gate %s`" % (c, c))
        return
    if not last.get("passed") or last.get("port_sha256") != cr.sha256_file(os.path.join(c, "src", "port.jl")):
        write("next: `just-code-better gate %s` (no current passing gate); `docs explain %s` reads "
              "the last verdict" % (c, c))
        return
    if last.get("runner"):
        write("next: run `just-code-better gate %s` outside the test harness: the last pass used a "
              "stand-in runner and is not evidence" % c)
        return
    if os.path.isfile(os.path.join(sdir, "enabled.json")):
        write("this unit is switched on. next: `just-code-better report %s`, or the next unit from "
              "`analyze`" % c)
        return
    write("the gate passes. next: `just-code-better shadow %s` (original keeps answering, mismatches "
          "reported), or `enable %s`" % (c, c))
