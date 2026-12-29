"""Case generation from a parameter's type, the way rust-anything's record draws inputs.

Type spec strings: str int float bool bytes any, list[T], opt[T], lit[<json list>].
Every value returned is already in recording form (markers for NaN, -0, bytes)."""
import hashlib
import json
import random

from .codec import enc

STRINGS = [
    "", "a", "A", "abc", "ABC", "aBc", " ", "  padded  ", "\t\n", "a.b.c", "a:b:c", "a,b,,c",
    "/no-such-folder/a/b", "*.txt", "{name}", "hello world", "Hello, World!", "straße", "İstanbul",
    "ΑΣ", "日本語", "😀", "👍🏽", "é", "﻿bom", "0", "-1", "3.14", "1e3", "null",
    "line1\nline2", "x" * 40,
]
# No entry may name something that exists on a real computer: an original that deletes, lists or writes what it
# is given gets these for real. Plain names land in the scratch folder the original runs in; a full path would not.
STR_TRAPS = ["café", "日本語テキスト", "👨‍👩‍👧", "a b", "ı", "²½①", "Ⅷ", "𝒜", "१२३", "٣٤"]
INTS = [0, 1, -1, 2, 7, 42, 100, -100, 255, 2**31 - 1, -2**31, 2**53, 9223372036854775807]
INT_TRAPS = [-7, 2**31, -2**31 - 1, 2**53 + 1, -9223372036854775807]
FLOATS = [0.0, -0.0, 1.0, -1.0, 0.5, -2.5, 3.14159, 42.0, 100.0, 1000.0, 1e6, 1e-7,
          float("nan"), float("inf"), float("-inf"), 2.0**53]
FLOAT_TRAPS = [-7.5, 0.1, 0.30000000000000004, 1e21, 1e-7, 5e-324, 1.7976931348623157e308, -0.0]
ANY = [None, True, 0, "x", [], {}, [1, "a"], {"a": 1}, 1.5]


def seed_for(name):
    return int.from_bytes(hashlib.sha256(name.encode()).digest()[:8], "big")


def _strlike(rng):
    s = rng.choice(STRINGS)
    return s + rng.choice(STRINGS) if rng.random() < 0.2 else s


def value(spec, rng, depth=0):
    if spec == "str":
        return _strlike(rng)
    if spec == "int":
        return rng.choice(INTS)
    if spec == "float":
        return enc(rng.choice(FLOATS))
    if spec == "bool":
        return rng.random() < 0.5
    if spec == "bytes":
        return {"$bytes": [rng.randrange(256) for _ in range(rng.randrange(4))]}
    if spec.startswith("list[") and depth < 4:
        return [value(spec[5:-1], rng, depth + 1) for _ in range(rng.randrange(4))]
    if spec.startswith("opt["):
        return None if rng.random() < 0.25 else value(spec[4:-1], rng, depth + 1)
    if spec.startswith("lit["):
        lits = json.loads(spec[4:-1])
        return rng.choice(lits) if rng.random() < 0.85 else _strlike(rng)
    return rng.choice(ANY)


def traps(spec):
    if spec == "str":
        return list(STR_TRAPS)
    if spec == "int":
        return list(INT_TRAPS)
    if spec == "float":
        return [enc(x) for x in FLOAT_TRAPS]
    if spec.startswith("list["):
        inner = spec[5:-1]
        base = [[]]
        if inner in ("str", "int", "float"):
            base.append(["b", "a", "B", "é", "10", "9", "a"] if inner == "str" else [3, 1, 2, 1])
        return base
    if spec.startswith("opt["):
        return [None] + traps(spec[4:-1])
    return []


def fit_fixed(v, p, rng):
    """A fixed-size array parameter ([f32; 3] in Rust) gets exactly its length."""
    n = p.get("fixed_len")
    if not n or not isinstance(v, list):
        return v
    inner = p["type"][5:-1] if p["type"].startswith("list[") else "float"
    while len(v) < n:
        v = v + [value(inner, rng, depth=4)]
    return v[:n]


def cases_for(fn, count, extra_seed=0):
    """fn: {"name", "params": [{"name", "type", "has_default"}]}. Deterministic per name and seed."""
    rng = random.Random(seed_for(fn["name"]) ^ extra_seed)
    params = fn["params"]
    out = []
    for _ in range(count):
        args = []
        for p in params:
            args.append(fit_fixed(value(p["type"], rng), p, rng))
        # a parameter with a default is sometimes left out, from the end
        while args and params[len(args) - 1].get("has_default") and rng.random() < 0.25:
            args.pop()
        out.append({"fn": fn["name"], "args": args, "from": "generated"})
    base = [fit_fixed(value(p["type"], rng), p, rng) for p in params]
    for i, p in enumerate(params):
        for t in traps(p["type"]):
            args = list(base)
            args[i] = fit_fixed(t, p, rng) if p.get("fixed_len") else t
            out.append({"fn": fn["name"], "args": args, "from": "trap"})
    if not params:
        out.append({"fn": fn["name"], "args": [], "from": "generated"})
    return out


def mutate(case, rng):
    """A recorded call with one argument changed (the held-out step of gate)."""
    args = list(case["args"])
    if not args:
        return None
    i = rng.randrange(len(args))
    a = args[i]
    if isinstance(a, str) and a:
        j = rng.randrange(len(a))
        args[i] = a[:j] + rng.choice("aZ é9-") + a[j + 1:]
    elif isinstance(a, bool):
        args[i] = not a
    elif isinstance(a, int):
        args[i] = -a if a else 1
    elif isinstance(a, float):
        args[i] = -a if a else 1.0
    elif isinstance(a, list) and len(a) > 1:
        a = list(a)
        a[0], a[-1] = a[-1], a[0]
        args[i] = a
    else:
        return None
    return {"fn": case["fn"], "args": args, "from": "mutated"}


def wide_value(spec, rng, depth=0):
    """Values the tiny pools never produce: random lengths, random code points, wide ints and floats. Used by the
    held-out step so that a port cannot pass on a memorised table of the recording's inputs."""
    if spec == "str":
        n = rng.choice([0, 1, 2, 3, 5, 8, 13, 40])
        pools = [(0x20, 0x7e), (0xa0, 0x24f), (0x370, 0x3ff), (0x400, 0x4ff), (0x3040, 0x30ff), (0x1f300, 0x1f64f)]
        out = []
        for _ in range(n):
            lo, hi = rng.choice(pools)
            out.append(chr(rng.randint(lo, hi)))
        s = "".join(out)
        # never a full path: "/" exists on every computer, and the original really gets these values
        return "_" + s[1:] if s[:1] in ("/", "\\") else s
    if spec == "int":
        return rng.choice([rng.randint(-100, 100), rng.randint(-10**6, 10**6), rng.randint(-2**40, 2**40),
                           rng.randint(-2**62, 2**62)])
    if spec == "float":
        x = rng.choice([rng.uniform(-10, 10), rng.uniform(-1e6, 1e6), rng.random() * 10 ** rng.randint(-12, 12),
                        float(rng.randint(-1000, 1000)), rng.randint(-1000, 1000) / 8])
        return enc(x)
    if spec == "bool":
        return rng.random() < 0.5
    if spec.startswith("list[") and depth < 4:
        return [wide_value(spec[5:-1], rng, depth + 1) for _ in range(rng.randrange(7))]
    if spec.startswith("opt["):
        return None if rng.random() < 0.2 else wide_value(spec[4:-1], rng, depth + 1)
    return value(spec, rng, depth)


def wide_cases(fn, count, rng):
    out = []
    for _ in range(count):
        out.append({"fn": fn["name"], "args": [fit_fixed(wide_value(p["type"], rng), p, rng) for p in fn["params"]], "from": "wide"})
    return out
