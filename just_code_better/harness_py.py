"""Runs the ORIGINAL Python module on recorded-form cases and writes what each call did.

usage: python3 harness_py.py MODULE.py CASES.jsonl OUT.jsonl [--pin-clock]

For every case: the return value or the thrown class and message, the arguments after the call
(only when they changed) and what it printed. Each case runs twice; a case whose two runs differ
(randomness, the clock) is written as {"unstable": true} and record drops it."""
import contextlib
import copy
import importlib.util
import io
import json
import os
import signal
import sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)) + "/..")
from just_code_better.codec import Unencodable, dec, dumps, enc  # noqa: E402


def load(path):
    path = os.path.abspath(path)
    sys.path.insert(0, os.path.dirname(path))
    name = os.path.splitext(os.path.basename(path))[0]
    spec = importlib.util.spec_from_file_location(name, path)
    mod = importlib.util.module_from_spec(spec)
    sys.modules[name] = mod
    spec.loader.exec_module(mod)
    return mod


PINNED = False
_EPOCH = 1700000000.0
_STATE = {"t": _EPOCH}


def _tick():
    _STATE["t"] += 0.001
    return _STATE["t"]


def pin_clock_and_random():
    """Make the clock and randomness deterministic for the recorded run: the clock starts at a fixed
    epoch and ticks 1ms per reading; the clock and `random` are reset before every call (`reset_pins`),
    so the recording does not depend on case order or count."""
    global PINNED
    PINNED = True
    os.environ["TZ"] = "UTC"
    import datetime as _dt
    import time as _time

    _time.time = _tick
    _time.time_ns = lambda: int(_tick() * 1e9)
    _time.monotonic = _tick
    _time.monotonic_ns = lambda: int(_tick() * 1e9)
    _time.perf_counter = _tick
    _time.perf_counter_ns = lambda: int(_tick() * 1e9)

    class _Pinned(_dt.datetime):
        @classmethod
        def now(cls, tz=None):
            return cls.fromtimestamp(_tick(), tz) if tz else cls.utcfromtimestamp(_tick())

        @classmethod
        def today(cls):
            return cls.utcfromtimestamp(_tick())

        @classmethod
        def utcnow(cls):
            return cls.utcfromtimestamp(_tick())

    _dt.datetime = _Pinned
    reset_pins()


def reset_pins():
    """Before every call, so a recording does not depend on case order or count."""
    if not PINNED:
        return
    import random as _random
    _random.seed(0)
    _STATE["t"] = _EPOCH


class Timeout(Exception):
    pass


def _alarm(_s, _f):
    raise Timeout()


def once(fn, case):
    reset_pins()
    args = dec(case["args"])
    kwargs = dec(case.get("kwargs", {}))
    canon = None
    if kwargs:  # canonical positional form, defaults applied: ports stay positional
        import inspect
        bound = inspect.signature(fn).bind(*args, **kwargs)
        bound.apply_defaults()
        args, kwargs = list(bound.arguments.values()), {}
        canon = enc(copy.deepcopy(args))
    before = enc(copy.deepcopy(args))
    buf = io.StringIO()
    result = {}
    old = signal.signal(signal.SIGALRM, _alarm)
    signal.alarm(5)
    try:
        with contextlib.redirect_stdout(buf):
            try:
                r = fn(*args, **kwargs)
            except (Timeout, MemoryError):
                raise
            except Exception as e:  # noqa: BLE001 - the original's error is the data
                result["throw"] = {"class": type(e).__name__, "message": str(e)}
            else:
                # outside the catch: a result that cannot be recorded is not an error the original raised
                result["ok"] = enc(r)
    finally:
        signal.alarm(0)
        signal.signal(signal.SIGALRM, old)
    after = enc(args)
    if after != before:
        result["args_after"] = after
    out = buf.getvalue()
    if out:
        result["stdout"] = out
    if canon is not None:
        result["args_canon"] = canon
    return result


def main():
    mod_path, cases_path, out_path = sys.argv[1:4]
    try:  # a recorded call must not be able to take the machine down (e.g. "-" * 2**53)
        import resource
        resource.setrlimit(resource.RLIMIT_AS, (1 << 30, 1 << 30))
    except (ImportError, ValueError, OSError):
        pass
    if "--pin-clock" in sys.argv:
        pin_clock_and_random()
    mod = load(mod_path)
    with open(cases_path, encoding="utf-8") as f, open(out_path, "w", encoding="utf-8") as out:
        for line in f:
            if not line.strip():
                continue
            case = json.loads(line)
            res = {"id": case["id"]}
            try:
                fn = getattr(mod, case["fn"])
                a = once(fn, case)
                b = once(fn, case)
                if dumps(a) != dumps(b):
                    res["unstable"] = True
                else:
                    res.update(a)
            except Timeout:
                res["unrecordable"] = "timeout"
            except MemoryError:
                res["unrecordable"] = "needs more than 1 GiB"
            except Unencodable as e:
                res["unrecordable"] = str(e)
            except Exception as e:  # noqa: BLE001
                res["unrecordable"] = "%s: %s" % (type(e).__name__, e)
            out.write(dumps(res) + "\n")


if __name__ == "__main__":
    main()
