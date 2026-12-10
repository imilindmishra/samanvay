"""Page text for every PDF page (for text rules: foreign project names C29, revision tags C40, completeness C21).

Writes one fact per page with a text layer: entity `page`, attribute `text`, value = page text (≤ 20,000 chars),
page set, bbox = full page. Pages without text get no fact (coverage is in the `page` table).
"""
import pymupdf

from samanvay import db

ROLES = {"SCHEDULE_A", "SCHEDULE_B", "SCHEDULE_C", "SCHEDULE_D", "TCS_SCHEDULE", "TCS_DRAWINGS", "PLAN_PROFILE",
         "ROAD_FURNITURE", "GAD", "MAIN_REPORT", "PAVEMENT_REPORT", "TRAFFIC_REPORT"}
FACTS = {"page.text": "text layer of one PDF page (≤ 20,000 characters); page + full-page bbox"}
MAX_CHARS = 20000


def extract(c, doc, path):
    stats = {"pages": 0, "pages_with_text": 0, "chars": 0}
    try:
        d = pymupdf.open(path)
    except Exception:
        return {"not_read": 1}
    try:
        for i in range(d.page_count):
            stats["pages"] += 1
            try:
                page = d[i]
                t = page.get_text().strip()
                r = page.rect
            except Exception:
                continue
            if len(t) < 20:
                continue
            stats["pages_with_text"] += 1
            stats["chars"] += min(len(t), MAX_CHARS)
            db.add_fact(c, doc["id"], "page", "text", t[:MAX_CHARS], page=i + 1, bbox=[0, 0, r.width, r.height],
                        extractor="pagetext", source_role=doc["role"], text=t[:200])
    finally:
        d.close()
    return stats
