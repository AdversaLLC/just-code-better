"""Explores every state a class of the ORIGINAL reaches: construct, then call every method on small
shared arguments in every state found, breadth first, within bounds. Prints JSON. The methods really
run (the caller starts this in an empty scratch folder); the object graph is rebuilt by replaying the
call sequence for every probe.

usage: python3 harness_explore.py MODULE.py [CLASS]
"""
import inspect
import json
import os
import sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)) + "/..")
from just_code_better.codec import Unencodable, dumps, enc  # noqa: E402
from just_code_better.harness_py import load  # noqa: E402

SMALL = {"str": ["a", ""], "int": [0, 2], "float": [0.0, 1.5], "bool": [True], "list": [[]], "dict": [{}]}
MAX_STATES = 200
MAX_DEPTH = 5


def args_for(fn):
    """One small argument tuple per parameter combination (first value of each pool; a second probe
    with the alternates when every parameter has one)."""
    try:
        sig = inspect.signature(fn)
    except (TypeError, ValueError):
        return [()]
    pools = []
    for name, p in sig.parameters.items():
        if name == "self" or p.kind in (p.VAR_POSITIONAL, p.VAR_KEYWORD):
            continue
        if p.default is not p.empty:
            continue
        ann = getattr(p.annotation, "__name__", str(p.annotation))
        pools.append(SMALL.get(ann, SMALL["int"]))
    if not pools:
        return [()]
    first = tuple(p[0] for p in pools)
    second = tuple(p[1 % len(p)] for p in pools)
    return [first] + ([second] if second != first else [])


def state_of(obj):
    try:
        return dumps(enc({k: v for k, v in sorted(vars(obj).items()) if not k.startswith("_")}))
    except (Unencodable, TypeError):
        return repr(sorted(vars(obj).keys()))


def replay(cls, ctor_args, seq):
    obj = cls(*ctor_args)
    for name, args in seq:
        try:
            getattr(obj, name)(*args)
        except Exception:  # noqa: BLE001 - a raising transition still leaves a state to read
            pass
    return obj


def main():
    mod_path = sys.argv[1]
    want = sys.argv[2] if len(sys.argv) > 2 else None
    mod = load(mod_path)
    classes = [(n, c) for n, c in vars(mod).items()
               if inspect.isclass(c) and c.__module__ == mod.__name__ and (not want or n == want)]
    if not classes:
        print(json.dumps({"error": "no class %sfound in %s" % (("named %s " % want) if want else "",
                                                               os.path.basename(mod_path))}))
        return
    name, cls = classes[0]
    methods = [n for n, m in inspect.getmembers(cls, callable) if not n.startswith("_")]
    ctors = args_for(cls.__init__) if hasattr(cls, "__init__") else [()]
    states = {}  # state -> {"seq": [...], "fields": ...}
    transitions = {m: 0 for m in methods}
    frontier = []
    for ca in ctors:
        try:
            obj = cls(*ca)
        except Exception as e:  # noqa: BLE001
            print(json.dumps({"error": "constructor failed: %s: %s" % (type(e).__name__, e)}))
            return
        s = state_of(obj)
        if s not in states:
            states[s] = {"seq": [], "ctor": list(ca)}
            frontier.append((ca, [], s))
    depth = 0
    while frontier and depth < MAX_DEPTH and len(states) < MAX_STATES:
        depth += 1
        nxt = []
        for ca, seq, _s in frontier:
            for m in methods:
                for args in args_for(getattr(cls, m)):
                    obj = replay(cls, ca, seq)
                    try:
                        getattr(obj, m)(*args)
                    except Exception:  # noqa: BLE001
                        pass
                    s2 = state_of(obj)
                    if s2 not in states:
                        transitions[m] += 1
                        states[s2] = {"seq": [[n, list(a)] for n, a in seq] + [[m, list(args)]],
                                      "ctor": list(ca)}
                        nxt.append((ca, seq + [(m, args)], s2))
        frontier = nxt
    print(json.dumps({"class": name, "methods": methods,
                      "states": [{"fields": json.loads(k) if k.startswith("{") else k, **v}
                                 for k, v in states.items()],
                      "transitions": transitions, "bounded": len(states) >= MAX_STATES}))


if __name__ == "__main__":
    main()
