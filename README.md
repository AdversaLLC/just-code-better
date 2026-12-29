# just-code-better

**The code that codes to code better.**

Created by Joshua Just. Part of the same project as [Just.jl](https://github.com/AdversaLLC/Just.jl).

No code can promise 100%. We promise to show every failure, learn from it, and keep gunning for 100%.

Bring the code you already have. A coding agent rewrites it in Julia, with the logic as Just.jl rules where that fits, and just-code-better checks that the new version behaves like the old one. It records what your original does, runs the same cases through the new version, then tries fresh inputs the agent never saw.

This is experimental. Try it on a copy of your code.

## What it can convert today

- Python, JavaScript, TypeScript and Rust, one function at a time.
- For a whole program in any language, it can record the command line or web server and compare a rewrite against that.
- Classes, async code and generators stay in the original language for now.
- Only simple functions, with numbers or true/false going in and out, are suggested as Just.jl rules. The rest becomes plain Julia.

Converting all code is the goal. It isn't there yet.

## Try it

You need Python 3.9+, Julia 1.10+, `swipl` and `scryer-prolog`. JavaScript and TypeScript also need Node and `npm i -g typescript@6`. Rust needs `rustc`, and `cargo` if the code uses other crates.

```sh
git clone https://github.com/AdversaLLC/just-code-better
cd just-code-better
./just-code-better doctor
./just-code-better analyze path/to/your/code
./just-code-better go path/to/your/code/module.py --agent 'your-agent-command'
```

The agent command has to read a task from standard input. Without `--agent`, you can write the new version yourself and use the same checks.

## How a conversion works

| Step | What happens |
|---|---|
| `analyze` | Lists what can be converted, what can't, and a good order |
| `bridge` | Sets up the Julia project; add `--just` to use Just.jl rules |
| `record` | Runs the original and saves what it returns, prints, changes and refuses |
| `diff` | Runs the same cases through the new version and groups the differences |
| `gate` | Repeats every case, tries fresh inputs, and looks for cheating or unsafe code |
| `enable` / `disable` | Switches Python callers to the new version, and back again |

`./just-code-better --help` lists the other commands.

## Test results

On 28 December 2026, with Julia 1.13.5, four converted examples matched their originals on every recorded case and every fresh input:

| Original | Recorded cases | Fresh inputs |
|---|---|---|
| Python text tools | 876 | 519 |
| Python sequence models | 470 | 368 |
| JavaScript maths | 444 | 340 |
| Rust statistics | 600 | 371 |

`selftest` plants 32 kinds of cheating and mistakes, and the gate refused all of them. The four conversions come with the project, so these results test the checker. They don't show how often an agent gets a conversion right.

## What it can miss

- A new version can still differ on inputs nobody recorded or tried.
- `record`, `gate` and `explore` really run the original. It runs in an empty scratch folder and is never given a full path, but code that builds its own paths, uses the network or starts programs does what it says.
- A function with no recorded case fails the gate, and `gate` refuses a unit that is enabled: `disable` it first.
- After `enable`, the new version changes the caller's own lists, dicts and sets as the original does. When it both moves and changes objects nested inside an argument, the values are right but which nested object holds them is a best guess.
- A unit made with an older copy of this tool needs `just-code-better refresh` once, or `gate` reports its generated files as edited.
- An agent can write to the folder that holds the recordings, so the gate catches mistakes and shortcuts, not a determined attacker. Run `gate` yourself before `enable`.
- The original code really runs while it's recorded. There are limits on time and memory, but it isn't a security sandbox.

## Credits

The record, compare and gate loop comes from [rust-anything](https://github.com/erkamyaman/rust-anything) by Erkam Yaman, which converts code to Rust. just-code-better brings that loop to Julia and Just.jl.

rust-anything uses the MIT licence. Its notice is in [THIRD-PARTY-NOTICES.md](THIRD-PARTY-NOTICES.md).
