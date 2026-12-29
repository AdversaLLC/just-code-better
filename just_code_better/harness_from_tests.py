"""Harvests INPUTS from the original's own test suite: wraps the unit's functions, runs the tests
beside the original (unittest discovery, test*.py), and writes every distinct call's arguments.

usage: python3 harness_from_tests.py MODULE.py NAMES_JSON OUT.jsonl

Only the arguments are kept. The outputs come from the normal recording path afterwards, with its
double-run stability check, so a wrong expectation in a test cannot plant a wrong recording.
"""
import io
import json
import os
import sys
import unittest

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)) + "/..")
from just_code_better.codec import Unencodable, dumps, enc  # noqa: E402
from just_code_better.harness_py import load  # noqa: E402


def main():
    mod_path, names_json, out_path = sys.argv[1:4]
    names = json.loads(names_json)
    mod = load(mod_path)
    seen, rows = set(), []

    def wrap(name, fn):
        def recorder(*args, **kwargs):
            try:
                pos = list(args)
                if kwargs:
                    import inspect
                    bound = inspect.signature(fn).bind(*args, **kwargs)
                    bound.apply_defaults()
                    pos = list(bound.arguments.values())
                encoded = enc(pos)
                key = dumps([name, encoded])
                if key not in seen:
                    seen.add(key)
                    rows.append({"fn": name, "args": encoded})
            except (Unencodable, TypeError):
                pass
            return fn(*args, **kwargs)
        return recorder

    originals = {}
    for n in names:
        if hasattr(mod, n):
            originals[n] = getattr(mod, n)
            setattr(mod, n, wrap(n, originals[n]))

    start = os.path.dirname(os.path.abspath(mod_path))
    buf = io.StringIO()
    try:
        suite = unittest.defaultTestLoader.discover(start, pattern="test*.py")
        result = unittest.TextTestRunner(stream=buf, verbosity=0).run(suite)
        status = "tests: %d run, %d failed, %d errors" % (
            result.testsRun, len(result.failures), len(result.errors))
    except Exception as e:  # noqa: BLE001 - a broken test suite still yields the calls made before it broke
        status = "tests: discovery or run failed (%s: %s)" % (type(e).__name__, e)
    for n, fn in originals.items():
        setattr(mod, n, fn)
    with open(out_path, "w", encoding="utf-8") as f:
        for r in rows:
            f.write(dumps(r) + "\n")
    print(status, file=sys.stderr)


if __name__ == "__main__":
    main()
