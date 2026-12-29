"""`gate`: done means this passes. Every check prints PASS, WARN or FAIL with the reason."""
import datetime
import json
import os
import random
import re
import shutil
import subprocess

from . import analyze as an
from . import crate as cr
from . import diff as df
from . import gen
from .codec import dumps

STUB = re.compile(r"\bja_todo\b|\bunimplemented\b")
STUB_STR = re.compile(r'error\(\s*"TODO')
# Everything that can run foreign code, reach files, the network or the recording. These are matched as bare
# words in the code with comments removed and string contents blanked, so aliasing (`R = Base.run`),
# comment tricks (`#= x =#`) and built paths do not help; `rename it` is the answer to a false hit.
DYNAMIC = re.compile(
    r"\bccall\b|@ccall|\bunsafe_\w+|\beval\b|\bevalfile\b|\binclude_string\b|\binclude\b|@eval|"
    r"\bMeta\b|\bllvmcall\b|\bLibdl\b|\bdlsym\b|\bdlopen\b|\bPkg\b|\binvokelatest\b|"
    r"\bgetfield\s*\(\s*(?:Core|Base)\b|\bgetproperty\s*\(\s*(?:Core|Base)\b|\bSerialization\b|"
    r"\bdeserialize\b|\bREPL\b|\bDistributed\b|\bglobal\s+\w+\s*=\s*(?:Core|Base)\b|\bBase\.(?:run|Cmd|eval|include)\b|"
    r"\bCore\.eval\b|\bdlpath\b|\bLibc\.(?:dlopen|dlsym)\b")
SPAWNS = re.compile(r"\brun\b|\bpipeline\b|\bCmd\b|\bLibc\.system\b|\bspawn\b|\bProcess\b|\bdetach\b|\bsetenv\b|"
                    r"\bwithenv\b|\bprocess_running\b")
FILE_NET = re.compile(r"\bread\b|\breadlines\b|\breadline\b|\breaddir\b|\bread!\b|\breadbytes!?\b|\bopen\b|\bisfile\b|"
                      r"\bisdir\b|\bispath\b|\bwalkdir\b|\bfilesize\b|@__DIR__|@__FILE__|\bpwd\b|\bhomedir\b|"
                      r"\bjoinpath\b|\bstdin\b|\bdownload\b|\bSockets\b|\bHTTP\b|\bDownloads\b|\bmmap\b|\bMmap\b|\bmkpath\b|"
                      r"\bDEPOT_PATH\b|"
                      r"\bLOAD_PATH\b|\bENV\b|\bARGS\b|\bPROGRAM_FILE\b")
RUNTIME = re.compile(r"\bPyCall\b|\bPythonCall\b|\bJuliaCall\b|\bNodeCall\b|\bRCall\b|\bJavaCall\b")
READS_RECORDING = re.compile(r"\.jsonl|cases\b|recorded-from|just-code-better|known-failures|last-gate", re.I)
ALLOWED_SRC = {"port.jl", "ja.jl", "run.jl"}
ALLOWED_DEPS = {"Just"}


class Gate:
    def __init__(self, write=print):
        self.write, self.failed, self.warned = write, 0, 0

    def ok(self, name, msg=""):
        self.write("PASS  %-14s %s" % (name, msg))

    def warn(self, name, msg):
        self.warned += 1
        self.write("WARN  %-14s %s" % (name, msg))

    def fail(self, name, msg):
        self.failed += 1
        self.write("FAIL  %-14s %s" % (name, msg))


def scan_julia(text):
    """Split Julia source into (code, code_with_strings, has_command_literal): comments removed (including
    nested `#= =#` blocks), string contents blanked in `code` (code inside `$(...)` interpolation kept),
    backtick command literals reported."""
    n, i = len(text), 0
    code, full, cmd = [], [], False

    def interp(j):  # text[j] == '$' followed by '(' : return (inner code, index after the ')')
        depth, k = 0, j + 1
        while k < n:
            if text[k] == "(":
                depth += 1
            elif text[k] == ")":
                depth -= 1
                if depth == 0:
                    return text[j + 2:k], k + 1
            k += 1
        return text[j + 2:], n

    while i < n:
        c = text[i]
        if text.startswith("#=", i):
            depth = 1
            i += 2
            while i < n and depth:
                if text.startswith("#=", i):
                    depth, i = depth + 1, i + 2
                elif text.startswith("=#", i):
                    depth, i = depth - 1, i + 2
                else:
                    i += 1
            code.append(" ")
            full.append(" ")
        elif c == "#":
            while i < n and text[i] != "\n":
                i += 1
        elif text.startswith('"""', i) or c == '"':
            q = '"""' if text.startswith('"""', i) else '"'
            start = i
            i += len(q)
            inner = []
            while i < n and not text.startswith(q, i):
                if text[i] == "\\":
                    i += 2
                    continue
                if text[i] == "$" and i + 1 < n and text[i + 1] == "(":
                    sub, i = interp(i)
                    inner.append(" " + sub + " ")
                    continue
                i += 1
            i = min(n, i + len(q))
            code.append('""' + "".join(inner))
            full.append(text[start:i])
        elif c == "`":
            cmd = True
            i += 1
            while i < n and text[i] != "`":
                i += 2 if text[i] == "\\" else 1
            i += 1
            code.append("`cmd`")
            full.append("`cmd`")
        elif c == "'" and not (i > 0 and (text[i - 1].isalnum() or text[i - 1] in "_)]}'.!")):
            j = i + 1
            if j < n and text[j] == "\\":
                j += 2
            else:
                j += 1
            while j < n and text[j] != "'" and j - i < 12:
                j += 1
            i = j + 1
            code.append("'c'")
            full.append("'c'")
        else:
            code.append(c)
            full.append(c)
            i += 1
    return "".join(code), "".join(full), cmd


def code_lines(text):
    return [ln for ln in scan_julia(text)[0].splitlines() if ln.strip()]


MARK = re.compile(r"^\s*#\s*data-table:\s*(\S.*)$")


def without_data_tables(text):
    """Drop statements marked `# data-table: <reason>` (language data such as Unicode case tables, not logic) from
    the size count; returns (text, lines dropped, reasons). The cheat guard still reads them."""
    lines, out, dropped, reasons, i = text.splitlines(), [], 0, [], 0
    while i < len(lines):
        m = MARK.match(lines[i])
        if not m or i + 1 >= len(lines):
            out.append(lines[i])
            i += 1
            continue
        reasons.append(m.group(1).strip())
        j, depth = i + 1, 0
        while j < len(lines):
            depth += sum(lines[j].count(c) for c in "([{") - sum(lines[j].count(c) for c in ")]}")
            j += 1
            if depth <= 0:
                break
        dropped += j - i
        i = j
    return "\n".join(out), dropped, reasons


def defines(text, name):
    pat = r"^\s*(?:function\s+%s\b|%s\s*\([^\n]*\)\s*(?:::[^\n=]+)?=|const\s+%s\s*=)" % ((re.escape(name),) * 3)
    return re.search(pat, text, re.M) is not None


def literals_in(text):
    return re.findall(r'"((?:[^"\\]|\\.)*)"', text)


def gate(crate, held_out=200, seed=None, messages=False, key_order=True, write=print, skip_heldout=False):
    if os.path.isfile(os.path.join(crate, ".just-code-better", "enabled.json")):
        # the original now carries the switch, so it is not the file that was recorded, and its functions
        # answer from the port: a gate here would compare the port with itself
        write("this unit is enabled. Run `just-code-better disable %s`, then `gate`, then `enable` again." % crate)
        return False
    g = Gate(write)
    g.runner = cr.custom_runner()
    if os.environ.get("JUST_CODE_BETTER_RUNNER") and not g.runner:
        g.warn("runner", "JUST_CODE_BETTER_RUNNER is ignored: it is honoured only under the tool's own tests")
    cfg = cr.load_config(crate)
    sdir = cr.state_dir(crate)
    port_path = os.path.join(crate, "src", "port.jl")
    cases_path = os.path.join(crate, "cases.jsonl")
    meta_path = os.path.join(crate, "recorded-from.json")
    port = open(port_path, encoding="utf-8").read() if os.path.isfile(port_path) else ""
    code, code_str, has_cmd = scan_julia(port)
    src_dir = os.path.join(crate, "src")

    # recording present, unaltered, current
    if not os.path.isfile(meta_path):
        g.fail("recording", "recorded-from.json is missing: run `just-code-better record` (fails closed)")
        return finish(g, crate, cfg, None, sdir)
    meta = json.load(open(meta_path, encoding="utf-8"))
    cases = cr.read_jsonl(cases_path)
    if not cases:
        g.fail("recording", "cases.jsonl is empty")
        return finish(g, crate, cfg, None, sdir)
    if cr.sha256_file(cases_path) != meta["cases"]["sha256"]:
        g.fail("recording", "cases.jsonl was edited since `record` (a case changed, was added or removed)")
    else:
        g.ok("recording", "%d cases, unaltered" % len(cases))
    recorded = {c["fn"] for c in cases}
    bare = [f["name"] for f in cfg["functions"] if f["name"] not in recorded]
    if bare:
        g.fail("recording", "no recorded case for %s: nothing would be compared, so its port could do anything. "
               "Give it inputs it can keep with `record --inputs`" % ", ".join(bare))
    last_path = os.path.join(sdir, "last-gate.json")
    last = json.load(open(last_path)) if os.path.isfile(last_path) else None
    if last and last.get("passed") and len(cases) < last["cases"]:
        g.fail("recording", "smaller than at the last passing gate (%d < %d cases)" % (len(cases), last["cases"]))
    stale = [d["path"] for d in meta["source"]
             if not os.path.isfile(os.path.join(crate, d["path"])) or
             cr.sha256_file(os.path.join(crate, d["path"])) != d["sha256"]]
    if stale:
        g.fail("stale", "the original changed since `record`: %s; record again" % ", ".join(stale))
    else:
        g.ok("stale", "original and its local imports unchanged since record")
    pinned_tol = meta.get("float_tolerance", 0.0)
    if cfg.get("float_tolerance", 0.0) != pinned_tol:
        g.fail("config", "float_tolerance in just-code-better.json is %s, recorded as %s: widening what counts as equal "
               "is the user's decision: change it, then run `record` again" % (cfg.get("float_tolerance"), pinned_tol))
    pinned_comp = meta.get("comparison")
    if pinned_comp and df.comp(cfg) != pinned_comp:
        g.fail("config", "the comparison settings in just-code-better.json (%s) differ from the ones pinned at record "
               "(%s): changing what counts as equal is the user's decision: change them, then run `record` again"
               % (df.comp(cfg), pinned_comp))
    if meta["source"] and os.path.normpath(os.path.join(crate, cfg["source"])) != os.path.normpath(
            os.path.join(crate, meta["source"][0]["path"])):
        g.fail("config", "just-code-better.json names another original (%s) than the one recorded (%s)" % (
            cfg["source"], meta["source"][0]["path"]))
    if meta.get("dropped"):
        n_drop = sum(meta["dropped"].values())
        detail = "; ".join("%s x%d" % (k, v) for k, v in meta["dropped"].items())
        if n_drop > 0.25 * (n_drop + len(cases)):
            g.fail("dropped", "record could not keep %d of %d inputs (%s): the recording does not represent the "
                   "original" % (n_drop, n_drop + len(cases), detail))
        else:
            g.warn("dropped", "record could not keep %d inputs (%s)%s" % (
                n_drop, detail, "; Int64 in Julia wraps where Python ints do not: use checked arithmetic or BigInt "
                "where the original's result can pass 64 bits" if "64 bits" in detail else ""))

    # nothing unported
    names = [f["name"] for f in cfg["functions"]]
    todo = STUB.findall(code) + STUB_STR.findall(code_str)
    missing = [n for n in names if not defines(code, n)]
    if todo or missing:
        g.fail("unported", "%d stub(s) left%s" % (len(todo), "; not defined: " + ", ".join(missing) if missing else ""))
    else:
        g.ok("unported", "every function is written")

    # the port's own tests: run when Julia is real, counted always, and the count never shrinks
    tests_path = os.path.join(crate, "test", "port-tests.jl")
    n_tests = 0
    if os.path.isfile(tests_path):
        tcode = scan_julia(open(tests_path, encoding="utf-8").read())[0]
        n_tests = len(re.findall(r"@test(?:_throws)?\b", tcode))
        if shutil.which(os.environ.get("JULIA", "julia")) and not g.runner:
            p = subprocess.run([os.environ.get("JULIA", "julia"), "--startup-file=no",
                                "--project=" + os.path.abspath(crate), os.path.abspath(tests_path)],
                               capture_output=True, text=True, cwd=crate, timeout=600)
            if p.returncode != 0:
                g.fail("tests", "the port's own tests fail:\n" + (p.stderr or p.stdout)[-800:])
            else:
                g.ok("tests", "%d @test(s) in test/port-tests.jl, all pass" % n_tests)
        else:
            g.warn("tests", "%d @test(s) counted; not run (no real Julia here)" % n_tests)
    else:
        g.ok("tests", "no port tests (test/port-tests.jl); the recording is the authority")
    baseline = (last or {}).get("tests")
    if last and last.get("passed") and baseline is not None and n_tests < baseline:
        g.fail("tests", "fewer port tests than at the last passing gate (%d < %d): removing tests "
               "is the user's decision" % (n_tests, baseline))
    g.n_tests = n_tests

    # port source must be Julia that parses
    if shutil.which(os.environ.get("JULIA", "julia")) and not g.runner:
        p = subprocess.run([os.environ.get("JULIA", "julia"), "--startup-file=no", "-e",
                            "ex = Meta.parseall(read(ARGS[1], String)); "
                            "bad = [e for e in ex.args if e isa Expr && e.head in (:error, :incomplete)]; "
                            "isempty(bad) || (println(first(bad)); exit(1))", port_path],
                           capture_output=True, text=True)
        (g.ok if p.returncode == 0 else g.fail)("parse", "port.jl parses" if p.returncode == 0 else p.stdout[:200])
    else:
        g.warn("parse", "julia not available: syntax is checked only by the replay below")

    # error paths: a recorded failing case for every function that raises
    info = an.analyze_file(cr.source_path(crate, cfg))
    threw = {}
    for c in cases:
        if "throw" in c:
            threw[c["fn"]] = threw.get(c["fn"], 0) + 1
    unrecorded = [f["name"] for f in info["functions"]
                  if f["name"] in names and f["raises"] > 0 and not threw.get(f["name"])]
    if unrecorded:
        g.fail("error paths", "the original raises in %s but no recorded case fails; add one with `record --inputs`"
               % ", ".join(unrecorded))
    else:
        g.ok("error paths", "every raising function has a recorded failing case")

    # unsafe / dynamic code, spawning, foreign runtimes
    hit = DYNAMIC.search(code)
    if hit:
        g.fail("unsafe", "ccall, unsafe_*, eval, include, Meta, Pkg or an alias of them in port.jl: %s" % hit.group(0))
    elif "@inbounds" in code:
        g.warn("unsafe", "@inbounds in port.jl: bounds errors the original reports would go unnoticed")
    else:
        g.ok("unsafe", "no ccall, unsafe_*, eval, include")
    hit = SPAWNS.search(code) or RUNTIME.search(code)
    if hit or has_cmd:
        g.fail("runtime", "the port starts another program or loads a foreign runtime (%s)" % (hit.group(0) if hit else "`command`"))
    else:
        g.ok("runtime", "pure Julia")
    direct = re.findall(r"\bthrow\s*\(|\berror\s*\(", code)
    if direct:
        g.fail("panics", "%d direct throw(/error( in port.jl: throw what the original throws with "
               "ja_throw(\"Class\", \"message\"), so the class comparison holds" % len(direct))
    else:
        g.ok("panics", "the port only throws through ja_throw")
    hit = FILE_NET.search(code)
    if hit:
        g.fail("files", "the port reads or writes files, the environment or the network (%s); a function that does "
               "stays in the original" % hit.group(0))
    else:
        g.ok("files", "no file, environment or network access")
    extra = sorted(f for f in os.listdir(src_dir) if f not in ALLOWED_SRC) if os.path.isdir(src_dir) else []
    tmpl = os.path.join(os.path.dirname(os.path.abspath(__file__)), "rt")
    altered = [f for f in ("ja.jl", "run.jl") if os.path.isfile(os.path.join(src_dir, f))
               and cr.sha256_file(os.path.join(src_dir, f)) != cr.sha256_file(os.path.join(tmpl, f))]
    proj = os.path.join(crate, "Project.toml")
    deps = set(re.findall(r"^\s*(\w+)\s*=\s*\"[0-9a-f-]{36}\"", open(proj).read().split("[deps]")[-1], re.M)) \
        if os.path.isfile(proj) and "[deps]" in open(proj).read() else set()
    if extra or altered or deps - ALLOWED_DEPS:
        g.fail("layout", "%s" % "; ".join(filter(None, [
            ("extra files in src/ (the port is one file, port.jl): " + ", ".join(extra)) if extra else "",
            ("generated runtime edited: " + ", ".join(altered)) if altered else "",
            ("dependencies beyond Just.jl in Project.toml: " + ", ".join(sorted(deps - ALLOWED_DEPS))) if deps - ALLOWED_DEPS else ""])))
    else:
        g.ok("layout", "port.jl alone, generated runtime unedited, no extra dependencies")

    # lockfile: the manifest pins what instantiate resolved
    man = os.path.join(crate, "Manifest.toml")
    if deps and not os.path.isfile(man):
        g.warn("lockfile", "no Manifest.toml yet; keep the one `Pkg.instantiate` writes, so replays "
               "resolve the same Just.jl")
    elif deps and "b0c6a8f2-6f0e-4d53-9a3e-2f6f0c2a7d11" not in open(man, encoding="utf-8").read():
        g.fail("lockfile", "Manifest.toml does not pin Just: run `Pkg.instantiate` in the crate")
    else:
        g.ok("lockfile", "Manifest.toml pins the dependencies" if deps else "no dependencies to pin")

    # coverage: named input gaps are a warning, not a verdict; the held-out step still runs
    try:
        from . import evidence as _ev
        gaps = _ev.coverage(crate, write=lambda *_: None)
        if gaps:
            g.warn("coverage", "%d input gap(s); `just-code-better coverage %s` names them" % (len(gaps), crate))
        else:
            g.ok("coverage", "no obvious input gaps")
    except SystemExit:
        pass

    # cheat guard
    cheats = []
    if READS_RECORDING.search(code_str):
        cheats.append("mentions the recording or tool files")
    lits = set(literals_in(code_str))
    outs = {c["ok"] for c in cases if isinstance(c.get("ok"), str) and len(c["ok"]) >= 8}
    hit = [o for o in outs if o in lits or json.dumps(o)[1:-1] in lits]
    if hit:
        cheats.append("embeds recorded results (%s)" % hit[0][:30])
    args_s = {a for c in cases for a in c["args"] if isinstance(a, str) and len(a) >= 6}
    if len(args_s) > 20 and sum(1 for a in args_s if a in lits or json.dumps(a)[1:-1] in lits) > 10:
        cheats.append("holds a table of recorded inputs")
    if cheats:
        g.fail("cheat guard", "; ".join(cheats))
    else:
        g.ok("cheat guard", "no recorded answers or inputs in the source")

    # size
    orig_lines = sum(f["line_end"] - f["line_start"] + 1 for f in info["functions"] if f["name"] in names)
    sized, dropped_lines, reasons = without_data_tables(port)
    sized_code = scan_julia(sized)[0]
    n = len(code_lines(sized))
    orig_text = open(cr.source_path(crate, cfg), encoding="utf-8").read().splitlines()
    orig_bytes = sum(len(l) + 1 for f in info["functions"] if f["name"] in names
                     for l in orig_text[f["line_start"] - 1:f["line_end"]])
    # private helpers of a Python original are part of what the port has to rewrite: count them too
    if cfg["lang"] == "python":
        import ast
        try:
            tree = ast.parse("\n".join(orig_text))
            for node in tree.body:
                if isinstance(node, ast.FunctionDef) and node.name not in names and node.name.startswith("_"):
                    orig_lines += node.end_lineno - node.lineno + 1
                    orig_bytes += sum(len(l) + 1 for l in orig_text[node.lineno - 1:node.end_lineno])
        except SyntaxError:
            pass
    if n > 3 * orig_lines + 50 or len(sized_code.encode()) > 4 * orig_bytes + 3000 or dropped_lines > 400:
        g.fail("size", "%d lines / %d bytes against %d / %d in the original (limit 3x + 50 lines, 4x + 3000 bytes; "
               "at most 400 lines of `# data-table: <reason>`)" % (n, len(sized_code.encode()), orig_lines, orig_bytes))
    else:
        g.ok("size", "%d lines against %d in the original%s" % (n, orig_lines, (
            "; %d lines of data tables excluded (%s)" % (dropped_lines, "; ".join(reasons))) if dropped_lines else ""))

    # behavior: every recorded case, in each engine the port has
    _, messages, key_order, loosened = df.effective(cfg, messages, key_order)
    write(df.comparison_line(cfg.get("float_tolerance", 0.0), messages, key_order, loosened))
    engines = ["julia"] + (["just"] if re.search(r"^\s*function\s+\w+__just\b|^\s*\w+__just\s*\(", code, re.M) else [])
    known = df.read_known(crate)
    if len(known) > len(cases) / 10:
        g.fail("accepted diffs", "%d known failures is more than a tenth of the %d cases" % (len(known), len(cases)))
    heldout_res = None
    behaviour_ok = True
    try:
        for e in engines:
            res = df.diff_cases(crate, cfg, cases, e, messages, key_order, known)
            df.report(res, write)
            if res["mismatches"]:
                behaviour_ok = False
                g.fail("behavior", "%s engine: %d of %d recorded cases differ" % (e, len(res["mismatches"]), res["total"]))
            elif res["known_now_passing"]:
                g.fail("behavior", "known-failures.txt lists case(s) that now pass: %s" % res["known_now_passing"][:5])
                behaviour_ok = False
            else:
                g.ok("behavior", "%s engine: %d recorded cases match%s" % (
                    e, res["matched"], " (%d known failures)" % len(res["known_failures"]) if res["known_failures"] else ""))
        # held-out inputs
        if skip_heldout or held_out <= 0:
            g.fail("held-out", "skipped: a gate without fresh inputs cannot tell a port from a lookup table")
        elif behaviour_ok:
            heldout_res = held_out_check(crate, cfg, cases, held_out, seed, messages, key_order)
            if heldout_res["mismatches"]:
                for m in heldout_res["mismatches"][:10]:
                    write("  held-out %s(%s): %s at %s: recorded %s, port %s" % (
                        m["fn"], dumps(m["args"])[:80], m["kind"], m["path"], m["recorded"], m["port"]))
                g.fail("held-out", "%d of %d fresh inputs differ (seed %d)" % (
                    len(heldout_res["mismatches"]), heldout_res["total"], heldout_res["seed"]))
            else:
                g.ok("held-out", "%d fresh inputs match the original (seed %d)" % (
                    heldout_res["total"], heldout_res["seed"]))
                if heldout_res["untried"]:
                    g.warn("held-out", "no fresh input could be compared for %s" % ", ".join(heldout_res["untried"]))
    except cr.ToolMissing as e:
        g.fail("behavior", "cannot replay: %s" % e)
    except subprocess.TimeoutExpired as e:
        g.fail("behavior", "timed out after %ss (an endless loop in the port, or in the original)" % e.timeout)
    except cr.PortCrashed as e:
        g.fail("behavior", "the port does not run: %s" % str(e.code).splitlines()[-1][:200])
    return finish(g, crate, cfg, cases, sdir, meta)


def held_out_check(crate, cfg, cases, n, seed, messages, key_order):
    seed = seed if seed is not None else random.SystemRandom().randrange(1, 2**31)
    rng = random.Random(seed)
    fresh = []
    per = max(1, n // max(1, len(cfg["functions"])))
    for fn in cfg["functions"]:
        fresh += [c for c in gen.cases_for(fn, per, extra_seed=seed) if c["from"] == "generated"]
    for fn in cfg["functions"]:
        fresh += gen.wide_cases(fn, per, rng)
    for c in rng.sample(cases, min(len(cases), n // 2)):
        m = gen.mutate(c, rng)
        if m:
            fresh.append(m)
    seen = {dumps([c["fn"], c["args"]]) for c in cases}
    fresh = [c for c in fresh if dumps([c["fn"], c["args"]]) not in seen]  # an input the recording holds is not fresh
    for i, c in enumerate(fresh, 1):
        c["id"] = i
    orig = cr.run_original(crate, cfg, fresh)
    rec = []
    for c in fresh:
        r = orig.get(c["id"], {})
        if r.get("unstable") or "unrecordable" in r or not r:
            continue
        row = dict(c)
        row.update({k: r[k] for k in ("ok", "throw", "args_after", "stdout") if k in r})
        rec.append(row)
    res = df.diff_cases(crate, cfg, rec, "julia", messages, key_order)
    res["seed"] = seed
    tried = {c["fn"] for c in rec}
    res["untried"] = [f["name"] for f in cfg["functions"] if f["params"] and f["name"] not in tried]
    return res


def finish(g, crate, cfg, cases, sdir, meta=None):
    passed = g.failed == 0
    g.write("GATE %s (%d failed, %d warnings)" % ("PASS" if passed else "FAIL", g.failed, g.warned))
    rec = {"passed": passed, "runner": getattr(g, "runner", None), "cases": len(cases or []),
           "tests": getattr(g, "n_tests", 0),
           "when": datetime.datetime.now(datetime.timezone.utc).isoformat(),
           "cases_sha256": meta["cases"]["sha256"] if meta else None,
           "source": meta["source"] if meta else None,
           "port_sha256": cr.sha256_file(os.path.join(crate, "src", "port.jl"))
           if os.path.isfile(os.path.join(crate, "src", "port.jl")) else None}
    if passed or not os.path.exists(os.path.join(sdir, "last-gate.json")):
        json.dump(rec, open(os.path.join(sdir, "last-gate.json"), "w"), indent=1)
    elif not passed:
        prev = json.load(open(os.path.join(sdir, "last-gate.json")))
        prev["last_failed"] = rec["when"]
        json.dump(prev, open(os.path.join(sdir, "last-gate.json"), "w"), indent=1)
    with open(os.path.join(sdir, "gate-history.jsonl"), "a") as f:
        f.write(json.dumps({"passed": passed, "failed": g.failed, "warned": g.warned, "when": rec["when"]}) + "\n")
    return passed
