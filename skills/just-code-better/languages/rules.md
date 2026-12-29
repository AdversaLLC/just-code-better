# Writing Just.jl rules

A function can have a second version, `NAME__just`, written as Just.jl rules next to the plain Julia `NAME`.
`JUST_CODE_BETTER_ENGINE=julia|just` picks which one answers. In `just` mode `NAME` is still used where
there is no `NAME__just`. `diff --engine both` and `gate` run every case through both.

## When it fits

`analyze` marks a function as fit for rules when it is pure and takes and returns only numbers or
booleans. Lookups, choices and searches work well. Keep strings, changing data, output and exceptions in
plain Julia.

## Example

```julia
using Just   # `bridge --just` adds it to Project.toml

const CF = Logic(@just([celsius_to_f_rule(C, Res) <<= is(Res, C * 9 / 5 + 32)]); memory = nothing)

function celsius_to_f__just(c)
    answers = ask(CF, @just(celsius_to_f_rule($c, Res)))
    isempty(answers) && ja_throw("NoProof", "celsius_to_f_rule($(c))")
    return answers[1].Res
end
```

- `head <<= body` is a rule. `head <<= true` is a fact. Variables start with a capital letter.
- `$name` puts a Julia value into a rule or a question.
- Put comparisons in brackets when joining them: `adult(X) <<= age(X, N) & (N >= 18)`.
- Write each choice as its own rule.
- Keep the `Logic` in a `const` outside the function. Starting it takes much longer than asking it.
- `memory = nothing` stops a conversion from saving what it learned on the user's computer.
- If the original fails on some input, raise the same error class. `NoProof` never matches the original.
