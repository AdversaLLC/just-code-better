"""`bridge`: the crate a unit's port lives in: stubs to write, the runner, the wrapper."""
import json
import os
import re
import shutil
import uuid

from . import analyze as an

HERE = os.path.dirname(os.path.abspath(__file__))
RESERVED = {"baremodule", "begin", "break", "catch", "const", "continue", "do", "else", "elseif", "end",
            "export", "false", "finally", "for", "function", "global", "if", "import", "let", "local",
            "macro", "module", "quote", "return", "struct", "true", "try", "using", "while"}
JUST_UUID = "b0c6a8f2-6f0e-4d53-9a3e-2f6f0c2a7d11"


def just_source():
    """Just.jl next to this tool, or the folder in JUST_JL; otherwise the published one."""
    here = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
    for folder in (os.environ.get("JUST_JL"), os.path.join(here, "Just.jl")):
        if folder and os.path.isfile(os.path.join(folder, "Project.toml")):
            return 'path = %s' % json.dumps(os.path.abspath(folder))
    return 'url = "https://github.com/AdversaLLC/Just.jl"'



def ident(s):
    s = re.sub(r"\W", "_", s)
    return s + "_" if s in RESERVED else s


def jl_literal(v):
    if v is None:
        return "nothing"
    if isinstance(v, bool):
        return "true" if v else "false"
    if isinstance(v, (int, float)):
        return repr(v)
    return json.dumps(v, ensure_ascii=False).replace("$", "\\$")


def stub(fn, lang, source):
    ps = []
    for p in fn["params"]:
        n = ident(p["name"])
        ps.append("%s=%s" % (n, jl_literal(p.get("default"))) if p.get("has_default") else n)
    sig = ", ".join("%s::%s" % (p["name"], p["type"]) for p in fn["params"])
    note = ""
    if fn.get("just_eligible"):
        note = ("\n# Pure numbers in and out: you may also write %s__just as Just.jl rules;\n"
                "# `just-code-better gate` then replays every case under both engines." % fn["name"])
    return ("# %s:%d  %s(%s) -> %s%s\nfunction %s(%s)\n    ja_todo(\"%s\")\nend\n" % (
        os.path.basename(source), fn["line_start"], fn["name"], sig, fn.get("returns", "any"), note,
        ident(fn["name"]), ", ".join(ps), fn["name"]))


def bridge(source, out_root="julia", just=False, force=False, write=print, float_tolerance=0.0):
    info = an.analyze_file(source)
    lang = info["lang"]
    unit = re.sub(r"\W", "_", os.path.splitext(os.path.basename(source))[0])
    crate = os.path.join(out_root, unit + "-jl")
    portable = [f for f in info["functions"] if not f["refused"]]
    for f in info["functions"]:
        if f["refused"]:
            write("stays in %s: %s (%s)" % (lang, f["name"], f["refused"]))
    if not portable:
        raise SystemExit("nothing in %s can be bridged" % source)
    os.makedirs(os.path.join(crate, "src"), exist_ok=True)
    port = os.path.join(crate, "src", "port.jl")
    if os.path.exists(port) and not force:
        write("%s exists: kept (use --force to write the stubs again)" % port)
    else:
        if os.path.exists(port):
            import time
            keep = "%s.bak-%d" % (port, int(time.time()))
            shutil.copy2(port, keep)
            write("%s overwritten; the old port is kept as %s" % (port, keep))
        head = ("# Port of %s (%s) to Julia. Written by you or your agent.\n"
                "#  - throw what the original throws: ja_throw(\"ValueError\", \"message\")\n"
                "#  - arguments arrive converted to the types in just-code-better.json\n"
                "#  - return the value the original returns; `missing` is JavaScript's undefined\n"
                "#  - write NAME__just next to NAME to give a function a Just.jl version\n\n") % (
            os.path.basename(source), lang)
        with open(port, "w", encoding="utf-8") as fh:
            fh.write(head + "\n".join(stub(f, lang, source) for f in portable))
    for name in ("ja.jl", "run.jl"):
        shutil.copy(os.path.join(HERE, "rt", name), os.path.join(crate, "src", name))
    deps = '\n[deps]\nJust = "%s"\n\n[sources]\nJust = {%s}\n' % (JUST_UUID, just_source()) if just else ""
    open(os.path.join(crate, "Project.toml"), "w").write(
        'name = "%s_jl"\nuuid = "%s"\nversion = "0.1.0"\n%s' % (
            unit, uuid.uuid5(uuid.NAMESPACE_URL, "just-code-better/" + unit), deps))
    cfg = {
        "version": 1, "lang": lang, "unit": unit,
        "source": os.path.relpath(os.path.abspath(source), os.path.abspath(crate)),
        "functions": portable,
        "signatures": {f["name"]: [an.julia_type(p["type"], lang) for p in f["params"]] for f in portable},
        "float_tolerance": float_tolerance,
        "comparison": {"float_tolerance": float_tolerance, "messages": False, "key_order": True},
    }
    open(os.path.join(crate, "just-code-better.json"), "w", encoding="utf-8").write(
        json.dumps(cfg, indent=2, ensure_ascii=False) + "\n")
    if not os.path.exists(os.path.join(crate, "cases.jsonl")):
        open(os.path.join(crate, "cases.jsonl"), "w").close()
    if lang == "python":
        shutil.copy(os.path.join(HERE, "rt", "wrapper_py.py"), os.path.join(crate, unit + "_jl.py"))
        shutil.copy(os.path.join(HERE, "codec.py"), os.path.join(crate, "ja_codec.py"))
    write("crate: %s  (%d functions to port in src/port.jl)" % (crate, len(portable)))
    return crate
