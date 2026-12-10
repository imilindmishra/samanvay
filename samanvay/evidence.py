"""Evidence renderer: highlighted page crops for PDF facts, cell cards for XLSX facts.

render(c, fact_id, input_root, cache_dir) -> {"kind": "crop", "path", "page", "w", "h"} |
                                              {"kind": "cell", "card": {...}} | {"kind": "none", "reason"}
PNG crops are cached under cache_dir (a run folder: private/ or runs/, never packaged).
"""
import functools, hashlib, json, re
from pathlib import Path

import pymupdf

DPI = 150
MARGIN = 36          # points around the bbox
MIN_W, MIN_H = 360, 120
HIGHLIGHT = (1.0, 0.85, 0.0)   # amber, 35% opacity


def _fact(c, fact_id):
    return c.execute("SELECT f.*, e.page, e.bbox, e.sheet, e.cell, e.text AS src_text, d.rel_path, d.role "
                     "FROM fact f JOIN extract e ON e.id=f.extract_id JOIN document d ON d.id=e.doc_id "
                     "WHERE f.id=?", (fact_id,)).fetchone()


def crop(pdf_path, page_no, bbox, out_png, dpi=DPI, margin=MARGIN):
    """Render page region around bbox with a translucent highlight; returns (w, h) in pixels."""
    doc = pymupdf.open(pdf_path)
    try:
        page = doc[page_no - 1]
        r = pymupdf.Rect(bbox) & page.rect
        clip = pymupdf.Rect(r.x0 - margin, r.y0 - margin, r.x1 + margin, r.y1 + margin)
        if clip.width < MIN_W:
            cx = (clip.x0 + clip.x1) / 2; clip.x0, clip.x1 = cx - MIN_W / 2, cx + MIN_W / 2
        if clip.height < MIN_H:
            cy = (clip.y0 + clip.y1) / 2; clip.y0, clip.y1 = cy - MIN_H / 2, cy + MIN_H / 2
        clip &= page.rect
        annot = page.add_rect_annot(r)
        annot.set_colors(stroke=(0.85, 0.45, 0.0), fill=HIGHLIGHT)
        annot.set_opacity(0.35)
        annot.set_border(width=1.2)
        annot.update()
        pix = page.get_pixmap(dpi=dpi, clip=clip, annots=True)
        Path(out_png).parent.mkdir(parents=True, exist_ok=True)
        pix.save(out_png)
        return pix.width, pix.height
    finally:
        doc.close()   # never saved: the source file is untouched


@functools.lru_cache(maxsize=4)
def _wb(path, data_only):
    import openpyxl
    return openpyxl.load_workbook(path, data_only=data_only, read_only=False)


def cell_card(xlsx_path, sheet, cell, neighbours=2):
    """Formula, cached value and neighbouring cells (row label, column header) for one cell."""
    from openpyxl.utils import column_index_from_string, get_column_letter
    wf, wv = _wb(str(xlsx_path), False), _wb(str(xlsx_path), True)
    if sheet not in wf.sheetnames:
        return None
    sf, sv = wf[sheet], wv[sheet]
    m = re.fullmatch(r"([A-Z]+)(\d+)", cell.replace("$", "").upper())
    if not m:
        return None
    col, row = column_index_from_string(m.group(1)), int(m.group(2))
    f = sf.cell(row=row, column=col).value
    grid = []
    for r in range(max(1, row - neighbours), row + neighbours + 1):
        grid.append([{"ref": f"{get_column_letter(cc)}{r}", "value": _s(sv.cell(row=r, column=cc).value)}
                     for cc in range(max(1, col - neighbours), col + neighbours + 1)])
    label = next((_s(sv.cell(row=row, column=cc).value) for cc in range(1, min(col, 6))
                  if isinstance(sv.cell(row=row, column=cc).value, str)), "")
    return {"sheet": sheet, "cell": f"{m.group(1)}{row}", "formula": f if isinstance(f, str) and f.startswith("=") else None,
            "cached_value": _s(sv.cell(row=row, column=col).value), "row_label": label, "neighbours": grid,
            "hidden_sheet": sf.sheet_state != "visible"}


def _s(v):
    if v is None:
        return ""
    if isinstance(v, float):
        return f"{v:.6g}"
    return str(v)[:120]


def render(c, fact_id, input_root, cache_dir):
    f = _fact(c, fact_id)
    if f is None:
        return {"kind": "none", "reason": "fact_not_found"}
    src = Path(input_root) / f["rel_path"]
    if f["sheet"] and f["cell"]:
        try:
            card = cell_card(src, f["sheet"], f["cell"])
        except Exception as e:
            return {"kind": "none", "reason": f"cell_card_failed:{type(e).__name__}"}
        return {"kind": "cell", "card": card} if card else {"kind": "none", "reason": "cell_not_found"}
    if f["page"] and f["bbox"] and src.suffix.lower() == ".pdf":
        bbox = json.loads(f["bbox"])
        key = hashlib.sha1(f"{f['rel_path']}|{f['page']}|{bbox}".encode()).hexdigest()[:16]
        out = Path(cache_dir) / "evidence" / f"{key}.png"
        if not out.exists():
            try:
                w, h = crop(src, f["page"], bbox, out)
            except Exception as e:
                return {"kind": "none", "reason": f"crop_failed:{type(e).__name__}"}
        else:
            pm = pymupdf.Pixmap(str(out)); w, h = pm.width, pm.height
        return {"kind": "crop", "path": str(out), "page": f["page"], "w": w, "h": h}
    return {"kind": "none", "reason": "no_location"}
