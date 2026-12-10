"""Probe harness: `python -m samanvay.agg <probe> --sample DIR [--role R] [--expect 'key>=v' ...]`.

A probe returns a dict of numbers. The harness prints only `key=value` lines and exits 1
if an expectation fails. Strings are rejected except role names and file IDs F01–F15.
Probes live here (selftest, spotcheck) and in samanvay/probes/*.py (PROBES dict).
"""
import argparse, csv, importlib, operator, pkgutil, re, sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
ROLES = {"SCHEDULE_A", "SCHEDULE_B", "SCHEDULE_C", "SCHEDULE_D", "TCS_SCHEDULE", "TCS_DRAWINGS",
         "PLAN_PROFILE", "ROAD_FURNITURE", "GAD", "MAIN_REPORT", "PAVEMENT_REPORT", "TRAFFIC_REPORT",
         "COST_ESTIMATE", "CURVE_REPORT", "PATSC_PPT", "ALIGNMENT_KMZ", "UNKNOWN"}
_OPS = {">=": operator.ge, "<=": operator.le, "==": operator.eq, "!=": operator.ne, ">": operator.gt, "<": operator.lt}
_EXPECT = re.compile(r"^\s*([A-Za-z0-9_]+)\s*(>=|<=|==|!=|>|<)\s*(-?[0-9.]+|true|false)\s*$")
PROBES = {}


def probe(name):
    def deco(fn):
        PROBES[name] = fn
        return fn
    return deco


def sample_files(sample):
    """Canonical order (Python code-point sort), same as research/spikes/file_index.md."""
    return [p for p in sorted(Path(sample).rglob("*")) if p.is_file()]


def check_value(k, v):
    if isinstance(v, bool) or isinstance(v, (int, float)):
        return v
    if isinstance(v, str) and (v in ROLES or re.fullmatch(r"F(0[1-9]|1[0-5])", v)):
        return v
    raise ValueError(f"probe value for {k!r} is not a number/role/file id")


def fmt(v):
    if isinstance(v, bool):
        return "true" if v else "false"
    if isinstance(v, float):
        return f"{v:.4g}" if abs(v) < 1e6 else f"{v:.0f}"
    return str(v)


def parse_expect(s):
    m = _EXPECT.match(s)
    if not m:
        raise ValueError(f"bad --expect {s!r}")
    k, op, v = m.groups()
    v = {"true": True, "false": False}.get(v, None) if v in ("true", "false") else float(v)
    return k, op, v


def evaluate(result, expects):
    failed = []
    for e in expects:
        k, op, v = parse_expect(e)
        if k not in result or not _OPS[op](result[k], v):
            failed.append(f"{k}{op}{fmt(v) if not isinstance(v, float) or not v.is_integer() else int(v)} (got {fmt(result.get(k, 'missing')) if k in result else 'missing'})")
    return failed


def load_probes():
    from samanvay import probes as pkg
    for m in pkgutil.iter_modules(pkg.__path__):
        mod = importlib.import_module(f"samanvay.probes.{m.name}")
        PROBES.update(getattr(mod, "PROBES", {}))


@probe("selftest")
def _selftest(ns):
    files = sample_files(ns.sample)
    return {"files": len(files), "bytes": sum(p.stat().st_size for p in files)}


@probe("spotcheck")
def _spotcheck(ns):
    path = Path(ns.labels or ROOT / "private" / "labels" / "spotchecks.csv")
    ok = total = 0
    if path.exists():
        with open(path, newline="", encoding="utf-8") as f:
            for row in csv.DictReader(f):
                if ns.task and row.get("task") != ns.task:
                    continue
                total += 1
                ok += row.get("ok", "").strip().lower() in ("1", "ok", "yes", "true", "y")
    return {"ok": ok, "total": total, "ok_pct": round(100.0 * ok / total, 2) if total else 0.0}


def build_parser():
    ap = argparse.ArgumentParser(prog="samanvay.agg")
    ap.add_argument("probe")
    ap.add_argument("--sample", default=str(ROOT.parent / "sample"))
    ap.add_argument("--role")
    ap.add_argument("--task")
    ap.add_argument("--labels")
    ap.add_argument("--db")
    ap.add_argument("--out")
    ap.add_argument("--pdf")
    ap.add_argument("--project")
    ap.add_argument("--expect", action="append", default=[])
    return ap


def main(argv=None):
    ns, extra = build_parser().parse_known_args(argv)
    ns.extra = extra
    load_probes()
    if ns.probe not in PROBES:
        print(f"error=unknown_probe", file=sys.stderr)
        print("known=" + ",".join(sorted(PROBES)), file=sys.stderr)
        return 2
    result = PROBES[ns.probe](ns)
    for k, v in result.items():
        print(f"{k}={fmt(check_value(k, v))}")
    failed = evaluate(result, ns.expect)
    for f in failed:
        print(f"EXPECT FAILED: {f}", file=sys.stderr)
    return 1 if failed else 0


if __name__ == "__main__":
    sys.exit(main())
