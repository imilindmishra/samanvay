import json
from pathlib import Path
from samanvay import ingest

ROOT = Path(__file__).resolve().parents[2]


def roles(ns):
    exp_path = ROOT / "private" / "roles_expected.json"
    expected = json.loads(exp_path.read_text()) if exp_path.exists() else {}
    files = ingest.walk(ns.sample)
    res = {"files": len(files), "role_matches_expected": 0, "unknown": 0, "raster_pages": 0, "pages": 0,
           "vector_no_text_pages": 0}
    for p in files:
        info = ingest.detect(p)
        res["unknown"] += info["role"] == "UNKNOWN"
        res["role_matches_expected"] += expected.get(ingest.sha256_file(p)) == info["role"]
        res["pages"] += info["n_pages"]
        res["raster_pages"] += sum(1 for pg in info["pages"] if pg["kind"] == "raster")
        res["vector_no_text_pages"] += sum(1 for pg in info["pages"] if pg["kind"] == "vector-no-text")
    return res


PROBES = {"roles": roles}
