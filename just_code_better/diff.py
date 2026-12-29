"""`diff`: replay every recorded case against the port and list what differs."""
import hashlib
import json
import os
import re

from . import crate as cr
from .codec import Diff, dumps, first_diff


def compare(case, got, cfg, messages=False, key_order=False):
    """Why the port's answer differs from the recording, or None."""
    lang, tol = cfg["lang"], cfg.get("float_tolerance", 0.0)
    if got is None:
        return Diff("$", "no answer", "a recorded result", "nothing")
    if got.get("timeout"):
        return Diff("$", "timed out", "a recorded result", "no answer after %ss" % got["timeout"])
    if "throw" in case:
        if "throw" not in got:
            return Diff("throw", "port returned", case["throw"]["class"], got.get("ok"))
        if case["throw"]["class"] != got["throw"]["class"]:
            return Diff("throw", "error class", case["throw"]["class"], got["throw"]["class"])
        if messages and case["throw"]["message"] != got["throw"]["message"]:
            return Diff("throw", "error message", case["throw"]["message"], got["throw"]["message"])
    else:
        if "throw" in got:
            return Diff("return", "port threw", case.get("ok"), "%s: %s" % (
                got["throw"]["class"], got["throw"]["message"][:80]))
        d = first_diff(case.get("ok"), got.get("ok"), "$", lang, tol, key_order)
        if d:
            return d
    if first_diff(case.get("args_after"), got.get("args_after"), "arguments after the call", lang, tol) is not None:
        return first_diff(case.get("args_after"), got.get("args_after"), "arguments after the call", lang, tol)
    if case.get("stdout", "") != got.get("stdout", ""):
        return Diff("stdout", "text", case.get("stdout", ""), got.get("stdout", ""))
    return None


def comp(cfg):
    """The saved comparison settings, with the legacy top-level float_tolerance as the fallback."""
    c = cfg.get("comparison") or {}
    return {"float_tolerance": c.get("float_tolerance", cfg.get("float_tolerance", 0.0)),
            "messages": c.get("messages", False), "key_order": c.get("key_order", True)}


def comparison_line(tol, messages, key_order, loosened=()):
    """One line naming the rules this verdict was reached under; anything loosened is named."""
    parts = ["floats exact" if not tol else "floats within rel %g" % tol,
             "error messages too" if messages else "error classes only",
             "key order strict" if key_order else "key order ignored"]
    line = "comparison: " + "; ".join(parts)
    if loosened:
        line += "  (loosened by %s)" % ", ".join(loosened)
    return line


def effective(cfg, messages=False, key_order=True):
    """Resolve the saved settings against the CLI flags: a flag may only loosen (key order) or
    tighten (messages), and loosening is reported so it reaches the verdict."""
    saved = comp(cfg)
    eff_messages = saved["messages"] or messages
    eff_key_order = saved["key_order"] and key_order
    loosened = ["--ignore-key-order"] if saved["key_order"] and not key_order else []
    return saved["float_tolerance"], eff_messages, eff_key_order, loosened


def group_id(fn, d):
    key = "%s|%s|%s" % (fn, d.kind, re.sub(r"\[\d+\]", "[]", d.path))
    return hashlib.sha1(key.encode()).hexdigest()[:6]


def read_known(crate):
    p = os.path.join(crate, "known-failures.txt")
    if not os.path.isfile(p):
        return set()
    return {int(x.split("#")[0].strip()) for x in open(p) if x.split("#")[0].strip().isdigit()}


def diff_cases(crate, cfg, cases, engine="julia", messages=False, key_order=True, known=None):
    got = cr.run_port(crate, cases, engine)
    stderr = got.pop("_stderr", "")
    known = known or set()
    bad, ok, known_failing = [], 0, []
    for c in cases:
        d = compare(c, got.get(c["id"]), cfg, messages, key_order)
        if d is None:
            ok += 1
            continue
        row = {"id": c["id"], "fn": c["fn"], "args": c["args"], "from": c.get("from", ""),
               "group": group_id(c["fn"], d), **d.as_dict()}
        (known_failing if c["id"] in known else bad).append(row)
    passing_known = sorted(known & {c["id"] for c in cases} - {r["id"] for r in known_failing})
    return {"engine": engine, "total": len(cases), "matched": ok, "mismatches": bad,
            "known_failures": known_failing, "known_now_passing": passing_known, "stderr": stderr[-1500:]}


def report(res, write=print, limit=20):
    write("[%s] %d recorded cases: %d match, %d differ, %d known failures" % (
        res["engine"], res["total"], res["matched"], len(res["mismatches"]), len(res["known_failures"])))
    groups = {}
    for m in res["mismatches"]:
        groups.setdefault(m["group"], []).append(m)
    for gid, ms in sorted(groups.items(), key=lambda kv: -len(kv[1])):
        m = ms[0]
        write("  %s  %d case(s)  %s: %s at %s: recorded %s, port %s" % (
            gid, len(ms), m["fn"], m["kind"], m["path"], m["recorded"], m["port"]))
    for m in res["mismatches"][:limit]:
        write("  case %d (%s) %s(%s)" % (m["id"], m["from"], m["fn"], dumps(m["args"])[:100]))
    for n in res["known_now_passing"]:
        write("  case %d is in known-failures.txt but now passes" % n)


def run(crate, engines=("julia",), messages=False, key_order=True, write=print):
    cfg = cr.load_config(crate)
    cases = cr.read_jsonl(os.path.join(crate, "cases.jsonl"))
    if not cases:
        raise SystemExit("no recording: run `just-code-better record %s` first" % crate)
    known = read_known(crate)
    tol, messages, key_order, loosened = effective(cfg, messages, key_order)
    write(comparison_line(tol, messages, key_order, loosened))
    out = []
    for e in engines:
        res = diff_cases(crate, cfg, cases, e, messages, key_order, known)
        report(res, write)
        out.append(res)
    json.dump(out, open(os.path.join(cr.state_dir(crate), "last-diff.json"), "w"), indent=1)
    return out
