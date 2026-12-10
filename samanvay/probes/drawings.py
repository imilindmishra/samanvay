"""Probes for the drawing readers (T-51 gad, T-16 pp, T-17 tcs_dwg, T-18 kmz): numbers only.

Files are read one at a time in this process (the sample P&P volume is ~355 MB; its pages are read one by one).
"""
import time

from samanvay import db, ingest

GAD_SCAN_ROLES = ("GAD", "PLAN_PROFILE", "ROAD_FURNITURE", "TCS_DRAWINGS")   # GAD sheets may sit in any drawing volume
MAX_KEYS = ("longest_chain_km", "max_gap_m")


def _run(ns, module, roles, **kw):
    total = {"files": 0, "crashed": 0}
    for role in roles:
        for p in ingest.files_with_role(ns.sample, role):
            c = db.connect(":memory:")
            doc = c.execute("SELECT * FROM document WHERE id=?",
                            (db.insert_document(c, sha256="-", rel_path=p.name, role=role),)).fetchone()
            try:
                st = module.extract(c, doc, str(p), **(kw.get(role, {}) if "by_role" in kw else kw))
            except Exception:
                total["crashed"] += 1
                continue
            finally:
                c.close()
            total["files"] += 1
            for k, v in st.items():
                if isinstance(v, (int, float)) and not k.endswith("_pct") and k != "seconds":
                    total[k] = max(total.get(k, 0), v) if k in MAX_KEYS else total.get(k, 0) + v
    return total


def _timed(fn):
    def run(ns):
        t0 = time.monotonic()
        out = fn(ns)
        out["seconds"] = round(time.monotonic() - t0, 2)
        return out
    return run


@_timed
def gad(ns):
    from samanvay.extract import gad as m
    zero = {k: 0 for k in ("pages", "gad_sheets", "with_type", "with_chainage", "with_span", "with_length",
                           "with_width", "with_vc", "with_skew")}
    # OCR (slow) only on volumes detected as GAD; other drawing volumes are scanned on their text layer
    kw = {"by_role": True, **{r: {"ocr": r == "GAD"} for r in GAD_SCAN_ROLES}}
    return m.summary({**zero, **_run(ns, m, GAD_SCAN_ROLES, **kw)})


@_timed
def pp(ns):
    from samanvay.extract import pp as m
    return m.summary(_run(ns, m, ["PLAN_PROFILE"]))


@_timed
def tcs_dwg(ns):
    from samanvay.extract import tcs_dwg as m
    return m.summary(_run(ns, m, ["TCS_DRAWINGS"]))


@_timed
def kmz(ns):
    from samanvay.extract import kmz as m
    return {"longest_chain_km": 0.0, "chains": 0, **_run(ns, m, ["ALIGNMENT_KMZ"])}


PROBES = {"gad": gad, "pp": pp, "tcs_dwg": tcs_dwg, "kmz": kmz}
