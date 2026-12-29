"""A small original to port: text and number helpers with edge cases that trip ports."""
from typing import List, Optional


def slugify(s: str) -> str:
    out = []
    for ch in s.lower():
        if ch.isalnum():
            out.append(ch)
        elif out and out[-1] != "-":
            out.append("-")
    return "".join(out).strip("-")


def clamp(x: int, lo: int, hi: int) -> int:
    if lo > hi:
        raise ValueError("lo > hi")
    return max(lo, min(hi, x))


def mean(xs: List[float]) -> float:
    if not xs:
        raise ValueError("empty")
    total = 0.0
    for x in xs:
        total += x
    return total / len(xs)


def pad_left(s: str, width: int, fill: str = " ") -> str:
    if len(fill) != 1:
        raise ValueError("fill must be one character")
    return fill * max(0, width - len(s)) + s


def first_word(s: str) -> Optional[str]:
    parts = s.split()
    return parts[0] if parts else None


def celsius_to_f(c: float) -> float:
    return c * 9 / 5 + 32


def sort_in_place(xs: List[int]) -> int:
    xs.sort()
    return len(xs)


def shout(s: str) -> str:
    print(s.upper())
    return s
