"""Tiny sequence models in plain Python, as the original for a Julia/Just.jl port.

mamba_logits   a Mamba language model (selective state-space blocks)
samba_logits   a Samba-style block: Mamba, MLP, sliding-window attention, MLP
rev_forward    an integer recurrence that is exactly reversible in time
rev_backward   its inverse: rev_backward(seed, tokens, rev_forward(seed, tokens, s)) == s mod 2**32

Weights come from a seeded generator, so a port rebuilds them instead of loading a file.
"""
import math
from typing import List

V, D, E, N, R, K, LAYERS, W = 16, 8, 16, 4, 2, 3, 2, 3
MOD = 2 ** 32


def _rnd(st):
    st[0] = (1103515245 * st[0] + 12345) % 2 ** 31
    return st[0] / 2 ** 31 - 0.5


def _mat(st, rows, cols, scale):
    return [[_rnd(st) * scale for _ in range(cols)] for _ in range(rows)]


def _gain(st):
    return [1.0 + _rnd(st) * 0.1 for _ in range(D)]


def _sigmoid(x):
    if x >= 0:
        return 1.0 / (1.0 + math.exp(-x))
    e = math.exp(x)
    return e / (1.0 + e)


def silu(x: float) -> float:
    return x * _sigmoid(x)


def softplus(x: float) -> float:
    return (x if x > 0 else 0.0) + math.log1p(math.exp(-abs(x)))


def _dot(a, b):
    t = 0.0
    for i in range(len(a)):
        t += a[i] * b[i]
    return t


def _matvec(m, v):
    return [_dot(row, v) for row in m]


def _norm(x, w):
    t = 0.0
    for a in x:
        t += a * a
    r = math.sqrt(t / len(x) + 1e-5)
    return [x[i] / r * w[i] for i in range(len(x))]


def rmsnorm(xs: List[float]) -> List[float]:
    if not xs:
        raise ValueError("empty")
    return _norm(xs, [1.0] * len(xs))


def _mamba_weights(st):
    return {
        "norm": _gain(st),
        "in_proj": _mat(st, 2 * E, D, 0.5),
        "conv_w": _mat(st, E, K, 0.5),
        "conv_b": [_rnd(st) * 0.1 for _ in range(E)],
        "x_proj": _mat(st, R + 2 * N, E, 0.5),
        "dt_proj": _mat(st, E, R, 0.5),
        "dt_b": [_rnd(st) * 0.1 for _ in range(E)],
        "out_proj": _mat(st, D, E, 0.5),
    }


def _mamba_mix(p, xs):
    """One Mamba mixer over a sequence. The state matrix is A[e][n] = -(n + 1), so the step decay is
    exp(-delta * (n + 1)), always in (0, 1]."""
    L = len(xs)
    xz = [_matvec(p["in_proj"], x) for x in xs]
    conv = []
    for t in range(L):
        row = []
        for e in range(E):
            acc = p["conv_b"][e]
            for k in range(K):
                j = t - (K - 1) + k
                if j >= 0:
                    acc += p["conv_w"][e][k] * xz[j][e]
            row.append(silu(acc))
        conv.append(row)
    h = [[0.0] * N for _ in range(E)]
    out = []
    for t in range(L):
        x = conv[t]
        dbc = _matvec(p["x_proj"], x)
        dt = _matvec(p["dt_proj"], dbc[:R])
        y = []
        for e in range(E):
            delta = softplus(dt[e] + p["dt_b"][e])
            acc = 0.0
            for n in range(N):
                a = math.exp(-delta * (n + 1))
                h[e][n] = a * h[e][n] + delta * dbc[R + n] * x[e]
                acc += h[e][n] * dbc[R + N + n]
            y.append((acc + x[e]) * silu(xz[t][E + e]))
        out.append(_matvec(p["out_proj"], y))
    return out


def _residual(xs, ys):
    return [[xs[t][i] + ys[t][i] for i in range(D)] for t in range(len(xs))]


def mamba_logits(seed: int, tokens: List[int]) -> List[float]:
    if not tokens:
        raise ValueError("no tokens")
    st = [seed % 2 ** 31]
    emb = _mat(st, V, D, 1.0)
    layers = [_mamba_weights(st) for _ in range(LAYERS)]
    normf = _gain(st)
    xs = [list(emb[t % V]) for t in tokens]
    for p in layers:
        xs = _residual(xs, _mamba_mix(p, [_norm(x, p["norm"]) for x in xs]))
    return _matvec(emb, _norm(xs[-1], normf))


def _mlp_weights(st):
    return {"norm": _gain(st), "w1": _mat(st, 2 * D, D, 0.5), "w2": _mat(st, D, 2 * D, 0.5)}


def _mlp(p, x):
    return _matvec(p["w2"], [silu(a) for a in _matvec(p["w1"], x)])


def _attn_weights(st):
    return {"norm": _gain(st), "q": _mat(st, D, D, 0.5), "k": _mat(st, D, D, 0.5),
            "v": _mat(st, D, D, 0.5), "o": _mat(st, D, D, 0.5)}


def _attend(p, xs):
    """Causal self-attention over the last W positions, one head, no position encoding."""
    q = [_matvec(p["q"], x) for x in xs]
    k = [_matvec(p["k"], x) for x in xs]
    v = [_matvec(p["v"], x) for x in xs]
    out = []
    for t in range(len(xs)):
        lo = max(0, t - W + 1)
        scores = [_dot(q[t], k[j]) / math.sqrt(D) for j in range(lo, t + 1)]
        m = scores[0]
        for s in scores:
            if s > m:
                m = s
        ws = [math.exp(s - m) for s in scores]
        z = 0.0
        for w in ws:
            z += w
        mix = [0.0] * D
        for i in range(len(ws)):
            c = ws[i] / z
            for d in range(D):
                mix[d] += c * v[lo + i][d]
        out.append(_matvec(p["o"], mix))
    return out


def samba_logits(seed: int, tokens: List[int]) -> List[float]:
    if not tokens:
        raise ValueError("no tokens")
    st = [seed % 2 ** 31]
    emb = _mat(st, V, D, 1.0)
    stack = [("mamba", _mamba_weights(st)), ("mlp", _mlp_weights(st)),
             ("attention", _attn_weights(st)), ("mlp", _mlp_weights(st))]
    normf = _gain(st)
    xs = [list(emb[t % V]) for t in tokens]
    for kind, p in stack:
        normed = [_norm(x, p["norm"]) for x in xs]
        if kind == "mamba":
            ys = _mamba_mix(p, normed)
        elif kind == "mlp":
            ys = [_mlp(p, x) for x in normed]
        else:
            ys = _attend(p, normed)
        xs = _residual(xs, ys)
    return _matvec(emb, _norm(xs[-1], normf))


def _irnd(st):
    st[0] = (1103515245 * st[0] + 12345) % 2 ** 31
    return (st[0] >> 16) % 256


def _rev_f(w, tok, x):
    out = []
    for i in range(len(x)):
        acc = tok * (i + 1)
        for j in range(len(x)):
            acc += w[i][j] * x[j]
        acc %= MOD
        out.append((acc ^ (acc >> 7)) % MOD)
    return out


def _rev_setup(seed, state):
    if len(state) == 0 or len(state) % 2:
        raise ValueError("state needs an even, non-zero length")
    half = len(state) // 2
    st = [seed % 2 ** 31]
    wf = [[_irnd(st) for _ in range(half)] for _ in range(half)]
    wg = [[_irnd(st) for _ in range(half)] for _ in range(half)]
    return wf, wg, [s % MOD for s in state[:half]], [s % MOD for s in state[half:]]


def rev_forward(seed: int, tokens: List[int], state: List[int]) -> List[int]:
    """Additive coupling over integers mod 2**32: each step can be undone exactly, with no rounding."""
    wf, wg, a, b = _rev_setup(seed, state)
    for t in tokens:
        f = _rev_f(wf, t % V, b)
        a = [(a[i] + f[i]) % MOD for i in range(len(a))]
        g = _rev_f(wg, t % V, a)
        b = [(b[i] + g[i]) % MOD for i in range(len(b))]
    return a + b


def rev_backward(seed: int, tokens: List[int], state: List[int]) -> List[int]:
    wf, wg, a, b = _rev_setup(seed, state)
    for t in reversed(tokens):
        g = _rev_f(wg, t % V, a)
        b = [(b[i] - g[i]) % MOD for i in range(len(b))]
        f = _rev_f(wf, t % V, b)
        a = [(a[i] - f[i]) % MOD for i in range(len(a))]
    return a + b
