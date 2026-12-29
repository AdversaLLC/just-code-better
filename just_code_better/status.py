"""`map`: one line per unit under the out folder: recording, last gate, switch state, drift.
`--write` saves the same table as MAP.md so upstream changes show up in the diff."""
import json
import os

from . import crate as cr


def unit_row(crate):
    cfg = cr.load_config(crate)
    cases = cr.read_jsonl(os.path.join(crate, "cases.jsonl")) if os.path.isfile(
        os.path.join(crate, "cases.jsonl")) else []
    sdir = os.path.join(crate, ".just-code-better")  # do not create state while only looking
    last_path = os.path.join(sdir, "last-gate.json")
    last = json.load(open(last_path)) if os.path.isfile(last_path) else None
    if last is None:
        gate = "no gate yet"
    else:
        gate = "gate %s %s" % ("PASS" if last["passed"] else "FAIL", (last.get("when") or "")[:19])
    en_path = os.path.join(sdir, "enabled.json")
    enabled = os.path.isfile(en_path)
    shadow = enabled and json.load(open(en_path)).get("mode") == "shadow"
    stale = ""
    meta_path = os.path.join(crate, "recorded-from.json")
    if os.path.isfile(meta_path):
        meta = json.load(open(meta_path, encoding="utf-8"))
        changed = [d["path"] for d in meta["source"]
                   if not os.path.isfile(os.path.join(crate, d["path"]))
                   or cr.sha256_file(os.path.join(crate, d["path"])) != d["sha256"]]
        if changed:
            stale = "stale: the original changed past the recording (%s)" % ", ".join(changed)
    return {"unit": cfg["unit"], "lang": cfg["lang"], "cases": len(cases), "gate": gate,
            "switch": ("shadow" if shadow else "on") if enabled else "off", "stale": stale}


def crates_in(out_dir):
    if not os.path.isdir(out_dir):
        return []
    return sorted(os.path.join(out_dir, d) for d in os.listdir(out_dir)
                  if os.path.isfile(os.path.join(out_dir, d, "just-code-better.json")))


def map_cmd(out_dir, write=print, write_file=False):
    crates = crates_in(out_dir)
    if not crates:
        write("no units under %s (crates are folders holding just-code-better.json)" % out_dir)
        return
    lines = ["| unit | lang | cases | gate | switch | drift |", "|---|---|---|---|---|---|"]
    for c in crates:
        r = unit_row(c)
        lines.append("| %s | %s | %d | %s | %s | %s |" % (
            r["unit"], r["lang"], r["cases"], r["gate"], r["switch"], r["stale"]))
    for line in lines:
        write(line)
    if write_file:
        open(os.path.join(out_dir, "MAP.md"), "w", encoding="utf-8").write(
            "# Migration map\n\n" + "\n".join(lines) + "\n")
        write("wrote %s" % os.path.join(out_dir, "MAP.md"))
