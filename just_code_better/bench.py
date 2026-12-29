"""`bench`: time the recorded cases on the original and on the port, crossing included, with the
port alone apart where the runtime reports it, plus the machine's load and runtime versions."""
import json
import os
import time

from . import crate as cr
from . import record as rc


def bench(crate, write=print):
    cfg = cr.load_config(crate)
    cases = cr.read_jsonl(os.path.join(crate, "cases.jsonl"))
    if not cases:
        raise SystemExit("no recording: run `just-code-better record %s` first" % crate)

    t0 = time.monotonic()
    cr.run_original(crate, cfg, cases)
    orig_wall = time.monotonic() - t0

    os.environ["JA_TIME"] = "1"
    try:
        t0 = time.monotonic()
        res = cr.run_port(crate, cases)
        port_wall = time.monotonic() - t0
    finally:
        del os.environ["JA_TIME"]
    ns = [v["ns"] for v in res.values() if isinstance(v, dict) and "ns" in v]
    port_alone = sum(ns) / 1e9 if ns else None

    try:
        load = os.getloadavg()[0]
    except OSError:
        load = None
    out = {
        "cases": len(cases),
        "original": {"wall_s": round(orig_wall, 4), "per_case_ms": round(1000 * orig_wall / len(cases), 4)},
        "port": {"wall_s": round(port_wall, 4), "per_case_ms": round(1000 * port_wall / len(cases), 4),
                 "alone_s": round(port_alone, 4) if port_alone is not None else None,
                 "alone_per_case_ms": round(1000 * port_alone / len(cases), 4) if port_alone is not None else None},
        "machine": {"load1": load, "runtime": rc.runtime_versions(cfg["lang"])},
        "when": __import__("datetime").datetime.now(__import__("datetime").timezone.utc).isoformat(),
    }
    json.dump(out, open(os.path.join(cr.state_dir(crate), "bench.json"), "w"), indent=1)
    write("%d recorded cases, one pass each (harness and process start included on both sides):" % len(cases))
    write("  original                 %8.3fs  (%.3f ms/case)" % (orig_wall, out["original"]["per_case_ms"]))
    write("  port (crossing included) %8.3fs  (%.3f ms/case)" % (port_wall, out["port"]["per_case_ms"]))
    if port_alone is not None:
        write("  port alone               %8.3fs  (%.3f ms/case); the rest of the port line is the "
              "crossing: process start, compilation and IO" % (port_alone, out["port"]["alone_per_case_ms"]))
    else:
        write("  port alone               not reported by this runner (real Julia reports per-case time)")
    if load is not None:
        write("  machine load (1 min)     %.2f" % load)
    write("saved to %s" % os.path.join(cr.state_dir(crate), "bench.json"))
    return out
