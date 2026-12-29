#!/usr/bin/env bash
# The whole loop on the Python and JS examples with the real Julia port: bridge, record, diff, gate,
# enable/disable, then selftest. Run from just-code-better/.
set -euo pipefail
ROOT="$(cd "$(dirname "$0")/.." && pwd)"
JA="$ROOT/just-code-better"
TMP="$(mktemp -d)"
cp -r "$ROOT/tests/fixtures/python-textkit" "$ROOT/tests/fixtures/js-mathkit" "$TMP/"
cd "$TMP"

echo "=== analyze"; "$JA" analyze .

echo "=== python original: textkit.py"
"$JA" bridge python-textkit/textkit.py --out julia --just
cp "$ROOT/tests/fixtures/ports/textkit.port.jl" julia/textkit-jl/src/port.jl
julia --project=julia/textkit-jl -e 'using Pkg; Pkg.instantiate()'
"$JA" record julia/textkit-jl --count 100 --from-tests
grep -q '"from":"tests"' julia/textkit-jl/cases.jsonl
"$JA" diff julia/textkit-jl --engine both
mkdir -p julia/textkit-jl/test
cat > julia/textkit-jl/test/port-tests.jl <<'JL'
include(joinpath(@__DIR__, "..", "src", "ja.jl"))
using .JA
include(joinpath(@__DIR__, "..", "src", "port.jl"))
using Test
@test slugify("Hello, World!") == "hello-world"
@test celsius_to_f(0.0) == 32.0
JL
"$JA" gate julia/textkit-jl --held-out-cases 300 | tee /tmp/gate.out
grep -q "2 @test(s) in test/port-tests.jl, all pass" /tmp/gate.out
grep -q "^comparison:" /tmp/gate.out
sha_before=$(sha256sum python-textkit/textkit.py | cut -d' ' -f1)
"$JA" enable julia/textkit-jl
JUST_CODE_BETTER_MODE=new python3 - <<'PY'
import sys
sys.path.insert(0, "python-textkit")
import textkit
assert textkit.slugify("Hello, World!") == "hello-world"
assert textkit.celsius_to_f(100.0) == 212.0
assert textkit.pad_left("ab", 5, "*") == "***ab"
try:
    textkit.clamp(1, 5, 2)
except ValueError as e:
    assert str(e) == "lo > hi"
else:
    raise SystemExit("clamp did not raise")
print("enabled wrapper answers from Julia")
PY
JUST_CODE_BETTER_ENGINE=just JUST_CODE_BETTER_MODE=new python3 -c "
import sys; sys.path.insert(0, 'python-textkit')
import textkit; assert textkit.celsius_to_f(100.0) == 212.0; print('Just.jl engine answers too')"
"$JA" disable julia/textkit-jl

echo "=== bench and report"
"$JA" bench julia/textkit-jl | tee /tmp/bench.out
grep -q "port alone" /tmp/bench.out
"$JA" report julia/textkit-jl
test -s julia/textkit-jl/REPORT.md && test -s julia/textkit-jl/card.svg
grep -q "ported to Julia" julia/textkit-jl/REPORT.md

echo "=== shadow: original answers, port runs beside"
"$JA" shadow julia/textkit-jl
python3 - <<'PY'
import sys
sys.path.insert(0, "python-textkit")
import textkit
assert textkit.slugify("Hello, World!") == "hello-world"
print("shadow wrapper returns the original's answer")
PY
"$JA" disable julia/textkit-jl
test "$(sha256sum python-textkit/textkit.py | cut -d' ' -f1)" = "$sha_before"
echo "disable restored the original byte for byte"

echo "=== python original: ssm.py (tiny Mamba, Samba-style block, reversible recurrence)"
cp -r "$ROOT/tests/fixtures/python-ssm" "$TMP/"
"$JA" bridge python-ssm/ssm.py --out julia --just --float-tolerance 1e-6
cp "$ROOT/tests/fixtures/ports/ssm.port.jl" julia/ssm-jl/src/port.jl
julia --project=julia/ssm-jl -e 'using Pkg; Pkg.instantiate()'
"$JA" record julia/ssm-jl --count 60
"$JA" diff julia/ssm-jl --engine both
"$JA" gate julia/ssm-jl --held-out-cases 200

echo "=== javascript original: mathkit.js"
"$JA" bridge js-mathkit/mathkit.js --out julia
cp "$ROOT/tests/fixtures/ports/mathkit.port.jl" julia/mathkit-jl/src/port.jl
"$JA" record julia/mathkit-jl --count 100
"$JA" diff julia/mathkit-jl
"$JA" gate julia/mathkit-jl --held-out-cases 200

echo "=== rust original: stats.rs (the Rust adapter: rustc harness -> Julia port)"
cp -r "$ROOT/tests/fixtures/rust-stats" .
"$JA" analyze rust-stats
"$JA" bridge rust-stats/stats.rs --out julia
cp "$ROOT/tests/fixtures/ports/stats.port.jl" julia/stats-jl/src/port.jl
julia --project=julia/stats-jl -e 'using Pkg; Pkg.instantiate()'
"$JA" record julia/stats-jl --count 60
"$JA" diff julia/stats-jl
"$JA" gate julia/stats-jl --held-out-cases 200

echo "=== selftest"
"$JA" selftest

echo "=== whole-app mode: record notes.py, front door, wire real Julia glue, lift, drift"
cp -r "$ROOT/tests/fixtures/app-cli" app-repo
printf '{"name":"add-one","args":["add","milk"]}\n{"name":"list-after-add","args":["list"],"files":{"notes.txt":"bread\\n"}}\n' > app-inputs.jsonl
"$JA" app record app-repo --inputs app-inputs.jsonl -- python3 "$PWD/app-repo/notes.py"
"$JA" app inspect app-repo
"$JA" app front-door app-repo | tee /tmp/fd.out
grep -q "fallback rate 100%" /tmp/fd.out
"$JA" app wire app-repo --name notes | tee /tmp/wire.out
grep -q "fallback rate 100%" /tmp/wire.out
cat > app-repo/julia/app/glue_notes.jl <<'JL'
# Glue for notes: the whole CLI in Julia.
function handle_notes(args::Vector{String})
    if isempty(args) || args[1] in ("-h", "--help")
        println("usage: notes.py add TEXT | list")
        return 0
    elseif args[1] == "add" && length(args) == 2
        open("notes.txt", "a") do io
            println(io, args[2])
        end
        println("added")
        return 0
    elseif args[1] == "list"
        if isfile("notes.txt")
            print(read("notes.txt", String))
        else
            println("no notes yet")
        end
        return 0
    end
    println(stderr, "unknown command: " * join(args, " "))
    return 2
end

push!(GLUE, ("notes", handle_notes))
JL
"$JA" app replay app-repo -- julia --startup-file=no "$PWD/app-repo/julia/app/main.jl"
JUST_CODE_BETTER_UNIT_NOTES=original "$JA" app replay app-repo -- julia --startup-file=no "$PWD/app-repo/julia/app/main.jl"
"$JA" obligations app-repo --add "does notes.py have an export command? no case records one"
if "$JA" app lift app-repo 2>/tmp/lift.err; then echo "lift must refuse an open obligation"; exit 1; fi
grep -q "open obligation" /tmp/lift.err
"$JA" obligations app-repo --attest 1 --by e2e
"$JA" app lift app-repo
grep -q "the original was lifted away" app-repo/julia/app/main.jl
"$JA" app replay app-repo -- julia --startup-file=no "$PWD/app-repo/julia/app/main.jl"
"$JA" app drift app-repo

echo "e2e ok"
