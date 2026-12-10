"""Shared helpers for the drawing readers (gad, pp, tcs_dwg): text lines, optional OCR, two-token bookkeeping.

Not an extractor (no ROLES). Coordinates are DISPLAYED page coordinates (page.rotation applied, the frame of
page.rect and of get_pixmap(clip=...)), so evidence.crop() works on rotated sheets too.
"""
import os, re, sys, time
from typing import NamedTuple

import pymupdf

from samanvay import db

NUM = r"\d+(?:\.\d+)?"


class Line(NamedTuple):
    text: str
    bbox: tuple       # displayed page coordinates
    src: str          # 'text' | 'ocr'
    size: float = 0.0


def center(b):
    return ((b[0] + b[2]) / 2, (b[1] + b[3]) / 2)


def dist(a, b):
    """Gap between two boxes (0 when they overlap)."""
    dx = max(0.0, max(a[0], b[0]) - min(a[2], b[2]))
    dy = max(0.0, max(a[1], b[1]) - min(a[3], b[3]))
    return (dx * dx + dy * dy) ** 0.5


def text_lines(page, hidden=False):
    """One Line per text line; spans of size < 0.5 pt (invisible duplicates) only when hidden=True."""
    m = page.rotation_matrix
    out = []
    for b in page.get_text("dict", flags=0)["blocks"]:
        for ln in b.get("lines", ()):
            spans = [s for s in ln["spans"] if s["text"].strip() and (hidden or s["size"] >= 0.5)]
            if spans:
                r = pymupdf.Rect(ln["bbox"]) * m
                r.normalize()
                out.append(Line(" ".join(s["text"].strip() for s in spans), tuple(round(v, 1) for v in r), "text",
                                round(max(s["size"] for s in spans), 1)))
    return out


_OCR = None


def ocr_engine():
    """RapidOCR (local ONNX models) or None when not installed. Loaded once, lazily (~300 MB)."""
    global _OCR
    if _OCR is None:
        try:
            # a fixed ONNX Runtime thread pool: the default (core count) differs between machines, and a
            # different reduction order could change OCR scores near thresholds (read at session creation)
            os.environ.setdefault("ORT_INTRA_OP_NUM_THREADS", "4")
            import onnxruntime
            onnxruntime.disable_telemetry_events()  # no usage events from the runtime (no outbound calls)
            from rapidocr_onnxruntime import RapidOCR
            _OCR = RapidOCR()
        except Exception:
            _OCR = False
    return _OCR or None


def ocr_lines(page, dpi=150, grid=3, cap_s=120):
    """OCR of the rendered page in grid x grid tiles (outlined CAD text). Returns (lines, timed_out) or (None, False)
    without an OCR engine. Soft per-page cap: tiles stop after cap_s seconds (onnxruntime ignores signals and its
    thread pool makes fork-based caps unsafe)."""
    eng = ocr_engine()
    if eng is None:
        return None, False
    import numpy as np
    r, z, pad = page.rect, dpi / 72.0, 20
    w, h = r.width / grid, r.height / grid
    out, t0 = [], time.monotonic()
    for i in range(grid):
        for j in range(grid):
            if time.monotonic() - t0 > cap_s:
                return _dedupe(out), True
            clip = pymupdf.Rect(r.x0 + i * w - pad, r.y0 + j * h - pad, r.x0 + (i + 1) * w + pad,
                                r.y0 + (j + 1) * h + pad) & r
            pix = page.get_pixmap(dpi=dpi, clip=clip, colorspace=pymupdf.csRGB, alpha=False)
            img = np.frombuffer(pix.samples, dtype=np.uint8).reshape(pix.h, pix.w, 3)
            res, _ = eng(img)
            for box, text, _score in res or ():
                xs, ys = [p[0] for p in box], [p[1] for p in box]
                text = re.sub(r"(?<=[\d.])[OoQ](?=[\d.\sm]|$)", "0", text.strip())   # OCR: 20Q00, 22.Om
                out.append(Line(text, (round(clip.x0 + min(xs) / z, 1), round(clip.y0 + min(ys) / z, 1),
                                               round(clip.x0 + max(xs) / z, 1), round(clip.y0 + max(ys) / z, 1)), "ocr"))
            del pix, img
    return _dedupe(out), False


def _dedupe(lines):
    """Tiles overlap by 20 pt: drop a line whose text (spaces ignored) and centre repeat an earlier one."""
    out = []
    for ln in lines:
        c = center(ln.bbox)
        if not any(o.text.replace(" ", "") == ln.text.replace(" ", "") and abs(center(o.bbox)[0] - c[0]) < 8 and abs(center(o.bbox)[1] - c[1]) < 8
                   for o in out):
            out.append(ln)
    return out


def emit(c, doc, entity, attr, value, *, line=None, page=None, agreed, extractor, struct=None, chainage_m=None,
         unit=None, text=None, reason=None):
    """One fact. agreed -> extract.agreement 1.0 / confidence 1.0; otherwise 0.0 / 0.5 plus a companion fact
    <entity>.not_verifiable = '<attr>:<reason>' so rules can abstain with the reason."""
    kw = dict(page=page, bbox=list(line.bbox) if line else None, extractor=extractor, chainage_m=chainage_m,
              struct=struct, source_role=doc["role"], text=(text or (line.text if line else None) or "")[:200])
    db.add_fact(c, doc["id"], entity, attr, value, agreement=1.0 if agreed else 0.0,
                confidence=1.0 if agreed else 0.5, unit=unit, **kw)
    n = 1
    if not agreed:
        db.add_fact(c, doc["id"], entity, "not_verifiable", f"{attr}:{reason or 'single_token'}", **kw)
        n += 1
    return n


def cli(module, role):
    """python -m samanvay.extract.<name> --pdf FILE [--pages 1-5] [--no-ocr] --summary [--expect 'k>=v' ...]."""
    import argparse, inspect
    from samanvay.agg import evaluate, fmt
    ap = argparse.ArgumentParser(prog=module.__name__)
    ap.add_argument("--pdf", required=True)
    ap.add_argument("--pages")
    ap.add_argument("--no-ocr", action="store_true")
    ap.add_argument("--summary", action="store_true")
    ap.add_argument("--expect", action="append", default=[])
    ns = ap.parse_args()
    c = db.connect(":memory:")
    doc = c.execute("SELECT * FROM document WHERE id=?",
                    (db.insert_document(c, sha256="-", rel_path="input", role=role),)).fetchone()
    pages = None
    if ns.pages:
        pages = []
        for part in ns.pages.split(","):
            a, _, b = part.partition("-")
            pages += range(int(a) - 1, int(b or a))
    kw = {"ocr": not ns.no_ocr} if "ocr" in inspect.signature(module.extract).parameters else {}
    if "ocr_max_pages" in inspect.signature(module.extract).parameters:
        kw["ocr_max_pages"] = None   # the standalone reader does a full read; the pipeline run has a fixed page budget
    st = module.extract(c, doc, ns.pdf, pages=pages, **kw)
    st = module.summary(st) if hasattr(module, "summary") else st
    for k, v in st.items():
        if isinstance(v, (int, float)):
            print(f"{k}={fmt(v)}")
    if not ns.summary:
        for f in db.facts_for(c):
            print(f["entity"], f["key_struct"], f["attribute"], f["value"], f["page"], f["agreement"], sep="\t")
    failed = evaluate(st, ns.expect)
    for f in failed:
        print(f"EXPECT FAILED: {f}", file=sys.stderr)
    return 1 if failed else 0


def pct(a, b):
    return round(100.0 * a / b, 2) if b else 0.0


def number(s):
    try:
        return float(s)
    except (TypeError, ValueError):
        return None


ARR = re.compile(r"(\d{1,2})\s*(?:no?s?\.?)?\s*[x×X*]\s*(\d{1,3}(?:\.\d+)?)(?:\s*[x×X*]\s*(\d{1,2}(?:\.\d+)?))?")
