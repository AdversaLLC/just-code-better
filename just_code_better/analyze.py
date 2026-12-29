"""`analyze`: what to port, in what order, and what is risky. Reads source, runs nothing."""
import ast
import json
import os
import subprocess
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
LANGS = {".py": "python", ".js": "javascript", ".mjs": "javascript", ".cjs": "javascript",
         ".ts": "javascript", ".mts": "javascript", ".rs": "rust"}
SKIP_DIRS = {"node_modules", ".git", "__pycache__", "venv", ".venv", "dist", "build", "target",
             "test", "tests", "__tests__", "julia", ".just-code-better"}

EFFECTS = ("can reach files: `record` really calls the original on generated inputs, in a scratch folder, and "
           "a port may not touch files at all; keep such functions in the original")
# imports where a Julia port has to decide something
JULIA_FIT = {
    "re": "regex syntax and Unicode handling differ from Julia's PCRE2: record traps decide",
    "json": "write the parser in the port or use a JSON package; key order and float printing differ",
    "datetime": "Dates stdlib differs from Python's datetime in parsing, zones and formatting",
    "random": "Julia's generators differ; pin the seed or port the algorithm",
    "decimal": "no stdlib equivalent with the same rounding modes",
    "fractions": "Rational{BigInt} is close; repr and normalisation differ",
    "unicodedata": "Unicode data versions differ; compare against the recorded version",
    "locale": "locale tables differ",
    "fs": "file system calls are effects: record cannot replay them",
    "os": EFFECTS, "shutil": EFFECTS, "pathlib": EFFECTS, "glob": EFFECTS, "tempfile": EFFECTS,
    "child_process": "spawns programs: not portable by replay",
    "subprocess": "spawns programs: not portable by replay",
    "socket": "network effects",
    "http": "network effects",
}


def lang_of(path):
    return LANGS.get(os.path.splitext(path)[1].lower())


def julia_type(spec, lang="python"):
    if spec == "str":
        return "String"
    if spec == "int":
        return "Int64"
    if spec == "float":
        return "Float64"
    if spec == "bool":
        return "Bool"
    if spec == "bytes":
        return "Vector{UInt8}"
    if spec.startswith("list["):
        return "Vector{%s}" % julia_type(spec[5:-1], lang)
    if spec.startswith("opt["):
        none = "Union{Nothing,Missing,%s}" if lang == "javascript" else "Union{Nothing,%s}"
        return none % julia_type(spec[4:-1], lang)
    if spec.startswith("lit["):
        lits = json.loads(spec[4:-1])
        return "String" if all(isinstance(x, str) for x in lits) else ("Int64" if all(isinstance(x, int) for x in lits) else "Any")
    return "Any"


# ---------------------------------------------------------------- python

def _name(n):
    return n.id if isinstance(n, ast.Name) else (n.attr if isinstance(n, ast.Attribute) else None)


def py_spec(n):
    if n is None:
        return "any"
    if isinstance(n, ast.Constant):
        if isinstance(n.value, str):  # forward reference
            try:
                return py_spec(ast.parse(n.value, mode="eval").body)
            except SyntaxError:
                return "any"
        return "any"
    nm = _name(n)
    if nm in ("str",):
        return "str"
    if nm == "int":
        return "int"
    if nm == "float":
        return "float"
    if nm == "bool":
        return "bool"
    if nm in ("bytes", "bytearray"):
        return "bytes"
    if isinstance(n, ast.Subscript):
        base = _name(n.value)
        sl = n.slice
        if base in ("list", "List", "Sequence", "Iterable", "MutableSequence"):
            return "list[%s]" % py_spec(sl)
        if base == "Optional":
            return "opt[%s]" % py_spec(sl)
        if base == "Literal":
            elts = sl.elts if isinstance(sl, ast.Tuple) else [sl]
            try:
                vals = [ast.literal_eval(e) for e in elts]
                if all(isinstance(v, (str, int)) and not isinstance(v, bool) for v in vals):
                    return "lit[%s]" % json.dumps(vals)
            except (ValueError, SyntaxError):
                pass
            return "any"
        if base == "Annotated":
            return py_spec(sl.elts[0]) if isinstance(sl, ast.Tuple) else "any"
        if base == "Union" and isinstance(sl, ast.Tuple):
            rest = [e for e in sl.elts if not (isinstance(e, ast.Constant) and e.value is None)]
            if len(rest) == 1 and len(rest) != len(sl.elts):
                return "opt[%s]" % py_spec(rest[0])
        return "any"
    if isinstance(n, ast.BinOp) and isinstance(n.op, ast.BitOr):
        sides = [n.left, n.right]
        rest = [s for s in sides if not (isinstance(s, ast.Constant) and s.value is None)]
        if len(rest) == 1:
            return "opt[%s]" % py_spec(rest[0])
    return "any"


def _is_none(n):
    return isinstance(n, ast.Constant) and n.value is None


_ELIGIBLE_NODES = (ast.Module, ast.FunctionDef, ast.arguments, ast.arg, ast.Return, ast.Assign, ast.AugAssign,
                   ast.If, ast.IfExp, ast.BinOp, ast.UnaryOp, ast.BoolOp, ast.Compare, ast.Name, ast.Load,
                   ast.Store, ast.Constant, ast.Add, ast.Sub, ast.Mult, ast.Div, ast.FloorDiv, ast.Mod,
                   ast.USub, ast.UAdd, ast.Not, ast.And, ast.Or, ast.Lt, ast.LtE, ast.Gt, ast.GtE,
                   ast.Eq, ast.NotEq, ast.Expr)


def just_eligible(node, specs):
    """A pure scalar function: only numbers and booleans in and out, arithmetic and branching."""
    if not specs or any(s not in ("int", "float", "bool") for s in specs):
        return False
    for sub in ast.walk(node):
        if isinstance(sub, ast.Call):
            if _name(sub.func) not in ("abs", "min", "max"):
                return False
        elif not isinstance(sub, _ELIGIBLE_NODES):
            return False
    return True


def analyze_python(path):
    src = open(path, encoding="utf-8").read()
    tree = ast.parse(src, filename=path)
    imports, fns = [], []
    all_names = None
    for n in tree.body:
        if isinstance(n, ast.Import):
            imports += [a.name.split(".")[0] for a in n.names]
        elif isinstance(n, ast.ImportFrom) and n.module and n.level == 0:
            imports.append(n.module.split(".")[0])
        elif isinstance(n, ast.Assign) and any(_name(t) == "__all__" for t in n.targets):
            try:
                all_names = set(ast.literal_eval(n.value))
            except (ValueError, SyntaxError):
                pass
    for n in tree.body:
        if not isinstance(n, (ast.FunctionDef, ast.AsyncFunctionDef)):
            continue
        if (all_names is not None and n.name not in all_names) or (all_names is None and n.name.startswith("_")):
            continue
        params, refused = [], None
        a = n.args
        if isinstance(n, ast.AsyncFunctionDef):
            refused = "async: the call returns a coroutine"
        if a.vararg or a.kwarg:
            refused = refused or "*args or **kwargs"
        if any(isinstance(s, (ast.Yield, ast.YieldFrom)) for s in ast.walk(n)):
            refused = refused or "generator: a lazy iterator"
        for d in n.decorator_list:
            if _name(d.func if isinstance(d, ast.Call) else d) not in ("cache", "lru_cache", "staticmethod"):
                refused = refused or "decorator " + str(_name(d.func if isinstance(d, ast.Call) else d))
        pos = a.posonlyargs + a.args
        defaults = [None] * (len(pos) - len(a.defaults)) + list(a.defaults)
        for arg, dflt in zip(pos, defaults):
            t = py_spec(arg.annotation)
            if arg.annotation is None and dflt is not None:
                try:
                    v = ast.literal_eval(dflt)
                    t = {bool: "bool", int: "int", float: "float", str: "str"}.get(type(v), "any")
                except (ValueError, SyntaxError):
                    pass
            params.append({"name": arg.arg, "type": t, "has_default": dflt is not None,
                           "default": _lit(dflt)})
        for arg, dflt in zip(a.kwonlyargs, a.kw_defaults):
            refused = refused or "keyword-only parameter"
        end = getattr(n, "end_lineno", n.lineno)
        fns.append({
            "name": n.name, "params": params, "returns": py_spec(n.returns),
            "line_start": n.lineno, "line_end": end,
            "raises": sum(isinstance(s, (ast.Raise, ast.Assert)) for s in ast.walk(n)),
            "refused": refused,
            "just_eligible": refused is None and just_eligible(n, [p["type"] for p in params]),
        })
    # a call into a raising local function raises too (to a fixpoint, so chains count)
    all_fns = {}
    for n in tree.body:
        if isinstance(n, (ast.FunctionDef, ast.AsyncFunctionDef)):
            all_fns[n.name] = (n, sum(isinstance(s, (ast.Raise, ast.Assert)) for s in ast.walk(n)))
    raising = {k for k, (_, r) in all_fns.items() if r}
    changed = True
    while changed:
        changed = False
        for k, (node, _r) in all_fns.items():
            if k in raising:
                continue
            calls = {c.func.id for c in ast.walk(node)
                     if isinstance(c, ast.Call) and isinstance(c.func, ast.Name)}
            if calls & raising:
                raising.add(k)
                changed = True
    for f in fns:
        if f["raises"] == 0 and f["name"] in raising:
            f["raises"] = 1
    opens = sorted({k for k, (node, _r) in all_fns.items() for c in ast.walk(node)
                    if isinstance(c, ast.Call) and isinstance(c.func, ast.Name) and c.func.id == "open"})
    return {"functions": fns, "imports": sorted(set(imports)), "lines": len(src.splitlines()), "opens_files": opens}


def _lit(node):
    if node is None:
        return None
    try:
        v = ast.literal_eval(node)
        return v if isinstance(v, (str, int, float, bool)) or v is None else None
    except (ValueError, SyntaxError):
        return None


# ---------------------------------------------------------------- javascript

def analyze_js(path):
    p = subprocess.run(["node", os.path.join(HERE, "analyze_js.cjs"), path], capture_output=True, text=True)
    if p.returncode != 0:
        raise RuntimeError("node failed: " + p.stderr.strip()[:300])
    out = json.loads(p.stdout)
    if "error" in out:
        raise RuntimeError(out["error"])
    for f in out["functions"]:
        f["just_eligible"] = False
    return out


def analyze_file(path):
    lang = lang_of(path)
    if lang == "python":
        r = analyze_python(path)
    elif lang == "javascript":
        r = analyze_js(path)
    elif lang == "rust":
        from .rust_lang import analyze_rust
        r = analyze_rust(path)
    else:
        raise ValueError("unsupported language: " + path)
    r["lang"], r["path"] = lang, path
    return r


def local_imports(path, info):
    base = os.path.dirname(os.path.abspath(path))
    out = []
    for m in info["imports"]:
        name = m.lstrip("./")
        if name.startswith("mod "):  # a Rust `mod x;` loads x.rs beside the file: pin it too
            name = name[4:]
        for ext in (".py", ".js", ".ts", ".mjs", ".cjs", ".rs"):
            cand = os.path.join(base, name + ext)
            if os.path.isfile(cand) and os.path.abspath(cand) != os.path.abspath(path):
                out.append(cand)
                break
    return out


def risks(info, path):
    out = []
    stdlib = getattr(sys, "stdlib_module_names", set())
    base = os.path.dirname(os.path.abspath(path))
    for m in info["imports"]:
        key = m.split("/")[-1].replace("node:", "")
        if key in JULIA_FIT:
            out.append("imports %s: %s" % (m, JULIA_FIT[key]))
        elif info["lang"] == "python" and m not in stdlib and not os.path.exists(os.path.join(base, m + ".py")):
            out.append("imports %s: third-party, needs its own port or a Julia package" % m)
        elif info["lang"] == "javascript" and not m.startswith(".") and not m.startswith("node:") and m not in JULIA_FIT:
            out.append("imports %s: package, needs its own port or a Julia package" % m)
    if info.get("opens_files"):
        out.append("calls open() in %s: %s" % (", ".join(info["opens_files"]), EFFECTS))
    for f in info["functions"]:
        if f["refused"]:
            out.append("%s:%d %s stays in %s: %s" % (os.path.basename(path), f["line_start"], f["name"],
                                                     info["lang"], f["refused"]))
    return out


def find_units(root):
    if os.path.isfile(root):
        return [root]
    out = []
    for d, dirs, files in os.walk(root):
        dirs[:] = sorted(x for x in dirs if x not in SKIP_DIRS and not x.startswith("."))
        for f in sorted(files):
            if lang_of(f) and not f.endswith((".d.ts", ".min.js")):
                out.append(os.path.join(d, f))
    return out


def plan(root, as_json=False, write=print):
    rows = []
    for p in find_units(root):
        try:
            info = analyze_file(p)
        except (SyntaxError, RuntimeError, ValueError) as e:
            rows.append({"path": p, "error": str(e)})
            continue
        ok = [f for f in info["functions"] if not f["refused"]]
        rk = risks(info, p)
        score = len(rk) * 10 + info["lines"] / 50 - len(ok) * 0.1
        rows.append({"path": p, "lang": info["lang"], "lines": info["lines"], "portable": len(ok),
                     "kept": len(info["functions"]) - len(ok),
                     "just": sum(1 for f in ok if f["just_eligible"]), "risks": rk, "score": score,
                     "functions": [f["name"] for f in ok]})
    rows.sort(key=lambda r: (r.get("score", 1e9), r["path"]))
    if as_json:
        write(json.dumps(rows, indent=2))
        return rows
    write("Port order, best first (fewest risks, smallest, most portable functions):")
    for i, r in enumerate(rows, 1):
        if "error" in r:
            write("%2d. %s  cannot analyze: %s" % (i, r["path"], r["error"]))
            continue
        write("%2d. %s  [%s] %d lines, %d portable (%d fit for rules), %d stay" % (
            i, r["path"], r["lang"], r["lines"], r["portable"], r["just"], r["kept"]))
        for k in r["risks"][:6]:
            write("      risk: " + k)
    return rows
