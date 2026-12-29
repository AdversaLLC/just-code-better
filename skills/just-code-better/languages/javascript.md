# Porting JavaScript and TypeScript to Julia (and Just.jl)

Types come from TypeScript annotations or JSDoc (`@param {number} n`). An untyped parameter is
`any`. `analyze` reads `.js`, `.ts`, `.mjs`, `.cjs` with the TypeScript compiler API (`typescript@6`).
Classes, async functions, generators, callbacks and `this` keep a function in JavaScript.
Markers: `{"$num": "NaN" | "Infinity" | "-Infinity" | "-0"}` and `{"$undefined": true}` (decoded to
`missing`); `null` arrives as `nothing`.

## Constructs

- **Errors**: `throw new RangeError("m")` becomes `ja_throw("RangeError", "m")`. `diff` compares the
  class name. A class of the original's own that extends `Error` counts as its own name.
- **number is Float64.** Every number, integers included, is a `Float64`; `1` and `1.0` are the
  same value, and `diff` compares numbers by value. Bitwise operators truncate to `Int32`
  (`>>>` to `UInt32`): convert explicitly.
- **undefined vs null**: `missing` is `undefined`, `nothing` is `null`.
- **Objects** keep insertion order except integer-like keys, which come first in numeric order
  (`Object.keys({b:1, 2:1, a:1, 1:1})` is `["1","2","b","a"]`). Use `JAObject`.
- **Mutated arguments** are compared after the call (`args_after`); change the same `Vector`.
- **console.log** output is captured as stdout; in Julia use `println` (with `join(args, " ")`).

## Traps

- **Strings are UTF-16.** `"😀".length` is 2; Julia's `length("😀")` is 1 and `s[i]` is a byte
  index. Work on `transcode(UInt16, s)` and convert back with `transcode(String, units)`. A slice
  that cuts a surrogate pair gives a string no Julia `String` can hold; where the original does that,
  ask the user.
- **Printing numbers**: `String(1e21)` is `"1e+21"`, `String(1e-7)` is `"1e-7"`, `String(-0)` is
  `"0"`, `String(2^53)` is `"9007199254740992"`; Julia prints `1.0e21`, `1.0e-7`, `-0.0`,
  `9.007199254740992e15`. Port `Number::toString` (shortest round-trip digits, then JS's exponent
  rules); do not use `string(x)`.
- **Rounding**: `Math.round` rounds half up (towards +Infinity): `Math.round(-2.5)` is `-2`,
  `Math.round(2.5)` is `3`; Julia's `round` is half-to-even. Use `floor(x + 0.5)` except for the
  values where `x + 0.5` rounds (0.49999999999999994, and anything >= 2^52, which is already whole);
  keep `-0` for results in `(-0.5, 0)`. `(2.5).toFixed(0)` is `"3"` and `(1.005).toFixed(2)` is
  `"1.00"`: `toFixed` formats the exact binary value, so use `BigFloat` or exact arithmetic.
- **`parseInt` and `parseFloat`** read a prefix (`parseInt("12px")` is 12); `Number("")` is 0 and
  `Number(" 12 ")` is 12. `Number.isInteger(5.0)` is true.
- **`sort()` without a comparator** sorts as strings (`[10, 9, 1]` becomes `[1, 10, 9]`) by UTF-16
  code units; with a comparator it is stable. Julia's `sort!` is not guaranteed stable for every
  algorithm: pass `alg=MergeSort`.
- **`Math.max()`/`Math.min()`** propagate NaN and treat `-0` below `0`, like Julia's `max`/`min`;
  with no arguments they give `-Infinity`/`Infinity`.
- **Truthiness**: `0`, `-0`, `NaN`, `""`, `null`, `undefined`, `false` are falsy; `[]` and `{}` are
  truthy (unlike Python). Julia accepts only `Bool` in a condition: write the test out.
- **`==` coerces**: `"1" == 1` is true, `null == undefined` is true, `NaN != NaN`. `===` does not
  coerce. Port the one the original uses.
- **Case mapping** of `toUpperCase` is full Unicode, like Python (`"ß"` becomes `"SS"`).
- **`Date`, `Intl`, `localeCompare`, `normalize`, `toLocale*`**: depend on the runtime's data; port
  only the formats the user's data holds, and record real inputs with `--inputs`.
- **Clock and random** (`Date.now`, `Math.random`): see the Python guide.

## Recording

`record <crate> --inputs file.jsonl` adds the user's real inputs (one `{"fn": ..., "args": [...]}`
per line). Exports that are not function declarations (`export const f = () => ...`) are
analyzed too; an arrow function with untyped parameters is `any`.

## Upper-casing one character

`s[0].toUpperCase()` can return more than one character (`"ß"` gives `"SS"`, `"ΐ"` gives three code points): 102 such
expansions. Julia's `uppercase(::Char)` maps one to one. Generate the table from Node itself and look it up, as
`JS_UPPER_EXPANSIONS` does in `tests/fixtures/ports/mathkit.port.jl`, marked `# data-table: <reason>`. And `s[0]` is one
UTF-16 unit: for a character outside the BMP it is half a surrogate pair, which `toUpperCase` leaves unchanged.
