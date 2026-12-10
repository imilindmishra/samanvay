"""Score the mutation suite (T-35, research/eval_design.md §5): run the pipeline per mutant, numbers only.

mutation_score.py --manifest DIR/manifest.json --out metrics.json [--tol-m 100] [--no-cache]
Incremental: the baseline is one full run of the source folder (manifest base_db, else built here once with
cli.run, 1 worker). For every source file that was mutated, a CONTROL is the baseline with that document
re-extracted from the original file (cli._process in a child process) and all rules re-run; each mutant is the
baseline with that document re-extracted from the mutant instead. Control and mutant differ only by the mutation,
so stale baseline facts of other documents cancel out.
Compared by finding identity (samanvay.revision.identity: rule + outcome key, no chainage):
  detected      a FINDING new in the mutant (or with a changed message) of an expected family AT the mutated
                location: chainage within --tol-m of a mutated chainage, or evidence in the mutated document on the
                mutated page / sheet row (the whole document when the mutation has no finer location, M10);
  side effects  FINDINGs new in the mutant that are not at the mutated location (any family);
  resolved      control FINDINGs gone in the mutant.
Per type: detection rate with a Wilson 95 % CI (eval/score.py). Per-mutant results are cached by mutant sha256 +
code/ruleset/baseline fingerprint, so a re-run only scores what changed.
"""
import argparse, hashlib, json, re, shutil, sys, tempfile
from collections import defaultdict
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from eval.mutate import process  # noqa: E402
from eval.score import wilson  # noqa: E402
from samanvay import cli, db, revision  # noqa: E402
from samanvay.rules.engine import run_rules  # noqa: E402


def code_sha(base_db):
    h = hashlib.sha256()
    for p in sorted([*(ROOT / "samanvay").rglob("*.py"), *(ROOT / "samanvay").rglob("*.toml"),
                     *(ROOT / "rules").glob("*.*")]):
        h.update(p.read_bytes())
    st = Path(base_db).stat()
    h.update(f"{Path(base_db).resolve()}|{st.st_size}|{st.st_mtime_ns}".encode())
    return h.hexdigest()


def run_with(base_db, rel, path, work):
    """Baseline with document `rel` re-extracted from `path` and every rule re-run -> {identity: finding}."""
    dst = Path(work) / "run.db"
    shutil.copyfile(base_db, dst)
    c = db.connect(str(dst))
    run, doc = c.execute("SELECT run_id, id FROM document WHERE rel_path=? ORDER BY run_id DESC LIMIT 1", (rel,)).fetchone()
    fids = [r[0] for r in c.execute("SELECT id FROM finding WHERE run_id=?", (run,))]
    c.executemany("DELETE FROM evidence WHERE finding_id=?", [(i,) for i in fids])
    c.execute("DELETE FROM finding WHERE run_id=?", (run,))
    c.execute("DELETE FROM fact WHERE extract_id IN (SELECT id FROM extract WHERE doc_id=?)", (doc,))
    for t in ("extract", "page"):
        c.execute(f"DELETE FROM {t} WHERE doc_id=?", (doc,))
    c.execute("DELETE FROM document WHERE id=?", (doc,))
    d, pages, ex, fa, _, cells = process(path)
    new_doc = cli._store(c, run, rel, d, pages, ex, fa, cells)
    run_rules(c, run)
    out = {}
    for f in c.execute("SELECT f.id, f.rule_id, r.family, f.message, f.fingerprint, f.key_chainage_m FROM finding f"
                       " JOIN rule r ON r.id=f.rule_id WHERE f.run_id=? AND f.status='FINDING' ORDER BY f.id", (run,)):
        locs = [{"doc": e[0] == new_doc, "page": e[1], "sheet": e[2], "cell": e[3], "ch": e[4]} for e in c.execute(
            "SELECT x.doc_id, x.page, x.sheet, x.cell, fa.key_chainage_m FROM evidence ev JOIN fact fa ON fa.id=ev.fact_id"
            " JOIN extract x ON x.id=fa.extract_id WHERE ev.finding_id=?", (f["id"],))]
        out[revision.identity(f["fingerprint"])] = {"family": f["family"], "message": f["message"],
                                                    "ch": f["key_chainage_m"], "locs": locs}
    c.close()
    dst.unlink()
    return out


def at_location(f, loc, tol_m):
    chs = [x for x in loc.get("chainages") or [] if x is not None]
    if any(abs(a - b) <= tol_m for a in [f["ch"]] + [l["ch"] for l in f["locs"]] if a is not None for b in chs):
        return True
    for l in f["locs"]:
        if not l["doc"] or (loc.get("page") is not None and l["page"] != loc["page"]):
            continue
        if loc.get("sheet") is None or (l["sheet"] == loc["sheet"] and l["cell"]
                                        and int(re.sub(r"\D", "", l["cell"]) or 0) in loc["rows"]):
            return True
    return False


def compare(ctl, mut, mu, tol_m):
    new = {i: f for i, f in mut.items() if i not in ctl}
    changed = {i: f for i, f in mut.items() if i in ctl and f["message"] != ctl[i]["message"]}
    hits = [i for i, f in {**new, **changed}.items() if f["family"] in mu["expect"] and at_location(f, mu["loc"], tol_m)]
    side = [i for i, f in new.items() if not at_location(f, mu["loc"], tol_m)]
    return {"id": mu["id"], "type": mu["type"], "detected": int(bool(hits)), "hit_families": sorted({mut[i]["family"] for i in hits}),
            "new": len(new), "changed": len(changed), "side_effects": len(side),
            "resolved": sum(i not in mut for i in ctl)}


def score(manifest_path, out, tol_m=100, cache=True, say=print):
    m = json.loads(Path(manifest_path).read_text())
    src = Path(m["src"])
    work = Path(tempfile.mkdtemp(prefix="mutscore_", dir=Path(out).resolve().parent))
    cache_path = Path(manifest_path).with_name("score_cache.json")
    try:
        base = m.get("base_db")
        if not base:
            say("building baseline run (1 worker)")
            base = cli.run(src, work / "base.db", work / "base_out", workers=1)["db"]
        key = code_sha(base)
        memo = json.loads(cache_path.read_text()) if cache and cache_path.exists() else {}
        results, groups = [], defaultdict(list)
        for mu in m["mutants"]:
            groups[mu["src_rel"]].append(mu)
        for rel, mus in groups.items():
            ctl = None
            for mu in mus:
                k = f"{mu['sha256']}|{key}|{tol_m}"
                if k not in memo:
                    if ctl is None:
                        ctl = run_with(base, rel, src / rel, work)
                    try:
                        memo[k] = compare(ctl, run_with(base, rel, mu["path"], work), mu, tol_m)
                    except Exception as e:  # extractor crash on the mutant: counted as not detected
                        memo[k] = {"id": mu["id"], "type": mu["type"], "detected": 0, "hit_families": [], "new": 0,
                                   "changed": 0, "side_effects": 0, "resolved": 0, "error": type(e).__name__}
                    if cache:
                        cache_path.write_text(json.dumps(memo))
                results.append(memo[k])
                say(f"{mu['id']} detected={memo[k]['detected']} side_effects={memo[k]['side_effects']}")
    finally:
        shutil.rmtree(work, ignore_errors=True)
    per = {}
    for t in m["types"]:
        rs = [r for r in results if r["type"] == t]
        x, n = sum(r["detected"] for r in rs), len(rs)
        lo, hi = wilson(x, n)
        per[t] = {"n": n, "detected": x, "rate": x / n if n else None, "ci_low": lo, "ci_high": hi,
                  "side_effects": sum(r["side_effects"] for r in rs),
                  "mutants_with_side_effects": sum(r["side_effects"] > 0 for r in rs),
                  "resolved": sum(r["resolved"] for r in rs), "skipped_candidates": m["skipped_candidates"].get(t)}
    x, n = sum(r["detected"] for r in results), len(results)
    lo, hi = wilson(x, n)
    metrics = {"label": "source-level mutation suite (synthetic errors in copies of the source files)",
               "seed": m["seed"], "k": m["k"], "tol_m": tol_m,
               "overall": {"n": n, "detected": x, "rate": x / n if n else None, "ci_low": lo, "ci_high": hi,
                           "side_effects": sum(r["side_effects"] for r in results)},
               "per_type": per, "mutants": results}
    Path(out).write_text(json.dumps(metrics, indent=1))
    return metrics


def _f(v):
    return "-" if v is None else f"{v:.3f}"


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    ap.add_argument("--manifest", required=True)
    ap.add_argument("--out", required=True)
    ap.add_argument("--tol-m", type=float, default=100)
    ap.add_argument("--no-cache", action="store_true")
    a = ap.parse_args(argv)
    m = score(a.manifest, a.out, a.tol_m, not a.no_cache, say=lambda *x: None)
    for t, r in m["per_type"].items():
        print(f"{t} n={r['n']} detected={r['detected']} rate={_f(r['rate'])} ci95=[{_f(r['ci_low'])},{_f(r['ci_high'])}]"
              f" side_effects={r['side_effects']} mutants_with_side_effects={r['mutants_with_side_effects']}")
    o = m["overall"]
    print(f"overall n={o['n']} detected={o['detected']} rate={_f(o['rate'])} ci95=[{_f(o['ci_low'])},{_f(o['ci_high'])}]"
          f" side_effects={o['side_effects']}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
