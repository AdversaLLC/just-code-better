"""Rust originals: analyze a .rs file's public functions and record them through a generated
harness compiled with rustc (no cargo, no dependencies). The port is still port.jl: this adapter
only lets `analyze`, `record`, `diff`, `fuzz` and `gate` read a Rust original.

Supported parameter and return types (everything else stays in Rust, named in the plan):
i8..i64, isize, u8..u32, usize -> int; f32/f64 -> float; bool; String/&str -> str;
Vec<T>/&[T] -> list[t]; Option<T> -> opt[t]; return Result<T, E> (Err recorded as a throw).
"""
import os
import re
import subprocess

from . import crate as cr

INT = {"i8", "i16", "i32", "i64", "isize", "u8", "u16", "u32", "usize"}
FLOAT = {"f32", "f64"}


def strip_rust(src):
    """Comments removed (nested /* */ too), string and char contents blanked; same length."""
    out, i, n = [], 0, len(src)
    while i < n:
        c = src[i]
        if src.startswith("//", i):
            while i < n and src[i] != "\n":
                out.append(" ")
                i += 1
        elif src.startswith("/*", i):
            depth = 1
            out += [" ", " "]
            i += 2
            while i < n and depth:
                if src.startswith("/*", i):
                    depth += 1
                    out += [" ", " "]
                    i += 2
                elif src.startswith("*/", i):
                    depth -= 1
                    out += [" ", " "]
                    i += 2
                else:
                    out.append("\n" if src[i] == "\n" else " ")
                    i += 1
        elif c == '"':
            out.append('"')
            i += 1
            while i < n and src[i] != '"':
                if src[i] == "\\":
                    out += [" ", " "]
                    i += 2
                else:
                    out.append("\n" if src[i] == "\n" else " ")
                    i += 1
            out.append('"')
            i += 1
        elif c == "'" and i + 2 < n and (src[i + 1] == "\\" or src[i + 2] == "'"):
            j = i + 2 if src[i + 1] != "\\" else i + 3
            out += ["'"] + [" "] * (j - i - 1) + ["'"]
            i = j + 1
        else:
            out.append(c)
            i += 1
    return "".join(out)


def fixed_len_of(t):
    m = re.fullmatch(r"&?\s*\[\s*(\w+)\s*;\s*(\d+)\s*\]", t.strip())
    return (m.group(1), int(m.group(2))) if m else None


def rs_spec(t):
    """The recording type for a Rust type, or None when it stays in Rust."""
    t = t.strip().rstrip(",")
    fixed = fixed_len_of(t)
    if fixed:
        inner = rs_spec(fixed[0])
        return "list[%s]" % inner if inner in ("int", "float", "bool") else None
    if t.startswith("&mut "):
        inner = re.fullmatch(r"&mut\s+Vec\s*<(.+)>", t)
        if inner:  # an out-parameter: its final contents are recorded as args_after
            e = rs_spec(inner.group(1))
            return "list[%s]" % e if e in ("int", "float", "str") else None
        return None
    if t.startswith("&"):
        t = t[1:].strip()
    if t in INT:
        return "int"
    if t in FLOAT:
        return "float"
    if t == "bool":
        return "bool"
    if t in ("String", "str"):
        return "str"
    m = re.fullmatch(r"Vec\s*<(.+)>|\[(.+)\]", t)
    if m:
        inner = rs_spec(m.group(1) or m.group(2))
        return "list[%s]" % inner if inner in ("int", "float", "str", "bool") else None
    m = re.fullmatch(r"Option\s*<(.+)>", t)
    if m:
        inner = rs_spec(m.group(1))
        return "opt[%s]" % inner if inner in ("int", "float", "str") else None
    return None


def split_params(text):
    parts, depth, cur = [], 0, ""
    for ch in text:
        if ch in "<([":
            depth += 1
        elif ch in ">)]":
            depth -= 1
        if ch == "," and depth == 0:
            parts.append(cur)
            cur = ""
        else:
            cur += ch
    if cur.strip():
        parts.append(cur)
    return parts


RAISES = re.compile(r"\bpanic!|\bunwrap\b|\bexpect\b|\bassert(_eq|_ne)?!|\bErr\s*\(|\btodo!|\bunimplemented!")
PRINTS = re.compile(r"\bprintln!|\bprint!|\beprintln!|\beprint!")
FN = re.compile(r"(pub\s+)?(const\s+|async\s+|unsafe\s+|extern\s+\"[^\"]*\"\s+)*fn\s+(\w+)\s*(<)?")


def analyze_rust(path):
    src = open(path, encoding="utf-8").read()
    code = strip_rust(src)
    fns = []
    imports = sorted({m.group(1) for m in re.finditer(r"^\s*use\s+(\w+)", code, re.M)}
                     - {"std", "core", "alloc", "self", "crate", "super"})
    mods = [m.group(1) for m in re.finditer(r"^\s*(?:pub\s+)?mod\s+(\w+)\s*;", code, re.M)]
    for m in FN.finditer(code):
        depth = code.count("{", 0, m.start()) - code.count("}", 0, m.start())
        if depth != 0:
            continue
        name = m.group(3)
        line = code.count("\n", 0, m.start()) + 1
        # signature runs to the matching ')' then '->' then '{'
        i = code.index("(", m.end() - 1 if m.group(4) else m.end())
        d, j = 0, i
        while j < len(code):
            if code[j] == "(":
                d += 1
            elif code[j] == ")":
                d -= 1
                if d == 0:
                    break
            j += 1
        params_text = code[i + 1:j]
        rest = code[j + 1:code.index("{", j)] if "{" in code[j + 1:] else ""
        ret_m = re.search(r"->\s*(.+)", rest.strip(), re.S)
        ret_t = ret_m.group(1).strip() if ret_m else "()"
        # body for raise/print counting
        b = code.index("{", j)
        d, k = 0, b
        while k < len(code):
            if code[k] == "{":
                d += 1
            elif code[k] == "}":
                d -= 1
                if d == 0:
                    break
            k += 1
        body = code[b:k + 1]
        end_line = code.count("\n", 0, k) + 1
        refused = None
        if not m.group(1):
            refused = "not pub: callers outside the file cannot reach it"
        if m.group(4):
            refused = refused or "generic parameters"
        if m.group(2) and "async" in m.group(2):
            refused = refused or "async fn"
        if m.group(2) and "unsafe" in m.group(2):
            refused = refused or "unsafe fn"
        if "where" in rest:
            refused = refused or "where clause"
        params = []
        for p in split_params(params_text):
            p = p.strip()
            if not p:
                continue
            if p in ("self", "&self", "&mut self"):
                refused = refused or "method taking self"
                continue
            if ":" not in p:
                refused = refused or "parameter pattern %r" % p
                continue
            pname, ptype = p.split(":", 1)
            if not re.fullmatch(r"(mut\s+)?\w+", pname.strip()):
                refused = refused or "parameter pattern %r" % pname.strip()
                continue
            spec = rs_spec(ptype)
            if spec is None:
                refused = refused or "parameter type `%s` stays in Rust" % ptype.strip()
                spec = "any"
            row = {"name": pname.replace("mut", "").strip(), "type": spec,
                   "has_default": False, "default": None, "rust_type": ptype.strip()}
            fixed = fixed_len_of(ptype)
            if fixed:
                row["fixed_len"] = fixed[1]
            if ptype.strip().startswith("&mut "):
                row["mutated"] = True
            params.append(row)
        result_m = re.fullmatch(r"Result\s*<(.+?),.+>", ret_t.strip(), re.S)
        plain_ret = result_m.group(1).strip() if result_m else ret_t.strip()
        ret_spec = "none" if plain_ret == "()" else rs_spec(plain_ret)
        ret_fixed = fixed_len_of(plain_ret)
        if ret_spec is None:
            refused = refused or "return type `%s` stays in Rust" % plain_ret
            ret_spec = "any"
        if PRINTS.search(body):
            refused = refused or "prints: the harness cannot capture Rust stdout per call"
        raises = len(RAISES.findall(body)) + (1 if result_m else 0)
        fns.append({"name": name, "params": params, "returns": ret_spec,
                    "rust_returns": plain_ret, "rust_result": bool(result_m),
                    "ret_fixed": ret_fixed[1] if ret_fixed else None,
                    "line_start": line, "line_end": end_line, "raises": raises,
                    "refused": refused, "just_eligible": False})
    return {"functions": fns, "imports": imports + ["mod " + m for m in mods],
            "lines": len(src.splitlines())}


# ------------------------------------------------------------------ harness
HARNESS_HEAD = r'''// Generated by just-code-better: records what the ORIGINAL Rust functions do on recorded-form
// cases. Each case runs twice; differing runs are written as {"unstable": true}.
#![allow(warnings)]
#[path = "ORIGINAL_PATH"]
mod original;

use std::cell::RefCell;
use std::fmt::Write as _;
use std::io::{BufRead, Write};

#[derive(Clone, Debug, PartialEq)]
enum J { Null, Bool(bool), Int(i64), Float(f64), Str(String), Arr(Vec<J>) }

struct P<'a> { s: &'a [u8], i: usize }
impl<'a> P<'a> {
    fn ws(&mut self) { while self.i < self.s.len() && (self.s[self.i] as char).is_whitespace() { self.i += 1 } }
    fn value(&mut self) -> J {
        self.ws();
        match self.s[self.i] {
            b'n' => { self.i += 4; J::Null }
            b't' => { self.i += 4; J::Bool(true) }
            b'f' => { self.i += 5; J::Bool(false) }
            b'"' => J::Str(self.string()),
            b'[' => { self.i += 1; let mut v = vec![]; self.ws();
                      if self.s[self.i] == b']' { self.i += 1; return J::Arr(v) }
                      loop { v.push(self.value()); self.ws();
                             if self.s[self.i] == b',' { self.i += 1 } else { self.i += 1; break } }
                      J::Arr(v) }
            b'{' => self.object(),
            _ => self.number(),
        }
    }
    fn string(&mut self) -> String {
        self.i += 1; let mut out = String::new();
        while self.s[self.i] != b'"' {
            if self.s[self.i] == b'\\' {
                self.i += 1;
                match self.s[self.i] {
                    b'n' => out.push('\n'), b't' => out.push('\t'), b'r' => out.push('\r'),
                    b'b' => out.push('\u{8}'), b'f' => out.push('\u{c}'),
                    b'u' => { let h = std::str::from_utf8(&self.s[self.i+1..self.i+5]).unwrap();
                              let cp = u32::from_str_radix(h, 16).unwrap(); self.i += 4;
                              if (0xD800..0xDC00).contains(&cp) && self.s[self.i+1] == b'\\' {
                                  let h2 = std::str::from_utf8(&self.s[self.i+3..self.i+7]).unwrap();
                                  let lo = u32::from_str_radix(h2, 16).unwrap(); self.i += 6;
                                  let c = 0x10000 + ((cp - 0xD800) << 10) + (lo - 0xDC00);
                                  out.push(char::from_u32(c).unwrap_or('\u{FFFD}'));
                              } else { out.push(char::from_u32(cp).unwrap_or('\u{FFFD}')); } }
                    c => out.push(c as char),
                }
                self.i += 1;
            } else {
                let start = self.i;
                while self.s[self.i] != b'"' && self.s[self.i] != b'\\' { self.i += 1 }
                out.push_str(std::str::from_utf8(&self.s[start..self.i]).unwrap());
            }
        }
        self.i += 1; out
    }
    fn number(&mut self) -> J {
        let start = self.i;
        while self.i < self.s.len() && matches!(self.s[self.i], b'0'..=b'9' | b'-' | b'+' | b'.' | b'e' | b'E') { self.i += 1 }
        let t = std::str::from_utf8(&self.s[start..self.i]).unwrap();
        if t.contains('.') || t.contains('e') || t.contains('E') { J::Float(t.parse().unwrap()) }
        else { match t.parse::<i64>() { Ok(v) => J::Int(v), Err(_) => J::Float(t.parse().unwrap()) } }
    }
    fn object(&mut self) -> J {
        // only the codec's one-key markers appear in arguments; others parse to Null
        self.i += 1; self.ws();
        let mut out = J::Null; let mut skipped = false;
        if self.s[self.i] == b'}' { self.i += 1; return J::Null }
        loop {
            let k = self.string(); self.ws(); self.i += 1; // ':'
            let v = self.value();
            if k == "$num" {
                if let J::Str(s) = &v {
                    out = J::Float(match s.as_str() {
                        "NaN" => f64::NAN, "Infinity" => f64::INFINITY,
                        "-Infinity" => f64::NEG_INFINITY, "-0" => -0.0, _ => f64::NAN });
                }
            } else { skipped = true; }
            self.ws();
            if self.s[self.i] == b',' { self.i += 1; self.ws() } else { self.i += 1; break }
        }
        let _ = skipped; out
    }
}

fn enc(out: &mut String, v: &J) {
    match v {
        J::Null => out.push_str("null"),
        J::Bool(b) => out.push_str(if *b { "true" } else { "false" }),
        J::Int(i) => { write!(out, "{}", i).unwrap() }
        J::Float(f) => {
            if f.is_nan() { out.push_str("{\"$num\":\"NaN\"}") }
            else if f.is_infinite() { out.push_str(if *f > 0.0 { "{\"$num\":\"Infinity\"}" } else { "{\"$num\":\"-Infinity\"}" }) }
            else if *f == 0.0 && f.is_sign_negative() { out.push_str("{\"$num\":\"-0\"}") }
            else if *f == f.trunc() { write!(out, "{:.1}", f).unwrap() } // ".0" keeps it a float
            else { write!(out, "{}", f).unwrap() }
        }
        J::Str(s) => {
            out.push('"');
            for c in s.chars() {
                match c {
                    '"' => out.push_str("\\\""), '\\' => out.push_str("\\\\"),
                    '\n' => out.push_str("\\n"), '\t' => out.push_str("\\t"), '\r' => out.push_str("\\r"),
                    c if (c as u32) < 0x20 => { write!(out, "\\u{:04x}", c as u32).unwrap() }
                    c => out.push(c),
                }
            }
            out.push('"');
        }
        J::Arr(xs) => {
            out.push('[');
            for (n, x) in xs.iter().enumerate() { if n > 0 { out.push(',') } enc(out, x) }
            out.push(']');
        }
    }
}

thread_local! { static PANIC_MSG: RefCell<String> = RefCell::new(String::new()); }
thread_local! { static AFTER: RefCell<Vec<(usize, J)>> = RefCell::new(Vec::new()); }

fn unrecordable(why: &str) -> ! {
    std::panic::panic_any(format!("__ja_unrecordable:{}", why))
}

fn as_fixed(v: &J, n: usize) -> Vec<J> {
    let a = as_arr(v);
    if a.len() != n { unrecordable("fixed-size array arity") }
    a
}

fn call_caught<F: FnOnce() -> J + std::panic::UnwindSafe>(f: F) -> Result<J, String> {
    match std::panic::catch_unwind(f) {
        Ok(v) => Ok(v),
        Err(_) => Err(PANIC_MSG.with(|m| m.borrow().clone())),
    }
}

fn as_i64(v: &J) -> i64 { match v { J::Int(i) => *i, J::Float(f) => *f as i64, _ => 0 } }
fn as_f64(v: &J) -> f64 { match v { J::Float(f) => *f, J::Int(i) => *i as f64, _ => f64::NAN } }
fn as_bool(v: &J) -> bool { matches!(v, J::Bool(true)) }
fn as_str(v: &J) -> String { match v { J::Str(s) => s.clone(), _ => String::new() } }
fn as_arr(v: &J) -> Vec<J> { match v { J::Arr(a) => a.clone(), _ => vec![] } }

fn main() {
    let args: Vec<String> = std::env::args().collect();
    let cases = std::fs::read_to_string(&args[1]).unwrap();
    let mut out = std::fs::File::create(&args[2]).unwrap();
    std::panic::set_hook(Box::new(|info| {
        let msg = if let Some(s) = info.payload().downcast_ref::<&str>() { s.to_string() }
                  else if let Some(s) = info.payload().downcast_ref::<String>() { s.clone() }
                  else { String::from("panic") };
        PANIC_MSG.with(|m| *m.borrow_mut() = msg);
    }));
    for line in cases.lines() {
        if line.trim().is_empty() { continue }
        let case = P { s: line.as_bytes(), i: 0 }.case();
        let (id, fname, cargs) = case;
        let run = || {
            AFTER.with(|a| a.borrow_mut().clear());
            let r = dispatch(&fname, &cargs);
            (r, AFTER.with(|a| a.borrow().clone()))
        };
        let (a, after_a) = run();
        let (b, after_b) = run();
        let mut row = String::new();
        let after_eq = {
            let (mut x, mut y) = (String::new(), String::new());
            for (_, v) in &after_a { enc(&mut x, v) }
            for (_, v) in &after_b { enc(&mut y, v) }
            x == y
        };
        match (a, b) {
            (Err(x), _) if x.starts_with("__ja_unrecordable:") => {
                let mut m = String::new(); enc(&mut m, &J::Str(x["__ja_unrecordable:".len()..].to_string()));
                write!(row, "{{\"id\":{},\"unrecordable\":{}}}", id, m).unwrap();
            }
            (Ok(x), Ok(y)) if (x == y || enc_eq(&x, &y)) && after_eq => {
                write!(row, "{{\"id\":{},\"ok\":", id).unwrap(); enc(&mut row, &x);
                if !after_a.is_empty() {
                    let mut full: Vec<J> = cargs.clone();
                    for (i, v) in &after_a { full[*i] = v.clone() }
                    if !enc_eq(&J::Arr(full.clone()), &J::Arr(cargs.clone())) {
                        row.push_str(",\"args_after\":");
                        enc(&mut row, &J::Arr(full));
                    }
                }
                row.push('}');
            }
            (Err(x), Err(y)) if x == y => {
                let mut m = String::new(); enc(&mut m, &J::Str(x));
                write!(row, "{{\"id\":{},\"throw\":{{\"class\":\"panic\",\"message\":{}}}}}", id, m).unwrap();
            }
            (Ok(_), _) | (Err(_), _) => { write!(row, "{{\"id\":{},\"unstable\":true}}", id).unwrap() }
        }
        writeln!(out, "{}", row).unwrap();
    }
}

fn enc_eq(a: &J, b: &J) -> bool {
    let (mut x, mut y) = (String::new(), String::new());
    enc(&mut x, a); enc(&mut y, b); x == y
}

impl<'a> P<'a> {
    fn case(&mut self) -> (i64, String, Vec<J>) {
        self.i += 1; // '{'
        let (mut id, mut f, mut a) = (0i64, String::new(), vec![]);
        loop {
            self.ws();
            let k = self.string(); self.ws(); self.i += 1; // ':'
            match k.as_str() {
                "id" => { if let J::Int(v) = self.value() { id = v } }
                "fn" => { f = match self.value() { J::Str(s) => s, _ => String::new() } }
                "args" => { if let J::Arr(v) = self.value() { a = v } }
                _ => { let _ = self.value(); }
            }
            self.ws();
            if self.i < self.s.len() && self.s[self.i] == b',' { self.i += 1 } else { break }
        }
        (id, f, a)
    }
}
'''


def _decode(spec, rust_type, expr):
    rt = rust_type.strip().lstrip("&").strip()
    if spec == "int":
        return "(as_i64(%s) as %s)" % (expr, rt)
    if spec == "float":
        return "(as_f64(%s) as %s)" % (expr, rt)
    if spec == "bool":
        return "as_bool(%s)" % expr
    if spec == "str":
        return "as_str(%s)" % expr if rt == "String" else "&as_str(%s)" % expr
    m = re.fullmatch(r"list\[(\w+)\]", spec)
    if m:
        conv = {"int": "as_i64", "float": "as_f64", "str": "as_str", "bool": "as_bool"}[m.group(1)]
        em = re.fullmatch(r"&?\s*(?:Vec\s*<(.+)>|\[\s*(\w+)[^\]]*\])", rt.strip())
        elem = ((em.group(1) or em.group(2)).strip() if em else {"int": "i64", "float": "f64"}.get(m.group(1), ""))
        cast = " as %s" % elem if m.group(1) in ("int", "float") and elem else ""
        it = "as_arr(%s).iter().map(|x| %s(x)%s).collect::<Vec<_>>()" % (expr, conv, cast)
        return it if rt.strip().startswith("Vec") else "&" + it
    m = re.fullmatch(r"opt\[(\w+)\]", spec)
    if m:
        inner = _decode(m.group(1), re.sub(r"Option\s*<(.+)>", r"\1", rt).strip(), "x")
        return "(match %s { J::Null => None, x => Some({let x = x; %s}) })" % (expr, inner)
    return expr


def _encode(spec, expr):
    if spec == "int":
        return "J::Int(%s as i64)" % expr
    if spec == "float":
        return "J::Float(%s as f64)" % expr
    if spec == "bool":
        return "J::Bool(%s)" % expr
    if spec == "str":
        return "J::Str(%s.to_string())" % expr
    if spec == "none":
        return "{ let _ = %s; J::Null }" % expr
    m = re.fullmatch(r"list\[(\w+)\]", spec)
    if m:
        return "J::Arr(%s.into_iter().map(|x| %s).collect())" % (expr, _encode(m.group(1), "x"))
    m = re.fullmatch(r"opt\[(\w+)\]", spec)
    if m:
        return "(match %s { None => J::Null, Some(x) => %s })" % (expr, _encode(m.group(1), "x"))
    return "J::Null"


def _arm(f):
    decls, actuals, posts = [], [], []
    for i, p in enumerate(f["params"]):
        rt = p.get("rust_type", "i64")
        if p.get("fixed_len"):
            n = p["fixed_len"]
            inner_rt = re.sub(r"&?\s*\[\s*(\w+)\s*;.*", r"\1", rt).strip()
            inner_spec = p["type"][5:-1]
            conv = {"int": "as_i64", "float": "as_f64", "bool": "as_bool"}[inner_spec]
            elems = ", ".join("%s(&v%d[%d]) as %s" % (conv, i, k, inner_rt) if inner_spec != "bool"
                              else "as_bool(&v%d[%d])" % (i, k) for k in range(n))
            decls.append("let v%d = as_fixed(&args[%d], %d); let a%d: [%s; %d] = [%s];"
                         % (i, i, n, i, inner_rt, n, elems))
            actuals.append("a%d" % i)
        elif p.get("mutated"):
            inner_rt = re.sub(r"&mut\s+Vec\s*<(.+)>", r"\1", rt).strip()
            inner_spec = p["type"][5:-1]
            conv = {"int": "as_i64", "float": "as_f64", "str": "as_str"}[inner_spec]
            cast = "" if inner_spec == "str" else " as %s" % inner_rt
            decls.append("let mut a%d: Vec<%s> = as_arr(&args[%d]).iter().map(|x| %s(x)%s).collect();"
                         % (i, inner_rt, i, conv, cast))
            actuals.append("&mut a%d" % i)
            posts.append("AFTER.with(|aa| aa.borrow_mut().push((%d, %s)));"
                         % (i, _encode(p["type"], "a%d" % i)))
        else:
            actuals.append(_decode(p["type"], rt, "&args[%d]" % i))
    call = "original::%s(%s)" % (f["name"], ", ".join(actuals))
    if f.get("rust_result"):
        got = ("match %s { Ok(v) => v, Err(e) => { PANIC_MSG.with(|m| *m.borrow_mut() = "
               "format!(\"{:?}\", e)); std::panic::panic_any(\"err\") } }" % call)
    else:
        got = call
    return ('        "%s" => {\n            %s\n            let __r = %s;\n            %s\n'
            '            %s\n        }') % (
        f["name"], "\n            ".join(decls) or "// no decls", got,
        "\n            ".join(posts) or "// no out-params", _encode(f["returns"], "__r"))


def harness_source(src_path, functions):
    arms = [_arm(f) for f in functions]
    dispatch = ("fn dispatch(name: &str, args: &Vec<J>) -> Result<J, String> {\n"
                "    call_caught(std::panic::AssertUnwindSafe(|| match name {\n"
                + "\n".join(arms) + "\n"
                '        _ => panic!("no such function"),\n'
                "    }))\n}\n")
    head = HARNESS_HEAD.replace("ORIGINAL_PATH", os.path.abspath(src_path).replace("\\", "\\\\"))
    return head + "\n" + dispatch


def crate_dependencies(src):
    """The external crates the file uses, with versions from its own crate's Cargo.toml (a
    `x.workspace = true` entry is resolved against the workspace root)."""
    from .rust_lang import analyze_rust as _ar
    used = [m for m in _ar(src)["imports"] if not m.startswith("mod ")]
    if not used:
        return {}
    d = os.path.dirname(os.path.abspath(src))
    toml = None
    while d != os.path.dirname(d):
        if os.path.isfile(os.path.join(d, "Cargo.toml")):
            toml = os.path.join(d, "Cargo.toml")
            break
        d = os.path.dirname(d)
    if not toml:
        return {u: "*" for u in used}

    def section(path, name):
        text = open(path, encoding="utf-8").read()
        m = re.search(r"^\[%s\]\n(.*?)(?=^\[|\Z)" % re.escape(name), text, re.S | re.M)
        return m.group(1) if m else ""

    deps, ws = {}, None
    for line in section(toml, "dependencies").splitlines():
        m = re.match(r"\s*([\w-]+)\s*=\s*\"([^\"]+)\"", line)
        if m:
            deps[m.group(1)] = m.group(2)
        m = re.match(r"\s*([\w-]+)\.workspace\s*=\s*true", line) or \
            re.match(r"\s*([\w-]+)\s*=\s*\{[^}]*workspace\s*=\s*true", line)
        if m:
            if ws is None:
                root = os.path.dirname(os.path.dirname(toml))
                wt = os.path.join(root, "Cargo.toml")
                ws = section(wt, "workspace.dependencies") if os.path.isfile(wt) else ""
            wm = re.search(r"^\s*%s\s*=\s*\"([^\"]+)\"" % re.escape(m.group(1)), ws, re.M)
            deps[m.group(1)] = wm.group(1) if wm else "*"
    return {u.replace("_", "-"): deps.get(u.replace("_", "-"), deps.get(u, "*")) for u in used}


def build_harness(crate, cfg):
    """Compile the recording harness for this crate's Rust original; cached by source hash.
    A file with no external crates builds with bare rustc; one with `use <crate>` lines builds as
    a small cargo project whose dependency versions come from the original's own Cargo.toml."""
    src = cr.source_path(crate, cfg)
    sdir = cr.state_dir(crate)
    tag = cr.sha256_file(src)[:16]
    binary = os.path.abspath(os.path.join(sdir, "rs-harness-" + tag))  # run_original uses cwd=scratch
    if os.path.isfile(binary):
        return binary
    functions = [f for f in cfg["functions"]]
    source = harness_source(src, functions)
    deps = crate_dependencies(src)
    if not deps:
        hs = os.path.join(sdir, "rs-harness.rs")
        open(hs, "w", encoding="utf-8").write(source)
        rustc = os.environ.get("RUSTC", "rustc")
        p = subprocess.run([rustc, "--edition=2021", "-O", "-o", binary, hs],
                           capture_output=True, text=True, timeout=600)
        if p.returncode != 0:
            raise SystemExit("the Rust recording harness does not compile (the original must build "
                             "on its own):\n" + p.stderr[-2000:])
        return binary
    proj = os.path.join(sdir, "rs-harness-cargo")
    os.makedirs(os.path.join(proj, "src"), exist_ok=True)
    open(os.path.join(proj, "Cargo.toml"), "w", encoding="utf-8").write(
        '[package]\nname = "ja-harness"\nversion = "0.0.0"\nedition = "2021"\n\n[dependencies]\n'
        + "".join('%s = "%s"\n' % kv for kv in sorted(deps.items()))
        + '\n[profile.release]\ndebug = false\n')
    open(os.path.join(proj, "src", "main.rs"), "w", encoding="utf-8").write(source)
    p = subprocess.run([os.environ.get("CARGO", "cargo"), "build", "--release", "-q"],
                       capture_output=True, text=True, timeout=1200, cwd=proj)
    if p.returncode != 0:
        raise SystemExit("the Rust recording harness does not build with cargo (dependencies: %s); "
                         "cargo needs the network once to fetch them:\n%s"
                         % (", ".join(sorted(deps)), p.stderr[-2000:]))
    shutil_copy = __import__("shutil").copy
    shutil_copy(os.path.join(proj, "target", "release",
                             "ja-harness" + (".exe" if os.name == "nt" else "")), binary)
    os.chmod(binary, 0o755)
    return binary
