"""`report`: a unit's result for a pull request or README: REPORT.md and card.svg with the recorded
cases matched, the held-out result, the timing from `bench` and the machine."""
import json
import os

from . import crate as cr

CARD = """<svg xmlns="http://www.w3.org/2000/svg" width="460" height="120" role="img" aria-label="just-code-better report">
  <rect width="460" height="120" rx="8" fill="#1a1b26"/>
  <text x="16" y="28" font-family="monospace" font-size="15" fill="#c0caf5">just-code-better · {unit} ({lang} → Julia{just})</text>
  <text x="16" y="54" font-family="monospace" font-size="13" fill="{colour}">{cases} recorded cases{matched} · gate {gate}</text>
  <text x="16" y="76" font-family="monospace" font-size="12" fill="#7aa2f7">{bench}</text>
  <text x="16" y="98" font-family="monospace" font-size="11" fill="#565f89">{machine}</text>
</svg>
"""


def report(crate, write=print):
    cfg = cr.load_config(crate)
    sdir = os.path.join(crate, ".just-code-better")
    last = cr.last_gate(crate)
    if last is None:
        write("no gate has run for %s yet: run `just-code-better gate %s`, then `bench`, then `report`"
              % (crate, crate))
        return
    bench_path = os.path.join(sdir, "bench.json")
    bench = json.load(open(bench_path)) if os.path.isfile(bench_path) else None

    port = open(os.path.join(crate, "src", "port.jl"), encoding="utf-8").read() \
        if os.path.isfile(os.path.join(crate, "src", "port.jl")) else ""
    has_just = "__just" in port
    gate_line = "%s (%s%s)" % ("PASS" if last.get("passed") else "FAIL", (last.get("when") or "")[:19],
                               "; stand-in runner, not evidence" if last.get("runner") else "")
    if bench and bench["port"].get("alone_per_case_ms") is not None:
        speed = ("original %.3f ms/case; port alone %.3f ms/case; crossing included %.3f ms/case"
                 % (bench["original"]["per_case_ms"], bench["port"]["alone_per_case_ms"],
                    bench["port"]["per_case_ms"]))
    elif bench:
        speed = ("original %.3f ms/case; port with crossing %.3f ms/case"
                 % (bench["original"]["per_case_ms"], bench["port"]["per_case_ms"]))
    else:
        speed = "no bench yet: run `just-code-better bench %s`" % crate
    machine = ""
    if bench:
        machine = "machine: load %s, %s" % (bench["machine"]["load1"],
                                            ", ".join("%s %s" % kv for kv in bench["machine"]["runtime"].items()))

    md = ["# %s: ported to Julia%s\n" % (cfg["unit"], " + Just.jl" if has_just else ""),
          "- **Gate:** %s" % gate_line,
          "- **Recorded cases:** %d, %s" % (last.get("cases", 0), "all matched at this gate" if last.get("passed") else
                                            "not vouched for: the last gate failed%s" % (
                                                " (an earlier gate passed, %s)" % last["passed_before"][:19]
                                                if last.get("passed_before") else "")),
          "- **Port tests:** %d" % last.get("tests", 0),
          "- **Timing:** %s" % speed]
    if machine:
        md.append("- **%s**" % machine)
    md += ["", "What a pass means: the port cleared the gate's checks (recording unaltered, nothing",
           "unported, no dynamic code or IO, no recorded answers pasted in, size in bounds, every",
           "recorded case matching under every engine, fresh held-out inputs matching). Untested",
           "inputs can still behave differently.", ""]
    open(os.path.join(crate, "REPORT.md"), "w", encoding="utf-8").write("\n".join(md))
    open(os.path.join(crate, "card.svg"), "w", encoding="utf-8").write(CARD.format(
        unit=cfg["unit"], lang=cfg["lang"], just=" + Just.jl" if has_just else "",
        cases=last.get("cases", 0), gate=gate_line.split(" ")[0],
        colour="#9ece6a" if last.get("passed") else "#f7768e", matched=" matched" if last.get("passed") else "", bench=speed[:70], machine=machine[:70]))
    write("wrote %s and %s" % (os.path.join(crate, "REPORT.md"), os.path.join(crate, "card.svg")))
