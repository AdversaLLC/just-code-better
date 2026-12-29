---
name: just-code-better
description: Port an app (Python, JavaScript, TypeScript, Rust) to Julia, or to Julia plus Just.jl (Prolog), one unit or the whole app at a time, and prove it behaves the same. Use when the user says just-code-better, "port this to Julia", "Just.jl", or asks to rewrite code in Julia and check it against the original.
---

# just-code-better

The same loop as rust-anything, with `port.jl` in place of `port.rs`. The tool has no translator inside: you
(the agent) write the Julia. It records what the original does, replays every recorded case against your
port and calls it done only when every case matches and `gate` passes.

```
analyze -> bridge -> record -> port.jl (you) -> diff -> gate -> enable / disable
```

## Before writing a port, read the guide for the original's language

[languages/python.md](languages/python.md), [languages/javascript.md](languages/javascript.md) or
[languages/rust.md](languages/rust.md): how its
constructs map to Julia and the traps that made recorded cases differ (unbounded ints, floor division,
half-even rounding, code points vs UTF-16, case mapping, float printing, truthiness). For a
function that may also get a Just.jl version, read [languages/rules.md](languages/rules.md).
Do not read `cases.jsonl` or `just_code_better/` itself; `just-code-better cases <crate>` summarizes the
recording.

## Steps

1. `just-code-better analyze <repo>`: port order, risks with the reason each function stays in its language.
2. `just-code-better bridge <file> [--just]`: creates `julia/<unit>-jl/` with `src/port.jl` stubs, the runner,
   `just-code-better.json` (signatures) and, for Python, the wrapper the callers load.
3. `just-code-better record <crate>`: runs the original on generated edge cases, traps (non-ASCII, emoji, `-0`,
   `NaN`, integer edges, float printing) and `--inputs file.jsonl`; saves `cases.jsonl` and `recorded-from.json`.
   Read the per-function error counts. A function that raises must have recorded failing cases.
4. Write `src/port.jl` (read `TASK.md` if `go` wrote one). Rules: throw what the original throws with
   `ja_throw("ValueError", "msg")`; return what it returns; no shelling out, no `eval`, no `ccall`, never read
   `cases.jsonl`. Python's `str` methods use full Unicode mapping and Julia's use simple mapping; JavaScript
   indexes UTF-16 code units. The traps in the recording show every place the two differ.
5. `just-code-better diff <crate>`: every mismatch with where it first differs and a short group id, so 40
   failing cases from one bug read as one line. Fix at the source and run again.
6. A function marked Just.jl-eligible (pure numbers in and out) may also get `NAME__just`, written as Just.jl
   clauses (`using Just.jl`; `bridge --just` adds the dependency). `diff --engine both` replays under each.
7. `just-code-better gate <crate>`: done means this passes: recording unaltered and current, nothing unported,
   error paths recorded, no unsafe or dynamic code, no spawning or foreign runtime, cheat guard, size,
   behavior in each engine, and held-out inputs (fresh ones from a new seed plus recorded calls with one
   change each).
8. `just-code-better enable <crate>` (Python originals) routes callers to Julia after a passing gate;
   `disable` restores the original byte for byte. `JUST_CODE_BETTER_MODE=old|shadow|new`,
   `JUST_CODE_BETTER_ENGINE=julia|just`.

`just-code-better go <file-or-folder> [--agent 'claude -p']` runs the loop end to end. `selftest` plants a
cheat for every refusal the gate makes and requires each to be caught. `doctor` checks the runtimes.

Useful along the way: `next <crate>` (the next step), `coverage` (input gaps to feed `record --inputs`),
`mutate` (planted changes the recording must catch), `confidence` (what the evidence adds up to),
`shadow` (callers keep the original's answers, mismatches reported), `bench` + `report` (timing and
REPORT.md), `map`/`log` (every unit's state, one unit's history), `rules --add` (a correction every
future task must honor).

## Whole-app mode (any language in)

`app record <repo> -- CMD` records the app's CLI (or server with `--http`) twice per case;
`app replay <repo> -- BUILD` holds any build to it. `app front-door` writes a Julia `main.jl` where
every command runs the original (replays 100% from day one); `app wire` hands commands to gated
units or named glue with a kill switch per glue; `app lift` makes it pure Julia only when a replay
shows fallback rate 0 and every `obligations` entry is attested. `app drift` fails CI when the
original moves past the recording.

## Limits (say them plainly)

- Unit loop: functions only — classes, async, generators stay in the original language (kwargs are
  recorded by binding them to positions). Whole apps of any language go through `app` mode.
- `enable` switches Python callers; Rust and JS apps switch at the app level through `app wire`.
- The gate proves the port matches the recording and fresh inputs, not every possible input.
