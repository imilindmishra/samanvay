"""Chainage normaliser: every notation → integer metres (design chainage key).

Accepted: `194+825`, `194 + 825`, `km 194.825`, `Km 194/825`, `194.825`, `KM 194+825.50`,
ranges with `-`, `–`, `—`, `to`; bare 5–6 digit integers only when header_says_chainage=True.
"""
import re
from dataclasses import dataclass

DASH = r"(?:-|–|—|to|TO|To)"
_PLUS = re.compile(r"(?<![\d.])(\d{1,3})\s*[+/]\s*(\d{1,3}(?:\.\d+)?)(?![\d])")
_KMDEC = re.compile(r"(?i)\bkm\.?\s*(\d{1,3})\.(\d{1,3})(?!\d)")
_DEC = re.compile(r"(?<![\d.+/])(\d{1,3})\.(\d{3})(?![\d.])")
_BARE = re.compile(r"(?<![\d.])(\d{5,6})(?![\d.])")
_EXIST = re.compile(r"(?i)\b(existing|exist\.?|ex\.?\s*ch|old)\b")
_DESIGN = re.compile(r"(?i)\b(design|proposed|prop\.?|dc)\b")


@dataclass(frozen=True)
class Chainage:
    m: int
    raw: str
    system: str = "unknown"  # design | existing | unknown

    def __str__(self):
        return format_ch(self.m)


def format_ch(m):
    if m is None:
        return ""
    m = int(round(m))
    sign = "-" if m < 0 else ""
    m = abs(m)
    return f"{sign}{m // 1000}+{m % 1000:03d}"


def _system(text):
    if _EXIST.search(text):
        return "existing"
    if _DESIGN.search(text):
        return "design"
    return "unknown"


def _plus_m(km, rest):
    if "." in rest:
        whole, frac = rest.split(".", 1)
        if len(whole) == 0 or int(whole) >= 1000:
            return None
        return int(km) * 1000 + round(float(rest))
    if len(rest) != 3:
        return None
    return int(km) * 1000 + int(rest)


def find_all(text, header_says_chainage=False, system=None):
    """All chainages in text, in order of appearance."""
    if not text:
        return []
    sysname = system or _system(text)
    hits, used = [], []

    def free(a, b):
        return all(b <= x or a >= y for x, y in used)

    for m in _PLUS.finditer(text):
        v = _plus_m(m.group(1), m.group(2))
        if v is not None and free(*m.span()):
            hits.append((m.start(), Chainage(v, m.group(0), sysname))); used.append(m.span())
    for m in _KMDEC.finditer(text):
        if free(*m.span()):
            frac = m.group(2).ljust(3, "0")
            hits.append((m.start(), Chainage(int(m.group(1)) * 1000 + int(frac), m.group(0), sysname))); used.append(m.span())
    for m in _DEC.finditer(text):
        if free(*m.span()):
            hits.append((m.start(), Chainage(int(m.group(1)) * 1000 + int(m.group(2)), m.group(0), sysname))); used.append(m.span())
    if header_says_chainage:
        for m in _BARE.finditer(text):
            if free(*m.span()):
                hits.append((m.start(), Chainage(int(m.group(1)), m.group(0), sysname))); used.append(m.span())
    return [c for _, c in sorted(hits, key=lambda h: h[0])]


def parse(text, header_says_chainage=False, system=None):
    """First chainage in text, or None."""
    r = find_all(str(text) if text is not None else "", header_says_chainage, system)
    return r[0] if r else None


def parse_range(text, header_says_chainage=False, system=None):
    """(from, to) Chainage pair when text holds a range `a - b` / `a to b`; else None."""
    if not text:
        return None
    t = str(text)
    hits = find_all(t, header_says_chainage, system)
    if len(hits) < 2:
        return None
    a, b = hits[0], hits[1]
    between = t[t.find(a.raw) + len(a.raw): t.find(b.raw, t.find(a.raw) + len(a.raw))]
    if re.fullmatch(rf"\s*(?:km\.?\s*)?{DASH}?\s*(?:km\.?\s*)?", between, re.I) and re.search(DASH, between) or between.strip() == "":
        if between.strip() == "" and not re.search(DASH, between):
            return None
        return (a, b)
    return None


class ChainageMap:
    """Piecewise existing→design map from Sch A/B equations: list of (ex_from, ex_to, de_from)."""

    def __init__(self, pieces=()):
        self.pieces = sorted(pieces)

    def to_design(self, ex_m):
        for ex_from, ex_to, de_from in self.pieces:
            if ex_from <= ex_m <= ex_to:
                return de_from + (ex_m - ex_from)
        return None
