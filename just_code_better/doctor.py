"""`doctor`: the runtimes just-code-better needs, with the fix for each."""
import os
import shutil
import subprocess
import sys


def _ver(cmd):
    try:
        p = subprocess.run(cmd, capture_output=True, text=True, timeout=60)
        return (p.stdout or p.stderr).strip().splitlines()[0]
    except Exception:  # noqa: BLE001
        return None


def doctor(write=print):
    bad = 0
    julia = os.environ.get("JULIA", "julia")
    v = _ver([julia, "--version"]) if shutil.which(julia) else None
    if v:
        write("OK    julia      %s" % v)
    else:
        bad += 1
        write("FAIL  julia      not found. Install Julia 1.10 or newer (https://julialang.org/downloads/, "
              "or `juliaup`); the port, `diff` and `gate` need it")
    write("OK    python3    %s (records Python originals)" % sys.version.split()[0])
    n = _ver(["node", "--version"]) if shutil.which("node") else None
    write(("OK    node       " + n + " (records JavaScript and TypeScript originals)") if n else
          "WARN  node       not found: JavaScript and TypeScript originals cannot be recorded")
    if n:
        t = subprocess.run(["node", os.path.join(os.path.dirname(os.path.abspath(__file__)), "tsversion.cjs")], capture_output=True, text=True)
        write(("OK    typescript %s" % t.stdout.strip()) if t.returncode == 0 else
              "WARN  typescript not installed (npm i -g typescript@6): needed to read types and run .ts originals")
    write(("OK    git        " + _ver(["git", "--version"])) if shutil.which("git") else "WARN  git        not found")
    if v:
        write("INFO  Just.jl    add it to a crate with `bridge --just` and `julia --project=<crate> -e 'using Pkg; Pkg.instantiate()'`")
        for engine in ("swipl", "scryer-prolog"):
            write(("OK    %-10s found" if shutil.which(engine) else "WARN  %-10s not found: Just.jl rules need it") % engine)
    return bad == 0
