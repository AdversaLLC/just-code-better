"""`log`: every gate result and every switch for a unit, oldest first, with the time."""
import json
import os

from . import crate as cr


def events(crate):
    sdir = cr.state_dir(crate)
    rows = []
    hist = os.path.join(sdir, "gate-history.jsonl")
    if os.path.isfile(hist):
        for r in cr.read_jsonl(hist):
            rows.append((r["when"], "gate %s (%d failed, %d warnings)" % (
                "PASS" if r["passed"] else "FAIL", r["failed"], r["warned"])))
    audit = os.path.join(sdir, "audit.jsonl")
    if os.path.isfile(audit):
        for r in cr.read_jsonl(audit):
            rows.append((r["when"], "%s  port %s" % (r["event"], (r.get("port_sha256") or "")[:12])))
    rows.sort(key=lambda x: x[0])
    return rows


def log(crate, write=print):
    rows = events(crate)
    if not rows:
        write("nothing yet: no gate has run and nothing was switched (%s)" % crate)
        return
    for when, line in rows:
        write("%s  %s" % (when, line))


def record_switch(crate, event):
    """Called by enable/disable so `log` shows every switch."""
    import datetime
    port = os.path.join(crate, "src", "port.jl")
    row = {"event": event, "when": datetime.datetime.now(datetime.timezone.utc).isoformat(),
           "port_sha256": cr.sha256_file(port) if os.path.isfile(port) else None}
    with open(os.path.join(cr.state_dir(crate), "audit.jsonl"), "a") as f:
        f.write(json.dumps(row) + "\n")
