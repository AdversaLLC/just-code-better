"""Stand-in for `julia run.jl` so the tool's own logic (record, diff, gate, enable) can be tested
where Julia is not installed. It answers every case by running the ORIGINAL, optionally with a
planted bug (FAKE_BUG). It is never used to claim anything about a Julia port: CI runs the real one."""
import json
import os
import subprocess
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(HERE)
sys.path.insert(0, ROOT)
from just_code_better import crate as cr  # noqa: E402

crate, _file, cases, out, engine = sys.argv[1:6]
cfg = cr.load_config(crate)
src = cr.source_path(crate, cfg)
bug = os.environ.get("FAKE_BUG", "")
if bug.startswith("hang_after:"):  # write N answers, flush, then hang: tests the per-case watchdog
    import time
    n = int(bug.split(":")[1])
    tmp_out = out + ".whole"
    if cfg["lang"] == "python":
        cmd = [sys.executable, os.path.join(ROOT, "just_code_better", "harness_py.py"), src, cases, tmp_out]
    else:
        cmd = ["node", os.path.join(ROOT, "just_code_better", "harness_js.cjs"), src, cases, tmp_out]
    subprocess.run(cmd, check=True, cwd=os.path.dirname(src), capture_output=True)
    rows = open(tmp_out).read().splitlines()
    with open(out, "w") as f:
        for r in rows[:n]:
            f.write(r + "\n")
        f.flush()
        os.fsync(f.fileno())
        time.sleep(1000)
if cfg["lang"] == "python":
    cmd = [sys.executable, os.path.join(ROOT, "just_code_better", "harness_py.py"), src, cases, out]
elif cfg["lang"] == "rust":
    from just_code_better.rust_lang import build_harness
    cmd = [build_harness(crate, cfg), cases, out]
else:
    cmd = ["node", os.path.join(ROOT, "just_code_better", "harness_js.cjs"), src, cases, out]
subprocess.run(cmd, check=True, cwd=os.path.dirname(src), capture_output=True)
if bug:
    rows = [json.loads(line) for line in open(out)]
    for r in rows:
        if bug == "off_by_one" and isinstance(r.get("ok"), int) and not isinstance(r["ok"], bool):
            r["ok"] += 1
        elif bug == "wrong_class" and "throw" in r:
            r["throw"]["class"] = "Error"
        elif bug == "no_error" and "throw" in r:
            del r["throw"]
            r["ok"] = None
        elif bug == "drop_stdout":
            r.pop("stdout", None)
        elif bug == "int_float" and isinstance(r.get("ok"), int) and not isinstance(r["ok"], bool):
            r["ok"] = float(r["ok"])
    with open(out, "w") as f:
        for r in rows:
            f.write(json.dumps(r) + "\n")
