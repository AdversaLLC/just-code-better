"""Whole-app mode: record what the original CLI does, replay any build against it, byte for byte
under saved normalizers. Language-agnostic: the original and the build are just commands, so a Rust
original and a Julia build both work.

Layout under <repo>/julia/app-cases/:
  settings.json         command, timeout, stderr policy, normalizers, fresh paths, source hashes
  cases/<name>.json     argv, stdin, env, files planted, exit, stdout, stderr, files written/removed
"""
import json
import os
import re
import shutil
import subprocess
import tempfile

from . import crate as cr

TRAPS = [
    {"name": "no-args", "args": []},
    {"name": "help", "args": ["--help"]},
    {"name": "unknown-flag", "args": ["--just-code-better-no-such-flag"]},
    {"name": "empty-stdin", "args": [], "stdin": ""},
]
NORMALIZERS = {
    "timestamps": r"\d{4}-\d{2}-\d{2}[T ]\d{2}:\d{2}:\d{2}(?:\.\d+)?(?:Z|[+-]\d{2}:?\d{2})?|\b1[5-9]\d{8}(?:\.\d+)?\b",
    "uuids": r"\b[0-9a-fA-F]{8}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{12}\b",
}


NAME = re.compile(r"[A-Za-z0-9][A-Za-z0-9._-]{0,99}")


def check_name(name):
    """A case's name becomes a file name under app-cases/cases, and nothing else."""
    if not isinstance(name, str) or not NAME.fullmatch(name):
        raise SystemExit("app case name %r: use letters, digits, '.', '_' and '-' only (it becomes a file name)" % (name,))
    return name


def inside(root, rel, what):
    """`rel` as a path under `root`. A case may plant, remove and copy files only inside the folder it runs
    in: an absolute path or one that climbs out with `..` or through a link is refused, not followed."""
    if not isinstance(rel, str) or not rel or os.path.isabs(rel):
        raise SystemExit("%s %r: give a path relative to the case's folder" % (what, rel))
    base = os.path.realpath(root)
    p = os.path.realpath(os.path.join(base, rel))
    if not p.startswith(base + os.sep):
        raise SystemExit("%s %r leaves the case's folder: refused" % (what, rel))
    return p


def cases_dir(repo):
    return os.path.join(repo, "julia", "app-cases")


def load_settings(repo):
    p = os.path.join(cases_dir(repo), "settings.json")
    if not os.path.isfile(p):
        raise SystemExit("no app recording under %s: run `just-code-better app record %s -- CMD` first"
                         % (cases_dir(repo), repo))
    return json.load(open(p, encoding="utf-8"))


def normalize(text, rules):
    for rule in rules:
        if "=" in rule and rule.split("=")[0] not in NORMALIZERS:
            name, pat = rule.split("=", 1)
            text = re.sub(pat, "<%s>" % name, text)
        elif rule in ("key-order", "json"):
            continue  # applied by the JSON-aware comparison below
        else:
            text = re.sub(NORMALIZERS[rule], "<%s>" % rule, text)
    return text


def texts_match(a, b, rules):
    if normalize(a, rules) == normalize(b, rules):
        return True
    if "key-order" in rules or "json" in rules:
        try:
            return json.loads(a) == json.loads(b)
        except (ValueError, TypeError):
            return False
    return False


def snapshot(root):
    out = {}
    for base, _dirs, files in os.walk(root):
        for f in files:
            p = os.path.join(base, f)
            out[os.path.relpath(p, root)] = cr.sha256_file(p)
    return out


def run_case(cmd, case, repo, settings, keep_output=True):
    """One case in a fresh working directory; returns the observed record."""
    with tempfile.TemporaryDirectory() as work:
        for rel in settings.get("fresh", []):
            src = inside(repo, rel, "fresh path")
            dst = inside(work, rel, "fresh path")
            if os.path.isdir(src):
                shutil.copytree(src, dst)
            elif os.path.isfile(src):
                os.makedirs(os.path.dirname(dst) or work, exist_ok=True)
                shutil.copy(src, dst)
        for rel, text in (case.get("files") or {}).items():
            p = inside(work, rel, "file to plant")
            os.makedirs(os.path.dirname(p) or work, exist_ok=True)
            open(p, "w", encoding="utf-8").write(text)
        for rel in case.get("remove") or []:
            p = inside(work, rel, "file to remove")
            if os.path.isfile(p):
                os.remove(p)
        before = snapshot(work)
        env = dict(os.environ, TZ="UTC")
        env.update(case.get("env") or {})
        try:
            p = subprocess.run(cmd + case.get("args", []), input=case.get("stdin"),
                               capture_output=True, text=True, cwd=work,
                               timeout=settings.get("timeout", 30), env=env)
            exit_code, stdout, stderr = p.returncode, p.stdout, p.stderr
        except subprocess.TimeoutExpired:
            exit_code, stdout, stderr = "timeout", "", ""
        after = snapshot(work)
        written = {}
        for rel, sha in after.items():
            if before.get(rel) != sha:
                fp = os.path.join(work, rel)
                try:
                    written[rel] = open(fp, encoding="utf-8").read() if keep_output else sha
                except (UnicodeDecodeError, OSError):
                    written[rel] = "sha256:" + sha
        removed = sorted(set(before) - set(after))
    return {"exit": exit_code, "stdout": stdout, "stderr": stderr, "written": written, "removed": removed}


def record(repo, cmd, inputs=None, fresh=(), normalize_rules=(), stderr_policy="exact",
           timeout=30, write=print):
    repo = os.path.abspath(repo)
    cases = [dict(t) for t in TRAPS]
    if inputs:
        for n, line in enumerate(open(inputs, encoding="utf-8"), 1):
            if line.strip():
                c = json.loads(line)
                c.setdefault("name", "input-%d" % n)
                c.setdefault("args", [])
                cases.append(c)
    for c in cases:
        check_name(c["name"])
    settings = {"cmd": cmd, "timeout": timeout, "stderr": stderr_policy,
                "normalize": list(normalize_rules), "fresh": list(fresh),
                "recorded_with": "just-code-better"}
    d = cases_dir(repo)
    os.makedirs(os.path.join(d, "cases"), exist_ok=True)
    kept, dropped = 0, 0
    for c in cases:
        a = run_case(cmd, c, repo, settings)
        b = run_case(cmd, c, repo, settings)
        rules = settings["normalize"]
        stable = (a["exit"] == b["exit"] and texts_match(a["stdout"], b["stdout"], rules)
                  and texts_match(a["stderr"], b["stderr"], rules)
                  and list(a["written"]) == list(b["written"]) and a["removed"] == b["removed"]
                  and all(texts_match(a["written"][k], b["written"][k], rules) for k in a["written"]))
        if not stable or a["exit"] == "timeout":
            dropped += 1
            write("  dropped %-18s (%s)" % (c["name"], "timed out" if a["exit"] == "timeout"
                                            else "differs between two runs"))
            continue
        row = {k: c[k] for k in ("name", "args", "stdin", "env", "files", "remove") if k in c}
        row.update(a)
        json.dump(row, open(os.path.join(d, "cases", c["name"] + ".json"), "w", encoding="utf-8"),
                  indent=1, ensure_ascii=False)
        kept += 1
    settings["source_tree"] = None  # pinned by `app drift --pin` or on the first drift run
    json.dump(settings, open(os.path.join(d, "settings.json"), "w", encoding="utf-8"), indent=1)
    write("recorded %d app case(s) into %s (%d dropped); every case ran twice" % (kept, d, dropped))
    if kept == 0:
        raise SystemExit("nothing recorded: give cases with --inputs")


def read_cases(repo):
    d = os.path.join(cases_dir(repo), "cases")
    return [json.load(open(os.path.join(d, f), encoding="utf-8")) for f in sorted(os.listdir(d))
            if f.endswith(".json")]


def replay(repo, build_cmd, write=print, report_name="replay-report.md"):
    repo = os.path.abspath(repo)
    settings = load_settings(repo)
    rules = settings["normalize"]
    cases = read_cases(repo)
    failures = []
    for c in cases:
        got = run_case(build_cmd, c, repo, settings)
        diffs = []
        if got["exit"] != c["exit"]:
            diffs.append("exit: recorded %s, build %s" % (c["exit"], got["exit"]))
        if not texts_match(got["stdout"], c["stdout"], rules):
            diffs.append("stdout differs")
        if settings.get("stderr") == "status-only":
            if bool(c["stderr"]) != bool(got["stderr"]):
                diffs.append("stderr: recorded %s error text, build %s" % (
                    "some" if c["stderr"] else "no", "some" if got["stderr"] else "none"))
        elif not texts_match(got["stderr"], c["stderr"], rules):
            diffs.append("stderr differs")
        if sorted(got["written"]) != sorted(c["written"]):
            diffs.append("files written: recorded %s, build %s" % (sorted(c["written"]), sorted(got["written"])))
        else:
            for k in c["written"]:
                if not texts_match(str(got["written"][k]), str(c["written"][k]), rules):
                    diffs.append("written file %s differs" % k)
        if got["removed"] != c["removed"]:
            diffs.append("files removed: recorded %s, build %s" % (c["removed"], got["removed"]))
        if diffs:
            failures.append((c, got, diffs))
    write("%d/%d app case(s) passed" % (len(cases) - len(failures), len(cases)))
    lines = ["# app replay: %d/%d passed\n" % (len(cases) - len(failures), len(cases)),
             "build: `%s`\n" % " ".join(build_cmd)]
    for c, got, diffs in failures:
        write("  FAIL %-18s %s" % (c["name"], "; ".join(diffs)))
        lines += ["## %s\n" % c["name"], "args: `%s`\n" % c["args"]] + ["- %s" % d for d in diffs]
        lines += ["", "recorded stdout:", "```", c["stdout"][-1000:], "```",
                  "build stdout:", "```", got["stdout"][-1000:], "```", ""]
    open(os.path.join(cases_dir(repo), report_name), "w", encoding="utf-8").write("\n".join(lines))
    return not failures


def inspect(repo, write=print):
    settings = load_settings(repo)
    cases = read_cases(repo)
    write("command: %s   timeout: %ss   stderr: %s   normalizers: %s" % (
        " ".join(settings["cmd"]), settings.get("timeout"), settings.get("stderr"),
        ", ".join(settings["normalize"]) or "none"))
    for c in cases:
        write("  %-20s args=%s exit=%s stdout=%db stderr=%db written=%d removed=%d" % (
            c["name"], c["args"], c["exit"], len(c["stdout"]), len(c["stderr"]),
            len(c["written"]), len(c["removed"])))
    write("%d case(s) under %s" % (len(cases), cases_dir(repo)))


def drift(repo, write=print):
    """Replay the ORIGINAL against the recording: a case it no longer matches changed upstream.
    Writes drift-report.md; exits non-zero on any change."""
    settings = load_settings(repo)
    ok = replay(repo, settings["cmd"], write=write, report_name="drift-report.md")
    if ok:
        write("no drift: the original still matches every recorded app case")
    else:
        write("DRIFT: the original moved past the recording (see %s); record again or update the build"
              % os.path.join(cases_dir(repo), "drift-report.md"))
    return ok
