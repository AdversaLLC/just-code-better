"""Shared helpers: a crate's files, hashing, running the original, running the port."""
import hashlib
import json
import os
import shlex
import shutil
import subprocess
import sys
import tempfile

HERE = os.path.dirname(os.path.abspath(__file__))


class ToolMissing(Exception):
    pass


def sha256_file(path):
    h = hashlib.sha256()
    with open(path, "rb") as f:
        for chunk in iter(lambda: f.read(1 << 16), b""):
            h.update(chunk)
    return h.hexdigest()


def load_config(crate):
    p = os.path.join(crate, "just-code-better.json")
    if not os.path.isfile(p):
        raise SystemExit("%s is not a just-code-better crate (no just-code-better.json); run `just-code-better bridge` first" % crate)
    return json.load(open(p, encoding="utf-8"))


def source_path(crate, cfg):
    return os.path.abspath(os.path.join(crate, cfg["source"]))


def read_jsonl(path):
    out = []
    if os.path.isfile(path):
        for line in open(path, encoding="utf-8"):
            if line.strip():
                out.append(json.loads(line))
    return out


def write_jsonl(path, rows):
    from .codec import dumps
    with open(path, "w", encoding="utf-8") as f:
        for r in rows:
            f.write(dumps(r) + "\n")


def state_dir(crate):
    d = os.path.join(crate, ".just-code-better")
    os.makedirs(d, exist_ok=True)
    return d


def last_gate(crate):
    """The last gate's record, or None. A failed run after a passing one keeps the passing record on disk
    (its counts are the baseline the next gate may not shrink) and adds `last_failed`; read through here,
    that is a failed gate, so nothing reports or enables on the strength of the older pass."""
    p = os.path.join(crate, ".just-code-better", "last-gate.json")  # do not create state while only looking
    if not os.path.isfile(p):
        return None
    last = json.load(open(p))
    if last.get("last_failed"):
        last = dict(last, passed=False, when=last["last_failed"],
                    passed_before=last.get("when") if last.get("passed") else None)
    return last


def run_original(crate, cfg, cases, pin_clock=False, timeout=900):
    """Run the original on `cases` (dicts with id, fn, args); return {id: result}."""
    src = source_path(crate, cfg)
    with tempfile.TemporaryDirectory() as tmp:
        cin, cout = os.path.join(tmp, "in.jsonl"), os.path.join(tmp, "out.jsonl")
        write_jsonl(cin, [{k: c[k] for k in ("id", "fn", "args", "kwargs") if k in c} for c in cases])
        if cfg["lang"] == "python":
            cmd = [sys.executable, os.path.join(HERE, "harness_py.py"), src, cin, cout]
            if pin_clock:
                cmd.append("--pin-clock")
        elif cfg["lang"] == "rust":
            if not shutil.which(os.environ.get("RUSTC", "rustc")):
                raise ToolMissing("rustc is not installed (needed to record a Rust original)")
            from .rust_lang import build_harness
            cmd = [build_harness(crate, cfg), cin, cout]
        else:
            if not shutil.which("node"):
                raise ToolMissing("node is not installed (needed to record a JavaScript original)")
            cmd = ["node", os.path.join(HERE, "harness_js.cjs"), src, cin, cout]
            if pin_clock:
                cmd.append("--pin-clock")
        env = dict(os.environ, TZ="UTC") if pin_clock else os.environ
        # in an empty scratch folder, not beside the source: generated inputs such as "a" or "*.txt" reach
        # os.remove and open() in an original that does file work, and they must not find the user's files
        work = os.path.join(tmp, "cwd")
        os.makedirs(work)
        p = subprocess.run(cmd, capture_output=True, text=True, timeout=timeout, env=env, cwd=work,
                           preexec_fn=_limit_original if os.name == "posix" else None)
        if p.returncode != 0 or not os.path.exists(cout):
            raise SystemExit("running the original failed:\n" + (p.stderr or p.stdout)[-1500:])
        return {r["id"]: r for r in read_jsonl(cout)}


def _limit_original():
    """Caps on every recorded original, whatever its language: CPU seconds and bytes written.
    Address space is capped per-language where it does not break the runtime (the Python harness
    does it inline). This bounds a runaway original; it is not a security sandbox, and the README
    says so."""
    try:
        import resource
        resource.setrlimit(resource.RLIMIT_CPU, (300, 300))
        resource.setrlimit(resource.RLIMIT_FSIZE, (1 << 26, 1 << 26))
    except (ImportError, ValueError, OSError):
        pass


def custom_runner():
    """A stand-in runner is honoured only under the tool's own tests (JUST_CODE_BETTER_TESTING=1): a gate
    that replays through anything else proves nothing about the Julia port."""
    if os.environ.get("JUST_CODE_BETTER_TESTING") == "1":
        return os.environ.get("JUST_CODE_BETTER_RUNNER")
    return None


def runner_cmd(crate, cases_path, out_path, engine):
    custom = custom_runner()
    if custom:
        return shlex.split(custom) + [crate, "file", cases_path, out_path, engine]
    julia = os.environ.get("JULIA", "julia")
    if not shutil.which(julia):
        raise ToolMissing("julia is not installed or not on PATH (run `just-code-better doctor`)")
    return [julia, "--startup-file=no", "--project=" + crate, os.path.join(crate, "src", "run.jl"),
            "file", cases_path, out_path, engine]


class PortCrashed(SystemExit):
    """The port does not load or crashed; the CLI exits with the message, the gate records a failure."""


def _run_batch(crate, pending, engine, timeout, case_timeout, first_case_timeout):
    """One runner process over `pending`. Returns (results, stderr, stalled_id): stalled_id is the
    case being computed when per-case progress stopped (the process was killed), or None."""
    import time
    with tempfile.TemporaryDirectory() as tmp:
        cin, cout = os.path.join(tmp, "in.jsonl"), os.path.join(tmp, "out.jsonl")
        write_jsonl(cin, [{k: c[k] for k in ("id", "fn", "args", "kwargs") if k in c} for c in pending])
        p = subprocess.Popen(runner_cmd(crate, cin, cout, engine),
                             stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True)
        start = time.monotonic()
        deadline = start + first_case_timeout  # the first case carries startup and compilation
        done = 0
        stalled = None
        while True:
            if p.poll() is not None:
                break
            now = time.monotonic()
            if now - start > timeout:
                p.kill()
                p.wait()
                raise subprocess.TimeoutExpired(p.args, timeout)
            lines = 0
            if os.path.exists(cout):
                with open(cout, encoding="utf-8", errors="replace") as f:
                    text = f.read()
                lines = text.count("\n")
            if lines > done:
                done = lines
                deadline = now + case_timeout
            elif now > deadline:
                p.kill()
                p.wait()
                if done < len(pending):
                    stalled = pending[done]["id"]
                break
            time.sleep(0.05)
        out, err = p.communicate()
        if not os.path.exists(cout):
            raise PortCrashed("the port did not run (it does not load or it crashed):\n"
                             + (err or out)[-2500:])
        res = {r["id"]: r for r in read_jsonl(cout)}
        return res, err, stalled


def run_port(crate, cases, engine="julia", timeout=1800, case_timeout=30, first_case_timeout=300,
             restarts=5):
    """Run `cases` through the port with the given engine (julia or just); return {id: result}.
    A case whose answer does not arrive within `case_timeout` seconds is marked timed out, the
    runner is restarted on the cases after it (at most `restarts` times), and the whole run still
    respects `timeout`."""
    results, stderr_all, pending, tries = {}, "", list(cases), 0
    while pending:
        res, err, stalled = _run_batch(crate, pending, engine, timeout, case_timeout, first_case_timeout)
        results.update(res)
        stderr_all += err or ""
        if stalled is None:
            break
        results[stalled] = {"id": stalled, "timeout": case_timeout}
        idx = next(i for i, c in enumerate(pending) if c["id"] == stalled)
        pending = pending[idx + 1:]
        tries += 1
        if tries > restarts:
            for c in pending:  # bounded: whatever is left gets no answer rather than another hang
                results[c["id"]] = {"id": c["id"], "timeout": case_timeout}
            break
    results["_stderr"] = stderr_all[-1500:]
    return results


def dependencies(crate, cfg):
    """The source file and every local file it reaches through imports, transitively: what
    `record` pins and `gate` re-checks."""
    from . import analyze as an
    src = source_path(crate, cfg)
    seen, queue, files = {os.path.abspath(src)}, [src], [src]
    while queue:
        cur = queue.pop(0)
        try:
            info = an.analyze_file(cur)
        except (ValueError, RuntimeError, SyntaxError):
            continue  # an import in another language or unreadable: the direct pin still holds
        for f in an.local_imports(cur, info):
            if os.path.abspath(f) not in seen:
                seen.add(os.path.abspath(f))
                files.append(f)
                queue.append(f)
    return [{"path": os.path.relpath(f, crate), "sha256": sha256_file(f)} for f in files]


def portable_functions(cfg):
    return cfg["functions"]
