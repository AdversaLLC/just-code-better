"""`docs brief` and `docs explain`: a one-page intro for an agent, and a plain reading of a
unit's last verdict with the next command to run."""
import json
import os

from . import crate as cr

BRIEF = """\
# just-code-better in one page

just-code-better ports an app to Julia (and Just.jl) one unit at a time, checked against the
original's recorded behavior at every step. It is rust-anything's loop with `port.jl` for
`port.rs`. There is no translator inside: a coding agent writes the Julia; the tool only
ever checks it against what the original does.

The loop, per unit:

1. `analyze <repo>` - what to port first, and what is risky.
2. `bridge <file> --just` - scaffold the crate: `src/port.jl` (stubs), the runtime, the config.
3. `record <crate>` - run the original on generated and given inputs; save every call.
4. Write `src/port.jl` (the agent's job). fit for rules functions may get a `NAME__just`
   version in Just.jl rules; `JUST_CODE_BETTER_ENGINE=julia|just` switches engines.
5. `diff <crate>` - replay every recorded case against the port.
6. `gate <crate>` - done means this passes: recording unaltered, nothing unported, no dynamic
   code, no file or process access, no recorded answers pasted in, size in bounds, every case
   matching under every engine, and fresh held-out inputs matching too.
7. `enable <crate>` - route callers to the port; `disable` restores the original byte for byte.

Rules that do not bend: the gate fails closed; anything that loosens a verdict needs an
explicit flag and is printed in the verdict; the port is one file with no dependencies
beyond Just.jl; `selftest` plants bugs the gate must refuse.

`map <out>` shows every unit's state; `log <crate>` the history; `rules <out>` the port rules
every task includes.
"""


def brief(write=print):
    for line in BRIEF.splitlines():
        write(line)


def explain(crate, write=print):
    sdir = os.path.join(crate, ".just-code-better")
    last_path = os.path.join(sdir, "last-gate.json")
    if not os.path.isfile(last_path):
        write("no gate has run for %s yet: run `just-code-better gate %s`" % (crate, crate))
        return
    last = json.load(open(last_path))
    hist = os.path.join(sdir, "gate-history.jsonl")
    runs = cr.read_jsonl(hist) if os.path.isfile(hist) else []
    tail = runs[-1] if runs else None
    if tail and not tail["passed"]:
        write("the last gate FAILED (%s): %d check(s) failed, %d warning(s)." % (
            tail["when"][:19], tail["failed"], tail["warned"]))
        write("run `just-code-better gate %s` to see each check; every FAIL line names what to fix." % crate)
        if last.get("passed"):
            write("an earlier gate passed (%s); the port or the recording changed since." % (last.get("when") or "")[:19])
        return
    write("the last gate passed (%s): %d recorded case(s), port %s." % (
        (last.get("when") or "")[:19], last.get("cases", 0), (last.get("port_sha256") or "")[:12]))
    if last.get("runner"):
        write("it ran under a stand-in runner (tests only): a real `gate` run is still needed before `enable`.")
    else:
        write("next: `just-code-better enable %s` routes callers to the port; `disable` restores the original." % crate)
