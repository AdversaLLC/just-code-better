# Porting a Rust original to Julia

How a recorded Rust unit behaves at the boundary, and what the Julia port must do to match it.
The recording comes from a generated harness compiled with rustc (or cargo when the file uses
external crates); panics and `Err` results are recorded as throws.

## What gets recorded

- Only top-level `pub fn`s with supported types. Non-pub, generic, `unsafe`, `async`, printing
  functions, `&mut` scalars and exotic types stay in Rust; `analyze` names each reason.
- Supported: `i8..i64`, `isize`, `u8..u32`, `usize` → `Int64`; `f32`/`f64` → `Float64`;
  `bool`; `String`/`&str` → `String`; `Vec<T>`/`&[T]` → `Vector`; `[T; N]` (fixed length);
  `Option<T>` → `Union{Nothing,T}`; return `Result<T, E>`.
- A panic is a throw with class `panic`. An `Err(e)` is a throw with class `panic` whose message
  is `format!("{:?}", e)` — a `String` error carries its quotes (`"odd: 5"`).
- A `&mut Vec<T>` parameter is an out-parameter: its final contents are recorded as `args_after`.
  Pushes made before a panic are NOT in the recording (the harness's vector unwinds), so buffer
  locally and flush on success. The vector crosses the boundary at its element width: replicate
  the round trip (`Float64(Float32(x))` for `Vec<f32>`) before appending.

## Matching Rust semantics in Julia

- **Narrowing casts.** The harness decodes recorded `Int64` arguments with `as`-casts, so the
  original saw the truncated value. Replicate: `as u32` → `v & 0xffffffff`; `as u8` → `v & 0xff`;
  `as i8` → `reinterpret(Int8, UInt8(v & 0xff))`; `as u16` → `v & 0xffff`.
- **f32 arithmetic.** Compute in `Float32` (`1.5f0`, `1f-6` literals), widen with `Float64(...)`
  only at the boundary. `exp`/`log` can differ in the last bit across languages: bridge with
  `--float-tolerance 1e-6` (pinned at record).
- **Integer overflow.** Both `Int64` in Julia and release-mode `i64` in Rust wrap two's-complement:
  plain `+`, `-`, `*` match. (`wrapping_*` in the original is explicit about the same thing.)
- **Integer division.** Rust `/` on integers truncates toward zero → Julia `div`. Rust `%` →
  Julia `rem` (which is `%`), NOT `mod`.
- **`f32::max` / `f32::min`.** Rust returns the non-NaN operand; Julia `max` propagates NaN.
  Use `isnan(a) ? b : (isnan(b) ? a : max(a, b))`.
- **f16.** `half::f16::from_bits(b).to_f32()` → `Float32(reinterpret(Float16, UInt16(b & 0xffff)))`.
- **Slice indexing.** `packed[k]` past the end panics; `ja_throw("panic", "index out of bounds...")`
  at the same access, in the same evaluation order. `chunks(n)` yields a short final chunk.
- **Strings.** `.len()` is BYTES → `sizeof(s)`, not `length(s)`. `format!("{}", x)` concatenation
  is plain `*`. Avoid `uppercase`-style locale-sensitive work unless the recording proves it.
- **Error messages.** Only the class is compared by default; still copy messages where cheap, so
  `--messages` stays available.

## The loop

    just-code-better bridge path/to/unit.rs --out julia --float-tolerance 1e-6   # numeric code
    # write src/port.jl (this guide + the recording are the contract)
    just-code-better record julia/unit-jl --count 40
    just-code-better diff julia/unit-jl
    just-code-better gate julia/unit-jl

`enable` does not switch Rust callers; a Rust app switches at the app level: `app record` the
binary, `app front-door`, `app wire`, and the kill switch per glue.
