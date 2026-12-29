# The Julia runtime on its own: JSON codec, markers, the case runner and the engine switch.
using Test
include(joinpath(@__DIR__, "..", "just_code_better", "rt", "ja.jl"))
using .JA

module T
using Main.JA
f(x) = x * 2
f__just(x) = x * 3
g(xs) = (push!(xs, 9); length(xs))
h(s) = (println("hi ", s); s)
bad(x) = ja_throw("ValueError", "nope")
boom(x) = [1][2]
k(a; b = 1) = a + b
end

@testset "JSON parse" begin
    v = ja_parse(raw"""{"b":1,"a":[1,2.5,"xé😀\n",null,true,false]}""")
    @test collect(keys(v)) == ["b", "a"]
    @test v["a"][1] === 1
    @test v["a"][2] === 2.5
    @test v["a"][3] == "xé\U0001F600\n"
    @test v["a"][4] === nothing
    @test v["a"][5] === true
    @test ja_parse("  [ ]  ") == Any[]
    @test ja_parse("-12") === -12
    @test ja_parse("1e3") === 1000.0
    @test_throws ErrorException ja_parse("[1,2")
    @test_throws ErrorException ja_parse(raw"\"\ud800\"")
    @test_throws ErrorException ja_parse("[1] x")
end

@testset "markers decode" begin
    @test isnan(ja_decode(ja_parse(raw"""{"$num":"NaN"}""")))
    @test ja_decode(ja_parse(raw"""{"$num":"-0"}""")) === -0.0
    @test ja_decode(ja_parse(raw"""{"$num":"Infinity"}""")) === Inf
    @test ja_decode(ja_parse(raw"""{"$tuple":[1,"a"]}""")) == (1, "a")
    @test ja_decode(ja_parse(raw"""{"$set":[1,2]}""")) == Set(Any[1, 2])
    @test ja_decode(ja_parse(raw"""{"$bytes":[1,2]}""")) == UInt8[1, 2]
    @test ismissing(ja_decode(ja_parse(raw"""{"$undefined":true}""")))
    @test ja_decode(ja_parse(raw"""{"$object":{"$set":{"n":1}}}""")) isa JAObject
end

@testset "encode" begin
    @test ja_encode(NaN) == raw"""{"$num":"NaN"}"""
    @test ja_encode(-0.0) == raw"""{"$num":"-0"}"""
    @test ja_encode(-Inf) == raw"""{"$num":"-Infinity"}"""
    @test ja_encode(1.0) == "1.0"
    @test ja_encode(3) == "3"
    @test ja_encode(0.1) == "0.1"
    @test ja_encode("a\"b\n") == "\"a\\\"b\\n\""
    @test ja_encode("é\U0001F600") == "\"é\U0001F600\""
    @test ja_encode((1, "a")) == raw"""{"$tuple":[1,"a"]}"""
    @test ja_encode(Set([2, 1])) == raw"""{"$set":[1,2]}"""
    @test ja_encode(UInt8[1, 2]) == raw"""{"$bytes":[1,2]}"""
    @test ja_encode(Dict("b" => 1, "a" => 2)) == raw"""{"a":2,"b":1}"""
    @test ja_encode(missing) == raw"""{"$undefined":true}"""
    @test ja_encode(nothing) == "null"
    @test ja_encode(true) == "true"
    @test ja_encode(Any[1, Any["x"]]) == raw"""[1,["x"]]"""
    @test ja_encode(Float64[1, 2.5]) == "[1.0,2.5]"
    o = JAObject(); o["z"] = 1; o["a"] = 2
    @test ja_encode(o) == raw"""{"z":1,"a":2}"""
    @test_throws JAError ja_encode(sin)
end

@testset "round trip" begin
    for x in Any[1, 2.5, "x", nothing, true, Any[1, Any[2.5, "y"]], (1, 2), Set(Any[1, 2]), UInt8[3, 4], NaN, -0.0, Inf]
        back = ja_decode(ja_parse(ja_encode(x)))
        @test isequal(back, x)
    end
end

types = Dict{String,Vector{Any}}("f" => Any[Float64], "g" => Any[Vector{Int64}])
rc(line) = ja_parse(JA.run_case(T, line, types))

@testset "run_case" begin
    r = rc(raw"""{"id":1,"fn":"f","args":[2]}""")
    @test r["id"] == 1
    @test r["ok"] === 4.0
    r = rc(raw"""{"id":2,"fn":"g","args":[[3,1,2]]}""")
    @test r["ok"] == 4
    @test r["args_after"] == Any[Any[3, 1, 2, 9]]
    r = rc(raw"""{"id":3,"fn":"h","args":["x"]}""")
    @test r["ok"] == "x"
    @test r["stdout"] == "hi x\n"
    r = rc(raw"""{"id":4,"fn":"bad","args":[1]}""")
    @test r["throw"]["class"] == "ValueError"
    @test r["throw"]["message"] == "nope"
    r = rc(raw"""{"id":5,"fn":"boom","args":[1]}""")
    @test r["throw"]["class"] == "BoundsError"
    r = rc(raw"""{"id":6,"fn":"k","args":[1],"kwargs":{"b":10}}""")
    @test r["ok"] == 11
    r = rc(raw"""{"id":7,"fn":"nothere","args":[]}""")
    @test r["throw"]["class"] == "NotPorted"
    r = rc(raw"""{"id":8,"fn":"f","args":[{"$num":"NaN"}]}""")
    @test ja_decode(r["ok"]) |> isnan
end

@testset "engine switch" begin
    @test ja_mode() === :julia
    @test rc(raw"""{"id":1,"fn":"f","args":[2]}""")["ok"] === 4.0
    ja_set_mode!(:just)
    @test rc(raw"""{"id":1,"fn":"f","args":[2]}""")["ok"] === 6.0
    @test rc(raw"""{"id":2,"fn":"k","args":[1]}""")["ok"] == 2     # no k__just: falls back
    ja_set_mode!(:julia)
    @test_throws ErrorException ja_set_mode!(:other)
end

@testset "files" begin
    dir = mktempdir()
    cases = joinpath(dir, "c.jsonl"); out = joinpath(dir, "o.jsonl")
    write(cases, raw"""{"id":1,"fn":"f","args":[1.5]}""" * "\n" * raw"""{"id":2,"fn":"bad","args":[0]}""" * "\n")
    JA.ja_run_file(T, cases, out; mode = "julia")
    lines = readlines(out)
    @test length(lines) == 2
    @test ja_parse(lines[1])["ok"] === 3.0
    @test ja_parse(lines[2])["throw"]["class"] == "ValueError"
end
