"""Recording values: Python <-> JSON with one-key markers, and the comparison `diff` uses.

Markers (the same ones rust-anything recordings use where they overlap):
  {"$num": "NaN" | "Infinity" | "-Infinity" | "-0"}   floats JSON cannot hold
  {"$tuple": [...]}  {"$set": [...]}  {"$bytes": [...]}
  {"$undefined": true}  {"$dict": [[k, v], ...]} (keys that are not strings)
  {"$object": {...}}   a dict that itself looks like a marker
"""
import json
import math

MARKERS = {"$num", "$tuple", "$set", "$bytes", "$undefined", "$dict", "$object", "$bigint", "$date", "$map"}


class Unencodable(Exception):
    pass


def enc(v):
    """Python value -> JSON-able value."""
    if v is None or isinstance(v, (bool, str)):
        return v
    if isinstance(v, int):
        if abs(v) >= 2**63:
            raise Unencodable("integer beyond 64 bits")
        return v
    if isinstance(v, float):
        if math.isnan(v):
            return {"$num": "NaN"}
        if math.isinf(v):
            return {"$num": "Infinity" if v > 0 else "-Infinity"}
        if v == 0.0 and math.copysign(1.0, v) < 0:
            return {"$num": "-0"}
        return v
    if isinstance(v, (bytes, bytearray)):
        return {"$bytes": list(v)}
    if isinstance(v, tuple):
        return {"$tuple": [enc(x) for x in v]}
    if isinstance(v, (set, frozenset)):
        items = [enc(x) for x in v]
        items.sort(key=lambda x: json.dumps(x, sort_keys=True))
        return {"$set": items}
    if isinstance(v, list):
        return [enc(x) for x in v]
    if isinstance(v, dict):
        if all(isinstance(k, str) for k in v):
            out = {k: enc(x) for k, x in v.items()}
            if len(out) == 1 and next(iter(out)) in MARKERS:
                return {"$object": out}
            return out
        return {"$dict": [[enc(k), enc(x)] for k, x in v.items()]}
    raise Unencodable("cannot record a value of type " + type(v).__name__)


def dec(j):
    """JSON-able value -> Python value."""
    if isinstance(j, list):
        return [dec(x) for x in j]
    if isinstance(j, dict):
        if len(j) == 1:
            (k, v), = j.items()
            if k == "$num":
                return {"NaN": math.nan, "Infinity": math.inf, "-Infinity": -math.inf, "-0": -0.0}[v]
            if k == "$tuple":
                return tuple(dec(x) for x in v)
            if k == "$set":
                return set(dec(x) for x in v)
            if k == "$bytes":
                return bytes(v)
            if k == "$undefined":
                return None
            if k == "$dict":
                return {_hashable(dec(a)): dec(b) for a, b in v}
            if k == "$object":
                return {a: dec(b) for a, b in v.items()}
        return {a: dec(b) for a, b in j.items()}
    return j


def _hashable(x):
    return tuple(_hashable(i) for i in x) if isinstance(x, list) else x


def dumps(j):
    return json.dumps(j, ensure_ascii=False, separators=(",", ":"), allow_nan=False)


# ---------------------------------------------------------------- comparison

class Diff:
    def __init__(self, path, kind, want, got):
        self.path, self.kind, self.want, self.got = path, kind, want, got

    def as_dict(self):
        return {"path": self.path, "kind": self.kind,
                "recorded": _short(self.want), "port": _short(self.got)}


def _short(x, n=120):
    s = dumps(x) if not isinstance(x, str) else json.dumps(x, ensure_ascii=False)
    return s if len(s) <= n else s[:n] + "..."


def _is_num(x):
    return isinstance(x, (int, float)) and not isinstance(x, bool)


def _marker(x):
    if isinstance(x, dict) and len(x) == 1:
        k = next(iter(x))
        if k in MARKERS:
            return k
    return None


def first_diff(a, b, path="$", lang="python", tol=0.0, key_order=False):
    """First difference between the recorded value `a` and the port's value `b`, or None."""
    ma, mb = _marker(a), _marker(b)
    if ma or mb:
        if ma != mb:
            return Diff(path, "kind", a, b)
        if ma == "$num":
            return None if a["$num"] == b["$num"] else Diff(path, "value", a, b)
        if ma == "$set":
            sa = sorted(dumps(x) for x in a["$set"])
            sb = sorted(dumps(x) for x in b["$set"])
            return None if sa == sb else Diff(path, "value", a, b)
        if ma == "$dict":
            da = sorted(dumps(x) for x in a["$dict"])
            db = sorted(dumps(x) for x in b["$dict"])
            return None if da == db else Diff(path, "value", a, b)
        va, vb = a[ma], b[mb]
        return first_diff(va, vb, path + "." + ma, lang, tol, key_order)
    if isinstance(a, bool) or isinstance(b, bool):
        return None if (isinstance(a, bool) and isinstance(b, bool) and a == b) else Diff(path, "kind", a, b)
    if _is_num(a) and _is_num(b):
        if lang == "javascript":
            return None if _close(float(a), float(b), tol) else Diff(path, "value", a, b)
        if isinstance(a, float) != isinstance(b, float):
            return Diff(path, "int vs float", a, b)
        return None if (a == b if isinstance(a, int) else _close(a, b, tol)) else Diff(path, "value", a, b)
    if isinstance(a, list) and isinstance(b, list):
        if len(a) != len(b):
            return Diff(path, "length", len(a), len(b))
        for i, (x, y) in enumerate(zip(a, b)):
            d = first_diff(x, y, "%s[%d]" % (path, i), lang, tol, key_order)
            if d:
                return d
        return None
    if isinstance(a, dict) and isinstance(b, dict):
        if set(a) != set(b):
            return Diff(path, "keys", sorted(a), sorted(b))
        if key_order and list(a) != list(b):
            return Diff(path, "key order", list(a), list(b))
        for k in a:
            d = first_diff(a[k], b[k], "%s.%s" % (path, k), lang, tol, key_order)
            if d:
                return d
        return None
    if a is None and b is None:
        return None
    if type(a) is not type(b):
        return Diff(path, "kind", a, b)
    return None if a == b else Diff(path, _str_kind(a, b), a, b)


def _close(x, y, tol):
    if math.isnan(x) and math.isnan(y):
        return True
    if x == y:
        return True
    return tol > 0 and abs(x - y) <= tol * max(abs(x), abs(y))


def _str_kind(a, b):
    if isinstance(a, str) and isinstance(b, str):
        if a.lower() == b.lower():
            return "letter case"
        if a.strip() == b.strip():
            return "whitespace"
        return "text"
    return "value"
