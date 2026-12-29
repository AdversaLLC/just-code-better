# Port of textkit.py to Julia. Python's str methods are Unicode-full, Julia's are simple-mapping:
# the recorded traps (İ, final sigma, ß) show where the two differ and this file closes each gap.
using Just

_cased(c::Char) = isuppercase(c) || islowercase(c)
_ignorable(c::Char) = Base.Unicode.category_abbrev(c) in ("Mn", "Me", "Cf", "Lm", "Sk") || c in ('\'', '.', ':', '·', '’', '­')

# Python's str.lower(): U+0130 lowers to "i" + U+0307, and a capital sigma ending a word lowers to final sigma.
function pylower(s::AbstractString)
    cs = collect(s)
    out = IOBuffer()
    for (i, c) in enumerate(cs)
        if c == 'İ'
            print(out, "i̇")
        elseif c == 'Σ'
            j = i - 1
            while j >= 1 && _ignorable(cs[j]); j -= 1; end
            prev_cased = j >= 1 && _cased(cs[j])
            k = i + 1
            while k <= length(cs) && _ignorable(cs[k]); k += 1; end
            next_cased = k <= length(cs) && _cased(cs[k])
            print(out, (prev_cased && !next_cased) ? 'ς' : 'σ')
        else
            print(out, lowercase(c))
        end
    end
    return String(take!(out))
end

# Generated with: python3 -c "[print(hex(c), ascii(chr(c).upper())) for c in range(0x110000) if len(chr(c).upper()) != 1]"
# (Python 3 full upper-case mappings that are longer than one code point; Julia's uppercase maps one to one.)
# data-table: Python's Unicode upper-case expansions, generated from Python itself
const PY_UPPER_EXPANSIONS = Dict{Char,String}(
    '\u00df' => "\u0053\u0053",
    '\u0149' => "\u02bc\u004e",
    '\u01f0' => "\u004a\u030c",
    '\u0390' => "\u0399\u0308\u0301",
    '\u03b0' => "\u03a5\u0308\u0301",
    '\u0587' => "\u0535\u0552",
    '\u1e96' => "\u0048\u0331",
    '\u1e97' => "\u0054\u0308",
    '\u1e98' => "\u0057\u030a",
    '\u1e99' => "\u0059\u030a",
    '\u1e9a' => "\u0041\u02be",
    '\u1f50' => "\u03a5\u0313",
    '\u1f52' => "\u03a5\u0313\u0300",
    '\u1f54' => "\u03a5\u0313\u0301",
    '\u1f56' => "\u03a5\u0313\u0342",
    '\u1f80' => "\u1f08\u0399",
    '\u1f81' => "\u1f09\u0399",
    '\u1f82' => "\u1f0a\u0399",
    '\u1f83' => "\u1f0b\u0399",
    '\u1f84' => "\u1f0c\u0399",
    '\u1f85' => "\u1f0d\u0399",
    '\u1f86' => "\u1f0e\u0399",
    '\u1f87' => "\u1f0f\u0399",
    '\u1f88' => "\u1f08\u0399",
    '\u1f89' => "\u1f09\u0399",
    '\u1f8a' => "\u1f0a\u0399",
    '\u1f8b' => "\u1f0b\u0399",
    '\u1f8c' => "\u1f0c\u0399",
    '\u1f8d' => "\u1f0d\u0399",
    '\u1f8e' => "\u1f0e\u0399",
    '\u1f8f' => "\u1f0f\u0399",
    '\u1f90' => "\u1f28\u0399",
    '\u1f91' => "\u1f29\u0399",
    '\u1f92' => "\u1f2a\u0399",
    '\u1f93' => "\u1f2b\u0399",
    '\u1f94' => "\u1f2c\u0399",
    '\u1f95' => "\u1f2d\u0399",
    '\u1f96' => "\u1f2e\u0399",
    '\u1f97' => "\u1f2f\u0399",
    '\u1f98' => "\u1f28\u0399",
    '\u1f99' => "\u1f29\u0399",
    '\u1f9a' => "\u1f2a\u0399",
    '\u1f9b' => "\u1f2b\u0399",
    '\u1f9c' => "\u1f2c\u0399",
    '\u1f9d' => "\u1f2d\u0399",
    '\u1f9e' => "\u1f2e\u0399",
    '\u1f9f' => "\u1f2f\u0399",
    '\u1fa0' => "\u1f68\u0399",
    '\u1fa1' => "\u1f69\u0399",
    '\u1fa2' => "\u1f6a\u0399",
    '\u1fa3' => "\u1f6b\u0399",
    '\u1fa4' => "\u1f6c\u0399",
    '\u1fa5' => "\u1f6d\u0399",
    '\u1fa6' => "\u1f6e\u0399",
    '\u1fa7' => "\u1f6f\u0399",
    '\u1fa8' => "\u1f68\u0399",
    '\u1fa9' => "\u1f69\u0399",
    '\u1faa' => "\u1f6a\u0399",
    '\u1fab' => "\u1f6b\u0399",
    '\u1fac' => "\u1f6c\u0399",
    '\u1fad' => "\u1f6d\u0399",
    '\u1fae' => "\u1f6e\u0399",
    '\u1faf' => "\u1f6f\u0399",
    '\u1fb2' => "\u1fba\u0399",
    '\u1fb3' => "\u0391\u0399",
    '\u1fb4' => "\u0386\u0399",
    '\u1fb6' => "\u0391\u0342",
    '\u1fb7' => "\u0391\u0342\u0399",
    '\u1fbc' => "\u0391\u0399",
    '\u1fc2' => "\u1fca\u0399",
    '\u1fc3' => "\u0397\u0399",
    '\u1fc4' => "\u0389\u0399",
    '\u1fc6' => "\u0397\u0342",
    '\u1fc7' => "\u0397\u0342\u0399",
    '\u1fcc' => "\u0397\u0399",
    '\u1fd2' => "\u0399\u0308\u0300",
    '\u1fd3' => "\u0399\u0308\u0301",
    '\u1fd6' => "\u0399\u0342",
    '\u1fd7' => "\u0399\u0308\u0342",
    '\u1fe2' => "\u03a5\u0308\u0300",
    '\u1fe3' => "\u03a5\u0308\u0301",
    '\u1fe4' => "\u03a1\u0313",
    '\u1fe6' => "\u03a5\u0342",
    '\u1fe7' => "\u03a5\u0308\u0342",
    '\u1ff2' => "\u1ffa\u0399",
    '\u1ff3' => "\u03a9\u0399",
    '\u1ff4' => "\u038f\u0399",
    '\u1ff6' => "\u03a9\u0342",
    '\u1ff7' => "\u03a9\u0342\u0399",
    '\u1ffc' => "\u03a9\u0399",
    '\ufb00' => "\u0046\u0046",
    '\ufb01' => "\u0046\u0049",
    '\ufb02' => "\u0046\u004c",
    '\ufb03' => "\u0046\u0046\u0049",
    '\ufb04' => "\u0046\u0046\u004c",
    '\ufb05' => "\u0053\u0054",
    '\ufb06' => "\u0053\u0054",
    '\ufb13' => "\u0544\u0546",
    '\ufb14' => "\u0544\u0535",
    '\ufb15' => "\u0544\u053b",
    '\ufb16' => "\u054e\u0546",
    '\ufb17' => "\u0544\u053d")

function pyupper(s::AbstractString)
    out = IOBuffer()
    for c in s
        print(out, get(PY_UPPER_EXPANSIONS, c, nothing) === nothing ? uppercase(c) : PY_UPPER_EXPANSIONS[c])
    end
    return String(take!(out))
end
pyalnum(c::Char) = isletter(c) || isnumeric(c)

function slugify(s)
    out = Char[]
    for ch in pylower(s)
        if pyalnum(ch)
            push!(out, ch)
        elseif !isempty(out) && out[end] != '-'
            push!(out, '-')
        end
    end
    return String(strip(String(out), '-'))
end

function clamp(x, lo, hi)
    lo > hi && ja_throw("ValueError", "lo > hi")
    return max(lo, min(hi, x))
end

function mean(xs)
    isempty(xs) && ja_throw("ValueError", "empty")
    total = 0.0
    for x in xs
        total += x
    end
    return total / length(xs)
end

function pad_left(s, width, fill = " ")
    length(fill) != 1 && ja_throw("ValueError", "fill must be one character")
    return repeat(fill, max(0, width - length(s))) * s
end

function first_word(s)
    parts = split(s)
    return isempty(parts) ? nothing : String(parts[1])
end

celsius_to_f(c) = c * 9 / 5 + 32

# The same function as a Just.jl rule; `just-code-better gate` replays every case under both engines.
const CF = Logic(@just([celsius_to_f_rule(C, Res) <<= is(Res, C * 9 / 5 + 32)]); memory = nothing)
function celsius_to_f__just(c)
    answers = ask(CF, @just(celsius_to_f_rule($c, Res)))
    isempty(answers) && ja_throw("NoProof", "celsius_to_f_rule($(c))")
    return answers[1].Res
end

function sort_in_place(xs)
    sort!(xs)
    return length(xs)
end

function shout(s)
    println(pyupper(s))
    return s
end
