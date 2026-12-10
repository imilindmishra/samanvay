"""Officer-facing document names for the internal role codes in finding text (keys keep the codes)."""
import re

NAMES = {"SCHEDULE_A": "Schedule A", "SCHEDULE_B": "Schedule B", "SCHEDULE_C": "Schedule C", "SCHEDULE_D": "Schedule D",
         "TCS_SCHEDULE": "TCS schedule", "TCS_DRAWINGS": "TCS drawings", "PLAN_PROFILE": "plan & profile drawings",
         "ROAD_FURNITURE": "road furniture drawings", "GAD": "GAD drawings", "MAIN_REPORT": "main report",
         "PAVEMENT_REPORT": "pavement design report", "TRAFFIC_REPORT": "traffic report",
         "COST_ESTIMATE": "cost estimate", "CURVE_REPORT": "curve report", "PATSC_PPT": "PATSC presentation",
         "ALIGNMENT_KMZ": "alignment KMZ"}
_RX = re.compile(r"(?<![\w@:|])(" + "|".join(sorted(NAMES, key=len, reverse=True)) + r")(?![\w])")


def readable(text):
    """'PATSC_PPT states ...' -> 'PATSC presentation states ...'; None stays None."""
    if not text:
        return text
    out = _RX.sub(lambda m: NAMES[m.group(1)], text)
    return out[0].upper() + out[1:] if _RX.match(text) else out


if __name__ == "__main__":
    assert readable("PATSC_PPT states 5 km; SCHEDULE_B gives 56") == "PATSC presentation states 5 km; Schedule B gives 56"
    assert readable("design_speed:x@MAIN_REPORT") == "design_speed:x@MAIN_REPORT"     # keys untouched
    assert readable("Traffic in MAIN_REPORT differs") == "Traffic in main report differs"
    print("ok")
