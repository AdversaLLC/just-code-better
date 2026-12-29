"""`result`, `package`, `new` and `spec`: store and query a unit's delivery result; lay out an
installable package and CI (never publishes); scaffold a NEW Julia app from a spec whose approved
cases fail until the app is written."""
import datetime
import json
import os
import uuid
import zipapp

from . import crate as cr

CACHE = os.path.join(os.path.expanduser("~"), ".cache", "just-code-better", "results")


def result_store(crate, write=print):
    cfg = cr.load_config(crate)
    sdir = os.path.join(crate, ".just-code-better")
    last_p = os.path.join(sdir, "last-gate.json")
    if not os.path.isfile(last_p):
        raise SystemExit("no gate has run; a delivery result records a verdict")
    last = json.load(open(last_p))
    rid = uuid.uuid4().hex[:12]
    os.makedirs(CACHE, exist_ok=True)
    row = {"delivery": {"result_id": rid, "unit": cfg["unit"], "lang": cfg["lang"],
                        "when": datetime.datetime.now(datetime.timezone.utc).isoformat()},
           "gate": last}
    json.dump(row, open(os.path.join(CACHE, rid + ".json"), "w"), indent=1)
    write(json.dumps({"delivery": {"result_id": rid}}))
    return rid


def result_query(rid, pointer=None, write=print):
    p = os.path.join(CACHE, rid + ".json")
    if not os.path.isfile(p):
        raise SystemExit("no stored result %s" % rid)
    doc = json.load(open(p))
    if pointer:
        for part in pointer.strip("/").split("/"):
            if isinstance(doc, list):
                doc = doc[int(part)]
            else:
                if part not in doc:
                    raise SystemExit("pointer %s: no %r" % (pointer, part))
                doc = doc[part]
    write(json.dumps(doc, indent=1))
    return doc


INSTALL_SH = '''#!/bin/sh
# just-code-better installer. Target platform: OpenAnolis 23 (any Linux with python3 >= 3.9 works).
set -e
if [ -r /etc/os-release ]; then
    . /etc/os-release
    case "$ID $VERSION_ID" in
        "openanolis 23"*) echo "OpenAnolis 23: the supported target" ;;
        *) echo "note: built and checked for OpenAnolis 23; found $PRETTY_NAME (should still work)" ;;
    esac
fi
command -v python3 >/dev/null || { echo "python3 is required"; exit 1; }
command -v julia >/dev/null || echo "julia not found: install Julia 1.10+ before running ports (\\`just-code-better doctor\\`)"
DEST="${1:-/usr/local/bin}"
cp "$(dirname "$0")/just-code-better.pyz" "$DEST/just-code-better"
chmod +x "$DEST/just-code-better"
echo "installed $DEST/just-code-better"
"$DEST/just-code-better" doctor || true
'''

CI_YML = '''name: just-code-better
on: [push, pull_request]
permissions:
  contents: read
jobs:
  gate:
    runs-on: ubuntu-latest
    steps:
      - uses: actions/checkout@11d5960a326750d5838078e36cf38b85af677262 # v4
      - uses: julia-actions/setup-julia@4c0cb0fce8556fdb04a90347310e5db8b1f98fb9 # v2
        with:
          version: '1.13'
      - run: just-code-better selftest
      # gate every crate under julia/
      - run: |
          for c in julia/*-jl; do
            [ -f "$c/just-code-better.json" ] && just-code-better gate "$c"
          done
'''


def package(out_dir="dist", write=print):
    """Lay out an installable package and a CI workflow; never publishes. The zipapp runs anywhere
    with python3; install.sh checks for the OpenAnolis 23 target."""
    here = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))  # just-code-better/
    os.makedirs(out_dir, exist_ok=True)
    pyz = os.path.join(out_dir, "just-code-better.pyz")
    import shutil
    import tempfile
    with tempfile.TemporaryDirectory() as t:
        pkg = os.path.join(t, "app")
        shutil.copytree(os.path.join(here, "just_code_better"), os.path.join(pkg, "just_code_better"))
        shutil.copytree(os.path.join(here, "skills"), os.path.join(pkg, "skills"))
        open(os.path.join(pkg, "__main__.py"), "w").write(
            "from just_code_better.cli import main\nmain()\n")
        zipapp.create_archive(pkg, pyz, interpreter="/usr/bin/env python3")
    open(os.path.join(out_dir, "install.sh"), "w").write(INSTALL_SH)
    os.chmod(os.path.join(out_dir, "install.sh"), 0o755)
    os.makedirs(os.path.join(out_dir, "ci"), exist_ok=True)
    open(os.path.join(out_dir, "ci", "just-code-better.yml"), "w").write(CI_YML)
    write("laid out %s: just-code-better.pyz (python3 zipapp), install.sh (OpenAnolis 23 check), "
          "ci/just-code-better.yml. Nothing was published." % out_dir)
    return pyz


SPEC_MD = """# %(name)s: the spec

What the app must do, one behavior per line. The cases in spec-cases.jsonl are the contract:
approve them (edit freely), then `just-code-better spec check %(name)s` says whether the app is done.

- [ ] describe the first behavior here
"""

NEW_MAIN = '''# %(name)s: a new Julia app. `just-code-better spec check %(name)s` replays the approved
# spec cases against it; `main` fails them until the app is written.
function main()
    println(stderr, "unimplemented: write main() in app/main.jl")
    exit(2)
end

main()
'''


def new_app(name, write=print):
    """Scaffold a NEW app: a spec with failing cases and a Julia skeleton that fails them."""
    if os.path.exists(name):
        raise SystemExit("%s exists" % name)
    os.makedirs(os.path.join(name, "app"))
    open(os.path.join(name, "SPEC.md"), "w").write(SPEC_MD % {"name": name})
    open(os.path.join(name, "spec-cases.jsonl"), "w").write(
        json.dumps({"name": "first", "args": [], "exit": 0, "stdout": "hello\n", "stderr": ""}) + "\n")
    open(os.path.join(name, "app", "main.jl"), "w").write(NEW_MAIN % {"name": name})
    write("scaffolded %s: SPEC.md, spec-cases.jsonl (the user approves these), app/main.jl "
          "(fails them until written). Check with `just-code-better spec check %s`." % (name, name))


def spec_check(name, write=print):
    """Replay the approved spec cases against the new app; done means every one passes."""
    import subprocess
    cases_p = os.path.join(name, "spec-cases.jsonl")
    if not os.path.isfile(cases_p):
        raise SystemExit("no spec: `just-code-better new %s` scaffolds one" % name)
    cases = cr.read_jsonl(cases_p)
    julia = os.environ.get("JULIA", "julia")
    failures = 0
    for c in cases:
        p = subprocess.run([julia, "--startup-file=no", os.path.join(name, "app", "main.jl")]
                           + c.get("args", []), input=c.get("stdin"), capture_output=True,
                           text=True, timeout=120)
        diffs = []
        if p.returncode != c.get("exit", 0):
            diffs.append("exit %s != %s" % (p.returncode, c.get("exit", 0)))
        if p.stdout != c.get("stdout", ""):
            diffs.append("stdout differs")
        if c.get("stderr") is not None and p.stderr != c["stderr"]:
            diffs.append("stderr differs")
        if diffs:
            failures += 1
            write("  FAIL %-14s %s" % (c["name"], "; ".join(diffs)))
    write("%d/%d spec case(s) pass%s" % (len(cases) - failures, len(cases),
                                         ": the app is done" if not failures else ""))
    return failures == 0
