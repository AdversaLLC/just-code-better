# just-code-better runtime for a port: JSON codec, error type, Julia/Just.jl mode switch and the
# case runner that `just-code-better diff`, `gate` and an enabled wrapper drive.
# No dependencies outside the Julia standard library.
module JA

export JAError, JAObject, ja_throw, ja_todo, ja_mode, ja_set_mode!, ja_parse, ja_decode,
       ja_encode, ja_run_file, ja_serve

const REAL_STDOUT = stdout

# ---------------------------------------------------------------- errors

"""An error the port raises on purpose. `class` is compared with the class the original threw
(`ValueError`, `TypeError`, ...); any other Julia exception reports its type name."""
struct JAError <: Exception
    class::String
    message::String
end
ja_throw(class::AbstractString, message::AbstractString = "") = throw(JAError(String(class), String(message)))
ja_todo(name) = throw(JAError("NotPorted", "the port of $(name) is not written"))
Base.showerror(io::IO, e::JAError) = print(io, e.class, ": ", e.message)

# ---------------------------------------------------------------- ordered object

"""A JSON object that keeps its key order (a Julia `Dict` does not)."""
struct JAObject <: AbstractDict{String,Any}
    d::Dict{String,Any}
    order::Vector{String}
end
JAObject() = JAObject(Dict{String,Any}(), String[])
Base.length(o::JAObject) = length(o.order)
Base.haskey(o::JAObject, k::AbstractString) = haskey(o.d, String(k))
Base.getindex(o::JAObject, k::AbstractString) = o.d[String(k)]
Base.get(o::JAObject, k::AbstractString, default) = get(o.d, String(k), default)
function Base.setindex!(o::JAObject, v, k::AbstractString)
    ks = String(k)
    haskey(o.d, ks) || push!(o.order, ks)
    o.d[ks] = v
    return o
end
function Base.iterate(o::JAObject, i::Int = 1)
    i > length(o.order) && return nothing
    k = o.order[i]
    return (k => o.d[k], i + 1)
end
function Base.delete!(o::JAObject, k::AbstractString)
    ks = String(k)
    if haskey(o.d, ks)
        delete!(o.d, ks)
        filter!(!=(ks), o.order)
    end
    return o
end

# ---------------------------------------------------------------- JSON parser

mutable struct Parser
    s::String
    i::Int
end

@inline more(p::Parser) = p.i <= ncodeunits(p.s)
@inline cu(p::Parser) = codeunit(p.s, p.i)

function skip_ws!(p::Parser)
    while more(p)
        c = cu(p)
        if c == 0x20 || c == 0x0a || c == 0x0d || c == 0x09
            p.i += 1
        else
            break
        end
    end
end

function expect!(p::Parser, word::String)
    for (k, b) in enumerate(codeunits(word))
        (p.i + k - 1 <= ncodeunits(p.s) && codeunit(p.s, p.i + k - 1) == b) ||
            error("bad JSON literal at byte $(p.i)")
    end
    p.i += ncodeunits(word)
end

function hex4!(p::Parser)
    p.i + 3 <= ncodeunits(p.s) || error("bad \\u escape in JSON")
    v = parse(UInt32, SubString(p.s, p.i, p.i + 3); base = 16)
    p.i += 4
    return v
end

function parse_string!(p::Parser)
    p.i += 1
    buf = IOBuffer()
    while true
        more(p) || error("unterminated JSON string")
        c = cu(p)
        if c == UInt8('"')
            p.i += 1
            break
        elseif c == UInt8('\\')
            p.i += 1
            more(p) || error("bad escape in JSON")
            e = cu(p)
            p.i += 1
            if e == UInt8('n')
                write(buf, 0x0a)
            elseif e == UInt8('t')
                write(buf, 0x09)
            elseif e == UInt8('r')
                write(buf, 0x0d)
            elseif e == UInt8('b')
                write(buf, 0x08)
            elseif e == UInt8('f')
                write(buf, 0x0c)
            elseif e == UInt8('/') || e == UInt8('\\') || e == UInt8('"')
                write(buf, e)
            elseif e == UInt8('u')
                cp = hex4!(p)
                if 0xD800 <= cp <= 0xDBFF
                    (p.i + 1 <= ncodeunits(p.s) && cu(p) == UInt8('\\') &&
                     codeunit(p.s, p.i + 1) == UInt8('u')) || error("lone surrogate in JSON string")
                    p.i += 2
                    lo = hex4!(p)
                    (0xDC00 <= lo <= 0xDFFF) || error("lone surrogate in JSON string")
                    cp = 0x10000 + ((cp - 0xD800) << 10) + (lo - 0xDC00)
                elseif 0xDC00 <= cp <= 0xDFFF
                    error("lone surrogate in JSON string")
                end
                print(buf, Char(cp))
            else
                error("bad escape in JSON")
            end
        else
            write(buf, c)
            p.i += 1
        end
    end
    return String(take!(buf))
end

function parse_number!(p::Parser)
    start = p.i
    isfloat = false
    while more(p)
        c = cu(p)
        if c == UInt8('.') || c == UInt8('e') || c == UInt8('E')
            isfloat = true
            p.i += 1
        elseif c == UInt8('-') || c == UInt8('+') || (UInt8('0') <= c <= UInt8('9'))
            p.i += 1
        else
            break
        end
    end
    p.i > start || error("unexpected character in JSON at byte $(start)")
    tok = SubString(p.s, start, p.i - 1)
    if !isfloat
        v = tryparse(Int64, tok)
        v === nothing || return v
    end
    return parse(Float64, tok)
end

function parse_array!(p::Parser)
    p.i += 1
    out = Any[]
    skip_ws!(p)
    if more(p) && cu(p) == UInt8(']')
        p.i += 1
        return out
    end
    while true
        push!(out, parse_value!(p))
        skip_ws!(p)
        more(p) || error("unterminated JSON array")
        c = cu(p)
        p.i += 1
        if c == UInt8(']')
            break
        elseif c != UInt8(',')
            error("expected , or ] in JSON array")
        end
    end
    return out
end

function parse_object!(p::Parser)
    p.i += 1
    out = JAObject()
    skip_ws!(p)
    if more(p) && cu(p) == UInt8('}')
        p.i += 1
        return out
    end
    while true
        skip_ws!(p)
        (more(p) && cu(p) == UInt8('"')) || error("expected a string key in JSON object")
        k = parse_string!(p)
        skip_ws!(p)
        (more(p) && cu(p) == UInt8(':')) || error("expected : in JSON object")
        p.i += 1
        out[k] = parse_value!(p)
        skip_ws!(p)
        more(p) || error("unterminated JSON object")
        c = cu(p)
        p.i += 1
        if c == UInt8('}')
            break
        elseif c != UInt8(',')
            error("expected , or } in JSON object")
        end
    end
    return out
end

function parse_value!(p::Parser)
    skip_ws!(p)
    more(p) || error("unexpected end of JSON")
    c = cu(p)
    if c == UInt8('{')
        return parse_object!(p)
    elseif c == UInt8('[')
        return parse_array!(p)
    elseif c == UInt8('"')
        return parse_string!(p)
    elseif c == UInt8('t')
        expect!(p, "true")
        return true
    elseif c == UInt8('f')
        expect!(p, "false")
        return false
    elseif c == UInt8('n')
        expect!(p, "null")
        return nothing
    else
        return parse_number!(p)
    end
end

"""Parse one JSON document. Objects become `JAObject`, arrays `Vector{Any}`, integers `Int64`."""
function ja_parse(s::AbstractString)
    p = Parser(String(s), 1)
    v = parse_value!(p)
    skip_ws!(p)
    more(p) && error("trailing characters after JSON value")
    return v
end

# ---------------------------------------------------------------- value codec

const NUM_MARKERS = Dict("NaN" => NaN, "Infinity" => Inf, "-Infinity" => -Inf, "-0" => -0.0)

"""Turn recorded markers back into values: `{"\$num": "NaN"}` -> NaN, `\$tuple`, `\$set`,
`\$bytes`, `\$undefined` (-> `missing`), `\$dict` (keys that are not strings)."""
function ja_decode(x)
    if x isa JAObject
        if length(x) == 1
            k = x.order[1]
            v = x.d[k]
            if k == "\$num"
                return NUM_MARKERS[v]
            elseif k == "\$tuple"
                return Tuple(Any[ja_decode(e) for e in v])
            elseif k == "\$set"
                return Set{Any}(Any[ja_decode(e) for e in v])
            elseif k == "\$bytes"
                return UInt8[UInt8(e) for e in v]
            elseif k == "\$undefined"
                return missing
            elseif k == "\$dict"
                d = Dict{Any,Any}()
                for kv in v
                    d[ja_decode(kv[1])] = ja_decode(kv[2])
                end
                return d
            elseif k == "\$object"
                return decode_object(v)
            end
        end
        return decode_object(x)
    elseif x isa Vector
        return Any[ja_decode(e) for e in x]
    end
    return x
end

function decode_object(x)
    out = JAObject()
    for (k, v) in x
        out[k] = ja_decode(v)
    end
    return out
end

function enc_str(io::IO, s::AbstractString)
    print(io, '"')
    for c in s
        if c == '"'
            print(io, "\\\"")
        elseif c == '\\'
            print(io, "\\\\")
        elseif c == '\n'
            print(io, "\\n")
        elseif c == '\r'
            print(io, "\\r")
        elseif c == '\t'
            print(io, "\\t")
        elseif c < ' '
            print(io, "\\u", lpad(string(UInt32(c), base = 16), 4, '0'))
        else
            print(io, c)
        end
    end
    print(io, '"')
end

function enc_float(io::IO, f::Float64)
    if isnan(f)
        print(io, "{\"\$num\":\"NaN\"}")
    elseif isinf(f)
        print(io, f > 0 ? "{\"\$num\":\"Infinity\"}" : "{\"\$num\":\"-Infinity\"}")
    elseif f == 0.0 && signbit(f)
        print(io, "{\"\$num\":\"-0\"}")
    else
        print(io, repr(f))
    end
end

function enc_list(io::IO, xs)
    print(io, '[')
    first = true
    for v in xs
        first || print(io, ',')
        first = false
        enc(io, v)
    end
    print(io, ']')
end

function enc(io::IO, x)
    if x === nothing
        print(io, "null")
    elseif x === missing
        print(io, "{\"\$undefined\":true}")
    elseif x isa Bool
        print(io, x ? "true" : "false")
    elseif x isa Integer
        print(io, x)
    elseif x isa AbstractFloat
        enc_float(io, Float64(x))
    elseif x isa AbstractString
        enc_str(io, x)
    elseif x isa Char
        enc_str(io, string(x))
    elseif x isa Symbol
        enc_str(io, String(x))
    elseif x isa Vector{UInt8}
        print(io, "{\"\$bytes\":[")
        join(io, x, ",")
        print(io, "]}")
    elseif x isa Tuple
        print(io, "{\"\$tuple\":")
        enc_list(io, x)
        print(io, '}')
    elseif x isa AbstractSet
        print(io, "{\"\$set\":")
        enc_list(io, sort!(collect(x); by = v -> sprint(enc, v)))
        print(io, '}')
    elseif x isa JAObject
        print(io, '{')
        first = true
        for (k, v) in x
            first || print(io, ',')
            first = false
            enc_str(io, k)
            print(io, ':')
            enc(io, v)
        end
        print(io, '}')
    elseif x isa AbstractDict
        if all(k -> k isa AbstractString || k isa Symbol, keys(x))
            print(io, '{')
            first = true
            for k in sort!(collect(keys(x)); by = string)
                first || print(io, ',')
                first = false
                enc_str(io, string(k))
                print(io, ':')
                enc(io, x[k])
            end
            print(io, '}')
        else
            print(io, "{\"\$dict\":")
            enc_list(io, sort!([Any[k, v] for (k, v) in x]; by = kv -> sprint(enc, kv[1])))
            print(io, '}')
        end
    elseif x isa AbstractVector
        enc_list(io, x)
    elseif x isa AbstractArray && ndims(x) == 1
        enc_list(io, x)
    else
        throw(JAError("Unencodable", "cannot encode a value of type $(typeof(x))"))
    end
end

"""Encode a value the way recordings hold it (markers for NaN, -0, tuples, sets, bytes, ...)."""
ja_encode(x) = sprint(enc, x)

# ---------------------------------------------------------------- mode switch

const MODE = Ref{Symbol}(Symbol(get(ENV, "JUST_CODE_BETTER_ENGINE", "julia")))
ja_mode() = MODE[]
function ja_set_mode!(m::Symbol)
    (m === :julia || m === :just) || error("mode must be :julia or :just, got $(m)")
    MODE[] = m
    return m
end

# ---------------------------------------------------------------- running cases

function resolve(M::Module, fname::AbstractString)
    if MODE[] === :just
        s = Symbol(fname, "__just")
        isdefined(M, s) && return getfield(M, s)
    end
    s = Symbol(fname)
    isdefined(M, s) || throw(JAError("NotPorted", "port.jl defines no function named $(fname)"))
    return getfield(M, s)
end

function capture(f)
    old = stdout
    rd, wr = redirect_stdout()
    reader = @async read(rd, String)
    result = nothing
    err = nothing
    try
        result = f()
    catch e
        err = e
    finally
        try
            flush(stdout)
        catch
        end
        redirect_stdout(old)
        close(wr)
    end
    text = fetch(reader)
    return result, err, text
end

function load_types(M::Module, sigs)
    out = Dict{String,Vector{Any}}()
    sigs === nothing && return out
    for (fname, ts) in sigs
        out[fname] = Any[Core.eval(M, Meta.parse(t)) for t in ts]
    end
    return out
end

function error_response(io::IO, id, e; args = nothing, before = nothing, text = "")
    cls = e isa JAError ? e.class : string(nameof(typeof(e)))
    msg = e isa JAError ? e.message : sprint(showerror, e)
    print(io, "{\"id\":", id, ",\"throw\":{\"class\":")
    enc_str(io, cls)
    print(io, ",\"message\":")
    enc_str(io, msg)
    print(io, "}")
    # the original records what it printed and changed before it raised; the port is held to the same
    if args !== nothing && !isequal(args, before)
        print(io, ",\"args_after\":")
        enc(io, args)
    end
    if !isempty(text)
        print(io, ",\"stdout\":")
        enc_str(io, text)
    end
    print(io, "}")
end

function run_case(M::Module, line::AbstractString, types)
    c = ja_parse(line)
    id = c["id"]
    io = IOBuffer()
    try
        fname = String(c["fn"])
        f = resolve(M, fname)
        args = Any[ja_decode(a) for a in c["args"]]
        ts = get(types, fname, Any[])
        for k in eachindex(args)
            k <= length(ts) && (args[k] = convert(ts[k], args[k]))
        end
        kw = Pair{Symbol,Any}[]
        if haskey(c, "kwargs")
            for (k, v) in c["kwargs"]
                push!(kw, Symbol(k) => ja_decode(v))
            end
        end
        before = deepcopy(args)
        result, err, text = capture(() -> Base.invokelatest(f, args...; kw...))
        if err !== nothing
            error_response(io, id, err; args = args, before = before, text = text)
            return String(take!(io))
        end
        print(io, "{\"id\":", id, ",\"ok\":")
        enc(io, result)
        isequal(args, before) || (print(io, ",\"args_after\":"); enc(io, args))
        if !isempty(text)
            print(io, ",\"stdout\":")
            enc_str(io, text)
        end
        print(io, '}')
    catch e
        io = IOBuffer()
        error_response(io, id, e)
    end
    return String(take!(io))
end

function setup(M::Module, sigs_path::AbstractString, mode)
    mode === nothing || ja_set_mode!(Symbol(mode))
    sigs = isfile(sigs_path) ? ja_parse(read(sigs_path, String)) : nothing
    return load_types(M, sigs === nothing ? nothing : get(sigs, "signatures", nothing))
end

"""Run every case of `cases_path` through the port in `M`, writing one result line per case."""
function ja_run_file(M::Module, cases_path::AbstractString, out_path::AbstractString;
                     sigs_path::AbstractString = "", mode = nothing)
    types = setup(M, sigs_path, mode)
    open(out_path, "w") do out
        for line in eachline(cases_path)
            isempty(strip(line)) && continue
            if get(ENV, "JA_TIME", "") == "1"  # `bench` asks for per-case time
                t = time_ns()
                row = run_case(M, line, types)
                dt = time_ns() - t
                println(out, "{\"ns\":" * string(dt) * "," * SubString(row, 2))
            else
                println(out, run_case(M, line, types))
            end
            flush(out)  # per-case progress: the driver's watchdog reads it
        end
    end
    return nothing
end

"""Read case lines from stdin and answer each on stdout until stdin closes."""
function ja_serve(M::Module; sigs_path::AbstractString = "", mode = nothing)
    types = setup(M, sigs_path, mode)
    for line in eachline(stdin)
        isempty(strip(line)) && continue
        println(REAL_STDOUT, run_case(M, line, types))
        flush(REAL_STDOUT)
    end
    return nothing
end

end # module JA
