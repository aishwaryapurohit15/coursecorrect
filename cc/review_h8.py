"""H8 reviewer session (proposal, Table 3): two people who did not build CourseCorrect each review
two weekly faculty summaries, rate their usefulness out of 5, and are timed. Target: an average
rating of at least 4.0, and an average review time of 15 minutes or less per summary.

    1. python -m cc.review_h8 make --reviewers NAME1 NAME2
         Writes one Excel form per reviewer in review/.
    2. Run the session. Each reviewer opens the Faculty dashboard (Claude mode, dataset processed)
         for Week 5, then Week 7. The session lead times each review and writes the minutes in.
    3. python -m cc.review_h8 score review/h8_form_NAME1.xlsx review/h8_form_NAME2.xlsx
         Writes review/h8_results.json. python -m cc.evaluate --refresh-tutor then puts H8 in the reports.
"""
import argparse
import json
import statistics
import sys
from pathlib import Path

from openpyxl import Workbook, load_workbook
from openpyxl.styles import Alignment, Font, PatternFill
from openpyxl.worksheet.datavalidation import DataValidation

from .config import ROOT

DIR = ROOT / "review"
RESULTS = DIR / "h8_results.json"
WEEKS = [5, 7]
TARGET_RATING, TARGET_MINUTES = 4.0, 15.0
HEADER = ["Week", "Minutes to review (filled in by the session lead)", "Usefulness (1 to 5)",
          "Would this change what you do in the next class? (yes, no or maybe)",
          "What was most useful?", "What was confusing or missing?"]
GUIDE = [
    "H8 reviewer session: how it works",
    "",
    "Imagine you are the instructor. It's Tuesday, and class is on Thursday.",
    "Open CourseCorrect, choose Faculty dashboard, and set Week to the week in the row (Week 5 first, then Week 7).",
    "Review it the way you would before class: the summary card, the escalated topics, the AI suggestions,",
    "the heatmap and the topic detail. Say \"done\" when you would be ready to decide what, if anything, to change.",
    "The session lead times each week from opening the dashboard to \"done\", and writes the minutes in.",
    "",
    "Then rate how useful the summary was for planning your next class:",
    "  5 = very useful: I know exactly what to revisit and why",
    "  4 = useful: clear enough to act on, with minor gaps",
    "  3 = somewhat useful: I'd act on it, but I'd need more information",
    "  2 = slightly useful: hard to tell what to do",
    "  1 = not useful",
    "",
    "Answer the other questions in a few words. Work alone, and don't discuss your ratings with the other reviewer.",
]


def make(reviewers: list[str]) -> list[Path]:
    DIR.mkdir(exist_ok=True)
    out = []
    for name in reviewers:
        wb = Workbook()
        ws = wb.active
        ws.title = "Ratings"
        ws.append(["Reviewer", name])
        ws.append(["Did you help build CourseCorrect? (yes or no)", ""])
        ws.append([])
        ws.append(HEADER)
        for c in ws[4]:
            c.font, c.fill = Font(bold=True, color="FFFFFF"), PatternFill("solid", fgColor="57068C")
            c.alignment = Alignment(wrap_text=True, vertical="center")
        for w in WEEKS:
            ws.append([f"Week {w}", None, None, "", "", ""])
        for col, wd in zip("ABCDEF", (16, 18, 14, 22, 40, 40)):
            ws.column_dimensions[col].width = wd
        ws["A2"].alignment = Alignment(wrap_text=True)
        ws.row_dimensions[4].height = 48
        for row in ws.iter_rows(min_row=5, max_row=4 + len(WEEKS)):
            for c in row:
                c.alignment = Alignment(wrap_text=True, vertical="top")
        rating = DataValidation(type="whole", operator="between", formula1="1", formula2="5",
                                error="Enter a whole number from 1 to 5.", showErrorMessage=True)
        minutes = DataValidation(type="decimal", operator="between", formula1="0", formula2="120",
                                 error="Enter the minutes as a number.", showErrorMessage=True)
        change = DataValidation(type="list", formula1='"yes,no,maybe"', allow_blank=True)
        built = DataValidation(type="list", formula1='"yes,no"', allow_blank=True)
        for dv in (rating, minutes, change, built):
            ws.add_data_validation(dv)
        last = 4 + len(WEEKS)
        rating.add(f"C5:C{last}")
        minutes.add(f"B5:B{last}")
        change.add(f"D5:D{last}")
        built.add("B2")
        g = wb.create_sheet("How it works")
        for line in GUIDE:
            g.append([line])
        g["A1"].font = Font(bold=True, size=14)
        g.column_dimensions["A"].width = 110
        path = DIR / f"h8_form_{name}.xlsx"
        wb.save(path)
        out.append(path)
    return out


def read_form(path: Path) -> dict:
    ws = load_workbook(path, data_only=True)["Ratings"]
    reviewer = str(ws["B1"].value or path.stem)
    built = str(ws["B2"].value or "").strip().lower()
    rows = []
    for row in ws.iter_rows(min_row=5, values_only=True):
        if not row or not row[0]:
            continue
        rows.append({"week": str(row[0]), "minutes": row[1], "rating": row[2], "would_change": row[3],
                     "most_useful": row[4], "confusing": row[5]})
    missing = [r["week"] for r in rows if r["minutes"] in (None, "") or r["rating"] in (None, "")]
    if missing:
        sys.exit(f"{path.name}: missing minutes or rating for {missing}.")
    return {"reviewer": reviewer, "helped_build": built, "reviews": rows}


def score(paths: list[Path]) -> dict:
    forms = [read_form(p) for p in paths]
    ratings = [float(r["rating"]) for f in forms for r in f["reviews"]]
    minutes = [float(r["minutes"]) for f in forms for r in f["reviews"]]
    res = {
        "reviewers": [f["reviewer"] for f in forms],
        "builders_among_reviewers": [f["reviewer"] for f in forms if f["helped_build"] == "yes"],
        "mean_rating": round(statistics.mean(ratings), 2),
        "mean_minutes_per_summary": round(statistics.mean(minutes), 1),
        "summaries_reviewed": len(ratings),
        "forms": forms,
    }
    RESULTS.write_text(json.dumps(res, indent=1, default=str), encoding="utf-8")
    return res


def h8_entry() -> dict | None:
    """H8 for the evaluation report, or None if the session hasn't been scored yet."""
    if not RESULTS.exists():
        return None
    r = json.loads(RESULTS.read_text(encoding="utf-8"))
    met = r["mean_rating"] >= TARGET_RATING and r["mean_minutes_per_summary"] <= TARGET_MINUTES
    enough = len(r["reviewers"]) >= 2
    note = ("Reviewed by " + " and ".join(r["reviewers"]) + ".")
    if r["builders_among_reviewers"]:
        note += " Reviewers who helped build it: " + ", ".join(r["builders_among_reviewers"]) + "."
    return {"metric": "Reviewers rate two summaries and time the review", "threshold": "4.0 of 5; 15 min",
            "value": f"{r['mean_rating']} of 5; {r['mean_minutes_per_summary']} min per summary",
            "status": ("met" if met else "not met") if enough else "insufficient evidence",
            "detail": {k: v for k, v in r.items() if k != "forms"} | {"note": note}}


if __name__ == "__main__":
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    sub = ap.add_subparsers(dest="cmd", required=True)
    m = sub.add_parser("make")
    m.add_argument("--reviewers", nargs=2, default=["reviewer_A", "reviewer_B"])
    s = sub.add_parser("score")
    s.add_argument("forms", nargs="+")
    a = ap.parse_args()
    if a.cmd == "make":
        for p in make(a.reviewers):
            print(f"Wrote {p}")
    else:
        r = score([Path(x) for x in a.forms])
        e = h8_entry()
        print(f"H8: average rating {r['mean_rating']} of 5 (target 4.0), {r['mean_minutes_per_summary']} min per summary "
              f"(target 15 or less): {e['status']}")
        if r["builders_among_reviewers"]:
            print("Note: these reviewers said they helped build it: " + ", ".join(r["builders_among_reviewers"]))
        print(f"Wrote {RESULTS}. Next: python -m cc.evaluate --backend claude --refresh-tutor, then python -m cc.labeling rescore --backend claude")
