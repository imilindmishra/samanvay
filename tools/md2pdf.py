"""Markdown → A4 PDF with PyMuPDF Story (no other dependencies). Supports the subset our docs use:
headings, paragraphs, bullet/numbered lists, pipe tables, fenced code, **bold**, *italic*, `code`, [links](url).

python tools/md2pdf.py docs/technical.md docs/technical.pdf
"""
import html, re, sys, unicodedata
from pathlib import Path

import pymupdf

CSS = """
body { font-family: sans-serif; font-size: 10pt; line-height: 1.35; margin: 0; padding: 0; }
h1 { font-size: 18pt; margin: 0 0 8pt 0; } h2 { font-size: 14pt; margin: 12pt 0 4pt 0; }
h3 { font-size: 11.5pt; margin: 9pt 0 3pt 0; } p { margin: 0 0 6pt 0; }
table { border-collapse: collapse; margin: 4pt 0 8pt 0; font-size: 8.5pt; }
th, td { border: 0.5pt solid #888; padding: 2pt 3pt; vertical-align: top; } th { background-color: #e8e8e8; }
pre { font-family: monospace; font-size: 8pt; background-color: #f2f2f2; padding: 4pt; }
code { font-family: monospace; font-size: 9pt; } li { margin-bottom: 2pt; } ul, ol { margin-top: 0; margin-bottom: 0; }
"""


SPLIT_MIN = 200   # pt: a block taller than the space left is split there only if at least this much space is left


def inline(t):
    t = html.escape(t, quote=False)
    t = re.sub(r"`([^`]+)`", r"<code>\1</code>", t)
    t = re.sub(r"\*\*([^*]+)\*\*", r"<b>\1</b>", t)
    t = re.sub(r"(?<![*\w])\*([^*]+)\*(?!\w)", r"<i>\1</i>", t)
    return re.sub(r"\[([^\]]+)\]\(([^)]+)\)", r'<a href="\2">\1</a>', t)


def md_to_html(md):
    return "\n".join(md_blocks(md))


def md_blocks(md):
    """Top-level HTML elements, one per list item (lists are split so a page break never falls inside one)."""
    out, lines, i = [], md.splitlines(), 0
    while i < len(lines):
        ln = lines[i]
        if ln.startswith("```"):
            j = i + 1
            while j < len(lines) and not lines[j].startswith("```"):
                j += 1
            out.append("<pre>" + html.escape("\n".join(lines[i + 1:j])) + "</pre>")
            i = j + 1
        elif m := re.match(r"^(#{1,4})\s+(.*)", ln):
            n = min(len(m.group(1)), 3)
            out.append(f"<h{n}>{inline(m.group(2))}</h{n}>")
            i += 1
        elif ln.lstrip().startswith("|"):
            rows = []
            while i < len(lines) and lines[i].lstrip().startswith("|"):
                cells = [c.strip() for c in lines[i].strip().strip("|").split("|")]
                if not all(re.fullmatch(r":?-{2,}:?", c) for c in cells if c):
                    rows.append(cells)
                i += 1
            if rows:
                head = "".join(f"<th>{inline(c)}</th>" for c in rows[0])
                body = "".join("<tr>" + "".join(f"<td>{inline(c)}</td>" for c in r) + "</tr>" for r in rows[1:])
                out.append(f"<table><tr>{head}</tr>{body}</table>")
        elif re.match(r"^\s*([-*]|\d+\.)\s+", ln):
            tag = "ol" if re.match(r"^\s*\d+\.", ln) else "ul"
            items = []
            while i < len(lines) and re.match(r"^\s*([-*]|\d+\.)\s+", lines[i]):
                items.append(re.sub(r"^\s*([-*]|\d+\.)\s+", "", lines[i]))
                i += 1
                while i < len(lines) and lines[i].startswith("  ") and lines[i].strip() and \
                        not re.match(r"^\s*([-*]|\d+\.)\s+", lines[i]):
                    items[-1] += " " + lines[i].strip()
                    i += 1
            out += [(f'<ol start="{k}">' if tag == "ol" else "<ul>") + f"<li>{inline(x)}</li></{tag}>"
                    for k, x in enumerate(items, 1)]
        elif not ln.strip():
            i += 1
        else:
            para = [ln.strip()]
            i += 1
            while i < len(lines) and lines[i].strip() and not re.match(r"^(#|```|\s*\||\s*([-*]|\d+\.)\s)", lines[i]):
                para.append(lines[i].strip())
                i += 1
            out.append(f"<p>{inline(' '.join(para))}</p>")
    return out


def convert(src, dst):
    """Lay out block by block: each paragraph, list item, table or code block is kept whole on a page (a heading
    goes with the block after it); a block is split only when it is taller than the space left and at least
    SPLIT_MIN is left. One Story for the whole document
    silently dropped text at page breaks (PyMuPDF 2.2); the check below fails loudly if any paragraph, list item,
    heading or table cell is missing from the PDF."""
    blocks, groups = md_blocks(Path(src).read_text(encoding="utf-8")), []
    for b in blocks:
        if groups and re.fullmatch(r"(<h[1-3]>.*?</h[1-3]>)+", groups[-1]) and not re.match(r"<h[1-3]>", b):
            groups[-1] += b
        else:
            groups.append(b)
    page = pymupdf.paper_rect("a4")
    full = page + (50, 50, -50, -50)
    writer, n = pymupdf.DocumentWriter(str(dst)), 1
    dev, top = writer.begin_page(page), full.y0
    for g in groups:
        story, more = pymupdf.Story(html=g, user_css=CSS), 1
        if top > full.y0:
            # a block fits only if it ends inside the page (a zero-height box is treated as unbounded)
            spill, filled = story.place(pymupdf.Rect(full.x0, top, full.x1, full.y1))
            if top >= full.y1 - 1 or filled[3] > full.y1 + 0.5 or (spill and full.y1 - top < SPLIT_MIN):
                writer.end_page()   # start it on a new page
                dev, top, n = writer.begin_page(page), full.y0, n + 1
            story.reset()
        while more:
            more, filled = story.place(pymupdf.Rect(full.x0, top, full.x1, full.y1))
            story.draw(dev)
            if more:
                writer.end_page()
                dev, top, n = writer.begin_page(page), full.y0, n + 1
            else:
                top = filled[3]
    writer.end_page()
    writer.close()
    html_all = "\n".join(blocks)
    text = re.sub(r"\s+", " ", unicodedata.normalize("NFKC", " ".join(p.get_text() for p in pymupdf.open(str(dst)))))
    lost = [x for x in re.findall(r"<(?:h[1-3]|p|li|th|td)>(.*?)</(?:h[1-3]|p|li|th|td)>", html_all)
            if (w := re.sub(r"\s+", " ", unicodedata.normalize("NFKC", html_text(x)))[:20]) and w not in text]
    if lost:
        raise SystemExit(f"md2pdf: text missing from {dst}: {[x[:60] for x in lost[:5]]}")
    manifest(Path(dst))
    return n


def html_text(h):
    return html.unescape(re.sub(r"<[^>]+>", "", h)).strip()


def manifest(pdf):
    """Record the generated PDF in its folder's MANIFEST.sha256 (the hygiene gate admits listed binaries; the
    content itself is gated through the Markdown source)."""
    import hashlib
    m = pdf.parent / "MANIFEST.sha256"
    lines = [l for l in (m.read_text().splitlines() if m.exists() else []) if not l.endswith("  " + pdf.name)]
    lines.append(f"{hashlib.sha256(pdf.read_bytes()).hexdigest()}  {pdf.name}")
    m.write_text("\n".join(sorted(lines)) + "\n")


if __name__ == "__main__":
    print(f"pages={convert(sys.argv[1], sys.argv[2])} out={sys.argv[2]}")
