"""`enable` / `disable`: route callers to a gated port and back, byte for byte (Python originals)."""
import hashlib
import json
import shutil
import os

from . import crate as cr

BEGIN = "# --- just-code-better:begin (generated; `just-code-better disable` restores this file byte for byte) ---"
END = "# --- just-code-better:end ---"


def _paths(crate, cfg):
    sdir = cr.state_dir(crate)
    return os.path.join(sdir, "enabled.json"), os.path.join(sdir, "original-" + os.path.basename(cfg["source"]))


def shim(crate, cfg, mode="new"):
    wrapper = os.path.relpath(os.path.join(crate, cfg["unit"] + "_jl.py"), os.path.dirname(cr.source_path(crate, cfg)))
    names = [f["name"] for f in cfg["functions"]]
    return ("\n%s\n"
            "def _just_code_better_enable():\n"
            "    import importlib.util, os\n"
            "    here = os.path.dirname(os.path.abspath(__file__))\n"
            "    spec = importlib.util.spec_from_file_location(\"%s_jl\", os.path.join(here, %r))\n"
            "    m = importlib.util.module_from_spec(spec)\n"
            "    spec.loader.exec_module(m)\n"
            "    g = globals()\n"
            "    for n in %r:\n"
            "        g[n] = m.wrap(n, g[n]%s)\n"
            "_just_code_better_enable()\n"
            "del _just_code_better_enable\n"
            "%s\n") % (BEGIN, cfg["unit"], wrapper, names,
                       "" if mode == "new" else ", %r" % mode, END)


def enable(crate, mode="new", write=print):
    cfg = cr.load_config(crate)
    if cfg["lang"] != "python":
        raise SystemExit("enable works for Python originals so far; %s originals can be recorded, diffed and "
                         "gated but not switched on" % cfg["lang"])
    state, backup = _paths(crate, cfg)
    if os.path.exists(state):
        raise SystemExit("already enabled")
    g = cr.last_gate(crate)
    if g is None:
        raise SystemExit("run `just-code-better gate` first: a port is enabled only after it passes")
    port = os.path.join(crate, "src", "port.jl")
    meta = json.load(open(os.path.join(crate, "recorded-from.json")))
    problems = []
    if not g.get("passed"):
        problems.append("the last gate failed")
    if g.get("port_sha256") != cr.sha256_file(port):
        problems.append("port.jl changed since the last passing gate")
    if g.get("cases_sha256") != cr.sha256_file(os.path.join(crate, "cases.jsonl")):
        problems.append("the recording changed since the last passing gate")
    if any(cr.sha256_file(os.path.join(crate, d["path"])) != d["sha256"] for d in meta["source"]):
        problems.append("the original changed since it was recorded")
    if problems:
        raise SystemExit("not enabled: " + "; ".join(problems) + ". Run `just-code-better gate` again.")
    if g.get("runner") and not cr.custom_runner():
        raise SystemExit("not enabled: the last gate used a stand-in runner or skipped a check")
    src = cr.source_path(crate, cfg)
    orig_bytes = open(src, "rb").read()
    new = orig_bytes + shim(crate, cfg, mode).encode()
    _atomic_write(backup, orig_bytes)
    # the state file first: a crash between the two writes leaves a state `disable` can act on
    with open(state, "w") as f:
        # the original is found through just-code-better.json, never through a path saved here: a saved path
        # still points at the first project after this one is copied or moved
        json.dump({"mode": mode, "original_sha256": hashlib.sha256(orig_bytes).hexdigest(),
                   "enabled_sha256": hashlib.sha256(new).hexdigest()}, f)
    _atomic_write(src, new)
    from . import logcmd
    logcmd.record_switch(crate, "enabled" if mode == "new" else "enabled (shadow)")
    if mode == "shadow":
        write("shadow on: %s answers from the ORIGINAL; every call also runs the Julia port and a "
              "mismatch is reported on stderr. `just-code-better disable` removes it." % src)
    else:
        write("enabled: %s now answers from the Julia port (JUST_CODE_BETTER_MODE=old|shadow|new, default new)" % src)


def _atomic_write(path, data):
    """Write beside the target and replace it, so a crash never leaves a truncated file."""
    tmp = path + ".just-code-better.tmp"
    with open(tmp, "wb") as f:
        f.write(data)
        f.flush()
        os.fsync(f.fileno())
    try:
        shutil.copymode(path, tmp)
    except OSError:
        pass
    os.replace(tmp, path)


def disable(crate, force=False, write=print):
    cfg = cr.load_config(crate)
    state, backup = _paths(crate, cfg)
    if not os.path.exists(state):
        raise SystemExit("not enabled")
    st = json.load(open(state))
    src = cr.source_path(crate, cfg)
    if not os.path.isfile(src):
        raise SystemExit("%s is not there; nothing was restored" % src)
    if cr.sha256_file(src) != st["enabled_sha256"] and not force:
        raise SystemExit("%s was edited after enable; disable would lose the edit (use --force)" % src)
    with open(backup, "rb") as f:
        saved = f.read()
    if hashlib.sha256(saved).hexdigest() != st["original_sha256"]:
        raise SystemExit("the backup %s is not the original any more; %s was left as it is" % (backup, src))
    _atomic_write(src, saved)
    if cr.sha256_file(src) != st["original_sha256"]:
        raise SystemExit("restore did not reproduce the original byte for byte")
    os.remove(state)
    os.remove(backup)
    from . import logcmd
    logcmd.record_switch(crate, "disabled")
    write("disabled: %s restored byte for byte" % src)
