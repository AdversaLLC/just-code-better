"""A tiny CLI: add NOTE appends to notes.txt; list prints them; bad flags exit 2."""
import sys


def main(argv):
    if not argv or argv[0] in ("-h", "--help"):
        print("usage: notes.py add TEXT | list")
        return 0
    if argv[0] == "add" and len(argv) == 2:
        with open("notes.txt", "a", encoding="utf-8") as f:
            f.write(argv[1] + "\n")
        print("added")
        return 0
    if argv[0] == "list":
        try:
            sys.stdout.write(open("notes.txt", encoding="utf-8").read())
        except FileNotFoundError:
            print("no notes yet")
        return 0
    print("unknown command: " + " ".join(argv), file=sys.stderr)
    return 2


if __name__ == "__main__":
    raise SystemExit(main(sys.argv[1:]))
