"""C33: KMZ centreline vs project limits/length (Schedule B, else Schedule A)."""
from samanvay.chainage import format_ch
from samanvay.rules.chainage import limits
from samanvay.rules.engine import NotVerifiable, finding, passed


def c33_kmz_length(ctx):
    lim = limits(ctx)
    if not lim:
        raise NotVerifiable("missing input: project start/end chainage (Schedule B or Schedule A)")
    start, end, ids, ref_role = lim
    al = {a: ctx.facts("alignment", a, "ALIGNMENT_KMZ")[:1] for a in ("length_m", "start_m", "end_m")}
    if not al["length_m"]:
        raise NotVerifiable("missing input: KMZ alignment (no centreline found)")
    tol = ctx.param("length_tol_m")
    f = al["length_m"][0]
    got, want = ctx.num(f), end - start
    key, ev = "project_limits:ALIGNMENT_KMZ.length", [(ids[0], "A"), (ids[1], "A"), (f["id"], "B")]
    if abs(got - want) > tol:
        where = ""
        if al["start_m"] and al["end_m"]:
            where = f" (centreline Ch. {format_ch(ctx.num(al['start_m'][0]))} - {format_ch(ctx.num(al['end_m'][0]))})"
        yield finding(f"KMZ centreline is {got / 1000:.3f} km long{where}; {ref_role} limits Ch. {format_ch(start)} - "
                      f"{format_ch(end)} give {want / 1000:.3f} km", observed=f"{got / 1000:.3f} km",
                      required=f"{want / 1000:.3f} km ± {tol:g} m", key=key, evidence=ev)
    else:
        yield passed(key=key, evidence=ev)
