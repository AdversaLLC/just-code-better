"""`rules`: port rules every agent task includes (<out>/RULES.md): behavior the port must keep
exactly, learned from corrections. `rules <out>` shows them; `rules <out> --add "..."` adds one."""
import os

HEADER = ("# Port rules\n\n"
          "Every rule here goes into every port task. One line per rule: behavior the port must\n"
          "keep exactly, learned from a correction.\n\n")


def path(out_dir):
    return os.path.join(out_dir, "RULES.md")


def read(out_dir):
    p = path(out_dir)
    return open(p, encoding="utf-8").read() if os.path.isfile(p) else ""


def rules(out_dir, add=None, write=print):
    p = path(out_dir)
    if add:
        text = read(out_dir) or HEADER
        if not text.endswith("\n"):
            text += "\n"
        os.makedirs(out_dir, exist_ok=True)
        open(p, "w", encoding="utf-8").write(text + "- " + add.strip() + "\n")
        write("added to %s" % p)
        return
    text = read(out_dir)
    if not text:
        write("no rules yet (%s does not exist); add one with `just-code-better rules %s --add \"...\"`" % (p, out_dir))
        return
    for line in text.splitlines():
        write(line)
