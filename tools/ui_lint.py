"""UI lint (T-53): python tools/ui_lint.py samanvay/web/static  -> prints ok=1 (exit 0) or the problems (exit 1).

1. No colour literals (#hex, rgb(), hsl()) outside tokens.css.
2. Every button has text or an aria-label (index.html buttons; el("button", {...}, text) calls in JS).
3. Every view that loads data (shows a loading state) also has an empty state.
"""
import re, sys
from pathlib import Path

COLOUR = re.compile(r"#[0-9a-fA-F]{3,8}\b(?![-\w])|\b(?:rgba?|hsla?)\(")
JS_BUTTON = re.compile(r'el\("button",\s*\{([^{}]*)\}\s*(\)|,\s*(.))')


def strip_comments(text):
    return re.sub(r"/\*.*?\*/", "", text, flags=re.S)


def view_bodies(js):
    """(name, body) of each top-level `function viewX` / `window.viewX = async function` until the next one."""
    starts = [(m.start(), m.group(1) or m.group(2)) for m in
              re.finditer(r"^\s*(?:async\s+)?function\s+(view\w+)|^\s*window\.(view\w+)\s*=", js, re.M)]
    for i, (pos, name) in enumerate(starts):
        end = starts[i + 1][0] if i + 1 < len(starts) else len(js)
        # a window.viewX inside a closure renders through the closure's helpers: the closure is its body
        yield name, js if js[pos:].lstrip().startswith("window.") else js[pos:end]


def lint(static):
    problems = []
    for f in sorted(Path(static).iterdir()):
        if f.suffix not in (".css", ".js", ".html"):
            continue
        text = f.read_text(encoding="utf-8")
        if f.name != "tokens.css":
            code = strip_comments(text) if f.suffix == ".css" else text
            for m in COLOUR.finditer(code):
                problems.append(f"{f.name}: colour literal {m.group()!r} (use a token from tokens.css)")
        if f.suffix == ".html":
            for m in re.finditer(r"<button([^>]*)>(.*?)</button>", text, re.S):
                if "aria-label" not in m.group(1) and not re.sub(r"<[^>]+>", "", m.group(2)).strip():
                    problems.append(f"{f.name}: button without text or aria-label")
        if f.suffix == ".js":
            for m in JS_BUTTON.finditer(text):
                attrs, closed = m.group(1), m.group(2) == ")"
                if "aria-label" not in attrs and closed:
                    problems.append(f"{f.name}: button without text or aria-label: {m.group()[:60]}")
            for name, body in view_bodies(text):
                if 'stateBox("loading"' in body and 'stateBox("empty"' not in body:
                    problems.append(f"{f.name}: {name} has a loading state but no empty state")
    return problems


def main(argv=None):
    static = (argv or sys.argv[1:] or ["samanvay/web/static"])[0]
    problems = lint(static)
    for p in problems:
        print(p)
    print(f"ok={int(not problems)}")
    return 1 if problems else 0


if __name__ == "__main__":
    sys.exit(main())
