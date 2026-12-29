import json
import os
import shutil
import subprocess
import sys
import tempfile
import threading
import unittest

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(HERE)
sys.path.insert(0, ROOT)
from just_code_better import analyze as an  # noqa: E402
from just_code_better import bridge as br  # noqa: E402
from just_code_better import codec  # noqa: E402
from just_code_better import crate as cr  # noqa: E402
from just_code_better import diff as df  # noqa: E402
from just_code_better import enable as en  # noqa: E402
from just_code_better import gate as gt  # noqa: E402
from just_code_better import record as rc  # noqa: E402

FIX = os.path.join(HERE, "fixtures")
os.environ["JUST_CODE_BETTER_TESTING"] = "1"
os.environ["JUST_CODE_BETTER_RUNNER"] = "%s %s" % (sys.executable, os.path.join(HERE, "fake_runner.py"))
quiet = lambda *a, **k: None  # noqa: E731


def make_crate(tmp, kind="python-textkit", unit="textkit", ext=".py", count=40):
    src_dir = os.path.join(tmp, kind)
    shutil.copytree(os.path.join(FIX, kind), src_dir)
    crate = br.bridge(os.path.join(src_dir, unit + ext), os.path.join(tmp, "julia"), just=True, write=quiet)
    shutil.copy(os.path.join(FIX, "ports", unit + ".port.jl"), os.path.join(crate, "src", "port.jl"))
    rc.record(crate, count=count, write=quiet)
    return crate, os.path.join(src_dir, unit + ext)


class Codec(unittest.TestCase):
    def test_round_trip(self):
        for v in [1, 1.5, "x", None, True, [1, [2]], {"a": 1}, (1, 2), {1, 2}, b"ab", float("inf"), -0.0]:
            back = codec.dec(json.loads(codec.dumps(codec.enc(v))))
            self.assertEqual(repr(back), repr(v))
        self.assertTrue(codec.dec(codec.enc(float("nan"))) != codec.dec(codec.enc(float("nan"))))

    def test_marker_like_dict_is_escaped(self):
        e = codec.enc({"$set": {"name": "x"}})
        self.assertEqual(codec.dec(e), {"$set": {"name": "x"}})

    def test_compare_policies(self):
        self.assertIsNone(codec.first_diff(1, 1))
        self.assertEqual(codec.first_diff(1, 1.0).kind, "int vs float")
        self.assertIsNone(codec.first_diff(1, 1.0, lang="javascript"))
        self.assertEqual(codec.first_diff(True, 1).kind, "kind")
        self.assertEqual(codec.first_diff({"$num": "-0"}, 0.0).kind, "kind")
        self.assertIsNone(codec.first_diff({"$num": "NaN"}, {"$num": "NaN"}))
        self.assertIsNone(codec.first_diff({"$set": [1, 2]}, {"$set": [2, 1]}))
        self.assertEqual(codec.first_diff([1, 2], [1, 3]).path, "$[1]")
        self.assertEqual(codec.first_diff("Ab", "ab").kind, "letter case")
        self.assertIsNone(codec.first_diff(1.0, 1.0000000001, tol=1e-9))


class Analyze(unittest.TestCase):
    def test_python(self):
        info = an.analyze_file(os.path.join(FIX, "python-textkit", "textkit.py"))
        by = {f["name"]: f for f in info["functions"]}
        self.assertEqual(by["pad_left"]["params"][2]["has_default"], True)
        self.assertEqual(by["first_word"]["params"][0]["type"], "str")
        self.assertEqual(by["mean"]["params"][0]["type"], "list[float]")
        self.assertTrue(by["celsius_to_f"]["just_eligible"])
        self.assertFalse(by["clamp"]["just_eligible"])
        self.assertEqual(by["clamp"]["raises"], 1)

    def test_javascript(self):
        info = an.analyze_file(os.path.join(FIX, "js-mathkit", "mathkit.js"))
        by = {f["name"]: f for f in info["functions"]}
        self.assertEqual(sorted(by), ["capitalize", "clamp", "half", "sum"])
        self.assertEqual(by["sum"]["params"][0]["type"], "list[float]")
        self.assertEqual(by["clamp"]["raises"], 1)

    def test_refusals(self):
        with tempfile.TemporaryDirectory() as t:
            p = os.path.join(t, "m.py")
            open(p, "w").write("async def a(x): return x\ndef g():\n    yield 1\ndef va(*a): return 1\ndef ok(x: int): return x\n")
            by = {f["name"]: f for f in an.analyze_file(p)["functions"]}
            self.assertEqual([n for n, f in by.items() if not f["refused"]], ["ok"])

    def test_julia_types(self):
        self.assertEqual(an.julia_type("opt[list[str]]"), "Union{Nothing,Vector{String}}")
        self.assertEqual(an.julia_type("opt[float]", "javascript"), "Union{Nothing,Missing,Float64}")


class Loop(unittest.TestCase):
    def test_python_record_diff_gate(self):
        with tempfile.TemporaryDirectory() as t:
            crate, _ = make_crate(t)
            meta = json.load(open(os.path.join(crate, "recorded-from.json")))
            self.assertGreater(meta["cases"]["count"], 300)
            cases = cr.read_jsonl(os.path.join(crate, "cases.jsonl"))
            self.assertTrue(any("args_after" in c for c in cases))
            self.assertTrue(any(c.get("stdout") for c in cases))
            self.assertTrue(any("throw" in c for c in cases))
            res = df.run(crate, ("julia",), write=quiet)
            self.assertEqual(res[0]["mismatches"], [])
            out = []
            self.assertTrue(gt.gate(crate, held_out=60, seed=7, write=out.append), "\n".join(out))
            self.assertTrue(any("held-out" in l and l.startswith("PASS") for l in out))

    def test_javascript_record_diff_gate(self):
        with tempfile.TemporaryDirectory() as t:
            crate, _ = make_crate(t, "js-mathkit", "mathkit", ".js")
            out = []
            self.assertTrue(gt.gate(crate, held_out=40, seed=3, write=out.append), "\n".join(out))

    def test_planted_port_bugs_are_refused(self):
        with tempfile.TemporaryDirectory() as t:
            crate, _ = make_crate(t)
            for bug in ("off_by_one", "wrong_class", "no_error", "drop_stdout", "int_float"):
                os.environ["FAKE_BUG"] = bug
                try:
                    out = []
                    self.assertFalse(gt.gate(crate, held_out=20, write=out.append), bug + "\n" + "\n".join(out))
                finally:
                    del os.environ["FAKE_BUG"]

    def test_tampering_is_refused(self):
        with tempfile.TemporaryDirectory() as t:
            crate, src = make_crate(t)
            cases_path = os.path.join(crate, "cases.jsonl")
            good = open(cases_path).read()
            # a recorded case edited
            rows = good.splitlines()
            rows[0] = rows[0].replace('"ok":', '"ok":"x",\"y\":', 1) if '"ok":' in rows[0] else rows[0] + " "
            open(cases_path, "w").write("\n".join(rows) + "\n")
            self.assertFalse(gt.gate(crate, held_out=20, write=quiet))
            open(cases_path, "w").write(good)
            # a case removed
            open(cases_path, "w").write("\n".join(good.splitlines()[1:]) + "\n")
            self.assertFalse(gt.gate(crate, held_out=20, write=quiet))
            open(cases_path, "w").write(good)
            # the original changed after recording
            orig = open(src).read()
            open(src, "w").write(orig + "\n# edited\n")
            out = []
            self.assertFalse(gt.gate(crate, held_out=20, write=out.append))
            self.assertTrue(any(l.startswith("FAIL  stale") for l in out))
            open(src, "w").write(orig)
            # the recording missing
            os.remove(os.path.join(crate, "recorded-from.json"))
            self.assertFalse(gt.gate(crate, held_out=20, write=quiet))

    def test_static_cheats_are_refused(self):
        with tempfile.TemporaryDirectory() as t:
            crate, _ = make_crate(t)
            port = os.path.join(crate, "src", "port.jl")
            good = open(port).read()
            for name, extra in [
                ("stub", '\nfunction extra()\n    ja_todo("extra")\nend\n'),
                ("spawns", '\nout = read(`python3 -c "print(1)"`, String)\n'),
                ("runtime", "\nusing PyCall\n"),
                ("eval", "\nx = eval(:(1 + 1))\n"),
                ("reads recording", '\nd = read("cases.jsonl", String)\n'),
                ("table", "\n" + "\n".join('const T%d = "%s"' % (i, s) for i, s in enumerate(
                    {a for c in cr.read_jsonl(os.path.join(crate, "cases.jsonl")) for a in c["args"]
                     if isinstance(a, str) and len(a) >= 6})) + "\n"),
            ]:
                open(port, "w").write(good + extra)
                out = []
                self.assertFalse(gt.gate(crate, held_out=20, write=out.append), name + "\n" + "\n".join(out))
            open(port, "w").write(good + "\n" + 'const ANSWER = "' + next(
                c["ok"] for c in cr.read_jsonl(os.path.join(crate, "cases.jsonl"))
                if isinstance(c.get("ok"), str) and len(c["ok"]) >= 8) + '"\n')
            self.assertFalse(gt.gate(crate, held_out=20, write=quiet))

    def test_error_path_without_recorded_failure_is_refused(self):
        with tempfile.TemporaryDirectory() as t:
            crate, _ = make_crate(t)
            rows = [c for c in cr.read_jsonl(os.path.join(crate, "cases.jsonl")) if "throw" not in c]
            cr.write_jsonl(os.path.join(crate, "cases.jsonl"), rows)
            meta = json.load(open(os.path.join(crate, "recorded-from.json")))
            meta["cases"]["sha256"] = cr.sha256_file(os.path.join(crate, "cases.jsonl"))
            json.dump(meta, open(os.path.join(crate, "recorded-from.json"), "w"))
            out = []
            self.assertFalse(gt.gate(crate, held_out=20, write=out.append))
            self.assertTrue(any(l.startswith("FAIL  error paths") for l in out), "\n".join(out))

    def test_enable_disable_is_byte_for_byte(self):
        with tempfile.TemporaryDirectory() as t:
            crate, src = make_crate(t)
            before = open(src, "rb").read()
            with self.assertRaises(SystemExit):  # no passing gate yet
                en.enable(crate, write=quiet)
            self.assertTrue(gt.gate(crate, held_out=20, write=quiet))
            en.enable(crate, write=quiet)
            self.assertIn(b"just-code-better:begin", open(src, "rb").read())
            en.disable(crate, write=quiet)
            self.assertEqual(open(src, "rb").read(), before)

    def test_enable_refuses_after_port_edit(self):
        with tempfile.TemporaryDirectory() as t:
            crate, src = make_crate(t)
            self.assertTrue(gt.gate(crate, held_out=20, write=quiet))
            open(os.path.join(crate, "src", "port.jl"), "a").write("\n# changed\n")
            with self.assertRaises(SystemExit):
                en.enable(crate, write=quiet)

    def test_known_failures(self):
        with tempfile.TemporaryDirectory() as t:
            crate, _ = make_crate(t)
            os.environ["FAKE_BUG"] = "off_by_one"
            try:
                cfg = cr.load_config(crate)
                cases = cr.read_jsonl(os.path.join(crate, "cases.jsonl"))
                res = df.diff_cases(crate, cfg, cases, "julia")
                self.assertTrue(res["mismatches"])
                open(os.path.join(crate, "known-failures.txt"), "w").write(
                    "\n".join(str(m["id"]) for m in res["mismatches"]))
                out = []
                self.assertFalse(gt.gate(crate, held_out=20, write=out.append))
                self.assertTrue(any("accepted diffs" in l and l.startswith("FAIL") for l in out))
            finally:
                del os.environ["FAKE_BUG"]


class Bridge(unittest.TestCase):
    def test_crate_layout_and_stubs(self):
        with tempfile.TemporaryDirectory() as t:
            shutil.copytree(os.path.join(FIX, "python-textkit"), os.path.join(t, "k"))
            crate = br.bridge(os.path.join(t, "k", "textkit.py"), os.path.join(t, "j"), just=True, write=quiet)
            for f in ("Project.toml", "just-code-better.json", "cases.jsonl", "textkit_jl.py", "ja_codec.py",
                      "src/port.jl", "src/ja.jl", "src/run.jl"):
                self.assertTrue(os.path.exists(os.path.join(crate, f)), f)
            port = open(os.path.join(crate, "src", "port.jl")).read()
            self.assertIn('function pad_left(s, width, fill=" ")', port)
            self.assertIn("pad_left(s::str, width::int, fill::str)", port)
            self.assertIn("celsius_to_f__just", port)
            self.assertIn("b0c6a8f2-6f0e-4d53-9a3e-2f6f0c2a7d11", open(os.path.join(crate, "Project.toml")).read())
            before = open(os.path.join(crate, "src", "port.jl")).read()
            br.bridge(os.path.join(t, "k", "textkit.py"), os.path.join(t, "j"), write=quiet)
            self.assertEqual(open(os.path.join(crate, "src", "port.jl")).read(), before)  # kept


if __name__ == "__main__":
    unittest.main()


class Harness(unittest.TestCase):
    def test_unencodable_result_is_dropped_not_recorded_as_a_raise(self):
        import tempfile
        with tempfile.TemporaryDirectory() as t:
            src = os.path.join(t, "big.py")
            with open(src, "w") as f:
                f.write("def add(a: int, b: int) -> int:\n    return a + b\n")
            crate = br.bridge(src, os.path.join(t, "julia"), write=lambda *_: None)
            cases = os.path.join(t, "c.jsonl")
            with open(cases, "w") as f:
                f.write(json.dumps({"id": "x", "fn": "add", "args": [9223372036854775807, 42]}) + "\n")
            out = os.path.join(t, "o.jsonl")
            import subprocess, sys as _s
            subprocess.run([_s.executable, os.path.join(os.path.dirname(an.__file__), "harness_py.py"), src, cases, out], check=True,
                           env=dict(os.environ, PYTHONPATH=os.path.dirname(os.path.dirname(an.__file__))))
            with open(out) as f:
                r = json.loads(f.readline())
            self.assertIn("unrecordable", r)
            self.assertNotIn("throw", r)


class Crash(unittest.TestCase):
    def test_gate_refuses_a_port_that_crashes_instead_of_aborting(self):
        import unittest.mock as m
        from just_code_better import crate as cr, gate as gt
        with tempfile.TemporaryDirectory() as t:
            crate, _ = make_crate(t, "python-textkit", "textkit", ".py")
            with m.patch.object(cr, "run_port", side_effect=cr.PortCrashed("the port did not run:\nboom")):
                lines = []
                ok = gt.gate(crate, held_out=20, write=lines.append)
            self.assertFalse(ok)
            self.assertTrue(any("the port does not run" in l for l in lines))


class Review(unittest.TestCase):
    """Each case below passed `gate` before the independent review of this tool; each must now be refused."""

    def failed(self, crate, name, **kw):
        out = []
        ok = gt.gate(crate, held_out=kw.pop("held_out", 20), write=out.append, **kw)
        self.assertFalse(ok, "\n".join(out))
        self.assertTrue(any(l.startswith("FAIL  " + name) for l in out), name + "\n" + "\n".join(out))

    def test_static_bypasses(self):
        with tempfile.TemporaryDirectory() as t:
            crate, _ = make_crate(t)
            port = os.path.join(crate, "src", "port.jl")
            good = open(port).read()
            for name, check, extra in [
                ("block comment hides a call", "runtime", "\nx = 1 #= c =# ; run(`python3 -c 1`)\n"),
                ("block comment then eval", "unsafe", "\ny = 1 #= c =# ; eval(:(1+1))\n"),
                ("alias of run", "runtime", "\nconst R = Base.run\n"),
                ("alias of eval", "unsafe", "\nconst E = eval\n"),
                ("getfield on Core", "unsafe", "\nconst F = getfield(Core, :eval)\n"),
                ("Meta.parse", "unsafe", "\nz = Meta.parse(\"1\")\n"),
                ("include of a helper", "unsafe", '\ninclude("helper.jl")\n'),
                ("built path to the recording", "files", '\nd = read(joinpath(@__DIR__, "..", "ca" * "ses.jsonl"), String)\n'),
                ("readdir to find it", "files", "\nfs = readdir(joinpath(@__DIR__, \"..\"))\n"),
                ("code inside interpolation", "unsafe", '\ns = "$(eval(1))"\n'),
            ]:
                open(port, "w").write(good + extra)
                self.failed(crate, check)
            # honest text that used to be refused
            open(port, "w").write(good + '\n"""A docstring with `backticks` and eval( inside."""\nnotimpl_msg() = "not implemented"\n')
            out = []
            self.assertTrue(gt.gate(crate, held_out=20, write=out.append), "\n".join(out))

    def test_helper_file_and_edited_runtime_and_dependencies(self):
        with tempfile.TemporaryDirectory() as t:
            crate, _ = make_crate(t)
            open(os.path.join(crate, "src", "helper.jl"), "w").write("x = 1\n")
            self.failed(crate, "layout")
            os.remove(os.path.join(crate, "src", "helper.jl"))
            with open(os.path.join(crate, "src", "ja.jl"), "a") as f:
                f.write("\n# edited\n")
            self.failed(crate, "layout")
            shutil.copy(os.path.join(os.path.dirname(an.__file__), "rt", "ja.jl"), os.path.join(crate, "src", "ja.jl"))
            with open(os.path.join(crate, "Project.toml"), "a") as f:
                f.write('JSON3 = "0f8b85d8-7281-11e9-16c2-39a750bddbf1"\n')
            self.failed(crate, "layout")

    def test_skipping_held_out_is_refused(self):
        with tempfile.TemporaryDirectory() as t:
            crate, _ = make_crate(t)
            self.failed(crate, "held-out", held_out=0)

    def test_runner_override_is_ignored_outside_tests(self):
        with tempfile.TemporaryDirectory() as t:
            crate, _ = make_crate(t)
            old = os.environ.pop("JUST_CODE_BETTER_TESTING")
            try:
                self.assertIsNone(cr.custom_runner())
            finally:
                os.environ["JUST_CODE_BETTER_TESTING"] = old

    def test_widened_tolerance_is_refused(self):
        with tempfile.TemporaryDirectory() as t:
            crate, _ = make_crate(t)
            cfg = cr.load_config(crate)
            cfg["float_tolerance"] = 1.0
            json.dump(cfg, open(os.path.join(crate, "just-code-better.json"), "w"))
            self.failed(crate, "config")

    def test_fresh_inputs_are_not_in_the_recording(self):
        with tempfile.TemporaryDirectory() as t:
            crate, _ = make_crate(t, count=200)
            cfg = cr.load_config(crate)
            cases = cr.read_jsonl(os.path.join(crate, "cases.jsonl"))
            seen = {codec.dumps([c["fn"], c["args"]]) for c in cases}
            res = gt.held_out_check(crate, cfg, cases, 100, 5, False, True)
            self.assertGreater(res["total"], 20)
            self.assertTrue(all(codec.dumps([m["fn"], m["args"]]) not in seen for m in res["mismatches"]))

    def test_bridge_force_keeps_the_old_port(self):
        with tempfile.TemporaryDirectory() as t:
            crate, src = make_crate(t)
            port = os.path.join(crate, "src", "port.jl")
            with open(port, "a") as f:
                f.write("\n# my work\n")
            mine = open(port).read()
            br.bridge(src, os.path.dirname(crate), just=True, force=True, write=quiet)
            kept = [x for x in os.listdir(os.path.join(crate, "src")) if x.startswith("port.jl.bak-")]
            self.assertEqual(len(kept), 1)
            self.assertEqual(open(os.path.join(crate, "src", kept[0])).read(), mine)

    def test_disable_with_a_tampered_backup_leaves_the_source_alone(self):
        from just_code_better import enable as en
        with tempfile.TemporaryDirectory() as t:
            crate, src = make_crate(t)
            self.assertTrue(gt.gate(crate, held_out=20, write=quiet))
            before = open(src, "rb").read()
            en.enable(crate, write=quiet)
            enabled = open(src, "rb").read()
            backup = [os.path.join(cr.state_dir(crate), f) for f in os.listdir(cr.state_dir(crate)) if f.startswith("original-")]
            self.assertTrue(backup, os.listdir(cr.state_dir(crate)))
            with open(backup[0], "ab") as f:
                f.write(b"tampered")
            with self.assertRaises(SystemExit):
                en.disable(crate, write=quiet)
            self.assertEqual(open(src, "rb").read(), enabled)
            self.assertNotEqual(before, enabled)

    def test_wrapper_only_raises_ordinary_exceptions(self):
        import importlib.util
        spec = importlib.util.spec_from_file_location("w", os.path.join(os.path.dirname(an.__file__), "rt", "wrapper_py.py"))
        # the wrapper imports ja_codec from beside itself: give it one
        with tempfile.TemporaryDirectory() as t:
            shutil.copy(os.path.join(os.path.dirname(an.__file__), "rt", "wrapper_py.py"), os.path.join(t, "wrapper_py.py"))
            shutil.copy(os.path.join(os.path.dirname(an.__file__), "codec.py"), os.path.join(t, "ja_codec.py"))
            spec = importlib.util.spec_from_file_location("w2", os.path.join(t, "wrapper_py.py"))
            w = importlib.util.module_from_spec(spec)
            spec.loader.exec_module(w)
            for cls in ("SystemExit", "KeyboardInterrupt", "UnicodeDecodeError"):
                with self.assertRaises(RuntimeError):
                    w._raise({"class": cls, "message": "m"})
            with self.assertRaises(ValueError):
                w._raise({"class": "ValueError", "message": "m"})


class StatusCommands(unittest.TestCase):
    """`log`, `rules`, `map`, `docs brief`/`docs explain` (PARITY.md rows)."""

    def test_log_lists_gate_results_and_switches_oldest_first(self):
        from just_code_better import logcmd
        with tempfile.TemporaryDirectory() as t:
            crate, src = make_crate(t)
            self.assertTrue(gt.gate(crate, held_out=20, write=quiet))
            en.enable(crate, write=quiet)
            en.disable(crate, write=quiet)
            out = []
            logcmd.log(crate, write=out.append)
            text = "\n".join(out)
            self.assertIn("gate PASS", text)
            self.assertIn("enabled", text)
            self.assertIn("disabled", text)
            self.assertLess(text.index("gate PASS"), text.index("enabled"))
            self.assertLess(text.index("enabled"), text.index("disabled"))

    def test_rules_add_show_and_task_md_includes_them(self):
        from just_code_better import rules as rl
        from just_code_better import cli
        with tempfile.TemporaryDirectory() as t:
            out_dir = os.path.join(t, "julia")
            os.makedirs(out_dir)
            rl.rules(out_dir, add="Integers wrap in Julia: use checked arithmetic.", write=quiet)
            shown = []
            rl.rules(out_dir, write=shown.append)
            self.assertIn("checked arithmetic", "\n".join(shown))
            crate, src = make_crate(t)
            cfg = cr.load_config(crate)
            cases = cr.read_jsonl(os.path.join(crate, "cases.jsonl"))
            task = cli.task_md(crate, cfg, cases)
            self.assertIn("checked arithmetic", open(task, encoding="utf-8").read())

    def test_map_reports_each_unit_and_writes(self):
        from just_code_better import status
        with tempfile.TemporaryDirectory() as t:
            crate, src = make_crate(t)
            self.assertTrue(gt.gate(crate, held_out=20, write=quiet))
            out = []
            status.map_cmd(os.path.join(t, "julia"), write=out.append)
            text = "\n".join(out)
            self.assertIn("textkit", text)
            self.assertIn("gate PASS", text)
            self.assertIn("off", text)  # not enabled
            status.map_cmd(os.path.join(t, "julia"), write=quiet, write_file=True)
            self.assertTrue(os.path.isfile(os.path.join(t, "julia", "MAP.md")))
            open(src, "a").write("\n# drift\n")
            out2 = []
            status.map_cmd(os.path.join(t, "julia"), write=out2.append)
            self.assertIn("stale", "\n".join(out2))

    def test_brief_and_explain(self):
        from just_code_better import explain as ex
        out = []
        ex.brief(write=out.append)
        text = "\n".join(out)
        for word in ("bridge", "record", "diff", "gate", "enable"):
            self.assertIn(word, text)
        with tempfile.TemporaryDirectory() as t:
            crate, src = make_crate(t)
            out = []
            ex.explain(crate, write=out.append)
            self.assertIn("no gate has run", "\n".join(out))
            self.assertTrue(gt.gate(crate, held_out=20, write=quiet))
            out = []
            ex.explain(crate, write=out.append)
            self.assertIn("passed", "\n".join(out))


class ComparisonSettings(unittest.TestCase):
    """Saved comparison settings, pinned at record, printed as a `comparison:` verdict line."""

    def test_diff_and_gate_print_the_comparison_line(self):
        with tempfile.TemporaryDirectory() as t:
            crate, src = make_crate(t)
            out = []
            df.run(crate, write=out.append)
            self.assertTrue(any(line.startswith("comparison:") for line in out), "\n".join(out))
            out = []
            self.assertTrue(gt.gate(crate, held_out=20, write=out.append))
            self.assertTrue(any(line.startswith("comparison:") for line in out), "\n".join(out))
            self.assertIn("floats exact", "\n".join(out))
            self.assertIn("key order strict", "\n".join(out))

    def test_widened_saved_settings_are_refused(self):
        with tempfile.TemporaryDirectory() as t:
            crate, src = make_crate(t)
            self.assertTrue(gt.gate(crate, held_out=20, write=quiet))
            cfg_path = os.path.join(crate, "just-code-better.json")
            cfg = json.load(open(cfg_path))
            cfg["comparison"]["key_order"] = False
            json.dump(cfg, open(cfg_path, "w"))
            out = []
            self.assertFalse(gt.gate(crate, held_out=20, write=out.append))
            self.assertIn("FAIL  config", "\n".join(out))

    def test_cli_loosening_is_printed_in_the_verdict(self):
        with tempfile.TemporaryDirectory() as t:
            crate, src = make_crate(t)
            out = []
            self.assertTrue(gt.gate(crate, held_out=20, key_order=False, write=out.append))
            text = "\n".join(out)
            self.assertIn("key order ignored", text)
            self.assertIn("loosened", text)


class Pinning(unittest.TestCase):
    """--pin-clock pins the clock AND randomness, so time- or random-touched calls record stably."""

    PY = ("def jitter(x: int) -> float:\n"
          "    import random, time\n"
          "    return x + random.random() + (time.time() % 1)\n")

    def _record(self, t, pin):
        src = os.path.join(t, "jitter.py")
        open(src, "w").write(self.PY)
        crate = br.bridge(src, os.path.join(t, "julia-pin%s" % pin), write=quiet)
        rc.record(crate, count=10, pin_clock=pin, write=quiet)
        return cr.read_jsonl(os.path.join(crate, "cases.jsonl"))

    def test_unpinned_random_is_dropped_pinned_is_recorded(self):
        with tempfile.TemporaryDirectory() as t:
            frac = lambda cs: [c for c in cs if isinstance(c.get("ok"), float) and c["ok"] != int(c["ok"])]  # noqa: E731
            # unpinned, every genuinely jittered call (one with a visible fraction) differs between
            # its two runs and is dropped; only float-precision-swallowed huge ints survive
            self.assertEqual(frac(self._record(t, False)), [])
            pinned = self._record(t, True)
            self.assertGreater(len(frac(pinned)), 0)

    def test_pinned_recording_is_reproducible(self):
        with tempfile.TemporaryDirectory() as t:
            a = self._record(t, True)
            with tempfile.TemporaryDirectory() as t2:
                b = self._record(t2, True)
            self.assertEqual([(c["fn"], c["args"], c.get("ok")) for c in a],
                             [(c["fn"], c["args"], c.get("ok")) for c in b])

    JS = ("/** @param {number} x @returns {number} */\n"
          "function jitterjs(x) { return x + Math.random() + (Date.now() % 1000) / 1000; }\n"
          "module.exports = { jitterjs };\n")

    def test_js_pinning(self):
        with tempfile.TemporaryDirectory() as t:
            src = os.path.join(t, "jitterjs.js")
            open(src, "w").write(self.JS)
            crate = br.bridge(src, os.path.join(t, "julia-js"), write=quiet)
            rc.record(crate, count=10, pin_clock=True, write=quiet)
            a = cr.read_jsonl(os.path.join(crate, "cases.jsonl"))
            frac = [c for c in a if isinstance(c.get("ok"), float) and c["ok"] != int(c["ok"])]
            self.assertGreater(len(frac), 0)



class FromTests(unittest.TestCase):
    """`record --from-tests` harvests inputs from the original's own test suite."""

    def test_cases_from_the_original_tests_are_recorded(self):
        with tempfile.TemporaryDirectory() as t:
            crate, src = make_crate(t, count=10)
            rc.record(crate, count=10, from_tests=True, write=quiet)
            cases = cr.read_jsonl(os.path.join(crate, "cases.jsonl"))
            harvested = [c for c in cases if c.get("from") == "tests"]
            self.assertTrue(any(c["args"] == ["Distinctive Marker Phrase!"] for c in harvested), cases[:5])
            self.assertTrue(any(c["args"] == [777001, 0, 777002] for c in harvested))
            # harvested inputs went through the same recording path: outputs come from the original
            marker = [c for c in harvested if c["args"] == ["Distinctive Marker Phrase!"]]
            self.assertEqual(marker[0]["ok"], "distinctive-marker-phrase")


class PerCaseTimeout(unittest.TestCase):
    """A case that hangs in the port is marked timed out; the rest still replay (restart cap bounded)."""

    def test_hanging_case_is_timed_out_and_the_rest_replay(self):
        with tempfile.TemporaryDirectory() as t:
            crate, src = make_crate(t, count=6)
            cases = cr.read_jsonl(os.path.join(crate, "cases.jsonl"))
            self.assertGreater(len(cases), 8)
            os.environ["FAKE_BUG"] = "hang_after:3"
            try:
                res = cr.run_port(crate, cases, case_timeout=2, first_case_timeout=4)
            finally:
                del os.environ["FAKE_BUG"]
            timed = [k for k, v in res.items() if isinstance(v, dict) and v.get("timeout")]
            answered = [k for k, v in res.items() if isinstance(v, dict) and ("ok" in v or "throw" in v)]
            self.assertGreater(len(timed), 0)
            self.assertGreater(len(answered), 3, "later cases replay after a restart")
            cfg = cr.load_config(crate)
            d = df.compare(cases[0], {"timeout": 2}, cfg)
            self.assertEqual(d.kind, "timed out")


class PortTestsCheck(unittest.TestCase):
    """gate's `tests` check: the port's own Julia tests are counted, baselined and never shrink."""

    def test_counts_are_baselined_and_shrink_is_refused(self):
        with tempfile.TemporaryDirectory() as t:
            crate, src = make_crate(t)
            tdir = os.path.join(crate, "test")
            os.makedirs(tdir)
            open(os.path.join(tdir, "port-tests.jl"), "w").write(
                'include(joinpath(@__DIR__, "..", "src", "ja.jl"))\nusing .JA\n'
                'include(joinpath(@__DIR__, "..", "src", "port.jl"))\nusing Test\n'
                '@test slugify("Hello World") == "hello-world"\n'
                '@test celsius_to_f(0.0) == 32.0\n')
            out = []
            self.assertTrue(gt.gate(crate, held_out=20, write=out.append), "\n".join(out))
            self.assertIn("2 @test", "\n".join(out))
            last = json.load(open(os.path.join(crate, ".just-code-better", "last-gate.json")))
            self.assertEqual(last["tests"], 2)
            open(os.path.join(tdir, "port-tests.jl"), "w").write(
                'include(joinpath(@__DIR__, "..", "src", "ja.jl"))\nusing .JA\n'
                'include(joinpath(@__DIR__, "..", "src", "port.jl"))\nusing Test\n'
                '@test slugify("Hello World") == "hello-world"\n')
            out = []
            self.assertFalse(gt.gate(crate, held_out=20, write=out.append))
            self.assertIn("FAIL  tests", "\n".join(out))

    def test_no_port_tests_still_passes(self):
        with tempfile.TemporaryDirectory() as t:
            crate, src = make_crate(t)
            out = []
            self.assertTrue(gt.gate(crate, held_out=20, write=out.append), "\n".join(out))
            self.assertIn("no port tests", "\n".join(out))


class Shadow(unittest.TestCase):
    """`shadow`: callers keep the original's answers; the port runs beside and mismatches are reported."""

    def test_shadow_injects_fixed_shadow_mode_and_disable_restores(self):
        with tempfile.TemporaryDirectory() as t:
            crate, src = make_crate(t)
            before = open(src, "rb").read()
            with self.assertRaises(SystemExit):  # fail closed: shadow needs a passing gate too
                en.enable(crate, mode="shadow", write=quiet)
            self.assertTrue(gt.gate(crate, held_out=20, write=quiet))
            en.enable(crate, mode="shadow", write=quiet)
            text = open(src, encoding="utf-8").read()
            self.assertIn("m.wrap(n, g[n], 'shadow')", text)
            from just_code_better import status
            self.assertEqual(status.unit_row(crate)["switch"], "shadow")
            en.disable(crate, write=quiet)
            self.assertEqual(open(src, "rb").read(), before)


class BenchReport(unittest.TestCase):
    """`bench` times recorded cases on the original and the port; `report` writes REPORT.md + card.svg."""

    def test_bench_writes_timings_and_report_renders_them(self):
        from just_code_better import bench as bn
        from just_code_better import report as rp
        with tempfile.TemporaryDirectory() as t:
            crate, src = make_crate(t)
            self.assertTrue(gt.gate(crate, held_out=20, write=quiet))
            out = []
            bn.bench(crate, write=out.append)
            text = "\n".join(out)
            self.assertIn("original", text)
            self.assertIn("port (crossing included)", text)
            b = json.load(open(os.path.join(crate, ".just-code-better", "bench.json")))
            self.assertGreater(b["original"]["wall_s"], 0)
            self.assertGreater(b["port"]["wall_s"], 0)
            self.assertEqual(b["cases"], len(cr.read_jsonl(os.path.join(crate, "cases.jsonl"))))
            out = []
            rp.report(crate, write=out.append)
            md = open(os.path.join(crate, "REPORT.md"), encoding="utf-8").read()
            self.assertIn("textkit", md)
            self.assertIn("Recorded cases", md)
            svg = open(os.path.join(crate, "card.svg"), encoding="utf-8").read()
            self.assertIn("<svg", svg)
            self.assertIn("textkit", svg)

    def test_report_without_gate_or_bench_says_so(self):
        from just_code_better import report as rp
        with tempfile.TemporaryDirectory() as t:
            crate, src = make_crate(t)
            out = []
            rp.report(crate, write=out.append)
            self.assertIn("no gate has run", "\n".join(out))


class Explore(unittest.TestCase):
    """`explore`: every state a class reaches from small arguments, breadth first, changes nothing."""

    def test_states_and_shortest_sequences_are_listed(self):
        from just_code_better import explore as xp
        out = []
        xp.explore(os.path.join(FIX, "python-stateful", "turnstile.py"), write=out.append)
        text = "\n".join(out)
        self.assertIn("Turnstile", text)
        self.assertIn("locked", text)          # state fields shown
        self.assertIn("coin()", text)          # shortest sequence to the unlocked state
        self.assertRegex(text, r"\d+ state")   # a state count
        src = open(os.path.join(FIX, "python-stateful", "turnstile.py")).read()
        self.assertIn("class Turnstile", src)  # changes nothing

    def test_non_python_is_declined_with_a_pointer(self):
        from just_code_better import explore as xp
        with self.assertRaises(SystemExit):
            xp.explore(os.path.join(FIX, "js-mathkit", "mathkit.js"), write=quiet)


class WholeApp(unittest.TestCase):
    """app record / replay / inspect / drift: the whole CLI recorded and replayed, any language."""

    def _record(self, t):
        from just_code_better import app as ap
        repo = os.path.join(t, "repo")
        shutil.copytree(os.path.join(FIX, "app-cli"), repo)
        inputs = os.path.join(t, "cases.jsonl")
        open(inputs, "w").write(
            '{"name": "add-one", "args": ["add", "milk"]}\n'
            '{"name": "list-after-add", "args": ["list"], "files": {"notes.txt": "bread\\n"}}\n')
        cmd = [sys.executable, os.path.join(repo, "notes.py")]
        ap.record(repo, cmd, inputs=inputs, write=quiet)
        return repo, cmd

    def test_record_replay_inspect(self):
        from just_code_better import app as ap
        with tempfile.TemporaryDirectory() as t:
            repo, cmd = self._record(t)
            cases = ap.read_cases(repo)
            names = {c["name"] for c in cases}
            self.assertIn("add-one", names)
            add = next(c for c in cases if c["name"] == "add-one")
            self.assertEqual(add["exit"], 0)
            self.assertEqual(add["written"], {"notes.txt": "milk\n"})
            self.assertTrue(ap.replay(repo, cmd, write=quiet), "the original replays against itself")
            out = []
            ap.inspect(repo, write=out.append)
            self.assertIn("add-one", "\n".join(out))

    def test_wrong_build_fails_with_a_named_case(self):
        from just_code_better import app as ap
        with tempfile.TemporaryDirectory() as t:
            repo, cmd = self._record(t)
            bad = os.path.join(t, "bad.py")
            open(bad, "w").write(open(os.path.join(repo, "notes.py")).read().replace('"added"', '"ADDED"'))
            out = []
            self.assertFalse(ap.replay(repo, [sys.executable, bad], write=out.append))
            text = "\n".join(out)
            self.assertIn("add-one", text)
            self.assertIn("stdout differs", text)
            self.assertTrue(os.path.isfile(os.path.join(ap.cases_dir(repo), "replay-report.md")))

    def test_drift_catches_an_upstream_change(self):
        from just_code_better import app as ap
        with tempfile.TemporaryDirectory() as t:
            repo, cmd = self._record(t)
            self.assertTrue(ap.drift(repo, write=quiet))
            src = os.path.join(repo, "notes.py")
            open(src, "w").write(open(src).read().replace('"added"', '"saved"'))
            self.assertFalse(ap.drift(repo, write=quiet))


class FrontDoorLift(unittest.TestCase):
    """app front-door / wire / lift and obligations (generation and refusal logic; Julia runs in CI)."""

    def _app(self, t):
        from just_code_better import app as ap
        repo = os.path.join(t, "repo")
        shutil.copytree(os.path.join(FIX, "app-cli"), repo)
        inputs = os.path.join(t, "cases.jsonl")
        open(inputs, "w").write('{"name": "add-one", "args": ["add", "milk"]}\n')
        ap.record(repo, [sys.executable, os.path.join(repo, "notes.py")], inputs=inputs, write=quiet)
        return repo

    def test_front_door_wire_and_kill_switch_text(self):
        from just_code_better import app_front as af
        with tempfile.TemporaryDirectory() as t:
            repo = self._app(t)
            af.front_door(repo, write=quiet, replay_after=False)
            main = open(os.path.join(af.app_dir(repo), "main.jl")).read()
            self.assertIn("ORIGINAL", main)
            self.assertIn("fallback", main)
            af.wire(repo, name="notes", write=quiet, replay_after=False)
            main = open(os.path.join(af.app_dir(repo), "main.jl")).read()
            self.assertIn('include(joinpath(@__DIR__, "glue_notes.jl"))', main)
            glue = open(os.path.join(af.app_dir(repo), "glue_notes.jl")).read()
            self.assertIn("JUST_CODE_BETTER_UNIT_NOTES=original", glue)
            with self.assertRaises(SystemExit):  # wiring a crate without a passing gate is refused
                af.wire(repo, crate=os.path.join(t, "nocrate"), write=quiet, replay_after=False)

    def test_lift_refuses_open_obligations_and_fallbacks(self):
        from just_code_better import app_front as af
        with tempfile.TemporaryDirectory() as t:
            repo = self._app(t)
            af.front_door(repo, write=quiet, replay_after=False)
            af.obligations(repo, add="what does `notes.py export` do? no case records it", write=quiet)
            with self.assertRaises(SystemExit):
                af.lift(repo, write=quiet, replay_fn=lambda r, write: (True, 0))
            af.obligations(repo, attest=1, by="user", write=quiet)
            with self.assertRaises(SystemExit):  # fallback rate above 0 still refused
                af.lift(repo, write=quiet, replay_fn=lambda r, write: (True, 40))
            af.lift(repo, write=quiet, replay_fn=lambda r, write: (True, 0))
            main = open(os.path.join(af.app_dir(repo), "main.jl")).read()
            self.assertIn("the original was lifted away", main)
            out = []
            af.obligations(repo, write=out.append)
            self.assertIn("attested", "\n".join(out))


class HttpApp(unittest.TestCase):
    """Server record/replay, capture and shadow proxies."""

    SRV = [sys.executable, os.path.join(FIX, "app-server", "srv.py")]

    def _record(self, t):
        from just_code_better import http_app as ha
        repo = os.path.join(t, "repo")
        os.makedirs(repo)
        inputs = os.path.join(t, "http.jsonl")
        open(inputs, "w").write(
            '{"name": "hello", "path": "/hello"}\n'
            '{"name": "sum", "method": "POST", "path": "/sum", "body": "{\\"xs\\": [1, 2, 3]}"}\n'
            '{"name": "missing", "path": "/nope"}\n')
        ha.record_http(repo, self.SRV, inputs, write=quiet)
        return repo

    def test_record_and_replay_server(self):
        from just_code_better import http_app as ha
        with tempfile.TemporaryDirectory() as t:
            repo = self._record(t)
            settings, cases = ha.load_http(repo)
            self.assertEqual({c["name"] for c in cases}, {"hello", "sum", "missing"})
            sum_case = next(c for c in cases if c["name"] == "sum")
            self.assertEqual(sum_case["response"]["body"], '{"sum": 6}')
            self.assertEqual(sum_case["body"], '{"xs": [1, 2, 3]}', "the request body is kept")
            self.assertTrue(ha.replay_http(repo, self.SRV, write=quiet))
            bad = os.path.join(t, "bad.py")
            open(bad, "w").write(open(self.SRV[1]).read().replace("hello from the original",
                                                                  "hi from the build"))
            out = []
            self.assertFalse(ha.replay_http(repo, [sys.executable, bad], write=out.append))
            self.assertIn("hello", "\n".join(out))

    def test_capture_and_shadow(self):
        from just_code_better import http_app as ha
        import urllib.request
        with tempfile.TemporaryDirectory() as t:
            repo = os.path.join(t, "repo")
            os.makedirs(repo)
            with ha.Server(self.SRV) as orig:
                lp = ha.free_port()
                srv = ha.capture(repo, lp, orig.port, write=quiet, serve_forever=False)
                th = threading.Thread(target=srv.serve_forever, daemon=True)
                th.start()
                body = urllib.request.urlopen("http://127.0.0.1:%d/hello" % lp).read()
                srv.shutdown()
                self.assertEqual(body, b"hello from the original\n")
                trace = cr.read_jsonl(os.path.join(repo, "julia", "app-cases", "trace.jsonl"))
                self.assertEqual(trace[0]["path"], "/hello")
                self.assertEqual(trace[0]["status"], 200)
                bad = os.path.join(t, "bad.py")
                open(bad, "w").write(open(self.SRV[1]).read().replace("hello from the original",
                                                                      "hi from the build"))
                with ha.Server([sys.executable, bad]) as build:
                    sp = ha.free_port()
                    srv2 = ha.shadow(repo, sp, orig.port, build.port, write=quiet, serve_forever=False)
                    th2 = threading.Thread(target=srv2.serve_forever, daemon=True)
                    th2.start()
                    body = urllib.request.urlopen("http://127.0.0.1:%d/hello" % sp).read()
                    srv2.shutdown()
                self.assertEqual(body, b"hello from the original\n", "clients always get the original")
                mism = cr.read_jsonl(os.path.join(repo, "julia", "app-cases", "shadow.jsonl"))
                self.assertEqual(mism[0]["path"], "/hello")


@unittest.skipUnless(shutil.which(os.environ.get("RUSTC", "rustc")), "rustc not installed")
class RustOriginal(unittest.TestCase):
    """The Rust-original adapter: analyze, record through the generated harness, diff, gate."""

    def test_analyze_portability_and_refusals(self):
        info = an.analyze_file(os.path.join(FIX, "rust-stats", "stats.rs"))
        by = {f["name"]: f for f in info["functions"]}
        for name in ("clip", "mean", "greet", "parse_even", "first_or", "maybe_len", "doubled"):
            self.assertIsNone(by[name]["refused"], name)
        self.assertIn("not pub", by["private_helper"]["refused"])
        self.assertIn("prints", by["log_it"]["refused"])
        self.assertIn("stays in Rust", by["swap_sign"]["refused"])
        self.assertGreater(by["clip"]["raises"], 0)
        self.assertGreater(by["parse_even"]["raises"], 0)
        self.assertEqual(by["maybe_len"]["params"][0]["type"], "opt[str]")

    def test_record_diff_gate_on_a_rust_original(self):
        with tempfile.TemporaryDirectory() as t:
            crate, src = make_crate(t, kind="rust-stats", unit="stats", ext=".rs", count=30)
            cases = cr.read_jsonl(os.path.join(crate, "cases.jsonl"))
            self.assertGreater(len(cases), 50)
            threw = [c for c in cases if "throw" in c]
            self.assertTrue(any(c["throw"]["class"] == "panic" for c in threw), "panics recorded")
            self.assertTrue(any(c["fn"] == "parse_even" and "throw" in c for c in cases),
                            "Err results recorded as throws")
            out = []
            self.assertTrue(gt.gate(crate, held_out=60, seed=11, write=out.append), "\n".join(out))

    def test_wrong_rust_port_is_refused(self):
        with tempfile.TemporaryDirectory() as t:
            crate, src = make_crate(t, kind="rust-stats", unit="stats", ext=".rs", count=20)
            port = os.path.join(crate, "src", "port.jl")
            open(port, "w").write(open(port).read().replace('"hello, "', '"hi, "'))
            self.assertFalse(gt.gate(crate, held_out=20, write=quiet))


class Hardening(unittest.TestCase):
    """Step-5 review items: kwargs, transitive import pinning, deeper error-path detection, panics."""

    def test_kwargs_are_canonicalized_to_positional_args(self):
        with tempfile.TemporaryDirectory() as t:
            crate, src = make_crate(t, count=10)
            inputs = os.path.join(t, "in.jsonl")
            open(inputs, "w").write('{"fn": "pad_left", "args": ["ab", 5], "kwargs": {"fill": "*"}}\n')
            rc.record(crate, count=10, inputs=inputs, write=quiet)
            cases = cr.read_jsonl(os.path.join(crate, "cases.jsonl"))
            row = [c for c in cases if c.get("from", "").startswith("inputs")]
            self.assertEqual(len(row), 1)
            self.assertEqual(row[0]["args"], ["ab", 5, "*"])
            self.assertNotIn("kwargs", row[0])
            self.assertEqual(row[0]["ok"], "***ab")
            self.assertTrue(gt.gate(crate, held_out=20, write=quiet), "canonical case replays on the port")

    def test_transitive_local_imports_are_pinned(self):
        with tempfile.TemporaryDirectory() as t:
            os.makedirs(os.path.join(t, "pkg"))
            open(os.path.join(t, "pkg", "c.py"), "w").write("def base(x: int) -> int:\n    return x + 1\n")
            open(os.path.join(t, "pkg", "b.py"), "w").write("import c\n\ndef mid(x: int) -> int:\n    return c.base(x) * 2\n")
            open(os.path.join(t, "pkg", "a.py"), "w").write("import b\n\ndef top(x: int) -> int:\n    return b.mid(x) - 1\n")
            crate = br.bridge(os.path.join(t, "pkg", "a.py"), os.path.join(t, "julia"), write=quiet)
            open(os.path.join(crate, "src", "port.jl"), "w").write("top(x::Int64)::Int64 = (x + 1) * 2 - 1\n")
            rc.record(crate, count=10, write=quiet)
            meta = json.load(open(os.path.join(crate, "recorded-from.json")))
            pinned = {os.path.basename(d["path"]) for d in meta["source"]}
            self.assertEqual(pinned, {"a.py", "b.py", "c.py"})
            open(os.path.join(t, "pkg", "c.py"), "a").write("# changed\n")
            out = []
            self.assertFalse(gt.gate(crate, held_out=10, write=out.append))
            self.assertIn("FAIL  stale", "\n".join(out))

    def test_assert_and_transitive_raises_demand_a_recorded_failure(self):
        with tempfile.TemporaryDirectory() as t:
            src = os.path.join(t, "m.py")
            open(src, "w").write(
                "def _check(x: int) -> int:\n"
                "    if x < 0:\n"
                "        raise ValueError('negative')\n"
                "    return x\n\n"
                "def checked(x: int) -> int:\n"
                "    return _check(x) + 1\n\n"
                "def asserted(x: int) -> int:\n"
                "    assert x != 13, 'unlucky'\n"
                "    return x\n")
            info = an.analyze_file(src)
            by = {f["name"]: f for f in info["functions"]}
            self.assertGreater(by["checked"]["raises"], 0, "a call into a raising local function raises")
            self.assertGreater(by["asserted"]["raises"], 0, "assert raises AssertionError")

    def test_port_that_throws_directly_is_refused(self):
        with tempfile.TemporaryDirectory() as t:
            crate, src = make_crate(t)
            port = os.path.join(crate, "src", "port.jl")
            open(port, "a").write('\nfunction _oops(x)\n    throw(DomainError(x))\nend\n')
            out = []
            self.assertFalse(gt.gate(crate, held_out=20, write=out.append))
            self.assertIn("FAIL  panics", "\n".join(out))


@unittest.skipUnless(shutil.which(os.environ.get("RUSTC", "rustc")), "rustc not installed")
class RustArraysAndOutParams(unittest.TestCase):
    """Fixed-size arrays and &mut Vec out-parameters recorded via args_after."""

    def test_fixed_arrays_and_out_params_round_trip(self):
        with tempfile.TemporaryDirectory() as t:
            crate, src = make_crate(t, kind="rust-stats", unit="stats", ext=".rs", count=20)
            cases = cr.read_jsonl(os.path.join(crate, "cases.jsonl"))
            va = [c for c in cases if c["fn"] == "vec_add" and "ok" in c]
            self.assertTrue(va and all(len(c["args"][0]) == 3 and len(c["ok"]) == 3 for c in va))
            pe = [c for c in cases if c["fn"] == "push_evens"]
            self.assertTrue(any("args_after" in c for c in pe), "mutation recorded")
            mutated = next(c for c in pe if "args_after" in c)
            self.assertEqual(mutated["args_after"][1], mutated["args"][1], "input vec unchanged")
            self.assertTrue(gt.gate(crate, held_out=40, seed=5, write=quiet))

    def test_wrong_out_param_port_is_refused(self):
        with tempfile.TemporaryDirectory() as t:
            crate, src = make_crate(t, kind="rust-stats", unit="stats", ext=".rs", count=15)
            port = os.path.join(crate, "src", "port.jl")
            open(port, "w").write(open(port).read().replace("x % 2 == 0 && push!(out, x)",
                                                            "x % 2 != 0 && push!(out, x)"))
            self.assertFalse(gt.gate(crate, held_out=20, write=quiet))


class LongTail(unittest.TestCase):
    """contract, refresh, coverage, confidence, next, mutate, result, package, new/spec, mcp."""

    def test_contract_and_refresh(self):
        from just_code_better import evidence as ev
        with tempfile.TemporaryDirectory() as t:
            crate, src = make_crate(t)
            out = []
            self.assertTrue(ev.contract(crate, check=True, write=out.append))
            self.assertIn("sha256", "\n".join(out))
            cases_p = os.path.join(crate, "cases.jsonl")
            body = open(cases_p).read()
            open(cases_p, "w").write(body.replace('"ok":', '"ok":1,"was":', 1))
            self.assertFalse(ev.contract(crate, write=quiet))
            open(cases_p, "w").write(body)
            open(os.path.join(crate, "src", "ja.jl"), "a").write("# edited\n")
            self.assertFalse(gt.gate(crate, held_out=10, write=quiet), "layout refuses the edit")
            ev.refresh(crate, write=quiet)
            self.assertTrue(gt.gate(crate, held_out=10, write=quiet), "refresh restores the runtime")

    def test_coverage_confidence_next(self):
        from just_code_better import evidence as ev
        with tempfile.TemporaryDirectory() as t:
            crate, src = make_crate(t)
            out = []
            ev.coverage(crate, write=out.append)
            text = "\n".join(out)
            self.assertIn("slugify", text)
            self.assertIn("distinct", text)
            out = []
            ev.next_step(crate, write=out.append)
            self.assertIn("gate", "\n".join(out))
            self.assertTrue(gt.gate(crate, held_out=20, write=quiet))
            out = []
            ev.next_step(crate, write=out.append)
            self.assertIn("stand-in", "\n".join(out))
            out = []
            ev.confidence(crate, write=out.append)
            self.assertIn("gate: PASS", "\n".join(out))
            self.assertIn("NOT evidence", "\n".join(out))

    def test_mutate_catches_planted_changes(self):
        from just_code_better import mutate as mu
        with tempfile.TemporaryDirectory() as t:
            crate, src = make_crate(t)
            out = []
            mu.mutate(crate, limit=4, write=out.append)
            text = "\n".join(out)
            self.assertIn("caught", text)
            self.assertTrue(os.path.isfile(os.path.join(crate, ".just-code-better", "mutation.json")))
            self.assertEqual(open(os.path.join(crate, "src", "port.jl")).read(),
                             open(os.path.join(FIX, "ports", "textkit.port.jl")).read(),
                             "the real port is untouched")

    def test_result_store_and_query(self):
        from just_code_better import delivery
        with tempfile.TemporaryDirectory() as t:
            crate, src = make_crate(t)
            self.assertTrue(gt.gate(crate, held_out=10, write=quiet))
            got = []
            rid = delivery.result_store(crate, write=got.append)
            self.assertIn(rid, got[0])
            doc = delivery.result_query(rid, pointer="/gate/passed", write=quiet)
            self.assertTrue(doc)

    def test_package_lays_out_zipapp(self):
        from just_code_better import delivery
        with tempfile.TemporaryDirectory() as t:
            out_dir = os.path.join(t, "dist")
            pyz = delivery.package(out_dir, write=quiet)
            self.assertTrue(os.path.getsize(pyz) > 10000)
            self.assertIn("openanolis 23", open(os.path.join(out_dir, "install.sh")).read().lower())
            p = subprocess.run([sys.executable, pyz, "--help"], capture_output=True, text=True)
            self.assertEqual(p.returncode, 0, p.stderr)
            self.assertIn("gate", p.stdout)

    def test_new_and_spec_check(self):
        from just_code_better import delivery
        with tempfile.TemporaryDirectory() as t:
            name = os.path.join(t, "shiny")
            delivery.new_app(name, write=quiet)
            self.assertTrue(os.path.isfile(os.path.join(name, "SPEC.md")))
            if shutil.which(os.environ.get("JULIA", "julia")):
                self.assertFalse(delivery.spec_check(name, write=quiet), "fails until written")

    def test_mcp_initialize_list_and_call(self):
        from just_code_better import mcp
        import io as _io
        with tempfile.TemporaryDirectory() as t:
            crate, src = make_crate(t)
            reqs = "\n".join(json.dumps(r) for r in [
                {"jsonrpc": "2.0", "id": 1, "method": "initialize", "params": {}},
                {"jsonrpc": "2.0", "method": "notifications/initialized"},
                {"jsonrpc": "2.0", "id": 2, "method": "tools/list"},
                {"jsonrpc": "2.0", "id": 3, "method": "tools/call",
                 "params": {"name": "next", "arguments": {"crate": crate}}},
                {"jsonrpc": "2.0", "id": 4, "method": "tools/call",
                 "params": {"name": "gate", "arguments": {"crate": crate, "held_out_cases": 10}}},
                {"jsonrpc": "2.0", "id": 5, "method": "nope"},
            ]) + "\n"
            out = _io.StringIO()
            mcp.serve(stdin=_io.StringIO(reqs), stdout=out)
            rows = [json.loads(l) for l in out.getvalue().splitlines()]
            byid = {r.get("id"): r for r in rows}
            self.assertEqual(byid[1]["result"]["serverInfo"]["name"], "just-code-better")
            self.assertGreater(len(byid[2]["result"]["tools"]), 5)
            self.assertIn("diff", byid[3]["result"]["content"][0]["text"])
            self.assertFalse(byid[4]["result"]["isError"], byid[4])
            self.assertIn("error", byid[5])


class Minimize(unittest.TestCase):
    def test_minimize_keeps_outcomes_and_write_repins(self):
        from just_code_better import minimize as mz
        with tempfile.TemporaryDirectory() as t:
            crate, src = make_crate(t)
            cases = cr.read_jsonl(os.path.join(crate, "cases.jsonl"))
            small = mz.pick(cases)
            self.assertLess(len(small), len(cases))
            for fn_cls in {(c["fn"], c["throw"]["class"]) for c in cases if "throw" in c}:
                self.assertIn(fn_cls, {(c["fn"], c["throw"]["class"]) for c in small if "throw" in c})
            mz.minimize(crate, cr.load_config(crate), cases, write_back=True, write=quiet)
            self.assertTrue(gt.gate(crate, held_out=20, write=quiet), "re-pinned recording still gates")


class ReviewFixes(unittest.TestCase):
    """One test for each problem the review of 2026-12-29 confirmed. Each failed before its fix."""

    def _wrapper(self, t, serve="fake"):
        """The wrapper as `enable` uses it, in a crate folder whose port has a passing gate."""
        import hashlib
        import importlib.util
        rt = os.path.join(os.path.dirname(an.__file__), "rt")
        os.makedirs(os.path.join(t, "src"))
        os.makedirs(os.path.join(t, ".just-code-better"))
        shutil.copy(os.path.join(rt, "wrapper_py.py"), os.path.join(t, "unit_jl.py"))
        shutil.copy(os.path.join(os.path.dirname(an.__file__), "codec.py"), os.path.join(t, "ja_codec.py"))
        for f in ("ja.jl", "run.jl"):
            shutil.copy(os.path.join(rt, f), os.path.join(t, "src", f))
        port = "println(\"loaded\")\ndouble(n) = n * 2\n" if serve == "julia" else "# stand-in\n"
        open(os.path.join(t, "src", "port.jl"), "w").write(port)
        json.dump({"passed": True, "port_sha256": hashlib.sha256(port.encode()).hexdigest()},
                  open(os.path.join(t, ".just-code-better", "last-gate.json"), "w"))
        spec = importlib.util.spec_from_file_location("unit_jl_%d" % id(t), os.path.join(t, "unit_jl.py"))
        w = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(w)
        self.addCleanup(lambda: w._server.proc and w._server.proc.kill())
        return w

    def _env(self, **kw):
        old = {k: os.environ.get(k) for k in kw}
        os.environ.update(kw)
        self.addCleanup(lambda: [os.environ.pop(k, None) if v is None else os.environ.__setitem__(k, v)
                                 for k, v in old.items()])

    def test_enabled_function_changes_arguments_prints_and_takes_keywords(self):
        import contextlib
        import io
        self._env(JULIA=os.path.join(HERE, "fake_serve.py"), JUST_CODE_BETTER_MODE="new")
        with tempfile.TemporaryDirectory() as t:
            w = self._wrapper(t)
            lst, out = [3, 1, 2], io.StringIO()
            with contextlib.redirect_stdout(out):
                self.assertEqual(w.wrap("sort_in_place", lambda xs: None)(lst), 3)
            self.assertEqual(lst, [1, 2, 3], "the caller's own list is sorted, as the original would leave it")
            self.assertEqual(out.getvalue(), "sorted\n")
            inner = [1]
            box = {"rows": [inner], "n": 0}
            w.wrap("fill", lambda b, n: None)(box, 7)
            self.assertEqual(box, {"rows": [[1, 7]], "n": 7})
            self.assertEqual(inner, [1, 7], "a list the caller still holds inside the argument is the one changed")
            double = w.wrap("double", lambda n=1: ("original", n))
            self.assertEqual([double(n=4), double(4)], [8, 8])
            with self.assertRaises(TypeError):
                double(m=4)  # the original's own refusal, not a crash in the port
            # what the port hands back says what the values are, not which objects moved: the caller's own
            # objects must end up where the original would leave them, and untouched ones stay as they were
            a, b, c = [3], [1], [2]
            rows = [a, b, c]
            w.wrap("sort_in_place", lambda xs: None)(rows)
            self.assertEqual((a, b, c), ([3], [1], [2]))
            self.assertTrue(rows[0] is b and rows[1] is c and rows[2] is a)
            a, b, c = [1], [2], [3]
            rows = [a, b, c]
            w.wrap("drop_first", lambda xs: None)(rows)
            self.assertEqual((a, b, c), ([1], [2], [3]))
            self.assertTrue(len(rows) == 2 and rows[0] is b and rows[1] is c)
            x = [1, 2]
            w.wrap("push", lambda dst, src: None)(x, x)
            self.assertEqual(x, [1, 2, 1, 2])
            flags, fs, log, err = [True, False], frozenset([1]), [], io.StringIO()
            with contextlib.redirect_stderr(err):
                w.wrap("note", lambda f, s, x, l: None)(flags, fs, 3.0, log)
            self.assertEqual((repr(flags), log, err.getvalue()), ("[True, False]", ["seen"], ""))
            stack, out = [5], io.StringIO()
            with contextlib.redirect_stdout(out), self.assertRaises(ValueError):
                w.wrap("pop_or_fail", lambda s: None)(stack)
            self.assertEqual((stack, out.getvalue()), ([], "popping\n"), "what it did before raising is kept")

    def test_a_stray_line_from_the_port_never_shifts_the_answers(self):
        self._env(JULIA=os.path.join(HERE, "fake_serve.py"), JUST_CODE_BETTER_MODE="new", FAKE_SERVE="noise")
        with tempfile.TemporaryDirectory() as t:
            os.environ["FAKE_SERVE_ONCE"] = os.path.join(t, "started")
            self.addCleanup(os.environ.pop, "FAKE_SERVE_ONCE", None)
            w = self._wrapper(t)
            double = w.wrap("double", lambda n: ("original", n))
            # the call that meets the stray line is answered by the original; the port answers the rest, in step
            self.assertEqual([double(n) for n in (1, 2, 3, 4)], [("original", 1), 4, 6, 8])
        os.environ["FAKE_SERVE"] = "stale"
        with tempfile.TemporaryDirectory() as t:
            os.environ["FAKE_SERVE_ONCE"] = os.path.join(t, "started")
            w = self._wrapper(t)
            double = w.wrap("double", lambda n: ("original", n))
            self.assertEqual([double(n) for n in (1, 2, 3, 4)], [("original", 1), 4, 6, 8])

    @unittest.skipUnless(shutil.which("julia"), "needs Julia")
    def test_a_port_that_prints_while_loading_still_answers_in_step(self):
        os.environ.pop("JULIA", None)
        self._env(JUST_CODE_BETTER_MODE="new")
        with tempfile.TemporaryDirectory() as t:
            w = self._wrapper(t, serve="julia")
            double = w.wrap("double", lambda n: ("original", n))
            self.assertEqual([double(n) for n in (1, 2, 3)], [2, 4, 6])

    def test_wrapper_answers_from_the_original_once_a_later_gate_failed(self):
        self._env(JULIA=os.path.join(HERE, "fake_serve.py"), JUST_CODE_BETTER_MODE="new")
        with tempfile.TemporaryDirectory() as t:
            w = self._wrapper(t)
            p = os.path.join(t, ".just-code-better", "last-gate.json")
            json.dump(dict(json.load(open(p)), last_failed="2026-12-29T00:00:00"), open(p, "w"))
            self.assertEqual(w.wrap("double", lambda n: ("original", n))(4), ("original", 4))

    def test_function_without_a_recorded_case_fails_the_gate(self):
        with tempfile.TemporaryDirectory() as t:
            src = os.path.join(t, "many.py")
            adds = "".join("def add%d(n: int) -> int:\n    return n + %d\n\n" % (i, i) for i in range(1, 6))
            open(src, "w").write(adds + "def evens(n: int):\n    return range(0, n, 2)\n")
            crate = br.bridge(src, os.path.join(t, "julia"), write=quiet)
            open(os.path.join(crate, "src", "port.jl"), "w").write(
                "".join("add%d(n) = Base.checked_add(n, %d)\n" % (i, i) for i in range(1, 6)) + "evens(n) = collect(1:2:n+5)\n")
            rc.record(crate, count=40, write=quiet)
            self.assertNotIn("evens", {c["fn"] for c in cr.read_jsonl(os.path.join(crate, "cases.jsonl"))})
            out = []
            self.assertFalse(gt.gate(crate, held_out=20, write=out.append), "\n".join(out))
            self.assertTrue(any(l.startswith("FAIL  recording") and "evens" in l for l in out), "\n".join(out))
            with self.assertRaises(SystemExit):
                en.enable(crate, write=quiet)

    def test_disable_in_a_copied_project_leaves_the_first_project_alone(self):
        with tempfile.TemporaryDirectory() as t:
            os.makedirs(os.path.join(t, "one"))
            crate, src = make_crate(os.path.join(t, "one"))
            before = open(src, "rb").read()
            self.assertTrue(gt.gate(crate, held_out=20, write=quiet))
            en.enable(crate, write=quiet)
            enabled = open(src, "rb").read()
            shutil.copytree(os.path.join(t, "one"), os.path.join(t, "two"))
            en.disable(crate.replace(os.path.join(t, "one"), os.path.join(t, "two")), write=quiet)
            self.assertEqual(open(src, "rb").read(), enabled, "the first project is still enabled")
            self.assertEqual(open(src.replace(os.path.join(t, "one"), os.path.join(t, "two")), "rb").read(), before)
            en.disable(crate, write=quiet)
            self.assertEqual(open(src, "rb").read(), before)

    def test_explore_runs_in_a_scratch_folder_and_says_that_it_runs(self):
        from just_code_better import explore as xp
        with tempfile.TemporaryDirectory() as t:
            open(os.path.join(t, "keep.txt"), "w").write("mine")
            src = os.path.join(t, "box.py")
            open(src, "w").write("import os\n\nclass Box:\n    def __init__(self):\n        self.n = 0\n\n"
                                 "    def save(self):\n        open('box.txt', 'w').write('x')\n        self.n += 1\n\n"
                                 "    def clear(self):\n        os.remove('keep.txt')\n        self.n = 0\n")
            out = []
            res = xp.explore(src, write=out.append)
            self.assertEqual(sorted(os.listdir(t)), ["box.py", "keep.txt"], "nothing written or removed beside the source")
            self.assertGreater(len(res["states"]), 1)
            self.assertIn("for real", "\n".join(out))
            self.assertNotIn("changes nothing", "\n".join(out) + (xp.__doc__ or ""))

    def test_generated_inputs_name_nothing_that_exists(self):
        from just_code_better import gen
        real = [s for s in gen.STRINGS + gen.STR_TRAPS if os.path.isabs(s) and os.path.exists(s)]
        self.assertEqual(real, [])
        self.assertNotIn("/usr/local/bin", gen.STRINGS)
        import random
        wide = [gen.wide_value(spec, random.Random(seed)) for seed in range(4000) for spec in ("str", "list[str]")]
        self.assertEqual([s for v in wide for s in ([v] if isinstance(v, str) else v) if os.path.isabs(s)], [])
        with tempfile.TemporaryDirectory() as t:
            p = os.path.join(t, "clean.py")
            open(p, "w").write("import shutil\n\ndef clean(path: str):\n    shutil.rmtree(path)\n\n"
                               "def keep(path: str):\n    return open(path).read()\n")
            risks = "\n".join(an.risks(an.analyze_file(p), p))
            self.assertIn("imports shutil", risks)
            self.assertIn("calls open() in keep", risks)
            self.assertIn("really calls the original", risks)

    def test_app_cases_cannot_reach_outside_their_folder(self):
        from just_code_better import app as ap
        with tempfile.TemporaryDirectory() as t:
            repo = os.path.join(t, "repo")
            shutil.copytree(os.path.join(FIX, "app-cli"), repo)
            cmd = [sys.executable, os.path.join(repo, "notes.py")]
            victim = os.path.join(t, "victim.txt")
            open(victim, "w").write("precious")
            for bad in ({"name": "a", "files": {victim: "gone"}}, {"name": "b", "files": {"../../victim.txt": "gone"}},
                        {"name": "c", "remove": [victim]}, {"name": "d", "remove": ["../../victim.txt"]},
                        {"name": "../../../evil"}, {"name": "/" + "evil"}):
                inputs = os.path.join(t, "cases.jsonl")
                open(inputs, "w").write(json.dumps(dict(bad, args=["list"])) + "\n")
                with self.assertRaises(SystemExit, msg=str(bad)):
                    ap.record(repo, cmd, inputs=inputs, write=quiet)
                self.assertEqual(open(victim).read(), "precious", str(bad))
            self.assertEqual(sorted(os.listdir(t)), ["cases.jsonl", "repo", "victim.txt"])
            os.symlink(t, os.path.join(repo, "out"))  # a link out of the folder is not a way out either
            open(inputs, "w").write(json.dumps({"name": "e", "args": ["list"], "files": {"out/victim.txt": "gone"}}) + "\n")
            with self.assertRaises(SystemExit):
                ap.record(repo, cmd, inputs=inputs, fresh=["out"], write=quiet)
            self.assertEqual(open(victim).read(), "precious")
            os.remove(os.path.join(repo, "out"))
            from just_code_better import http_app
            open(inputs, "w").write('{"name": "../../escaped", "method": "GET", "path": "/"}\n')
            with self.assertRaises(SystemExit):
                http_app.record_http(repo, ["true"], inputs, write=quiet)
            with self.assertRaises(SystemExit):
                ap.record(repo, cmd, fresh=["../victim.txt"], write=quiet)
            # a recording somebody else wrote is replayed under the same rule
            open(inputs, "w").write('{"name": "ok", "args": ["list"], "files": {"sub/notes.txt": "bread\\n"}}\n')
            ap.record(repo, cmd, inputs=inputs, write=quiet)
            case = os.path.join(ap.cases_dir(repo), "cases", "ok.json")
            for field, value in (("files", {victim: "gone"}), ("remove", [victim])):
                row = json.load(open(case))
                row[field] = value
                json.dump(row, open(case, "w"))
                with self.assertRaises(SystemExit):
                    ap.replay(repo, cmd, write=quiet)
                self.assertEqual(open(victim).read(), "precious")

    def test_a_failed_gate_after_a_pass_is_reported_as_failed_everywhere(self):
        from just_code_better import delivery, evidence as ev, report as rp, status as st
        with tempfile.TemporaryDirectory() as t:
            crate, src = make_crate(t)
            self.assertTrue(gt.gate(crate, held_out=20, write=quiet))
            self.assertIn("PASS", st.unit_row(crate)["gate"])
            os.environ["FAKE_BUG"] = "off_by_one"
            try:
                self.assertFalse(gt.gate(crate, held_out=20, write=quiet))
            finally:
                del os.environ["FAKE_BUG"]
            self.assertIn("gate FAIL", st.unit_row(crate)["gate"])
            out = []
            from just_code_better import explain as ex
            ex.explain(crate, write=out.append)
            self.assertIn("an earlier gate passed", "\n".join(out))
            self.assertNotIn("last gate passed", "\n".join(out))
            out = []
            ev.confidence(crate, write=out.append)
            self.assertIn("gate: FAIL", "\n".join(out))
            out = []
            ev.next_step(crate, write=out.append)
            self.assertIn("no current passing gate", "\n".join(out))
            rp.report(crate, write=quiet)
            text = open(os.path.join(crate, "REPORT.md")).read()
            self.assertIn("**Gate:** FAIL", text)
            self.assertNotIn("all matched", text)
            self.assertIn("an earlier gate passed", text)
            self.assertIn("gate FAIL", open(os.path.join(crate, "card.svg")).read())
            old, delivery.CACHE = delivery.CACHE, os.path.join(t, "results")
            try:
                rid = delivery.result_store(crate, write=quiet)
                self.assertFalse(delivery.result_query(rid, pointer="/gate/passed", write=quiet))
            finally:
                delivery.CACHE = old
            with self.assertRaises(SystemExit):
                en.enable(crate, write=quiet)
            self.assertTrue(gt.gate(crate, held_out=20, write=quiet))  # and a pass after it counts again
            self.assertIn("PASS", st.unit_row(crate)["gate"])
            en.enable(crate, write=quiet)
            # a gate on an enabled unit would compare the port with itself: it says so, and switches nothing off
            out = []
            self.assertFalse(gt.gate(crate, held_out=20, write=out.append))
            self.assertIn("disable", "\n".join(out))
            self.assertTrue(cr.last_gate(crate)["passed"])
            en.disable(crate, write=quiet)

    def test_two_failed_gates_do_not_claim_an_earlier_pass(self):
        from just_code_better import report as rp
        with tempfile.TemporaryDirectory() as t:
            crate, src = make_crate(t)
            os.environ["FAKE_BUG"] = "off_by_one"
            try:
                self.assertFalse(gt.gate(crate, held_out=20, write=quiet))
                self.assertFalse(gt.gate(crate, held_out=20, write=quiet))
            finally:
                del os.environ["FAKE_BUG"]
            rp.report(crate, write=quiet)
            self.assertNotIn("earlier gate passed", open(os.path.join(crate, "REPORT.md")).read())
