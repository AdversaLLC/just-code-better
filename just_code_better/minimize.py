"""`cases --minimize [--write]`: a smaller recording that keeps every outcome: all throws by class,
every trap, input, test and mutated case, the numeric and length boundaries, and a sample of the
generated bulk. `--write` re-pins the recording (a sanctioned re-record, logged in the meta)."""
import json
import os

from . import crate as cr

KEEP_GENERATED = 12


def pick(cases):
    keep, seen_cls = [], set()
    by_fn = {}
    for c in cases:
        by_fn.setdefault(c["fn"], []).append(c)
    for fn, rows in by_fn.items():
        gen = []
        for c in rows:
            src = c.get("from", "").split(" ")[0]
            if "throw" in c:
                key = (fn, c["throw"]["class"])
                if key not in seen_cls:
                    seen_cls.add(key)
                    keep.append(c)
                elif src != "generated":
                    keep.append(c)
                continue
            if src != "generated":
                keep.append(c)
            else:
                gen.append(c)
        nums = [(i, c) for c in gen for i, a in enumerate(c["args"])
                if isinstance(a, (int, float)) and not isinstance(a, bool)]
        bounds = set()
        for i in {i for i, _ in nums}:
            vals = [(c["args"][i], id(c), c) for _, c in nums if len(c["args"]) > i
                    and isinstance(c["args"][i], (int, float))]
            if vals:
                bounds.add(min(vals, key=lambda v: v[0])[1])
                bounds.add(max(vals, key=lambda v: v[0])[1])
        kept_gen = [c for c in gen if id(c) in bounds] + \
                   [c for c in gen if id(c) not in bounds][:KEEP_GENERATED]
        keep += kept_gen
    order = {id(c): n for n, c in enumerate(cases)}
    keep.sort(key=lambda c: order[id(c)])
    return keep


def minimize(crate, cfg, cases, write_back=False, write=print):
    small = pick(cases)
    write("%d of %d case(s) keep every outcome, boundary and non-generated input" % (len(small), len(cases)))
    if not write_back:
        write("add --write to keep only these (the recording is re-pinned)")
        return small
    for n, c in enumerate(small, 1):
        c["id"] = n
    path = os.path.join(crate, "cases.jsonl")
    cr.write_jsonl(path, small)
    meta_p = os.path.join(crate, "recorded-from.json")
    meta = json.load(open(meta_p, encoding="utf-8"))
    meta["cases"]["count"] = len(small)
    meta["cases"]["sha256"] = cr.sha256_file(path)
    meta["minimized_from"] = len(cases)
    json.dump(meta, open(meta_p, "w", encoding="utf-8"), indent=2)
    # a smaller recording must not trip the shrink check: the minimize is the user's decision
    last_p = os.path.join(cr.state_dir(crate), "last-gate.json")
    if os.path.isfile(last_p):
        last = json.load(open(last_p))
        if last.get("cases", 0) > len(small):
            last["cases"] = len(small)
            last["minimized"] = True
            json.dump(last, open(last_p, "w"), indent=1)
    write("wrote %d case(s); run `just-code-better gate %s` again" % (len(small), crate))
    return small
