# The Julia port of stats.rs, used by the tool's own tests and e2e.

function clip(x::Int64, lo::Int64, hi::Int64)::Int64
    lo > hi && ja_throw("panic", "lo > hi")
    x < lo ? lo : (x > hi ? hi : x)
end

function mean(xs::Vector{Float64})::Float64
    isempty(xs) && ja_throw("panic", "empty")
    s = 0.0
    for x in xs
        s += x
    end
    s / length(xs)
end

greet(name::String)::String = "hello, " * name * "!"

function parse_even(n::Int64)::Int64
    n % 2 == 0 || ja_throw("panic", "\"odd: " * string(n) * "\"")
    div(n, 2)
end

first_or(xs::Vector{Int64}, d::Int64)::Int64 = isempty(xs) ? d : xs[1]

maybe_len(s::Union{Nothing,String})::Int64 = s === nothing ? Int64(-1) : Int64(sizeof(s))

doubled(xs::Vector{Int64})::Vector{Int64} = Int64[x * 2 for x in xs]

vec_add(a::Vector{Float64}, b::Vector{Float64})::Vector{Float64} = Float64[a[1] + b[1], a[2] + b[2], a[3] + b[3]]

function push_evens(out::Vector{Int64}, xs::Vector{Int64})
    for x in xs
        x % 2 == 0 && push!(out, x)
    end
    return nothing
end
