# Porting Python to Julia (and Just.jl)

Types come from the hints; an unhinted parameter takes its default's type, else `any`. `*args`,
`**kwargs`, generators, async and classes keep a function in Python (`analyze` says why).
Values in `cases.jsonl` use markers: `{"$num": "NaN"}`, `$tuple`, `$set`, `$bytes`, `$dict`,
`$undefined`. The runtime decodes them for you: tuple to `Tuple`, set to `Set`, bytes to
`Vector{UInt8}`, NaN/Inf/-0 to floats, and a dict with non-string keys to a `Dict{Any,Any}`. Plain JSON
objects arrive as `JAObject` (an ordered dict; build results with `JAObject()` and `o["k"] = v`).

## Constructs

- **Errors**: `raise ValueError("m")` becomes `ja_throw("ValueError", "m")`. `diff` compares the
  class, and the message only after `record --messages`. A Julia error you did not mean (a
  `BoundsError`, a `MethodError`) is a different class from the original's and fails the case.
- **None** is `nothing`. A parameter typed `Optional[T]` arrives as `T` or `nothing`.
- **Truthiness**: Python's `if x:` is false for `0`, `0.0`, `""`, `[]`, `{}`, `None`. Julia only
  accepts `Bool` in a condition: write the test out (`!isempty(x)`, `x != 0`).
- **Mutated arguments**: a function that changes its argument in place (`xs.sort()`) must change
  the same `Vector` (`sort!(xs)`); `args_after` is compared. Return `nothing` for `None`.
- **print**: `println` is captured and compared as stdout.
- **Just.jl**: see [rules.md](rules.md).

## Traps (each one made a recorded case differ somewhere)

- **int is unbounded.** Julia's `Int64` wraps silently: `9223372036854775807 + 1` is a negative
  number. A recorded result beyond 64 bits is dropped by `record` (it says how many), so a port
  that wraps passes unless the user asks you to check it. Use `Base.checked_add` (or `BigInt`)
  where overflow is part of what the function means, and tell the user which one you chose.
- **Floor division and modulo**: `//` is `fld(a, b)` and `%` is `mod(a, b)` (sign of the divisor),
  `divmod` is `fldmod`. `÷` and `rem` truncate, like Rust, and are wrong here. Division by zero:
  Python raises `ZeroDivisionError` for ints *and* floats (`1.0 / 0.0`, `1.0 // 0.0`, `1 % 0`);
  Julia returns `Inf`/`NaN` for floats and throws `DivideError` for ints. Check and
  `ja_throw("ZeroDivisionError", "division by zero")`.
- **`/` always gives a float**, even for `4 / 2` (`2.0`). Julia's `/` does too; Julia's `÷` does not.
  Int-or-float results the original passes through must keep their kind: `diff` distinguishes `2`
  from `2.0`.
- **round**: `round(x)` is half-to-even and returns an `int` (Julia: `round(Int, x)`, which is also
  half-to-even); `round(x, n)` works on the shortest decimal repr of `x` in Python and on the
  binary value in Julia, so `round(2.675, 2)` is `2.67` in both but other values differ. Record
  such inputs and compare.
- **Strings are code points.** `len`, indexes and slices count code points. Julia's `length(s)`
  does too, but `s[i]` is a *byte* index and throws on a non-boundary: use `collect(s)`,
  `first(s, n)`, `last(s, n)` or `nextind`.
- **Case mapping is full Unicode**: `"ß".upper()` is `"SS"`, `"İ".lower()` is `"i̇"` (two code
  points) and a final sigma lowercases to `ς`. Julia's `uppercase`/`lowercase` map one code point
  to one, and there are 102 such expansions (`"ǰ".upper()` is `"J̌"`, ligatures like `"ﬁ"` become `"FI"`). Generate the
  table from Python itself (`[(hex(c), ascii(chr(c).upper())) for c in range(0x110000) if len(chr(c).upper()) != 1]`) and look
  it up per character: see `PY_UPPER_EXPANSIONS`, `pyupper` and `pylower` in `tests/fixtures/ports/textkit.port.jl`. Mark such a generated table with a `# data-table: <reason>` comment on the line above its `const`: `gate` leaves up to 400
  marked lines out of the size limit, and still reads them for the cheat guard. A fixed
  pool of test strings never reaches these; the held-out step's wide random strings do.
- **`str.split()`** with no argument splits on runs of whitespace and drops empty strings, like
  Julia's `split(s)`, but the two disagree on a few characters (U+001C to U+001F, U+0085 are
  whitespace in Python; check them). `s.split(",")` keeps empty pieces: `split(s, ","; keepempty=true)`.
- **float printing**: `repr(1e16)` is `1e+16`, Julia prints `1.0e16`; `repr(1e-5)` is `1e-05`.
  `str(float)` formatting is a function you port; do not rely on `string(x)`.
- **bool is an int**: `True + 1 == 2`, `isinstance(True, int)`. Julia's `Bool` is also a `Number`,
  but `JSON`-recorded `true` arrives as `Bool`: keep it a `Bool` when the original returns it.
- **dict and set order**: dicts keep insertion order (use `JAObject`, not `Dict`); set iteration
  order comes from hashing, so a function that returns a list built from a set is order-dependent
  in the original. `diff` compares sets as sets and lists in order.
- **NaN**: `nan == nan` is false in both; `max(nan, 1)` is `nan` in Python (first wins unless a
  later value compares greater) and `nan` in Julia's `max` for any position: differs for
  `max(1, nan)` (Python gives `1`). Port `min`/`max` over several arguments by the original's rule.
- **`sum()`** of floats uses compensated summation in Python 3.12+; a plain loop does not match.
  Write the compensation (Neumaier) or record the inputs that expose the difference.
- **Clock and random** (`time.time`, `datetime.now`, `random`): the original's answers change
  between runs; `record` drops cases that differ between two runs of the original, so such
  functions end up with few cases. Port them only with the user's say-so.

## What `gate` refuses to count

A port that answers from a table of recorded values, shells out (`run`, ``` `cmd` ```, `ccall`),
calls `eval`/`include_string`, reads `cases.jsonl`, or leaves `ja_todo` in is refused. Port the
logic.
