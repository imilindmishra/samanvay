"""Run every extractor module in samanvay.extract on an ingested package (used by tests and, later, the CLI).

extract_all(c, input_dir, run_id=None) -> {"documents": n, "<module>": stats|"error:<Type>"}.
A module is any samanvay.extract.<name> with ROLES and extract(c, doc, path). Failures never stop the run.
"""
import importlib, inspect, pkgutil, time
from pathlib import Path

from samanvay import ingest


def extractor_modules():
    import samanvay.extract as pkg
    mods = []
    for m in pkgutil.iter_modules(pkg.__path__):
        try:
            mod = importlib.import_module(f"samanvay.extract.{m.name}")
        except Exception:
            continue
        if hasattr(mod, "ROLES") and callable(getattr(mod, "extract", None)):
            mods.append(mod)
    return mods


def run_extractors(c, doc, path, sections=None, mods=None):
    """Every extractor whose ROLES hold the document role, on one file -> {name: stats|"error:<Type>", name_s: secs}.
    A combined schedules PDF (sections = {role: [0-based pages]}, ingest.schedule_sections) is extracted per schedule:
    extractors that take `pages=` run on each schedule's pages under that schedule's role; the others run once."""
    out = {}
    for mod in mods if mods is not None else extractor_modules():
        name = mod.__name__.rsplit(".", 1)[1]
        if sections and "pages" in inspect.signature(mod.extract).parameters:
            jobs = [(r, pg) for r, pg in sections.items() if r in mod.ROLES]
        else:
            jobs = [(doc["role"], None)] if doc["role"] in mod.ROLES else []
        for role, pages in jobs:
            key, t = (name if pages is None else f"{name}@{role}"), time.time()
            try:  # never stop the run; recorded as NOT READ
                out[key] = (mod.extract(c, doc, str(path)) if pages is None else
                            mod.extract(c, {**dict(doc), "role": role}, str(path), pages=pages))
            except Exception as e:
                out[key] = f"error:{type(e).__name__}"
            out[key + "_s"] = round(time.time() - t, 2)
    return out


def page_sections(c, doc_id, role):
    """Stored per-page schedule roles of a combined schedules PDF as {role: [0-based pages]}, else None."""
    rows = c.execute("SELECT no, role FROM page WHERE doc_id=? ORDER BY no", (doc_id,)).fetchall()
    if all(r["role"] == role for r in rows):
        return None
    sec = {}
    for r in rows:
        if r["role"]:
            sec.setdefault(r["role"], []).append(r["no"] - 1)
    return sec


def extract_all(c, input_dir, run_id=None, docs=None):
    docs = docs if docs is not None else ingest.ingest(c, input_dir, run_id)
    out = {"documents": len(docs)}
    mods = extractor_modules()
    for doc_id, path, role in docs:
        row = c.execute("SELECT * FROM document WHERE id=?", (doc_id,)).fetchone()
        st = run_extractors(c, row, path, page_sections(c, doc_id, role), mods)
        out.update({f"{k}:{Path(path).name}": v for k, v in st.items() if not k.endswith("_s")})
        c.commit()
    return out


_CACHE = {}


def fixture_db(name="synth_v1"):
    """In-memory DB with every extractor run on tests/fixtures/<name> (cached per process, read-only use)."""
    if name not in _CACHE:
        from samanvay import db
        c = db.connect(":memory:")
        run = db.insert_run(c, project_id=name, started="fixture")
        extract_all(c, Path(__file__).resolve().parent.parent / "tests" / "fixtures" / name, run)
        _CACHE[name] = (c, run)
    return _CACHE[name]
