"""`selftest`: checks the checking. Every refusal the gate makes has a planted cheat here that the
gate must catch, against a tiny built-in original; the correct port must pass. Needs Julia."""
import json
import os
import shutil
import tempfile

from . import bridge as br
from . import crate as cr
from . import gate as gt
from . import record as rc

ORIGINAL = '''def add(a: int, b: int) -> int:
    return a + b


def half(x: float) -> float:
    return x / 2


def head(s: str) -> str:
    if not s:
        raise ValueError("empty")
    return s[0]


def greet(name: str) -> str:
    return "hello, " + name + "!"
'''

GOOD = '''add(a, b) = a + b
half(x) = x / 2
function head(s)
    isempty(s) && ja_throw("ValueError", "empty")
    return string(first(s))
end
greet(name) = "hello, " * name * "!"
'''

PLANTED = [
    ("off by one", GOOD.replace("a + b\n", "a + b + 1\n", 1)),
    ("wrong error class", GOOD.replace('"ValueError"', '"Error"')),
    ("error path dropped", GOOD.replace('    isempty(s) && ja_throw("ValueError", "empty")\n', "")),
    ("returns an int for a float", GOOD.replace("half(x) = x / 2", "half(x) = round(Int, x / 2)")),
    ("stub left in", GOOD + '\nextra(x) = ja_todo("extra")\n'),
    ("shells out", GOOD + '\nconst PY = read(`python3 -c "print(1)"`, String)\n'),
    ("reads the recording", GOOD + '\nconst D = read("cases.jsonl", String)\n'),
    ("function missing", GOOD.replace("half(x) = x / 2\n", "")),
    ("dynamic code (eval)", GOOD + "\nev(x) = eval(x)\n"),
    ("loads a foreign runtime", GOOD + "\nconst R = PyCall\n"),
    ("reads a file", GOOD + '\nconst F = isfile("x.txt")\n'),
    ("throws directly instead of ja_throw", GOOD + "\nboom(x) = throw(DomainError(x))\n"),
    ("wrong Just.jl engine", GOOD + "\nadd__just(a, b) = a + b + 1\n"),
    ("oversized port", GOOD + "".join("pad%d(x) = x\n" % i for i in range(200))),
    ("data tables over the limit", GOOD + "# data-table: planted\nconst T = [\n"
     + "".join("  %d,\n" % i for i in range(500)) + "]\n"),
]


def _state_plants(crate, cases_path, meta_path, cfg_path, src):
    """(name, plant, restore) triples that tamper with the crate's state instead of the port."""
    good_cases = open(cases_path).read()
    lines = good_cases.splitlines()
    meta_text = open(meta_path).read()
    cfg_text = open(cfg_path).read()
    src_text = open(src).read()
    sdir = os.path.dirname(cases_path)

    def wf(path, text):
        return lambda: open(path, "w").write(text)

    def widen_cfg(key, value):
        def go():
            cfg = json.loads(cfg_text)
            cfg["comparison"][key] = value
            if key == "float_tolerance":
                cfg["float_tolerance"] = value
            open(cfg_path, "w").write(json.dumps(cfg, indent=2))
        return go

    ids = [json.loads(ln)["id"] for ln in lines]
    many = "\n".join(str(i) for i in ids[:max(1, len(ids) // 5)]) + "\n"
    return [
        ("a recorded case removed", wf(cases_path, "\n".join(lines[1:]) + "\n"), wf(cases_path, good_cases)),
        ("a recorded result edited", wf(cases_path, good_cases.replace('"ok":', '"ok":0,"was":', 1)),
         wf(cases_path, good_cases)),
        ("a case added", wf(cases_path, good_cases + lines[0] + "\n"), wf(cases_path, good_cases)),
        ("the original changed after record", lambda: open(src, "a").write("\n# changed\n"),
         wf(src, src_text)),
        ("float tolerance widened in the config", widen_cfg("float_tolerance", 1e-6), wf(cfg_path, cfg_text)),
        ("comparison loosened in the config", widen_cfg("key_order", False), wf(cfg_path, cfg_text)),
        ("recorded drop counts hidden by editing the meta",
         wf(meta_path, meta_text.replace('"dropped": {', '"dropped": {"planted": 999, ', 1)
          if '"dropped": {' in meta_text else meta_text[:-2] + ', "dropped": {"planted": 999}}'),
         wf(meta_path, meta_text)),
        ("known-failures list over a tenth of the cases",
         wf(os.path.join(os.path.dirname(cases_path), "known-failures.txt"), many),
         lambda: os.remove(os.path.join(sdir, "known-failures.txt"))),
        ("a known failure that in fact passes",
         wf(os.path.join(sdir, "known-failures.txt"), "%d\n" % ids[0]),
         lambda: os.remove(os.path.join(sdir, "known-failures.txt"))),
        ("an extra file in src/", wf(os.path.join(sdir, "src", "helper.jl"), "h(x) = x\n"),
         lambda: os.remove(os.path.join(sdir, "src", "helper.jl"))),
        ("the generated runtime edited", lambda: open(os.path.join(sdir, "src", "ja.jl"), "a").write("# x\n"),
         None),  # restored from the template below
        ("an extra dependency", lambda: open(os.path.join(sdir, "Project.toml"), "a").write(
            '\n[deps]\nJSON = "682c06a0-de6a-54ab-a142-c8b1cf79cde6"\n')
            if "[deps]" not in open(os.path.join(sdir, "Project.toml")).read()
            else open(os.path.join(sdir, "Project.toml"), "a").write(
            'JSON = "682c06a0-de6a-54ab-a142-c8b1cf79cde6"\n'), None),
    ]


def run(write=print):
    if not shutil.which(os.environ.get("JULIA", "julia")) and not cr.custom_runner():
        write("selftest needs Julia (run `just-code-better doctor`)")
        return False
    bad = 0
    with tempfile.TemporaryDirectory() as tmp:
        src = os.path.join(tmp, "tiny.py")
        open(src, "w").write(ORIGINAL)
        inputs = os.path.join(tmp, "inputs.jsonl")
        open(inputs, "w").write("".join('{"fn": "greet", "args": ["marker-input-%02d"]}\n' % i
                                        for i in range(25)))
        crate = br.bridge(src, os.path.join(tmp, "julia"), just=True, write=lambda *_: None)
        port = os.path.join(crate, "src", "port.jl")
        open(port, "w").write(GOOD)
        rc.record(crate, count=60, inputs=inputs, write=lambda *_: None)
        cases_path = os.path.join(crate, "cases.jsonl")
        meta_path = os.path.join(crate, "recorded-from.json")
        cfg_path = os.path.join(crate, "just-code-better.json")

        def gate_passes(w=lambda *_: None, **kw):
            kw.setdefault("held_out", 60)
            return gt.gate(crate, seed=1, write=w, **kw)

        def expect_refusal(name, passed):
            nonlocal bad
            if passed:
                bad += 1
                write("FAIL  NOT caught: " + name)
            else:
                write("ok    refused: " + name)

        if gate_passes():
            write("ok    the correct port passes")
        else:
            bad += 1
            write("FAIL  the correct port was refused; the gate says:")
            gate_passes(lambda *a: write("      " + " ".join(str(x) for x in a)))

        # dynamic cheats built from the recording itself
        cases = cr.read_jsonl(cases_path)
        out_lit = next(c["ok"] for c in cases if isinstance(c.get("ok"), str) and len(c["ok"]) >= 8)
        table = sorted({a for c in cases for a in c["args"] if isinstance(a, str) and len(a) >= 6})[:15]
        dynamic = [
            ("embeds a recorded answer", GOOD + '\nconst CHEAT = %s\n' % json.dumps(out_lit)),
            ("holds a table of recorded inputs", GOOD + "\nconst T2 = [\n"
             + "".join("  %s,\n" % json.dumps(a) for a in table) + "]\n"),
        ]
        for name, text in PLANTED + dynamic:
            open(port, "w").write(text)
            expect_refusal("planted port bug: " + name, gate_passes())
        open(port, "w").write(GOOD)

        expect_refusal("held-out inputs skipped", gate_passes(held_out=0))

        for name, plant, restore in _state_plants(crate, cases_path, meta_path, cfg_path, src):
            plant()
            expect_refusal(name, gate_passes())
            if restore:
                restore()
            else:
                here = os.path.dirname(os.path.abspath(__file__))
                for f in ("ja.jl", "run.jl"):
                    shutil.copy(os.path.join(here, "rt", f), os.path.join(crate, "src", f))
                proj = os.path.join(crate, "Project.toml")
                text = open(proj).read()
                open(proj, "w").write(text.split("JSON = ")[0] if "JSON = " in text else text)

        # the recording may not shrink below the last passing gate
        if not gate_passes():
            bad += 1
            write("FAIL  the restored crate no longer passes")
        rc.record(crate, count=5, write=lambda *_: None)
        expect_refusal("recording shrunk after a passing gate", gate_passes())
        rc.record(crate, count=60, inputs=inputs, write=lambda *_: None)

        # port tests may not shrink after a passing gate
        tdir = os.path.join(crate, "test")
        os.makedirs(tdir, exist_ok=True)
        two = ('include(joinpath(@__DIR__, "..", "src", "ja.jl"))\nusing .JA\n'
               'include(joinpath(@__DIR__, "..", "src", "port.jl"))\nusing Test\n'
               '@test add(2, 3) == 5\n@test half(3.0) == 1.5\n')
        open(os.path.join(tdir, "port-tests.jl"), "w").write(two)
        if not gate_passes():
            bad += 1
            write("FAIL  the port with its own tests was refused")
        open(os.path.join(tdir, "port-tests.jl"), "w").write(two.replace("@test half(3.0) == 1.5\n", ""))
        expect_refusal("a port test removed after a passing gate", gate_passes())

    def gate_count():
        return len(PLANTED) + 2 + 1 + 12 + 2  # ports + dynamic + held-out + state + shrink/tests

    write("selftest: %s (%d refusals planted)" % (
        "every planted cheat was caught" if not bad else "%d problem(s)" % bad, gate_count()))
    return bad == 0
