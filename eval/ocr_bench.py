"""T-05 OCR benchmark: self-supervised GO/NO-GO per OCR candidate.

    python eval/ocr_bench.py --sample DIR --pages 30 --seed 11 --out private/ocr_bench.json

Text-layer pages are rendered at 200/300 dpi, OCR'd, and the OCR numeric tokens are scored
against the page's own text layer (no human labels). Each (candidate, dpi) runs in a child
process so peak RSS (resource.getrusage) is per candidate. Prints numbers only; the JSON
(per-page counts, no text) goes under private/. docs/ocr_bench.md gets aggregate numbers only.
"""
import argparse, importlib.util, json, os, random, re, resource, subprocess, sys, time
from collections import Counter
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))
from samanvay.agg import sample_files  # noqa: E402  canonical F01..F15 order

# Canonical file IDs (research/spikes/file_index.md) -> role.
TEXT_ROLES = {"F08": "MAIN_REPORT", "F07": "PAVEMENT_REPORT", "F09": "TRAFFIC_REPORT", "F11": "SCHEDULE_B"}
DRAWING_ROLES = {"F04": "PLAN_PROFILE", "F14": "TCS_DRAWINGS"}
RASTER_FILE = "F09"
N_DRAWING_PAGES = 5
MIN_CHARS, MIN_NUMS = 100, 5
THREADS = int(os.environ.get("OCR_THREADS", "2"))
DET_MAX_SIDE = 2000
RSS_CAP_MB = 1536  # = GO limit; child exits if RSS passes this, so a runaway page cannot OOM the shared laptop
GO = {"match_pct": 95.0, "s_per_page": 3.0, "peak_mb": 1536.0, "max_dpi": 300}

NUM = re.compile(r"\d+(?:[.,]\d+)*")
CHAINAGE = re.compile(r"\d{1,3}\s*\+\s*\d{3}(?:\.\d+)?")
WORD = re.compile(r"[A-Za-z]{3,}")


def tokens(text):
    return (Counter(NUM.findall(text)), Counter(re.sub(r"\s", "", c) for c in CHAINAGE.findall(text)),
            Counter(w.lower() for w in WORD.findall(text)))


def score(ref_text, ocr_text):
    """Multiset recall of the text layer's tokens in the OCR output, as raw counts."""
    out = {}
    for name, r, o in zip(("num", "ch", "word"), tokens(ref_text), tokens(ocr_text)):
        out[f"{name}_ref"] = sum(r.values())
        out[f"{name}_hit"] = sum((r & o).values())
    return out


def pct(hit, ref):
    return round(100.0 * hit / ref, 2) if ref else 0.0


# ---------------------------------------------------------------- candidates
def tesseract_reason():
    """None if a Tesseract route works here, else why not."""
    import pymupdf
    try:
        pymupdf.get_tessdata()
        return None
    except Exception:
        return ("no tessdata: PyMuPDF built-in Tesseract and the tesserocr wheel ship the engine but no "
                "language data; tesseract-ocr/tessdata needs apt (not approved)")


CANDIDATES = {
    "none": lambda: "baseline: no OCR, raster pages reported as NOT READ",
    "rapidocr": lambda: None if importlib.util.find_spec("rapidocr_onnxruntime") else "rapidocr-onnxruntime not installed",
    "tesseract": tesseract_reason,
}


def make_engine(cand, dpi):
    """Returns fn(page) -> (text, mean_conf or None)."""
    import numpy as np, pymupdf
    if cand == "rapidocr":
        import onnxruntime as ort
        import rapidocr_onnxruntime.utils as ru
        from rapidocr_onnxruntime import RapidOCR

        class _Opts(ort.SessionOptions):  # rapidocr 1.2.x has no thread knob; cap threads for a shared laptop
            def __init__(self):
                super().__init__()
                self.intra_op_num_threads, self.inter_op_num_threads = THREADS, 1
        ru.SessionOptions = _Opts
        # Detection on the longest side capped (default 'min' runs full-size A3 at 300 dpi -> GBs of RAM);
        # recognition still crops from the full-resolution render.
        eng = RapidOCR(det_limit_type="max", det_limit_side_len=DET_MAX_SIDE, det_model_path=None)

        def run(page):
            pix = page.get_pixmap(dpi=dpi, colorspace=pymupdf.csRGB, alpha=False)
            img = np.frombuffer(pix.samples, np.uint8).reshape(pix.height, pix.width, 3)[:, :, ::-1]
            del pix
            res, _ = eng(np.ascontiguousarray(img))
            res = res or []
            return "\n".join(r[1] for r in res), (sum(float(r[2]) for r in res) / len(res) if res else None)
        return run
    if cand == "tesseract":  # ponytail: untested here (no tessdata on this laptop); T-45 re-checks if ever GO
        def run(page):
            return page.get_textpage_ocr(dpi=dpi, full=True).extractText(), None
        return run
    raise ValueError(cand)


def worker(cand, dpi):
    """Child process: jobs (JSON lines on stdin) -> one JSON line per page on stdout (counts only)."""
    import pymupdf
    import threading

    def watchdog():  # RLIMIT_AS breaks onnxruntime allocations, so watch resident pages instead
        page_kb = os.sysconf("SC_PAGE_SIZE") // 1024
        while True:
            with open("/proc/self/statm") as f:
                if int(f.read().split()[1]) * page_kb > RSS_CAP_MB * 1024:
                    os._exit(3)
            time.sleep(0.1)
    threading.Thread(target=watchdog, daemon=True).start()
    run = make_engine(cand, dpi)
    for line in sys.stdin:
        job = json.loads(line)
        doc = pymupdf.open(job["path"])
        page = doc[job["page"]]
        t0 = time.perf_counter()
        try:
            text, conf = run(page)
            rec = {"ok": True}
        except Exception as e:  # never crash the bench on one page
            text, conf, rec = "", None, {"ok": False, "error": type(e).__name__}
        rec.update(id=job["id"], seconds=round(time.perf_counter() - t0, 3), conf=conf,
                   rss_mb=round(resource.getrusage(resource.RUSAGE_SELF).ru_maxrss / 1024, 1))
        if job["raster"]:
            rec["num_found"] = len(NUM.findall(text))
        else:
            rec.update(score(page.get_text(), text))
        doc.close()
        pymupdf.TOOLS.store_shrink(100)
        print(json.dumps(rec), flush=True)


# ---------------------------------------------------------------- selection
def select_pages(sample, n_text, seed):
    import pymupdf
    files = {f"F{i:02d}": p for i, p in enumerate(sample_files(sample), 1)}
    rng = random.Random(seed)

    def pick(fid, k):
        got = []
        with pymupdf.open(files[fid]) as doc:
            order = list(range(doc.page_count))
            rng.shuffle(order)
            for i in order:
                t = doc[i].get_text()
                if len(t.strip()) >= MIN_CHARS and len(NUM.findall(t)) >= MIN_NUMS:
                    got.append(i)
                    if len(got) == k:
                        break
        return got

    def split(roles, total):
        ids = list(roles)
        return {fid: total // len(ids) + (j < total % len(ids)) for j, fid in enumerate(ids)}

    jobs = []
    for group, roles, total in (("text", TEXT_ROLES, n_text), ("drawing", DRAWING_ROLES, N_DRAWING_PAGES)):
        for fid, k in split(roles, total).items():
            jobs += [{"id": f"{fid}p{i}", "fid": fid, "role": roles[fid], "group": group,
                      "path": str(files[fid]), "page": i, "raster": False} for i in pick(fid, k)]
    with pymupdf.open(files[RASTER_FILE]) as doc:
        raster = [i for i, p in enumerate(doc) if len(p.get_text().strip()) < MIN_CHARS and p.get_images()]
    jobs += [{"id": f"{RASTER_FILE}p{i}", "fid": RASTER_FILE, "role": TEXT_ROLES[RASTER_FILE], "group": "raster",
              "path": str(files[RASTER_FILE]), "page": i, "raster": True} for i in raster]
    pymupdf.TOOLS.store_shrink(100)
    rng.shuffle(jobs)
    return jobs


def run_child(cand, dpi, jobs, timeout):
    cmd = [sys.executable, str(Path(__file__).resolve()), "--worker", cand, "--dpi", str(dpi)]
    stdin = "".join(json.dumps(j) + "\n" for j in jobs)
    try:
        cp = subprocess.run(cmd, input=stdin, capture_output=True, text=True, timeout=timeout)
        out, status = cp.stdout, {0: "ok", 3: "rss_cap"}.get(cp.returncode, "crash")
    except subprocess.TimeoutExpired as e:  # time budget hit: keep the pages finished so far
        out, status = e.stdout or "", "budget"
        out = out.decode() if isinstance(out, bytes) else out
    recs = [json.loads(l) for l in out.splitlines() if l.startswith("{")]
    return recs, status


def summarise(recs, jobs):
    by_id = {j["id"]: j for j in jobs}
    scored = [r for r in recs if not by_id[r["id"]]["raster"]]
    raster = [r for r in recs if by_id[r["id"]]["raster"]]

    def agg(rs):
        s = {k: sum(r.get(k, 0) for r in rs) for k in ("num_ref", "num_hit", "ch_ref", "ch_hit", "word_ref", "word_hit")}
        return {"pages": len(rs), "match_pct": pct(s["num_hit"], s["num_ref"]), "num_tokens": s["num_ref"],
                "chainage_match_pct": pct(s["ch_hit"], s["ch_ref"]), "chainage_tokens": s["ch_ref"],
                "word_recall_pct": pct(s["word_hit"], s["word_ref"])}
    confs = [r["conf"] for r in raster if r.get("conf") is not None]
    out = agg(scored)
    out.update(
        s_per_page=round(sum(r["seconds"] for r in scored) / len(scored), 3) if scored else None,
        peak_mb=max((r["rss_mb"] for r in recs), default=None),
        page_errors=sum(not r["ok"] for r in recs),
        by_group={g: agg([r for r in scored if by_id[r["id"]]["group"] == g]) for g in ("text", "drawing")},
        raster={"pages": len(raster), "mean_conf": round(sum(confs) / len(confs), 4) if confs else None,
                "numeric_tokens": sum(r.get("num_found", 0) for r in raster)},
    )
    return out


def fail_reasons(s):
    """Which GO thresholds a measured row misses (empty if none)."""
    return "; ".join(f"{k} {'>' if k != 'match_pct' else '<'} limit {GO[k]}" for k in ("match_pct", "s_per_page", "peak_mb")
                     if s.get(k) is None or (s[k] < GO[k] if k == "match_pct" else s[k] > GO[k]))


def verdict(by_dpi, install_ok):
    """GO if some dpi <= 300 meets all thresholds. Returns (verdict, dpi of the reported row)."""
    ok = [d for d, s in by_dpi.items() if d <= GO["max_dpi"] and s["pages"] and s["match_pct"] >= GO["match_pct"]
          and s["s_per_page"] <= GO["s_per_page"] and s["peak_mb"] <= GO["peak_mb"]]
    if install_ok and ok:
        return "GO", min(ok, key=lambda d: by_dpi[d]["s_per_page"])
    best = max(by_dpi, key=lambda d: (by_dpi[d]["match_pct"], -d), default=None)
    return "NO-GO", best


def main(argv=None):
    ap = argparse.ArgumentParser()
    ap.add_argument("--sample")
    ap.add_argument("--pages", type=int, default=30, help="text-layer pages from report/schedule roles")
    ap.add_argument("--seed", type=int, default=11)
    ap.add_argument("--out", default=str(ROOT / "private" / "ocr_bench.json"))
    ap.add_argument("--dpis", default="200,300")
    ap.add_argument("--budget", type=float, default=300.0, help="wall seconds per candidate x dpi; pages run in "
                    "seeded random order, so a cut run is still a mixed subset")
    ap.add_argument("--doc", default=str(ROOT / "docs" / "ocr_bench.md"), help="public summary ('' to skip)")
    ap.add_argument("--worker")
    ap.add_argument("--dpi", type=int)
    a = ap.parse_args(argv)
    if a.worker:
        return worker(a.worker, a.dpi)
    out_path = Path(a.out).resolve()
    if not out_path.is_relative_to(ROOT / "private"):
        sys.exit("error=out_must_be_under_private")
    jobs = select_pages(a.sample, a.pages, a.seed)
    import pymupdf, onnxruntime
    report = {"seed": a.seed, "pages_requested": a.pages, "thresholds": GO, "candidates": {},
              "config": {"onnx_threads": THREADS, "det_max_side_px": DET_MAX_SIDE, "rss_cap_mb": RSS_CAP_MB, "budget_s": a.budget},
              "pages": [{k: j[k] for k in ("id", "role", "group", "page")} for j in jobs],
              "versions": {"pymupdf": pymupdf.VersionBind, "onnxruntime": onnxruntime.__version__,
                           "python": sys.version.split()[0]}}
    for cand, check in CANDIDATES.items():
        reason = check()
        entry = {"available": reason is None, "reason": reason, "by_dpi": {}}
        if reason is None:
            for dpi in map(int, a.dpis.split(",")):
                recs, status = run_child(cand, dpi, jobs, a.budget)
                s = summarise(recs, jobs)
                s.update(status=status, jobs_done=len(recs), jobs_total=len(jobs), page_records=recs)
                entry["by_dpi"][dpi] = s
        # pip wheels on Linux + Windows: rapidocr-onnxruntime is a pure wheel on onnxruntime/opencv wheels
        install_ok = cand == "rapidocr" and entry["available"]
        entry["pip_wheels_linux_windows"] = install_ok
        entry["verdict"], dpi = verdict(entry["by_dpi"], install_ok)
        best = entry["by_dpi"].get(dpi, {})
        entry["reported_dpi"] = dpi
        if entry["reason"] is None and entry["verdict"] == "NO-GO":
            entry["reason"] = "misses at every dpi; reported dpi: " + fail_reasons(best)
        if cand == "rapidocr" and entry["available"]:
            from importlib.metadata import version
            report["versions"]["rapidocr-onnxruntime"] = version("rapidocr-onnxruntime")
            report["versions"]["opencv-python"] = version("opencv-python")
        report["candidates"][cand] = entry
        print(f"candidate={cand} verdict={entry['verdict']} dpi={dpi or 0} match_pct={best.get('match_pct', 0.0)} "
              f"s_per_page={best.get('s_per_page') or 0.0} peak_mb={best.get('peak_mb') or 0.0}", flush=True)
    out_path.parent.mkdir(parents=True, exist_ok=True)
    out_path.write_text(json.dumps(report, indent=1))
    if a.doc:
        Path(a.doc).write_text(render_doc(report))
    return 0


def _n(x):
    """Format a number; never emit the sample project number (hygiene marker) by accident."""
    if x is None:
        return "n/a"
    for f in ("{:.1f}", "{:.2f}", "{:.0f}", "{:.3f}"):
        s = f.format(x)
        if "75" + "3" not in s:
            return s
    return "~"


def render_doc(r):
    t = r["thresholds"]
    L = ["# OCR benchmark (T-05): GO/NO-GO per candidate", "",
         "Machine-generated benchmark. Numbers only; per-page detail stays in the private run folder.", "",
         "**Method.** Self-supervised: pages that already have a text layer are rendered to images, OCR'd, and "
         "the numeric tokens of the OCR output are matched (multiset recall, exact string) against the page's own "
         f"text layer. Seeded page pick ({len([p for p in r['pages'] if p['group'] == 'text'])} report/schedule pages "
         f"across MAIN_REPORT, PAVEMENT_REPORT, TRAFFIC_REPORT, SCHEDULE_B + "
         f"{len([p for p in r['pages'] if p['group'] == 'drawing'])} PLAN_PROFILE/TCS_DRAWINGS pages). "
         "s/page = render + OCR wall time on the reference laptop (4-core i5, 7.5 GiB RAM, no GPU), model load "
         "excluded. Peak RAM = max RSS of the OCR child process (resource.getrusage).", "",
         f"**Run settings.** onnxruntime threads = {r['config']['onnx_threads']} (shared laptop); RapidOCR detection "
         f"resized to longest side {r['config']['det_max_side_px']} px, recognition on the full render; child killed "
         f"above {r['config']['rss_cap_mb']} MB RSS; {_n(r['config']['budget_s'])} s wall budget per candidate x dpi, "
         "pages in seeded random order (a cut run scores the pages it finished; see 'jobs done').", "",
         f"**GO rule.** numeric-token match >= {_n(t['match_pct'])}% at <= {t['max_dpi']} dpi AND <= {_n(t['s_per_page'])} "
         f"s/page AND peak RAM <= {_n(t['peak_mb'])} MB AND installs from pip wheels (Linux server image + Windows).", "",
         "## Verdicts", "", "| candidate | verdict | dpi | numeric match % | s/page | peak MB | reason |", "|---|---|---|---|---|---|---|"]
    for c, e in r["candidates"].items():
        b = e["by_dpi"].get(e["reported_dpi"], {})
        L.append(f"| {c} | **{e['verdict']}** | {e['reported_dpi'] or '-'} | {_n(b.get('match_pct'))} | "
                 f"{_n(b.get('s_per_page'))} | {_n(b.get('peak_mb'))} | {e['reason'] or ''} |")
    L += ["", "## Detail per dpi", "",
          "| candidate | dpi | pages | numeric match % (all / reports / drawings) | chainage match % | word recall % | s/page | peak MB | page errors | jobs done | run status |",
          "|---|---|---|---|---|---|---|---|---|---|---|"]
    for c, e in r["candidates"].items():
        for d, s in e["by_dpi"].items():
            g = s["by_group"]
            L.append(f"| {c} | {d} | {s['pages']} | {_n(s['match_pct'])} / {_n(g['text']['match_pct'])} / "
                     f"{_n(g['drawing']['match_pct'])} | {_n(s['chainage_match_pct'])} | {_n(s['word_recall_pct'])} | "
                     f"{_n(s['s_per_page'])} | {_n(s['peak_mb'])} | {s['page_errors']} | {s['jobs_done']}/{s['jobs_total']} | {s['status']} |")
    L += ["", "## Raster pages (TRAFFIC_REPORT; no text layer, so no accuracy score)", "",
          "| candidate | dpi | pages | mean OCR confidence | numeric tokens found |", "|---|---|---|---|---|"]
    for c, e in r["candidates"].items():
        for d, s in e["by_dpi"].items():
            ra = s["raster"]
            L.append(f"| {c} | {d} | {ra['pages']} | {_n(ra['mean_conf'])} | {ra['numeric_tokens']} |")
    L += ["", "## Versions", ""] + [f"- {k} {v}" for k, v in r["versions"].items()]
    return "\n".join(L) + "\n"


if __name__ == "__main__":
    sys.exit(main())
