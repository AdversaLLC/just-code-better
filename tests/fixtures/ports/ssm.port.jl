# Port of ssm.py to Julia and Just.jl: a tiny Mamba, a Samba-style block and an exactly reversible
# integer recurrence. The arithmetic is plain Julia; the Samba layer order and the reversible
# coupling step are Just.jl rules, used when the engine is `just`.
using Just

const V, D, E, N, R, K, LAYERS, W = 16, 8, 16, 4, 2, 3, 2, 3
const MOD = 2^32
const LCG = 2^31

function rnd!(g)
    g[] = mod(1103515245 * g[] + 12345, LCG)
    return g[] / LCG - 0.5
end

mat(g, rows, cols, scale) = [[rnd!(g) * scale for _ in 1:cols] for _ in 1:rows]
gain(g) = [1.0 + rnd!(g) * 0.1 for _ in 1:D]

function sigmoid(x)
    if x >= 0
        return 1.0 / (1.0 + exp(-x))
    end
    e = exp(x)
    return e / (1.0 + e)
end

silu(x) = x * sigmoid(x)
softplus(x) = (x > 0 ? x : 0.0) + log1p(exp(-abs(x)))

function dotp(a, b)
    t = 0.0
    for i in eachindex(a)
        t += a[i] * b[i]
    end
    return t
end

matvec(m, v) = [dotp(row, v) for row in m]

function rms(x, w)
    t = 0.0
    for a in x
        t += a * a
    end
    r = sqrt(t / length(x) + 1e-5)
    return [x[i] / r * w[i] for i in eachindex(x)]
end

function rmsnorm(xs)
    isempty(xs) && ja_throw("ValueError", "empty")
    return rms(xs, ones(length(xs)))
end

function mamba_weights(g)
    norm = gain(g)
    in_proj = mat(g, 2 * E, D, 0.5)
    conv_w = mat(g, E, K, 0.5)
    conv_b = [rnd!(g) * 0.1 for _ in 1:E]
    x_proj = mat(g, R + 2 * N, E, 0.5)
    dt_proj = mat(g, E, R, 0.5)
    dt_b = [rnd!(g) * 0.1 for _ in 1:E]
    out_proj = mat(g, D, E, 0.5)
    return (; norm, in_proj, conv_w, conv_b, x_proj, dt_proj, dt_b, out_proj)
end

# One Mamba mixer over a sequence: causal depthwise convolution, then the selective scan
# h = exp(-delta * n) * h + delta * B * x with the state matrix A[e][n] = -n.
function mamba_mix(p, xs)
    L = length(xs)
    xz = [matvec(p.in_proj, x) for x in xs]
    conv = Vector{Vector{Float64}}()
    for t in 1:L
        row = Float64[]
        for e in 1:E
            acc = p.conv_b[e]
            for k in 1:K
                j = t - K + k
                if j >= 1
                    acc += p.conv_w[e][k] * xz[j][e]
                end
            end
            push!(row, silu(acc))
        end
        push!(conv, row)
    end
    h = [zeros(N) for _ in 1:E]
    out = Vector{Vector{Float64}}()
    for t in 1:L
        x = conv[t]
        dbc = matvec(p.x_proj, x)
        dt = matvec(p.dt_proj, dbc[1:R])
        y = Float64[]
        for e in 1:E
            delta = softplus(dt[e] + p.dt_b[e])
            acc = 0.0
            for n in 1:N
                a = exp(-delta * n)
                h[e][n] = a * h[e][n] + delta * dbc[R + n] * x[e]
                acc += h[e][n] * dbc[R + N + n]
            end
            push!(y, (acc + x[e]) * silu(xz[t][E + e]))
        end
        push!(out, matvec(p.out_proj, y))
    end
    return out
end

residual(xs, ys) = [[xs[t][i] + ys[t][i] for i in 1:D] for t in eachindex(xs)]
embed(emb, tokens) = [copy(emb[mod(t, V) + 1]) for t in tokens]

function mamba_logits(seed, tokens)
    isempty(tokens) && ja_throw("ValueError", "no tokens")
    g = Ref(mod(seed, LCG))
    emb = mat(g, V, D, 1.0)
    layers = [mamba_weights(g) for _ in 1:LAYERS]
    normf = gain(g)
    xs = embed(emb, tokens)
    for p in layers
        xs = residual(xs, mamba_mix(p, [rms(x, p.norm) for x in xs]))
    end
    return matvec(emb, rms(xs[end], normf))
end

function mlp_weights(g)
    norm = gain(g)
    w1 = mat(g, 2 * D, D, 0.5)
    w2 = mat(g, D, 2 * D, 0.5)
    return (; norm, w1, w2)
end

mlp(p, x) = matvec(p.w2, [silu(a) for a in matvec(p.w1, x)])

function attn_weights(g)
    norm = gain(g)
    q = mat(g, D, D, 0.5)
    k = mat(g, D, D, 0.5)
    v = mat(g, D, D, 0.5)
    o = mat(g, D, D, 0.5)
    return (; norm, q, k, v, o)
end

# Causal self-attention over the last W positions, one head, no position encoding.
function attend(p, xs)
    q = [matvec(p.q, x) for x in xs]
    k = [matvec(p.k, x) for x in xs]
    v = [matvec(p.v, x) for x in xs]
    out = Vector{Vector{Float64}}()
    for t in eachindex(xs)
        lo = max(1, t - W + 1)
        scores = [dotp(q[t], k[j]) / sqrt(D) for j in lo:t]
        m = scores[1]
        for s in scores
            if s > m
                m = s
            end
        end
        ws = [exp(s - m) for s in scores]
        z = 0.0
        for w in ws
            z += w
        end
        mix = zeros(D)
        for i in eachindex(ws)
            c = ws[i] / z
            for d in 1:D
                mix[d] += c * v[lo + i - 1][d]
            end
        end
        push!(out, matvec(p.o, mix))
    end
    return out
end

function samba_core(seed, tokens, order)
    isempty(tokens) && ja_throw("ValueError", "no tokens")
    g = Ref(mod(seed, LCG))
    emb = mat(g, V, D, 1.0)
    stack = [(kind, kind === :mamba ? mamba_weights(g) : kind === :attention ? attn_weights(g) : mlp_weights(g))
             for kind in order]
    normf = gain(g)
    xs = embed(emb, tokens)
    for (kind, p) in stack
        normed = [rms(x, p.norm) for x in xs]
        ys = kind === :mamba ? mamba_mix(p, normed) : kind === :attention ? attend(p, normed) : [mlp(p, x) for x in normed]
        xs = residual(xs, ys)
    end
    return matvec(emb, rms(xs[end], normf))
end

samba_logits(seed, tokens) = samba_core(seed, tokens, [:mamba, :mlp, :attention, :mlp])

function irnd!(g)
    g[] = mod(1103515245 * g[] + 12345, LCG)
    return (g[] >> 16) % 256
end

function rev_f(w, tok, x)
    out = Int[]
    for i in eachindex(x)
        acc = tok * i
        for j in eachindex(x)
            acc += w[i][j] * x[j]
        end
        acc = mod(acc, MOD)
        push!(out, mod(xor(acc, acc >> 7), MOD))
    end
    return out
end

# Additive coupling over integers mod 2^32: `couple(:fwd, ...)` adds, `couple(:bwd, ...)` subtracts,
# so running the tokens in reverse with :bwd undoes the forward pass exactly.
function rev_core(seed, tokens, state, dir, couple)
    (isempty(state) || isodd(length(state))) && ja_throw("ValueError", "state needs an even, non-zero length")
    half = length(state) ÷ 2
    g = Ref(mod(seed, LCG))
    wf = [[irnd!(g) for _ in 1:half] for _ in 1:half]
    wg = [[irnd!(g) for _ in 1:half] for _ in 1:half]
    a = [mod(s, MOD) for s in state[1:half]]
    b = [mod(s, MOD) for s in state[half+1:end]]
    if dir === :fwd
        for t in tokens
            f = rev_f(wf, mod(t, V), b)
            a = [couple(:fwd, a[i], f[i]) for i in 1:half]
            g2 = rev_f(wg, mod(t, V), a)
            b = [couple(:fwd, b[i], g2[i]) for i in 1:half]
        end
    else
        for t in reverse(tokens)
            g2 = rev_f(wg, mod(t, V), a)
            b = [couple(:bwd, b[i], g2[i]) for i in 1:half]
            f = rev_f(wf, mod(t, V), b)
            a = [couple(:bwd, a[i], f[i]) for i in 1:half]
        end
    end
    return vcat(a, b)
end

couple_julia(dir, x, f) = dir === :fwd ? mod(x + f, MOD) : mod(x - f, MOD)
rev_forward(seed, tokens, state) = rev_core(seed, tokens, state, :fwd, couple_julia)
rev_backward(seed, tokens, state) = rev_core(seed, tokens, state, :bwd, couple_julia)

# The same structure as Just.jl rules. `couple` is one relation with a direction: the forward rule
# and the backward rule are each other's inverse. `samba_layer` facts give the block order.
const SSM = Logic(@just([
    couple(fwd, X, F, Out) <<= is(Out, mod(X + F, $MOD)),
    couple(bwd, X, F, Out) <<= is(Out, mod(X - F, $MOD)),
    samba_layer(1, mamba) <<= true,
    samba_layer(2, mlp) <<= true,
    samba_layer(3, attention) <<= true,
    samba_layer(4, mlp) <<= true
]); memory = nothing)

function couple_rules(dir, x, f)
    answers = ask(SSM, @just(couple($dir, $x, $f, Out)))
    isempty(answers) && ja_throw("NoProof", "couple")
    return answers[1].Out
end

rev_forward__just(seed, tokens, state) = rev_core(seed, tokens, state, :fwd, couple_rules)
rev_backward__just(seed, tokens, state) = rev_core(seed, tokens, state, :bwd, couple_rules)

function samba_logits__just(seed, tokens)
    order = Symbol[]
    for i in 1:4
        answers = ask(SSM, @just(samba_layer($i, Kind)))
        isempty(answers) && ja_throw("NoProof", "samba_layer")
        push!(order, answers[1].Kind)
    end
    return samba_core(seed, tokens, order)
end
