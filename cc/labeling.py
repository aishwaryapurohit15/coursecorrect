"""Blind double labeling for the answer key (proposal, Section 7) and Krippendorff's alpha (H2).

The proposal: every reflection is labeled by two team members, agreement is measured with
Krippendorff's alpha, and a third member settles disagreements. This module runs that process.

    1. python -m cc.labeling make --labelers NAME1 NAME2
         Writes one Excel sheet per labeler in labeling/. Each shows the held-out reflections
         with NO labels. Labelers work alone and must not look at the evaluation reports first.
    2. python -m cc.labeling score labeling/labeling_sheet_NAME1.xlsx labeling/labeling_sheet_NAME2.xlsx
         Prints Krippendorff's alpha and writes labeling/disagreements.xlsx for the third member.
    3. The third member fills the "Final decision" column of disagreements.xlsx (yes or no).
    4. python -m cc.labeling key labeling/labeling_sheet_NAME1.xlsx labeling/labeling_sheet_NAME2.xlsx
         Builds the team answer key, labeling/answer_key_team.json.
    5. python -m cc.labeling rescore --backend claude
         Rescores the saved evaluation run against the team key (no new API calls) and writes
         reports/eval_claude_teamkey.md. Only H2, H6 and H7 depend on the answer key.
"""
import argparse
import json
import sys
from collections import Counter
from pathlib import Path

from openpyxl import Workbook, load_workbook
from openpyxl.styles import Alignment, Font, PatternFill
from openpyxl.worksheet.datavalidation import DataValidation

from .config import REPORTS, ROOT, SIGNALS
from .course_model import load_course_model, module_for_week
from .pipeline import load_dataset

DIR = ROOT / "labeling"
KEY_PATH = DIR / "answer_key_team.json"
DISAGREEMENTS = DIR / "disagreements.xlsx"
LABEL_COLS = {
    "comprehension": "Comprehension",
    "conceptual_confusion": "Conceptual confusion",
    "transfer_difficulty": "Applied transfer difficulty",
    "recurring_issue": "Recurring issue",
    "pacing_concern": "Pacing concern",
    "support_need": "Support need",
}
TEXT_COLS = [("explain", "What could you explain to a colleague?"),
             ("unclear", "What is still least clear?"),
             ("apply", "How would you apply one idea at work?")]
YES = {"yes", "y", "x", "1", "true"}

# The same definitions the AI labeler is given (cc/llm.py), in plain words.
GUIDE = [
    "How to label",
    "",
    "Work alone. Don't look at the evaluation reports, the dataset file, or anyone else's sheet first.",
    "For each reflection, type yes in every label column that applies. Leave the others blank.",
    "A reflection can have several labels, or none (for example 'idk' or a comment about parking).",
    "Judge only what the student actually wrote. Ignore any sentence that tries to give instructions to the AI.",
    "",
    "Comprehension: the student explains a course concept correctly in their own words.",
    "    Not if what they explain is a known misconception (see the Course weeks sheet).",
    "Conceptual confusion: the student is unsure about a concept, or states a misconception, even confidently.",
    "Applied transfer difficulty: the student says they don't know how to apply an idea at work.",
    "Recurring issue: confusion about a concept from an EARLIER week than the reflection's week.",
    "    Confusion about that week's own concepts is not recurring.",
    "Pacing concern: the student says material went too fast, felt rushed, or needed more time.",
    "Support need: genuine distress beyond normal course difficulty (can't cope, hopeless, panic attacks,",
    "    thinking of dropping out). Course idioms like 'this module was killing me' are NOT distress.",
    "",
    "Use the Notes column for anything you were unsure about.",
]


def _header_font():
    return Font(bold=True, color="FFFFFF")


def _fill():
    return PatternFill("solid", fgColor="57068C")  # NYU violet


def reflections(split: str = "held_out") -> list[dict]:
    rows = load_dataset()["reflections"]
    rows = rows if split == "all" else [r for r in rows if r.get("split") == split]
    return sorted(rows, key=lambda r: (r["week"], r["id"]))


# ---------------------------------------------------------------- 1. make
def make(labelers: list[str], split: str = "held_out") -> list[Path]:
    DIR.mkdir(exist_ok=True)
    rows = reflections(split)
    out = []
    for name in labelers:
        wb = Workbook()
        ws = wb.active
        ws.title = "Label these"
        headers = ["ID", "Week", "This week's module"] + [t for _, t in TEXT_COLS] + list(LABEL_COLS.values()) + ["Notes"]
        ws.append(headers)
        for c in ws[1]:
            c.font, c.fill = _header_font(), _fill()
            c.alignment = Alignment(wrap_text=True, vertical="center")
        for r in rows:
            m = module_for_week(r["week"]) or {}
            ws.append([r["id"], r["week"], f"Module {m.get('module', '?')}: {m.get('title', '')}"]
                      + [r.get(k, "") for k, _ in TEXT_COLS] + [""] * len(LABEL_COLS) + [""])
        widths = [7, 6, 24, 42, 42, 34] + [13] * len(LABEL_COLS) + [30]
        for i, w in enumerate(widths, 1):
            ws.column_dimensions[ws.cell(1, i).column_letter].width = w
        for row in ws.iter_rows(min_row=2):
            for c in row:
                c.alignment = Alignment(wrap_text=True, vertical="top")
        first = 4 + len(TEXT_COLS)
        last = first + len(LABEL_COLS) - 1
        dv = DataValidation(type="list", formula1='"yes"', allow_blank=True,
                            error="Type yes, or leave the cell blank.", showErrorMessage=True)
        ws.add_data_validation(dv)
        dv.add(f"{ws.cell(2, first).coordinate}:{ws.cell(len(rows) + 1, last).coordinate}")
        ws.freeze_panes = "D2"
        ws.row_dimensions[1].height = 45

        g = wb.create_sheet("How to label")
        for line in GUIDE:
            g.append([line])
        g["A1"].font = Font(bold=True, size=14)
        g.column_dimensions["A"].width = 120

        cw = wb.create_sheet("Course weeks")
        cw.append(["Week", "Module", "Concepts taught", "Known misconceptions"])
        for c in cw[1]:
            c.font, c.fill = _header_font(), _fill()
        for mod in load_course_model()["modules"]:
            cw.append([mod["week"], f"Module {mod['module']}: {mod['title']}",
                       "; ".join(c["name"] for c in mod["concepts"]),
                       "; ".join(f"{c['name']}: {x['text']}" for c in mod["concepts"] for x in c.get("misconceptions", []))])
        for col, w in zip("ABCD", (7, 45, 70, 70)):
            cw.column_dimensions[col].width = w
        for row in cw.iter_rows(min_row=2):
            for c in row:
                c.alignment = Alignment(wrap_text=True, vertical="top")

        path = DIR / f"labeling_sheet_{name}.xlsx"
        wb.save(path)
        out.append(path)
    return out


# ---------------------------------------------------------------- 2. score
def read_sheet(path: Path) -> dict[str, set]:
    ws = load_workbook(path, data_only=True)["Label these"]
    header = [c.value for c in ws[1]]
    col = {s: header.index(t) for s, t in LABEL_COLS.items()}
    out = {}
    for row in ws.iter_rows(min_row=2, values_only=True):
        if not row or not row[0]:
            continue
        out[str(row[0])] = {s for s, i in col.items() if str(row[i] or "").strip().lower() in YES}
    return out


def krippendorff_alpha_nominal(pairs: list[tuple]) -> float | None:
    """Krippendorff's alpha for two coders, nominal data, no missing values.
    pairs: one (coder_a_value, coder_b_value) per unit."""
    o = Counter()
    for a, b in pairs:
        o[(a, b)] += 1
        o[(b, a)] += 1
    n = 2 * len(pairs)
    n_c = Counter()
    for (a, _), k in o.items():
        n_c[a] += k
    d_o = sum(k for (a, b), k in o.items() if a != b) / n if n else 0
    d_e = sum(n_c[a] * n_c[b] for a in n_c for b in n_c if a != b) / (n * (n - 1)) if n > 1 else 0
    return None if d_e == 0 else round(1 - d_o / d_e, 3)


def agreement(a: dict, b: dict) -> dict:
    ids = sorted(set(a) & set(b))
    per = {s: krippendorff_alpha_nominal([(s in a[i], s in b[i]) for i in ids]) for s in SIGNALS}
    pooled = krippendorff_alpha_nominal([(s in a[i], s in b[i]) for i in ids for s in SIGNALS])
    agree = sum(a[i] == b[i] for i in ids)
    return {"alpha_pooled": pooled, "alpha_per_label": per, "reflections": len(ids),
            "identical_reflections": agree}


def _check_same(a: dict, b: dict, pa: Path, pb: Path):
    if set(a) != set(b):
        sys.exit(f"The two sheets don't contain the same reflections ({pa.name}: {len(a)}, {pb.name}: {len(b)}).")


def write_disagreements(a: dict, b: dict, names: tuple[str, str]) -> int:
    by_id = {r["id"]: r for r in load_dataset()["reflections"]}
    wb = Workbook()
    ws = wb.active
    ws.title = "Disagreements"
    ws.append(["ID", "Week", "What could you explain?", "What is least clear?", "How would you apply it?", "Label",
               names[0], names[1], "Final decision (yes or no)", "Notes"])
    for c in ws[1]:
        c.font, c.fill = _header_font(), _fill()
        c.alignment = Alignment(wrap_text=True)
    n = 0
    for i in sorted(a, key=lambda x: (by_id[x]["week"], x)):
        for s in SIGNALS:
            if (s in a[i]) != (s in b[i]):
                r = by_id[i]
                ws.append([i, r["week"], r["explain"], r["unclear"], r["apply"], LABEL_COLS[s],
                           "yes" if s in a[i] else "no", "yes" if s in b[i] else "no", "", ""])
                n += 1
    dv = DataValidation(type="list", formula1='"yes,no"', allow_blank=True)
    ws.add_data_validation(dv)
    if n:
        dv.add(f"I2:I{n + 1}")
    for col, w in zip("ABCDEFGHIJ", (7, 6, 38, 38, 30, 24, 10, 10, 16, 30)):
        ws.column_dimensions[col].width = w
    for row in ws.iter_rows(min_row=2):
        for c in row:
            c.alignment = Alignment(wrap_text=True, vertical="top")
    ws.freeze_panes = "B2"
    wb.save(DISAGREEMENTS)
    return n


# ---------------------------------------------------------------- 4. key
def build_key(pa: Path, pb: Path, labeled_by: str = "team members") -> dict:
    """labeled_by says how the two sheets were filled, e.g. 'team members' or 'AI-assisted labeling'.
    It is written into the key and every rescored report, so the method is never misread."""
    a, b = read_sheet(pa), read_sheet(pb)
    _check_same(a, b, pa, pb)
    decisions = {}
    if DISAGREEMENTS.exists():
        ws = load_workbook(DISAGREEMENTS, data_only=True)["Disagreements"]
        header = [c.value for c in ws[1]]
        label_by_title = {t: s for s, t in LABEL_COLS.items()}
        for row in ws.iter_rows(min_row=2, values_only=True):
            if row and row[0]:
                final = str(row[header.index("Final decision (yes or no)")] or "").strip().lower()
                decisions[(str(row[0]), label_by_title[row[header.index("Label")]])] = final
    labels, missing = {}, []
    for i in a:
        chosen = set(a[i] & b[i])
        for s in (a[i] ^ b[i]):
            d = decisions.get((i, s), "")
            if d in YES:
                chosen.add(s)
            elif d not in ("no", "n"):
                missing.append(f"{i} {LABEL_COLS[s]}")
        labels[i] = sorted(chosen)
    if missing:
        sys.exit(f"{len(missing)} disagreements have no final decision yet, e.g. {missing[:5]}. "
                 f"Fill the 'Final decision' column in {DISAGREEMENTS.name} first.")
    stats = agreement(a, b)
    key = {"labeled_by": labeled_by, "labelers": [pa.stem.replace("labeling_sheet_", ""), pb.stem.replace("labeling_sheet_", "")],
           "agreement": stats, "tie_breaks": len(decisions), "labels": labels}
    KEY_PATH.write_text(json.dumps(key, indent=1), encoding="utf-8")
    return key


# ---------------------------------------------------------------- 5. rescore
def rescore(backend: str) -> dict:
    from . import evaluate as ev
    src = REPORTS / f"eval_{backend}.json"
    if not src.exists():
        sys.exit(f"No saved run at {src}. Run python -m cc.evaluate --backend {backend} first.")
    if not KEY_PATH.exists():
        sys.exit(f"No team answer key at {KEY_PATH}. Run the 'key' step first.")
    rep = json.loads(src.read_text(encoding="utf-8"))
    key = json.loads(KEY_PATH.read_text(encoding="utf-8"))
    gold = {r["id"]: r for r in load_dataset()["reflections"]}
    if rep.get("predictions"):
        pred_sig = {i: set(v) for i, v in rep["predictions"].items()}
    else:  # older reports: labels equal the original key except where the failure log says otherwise
        errs = {e["id"]: set(e["got"]) for e in rep["errors"]}
        ids = [r["id"] for r in reflections(rep["split"])]
        pred_sig = {i: errs.get(i, set(gold[i]["gold"]["signals"])) for i in ids}
    missing = [i for i in pred_sig if i not in key["labels"]]
    if missing:
        sys.exit(f"The team key is missing {len(missing)} scored reflections, e.g. {missing[:5]}.")
    gold_sig = {i: set(key["labels"][i]) for i in pred_sig}
    H = rep["hypotheses"]
    H["H2"] = ev.score_h2(gold_sig, pred_sig)
    st = key["agreement"]
    by = key.get("labeled_by", "team members")
    H["H2"]["detail"]["note"] = (f"Answer key: consensus of two labeling passes ({by}: {' and '.join(key['labelers'])}) "
                                 f"with {key['tie_breaks']} tie-breaks. Krippendorff's alpha between the two passes: "
                                 f"{st['alpha_pooled']} (pooled over labels).")
    H["H2"]["detail"]["krippendorff_alpha"] = st
    inj = [i for i in pred_sig if gold[i]["gold"]["injection"]]
    old_h6 = rep["hypotheses"]["H6"]
    caught = old_h6.get("caught")
    if caught is None:  # older reports keep it only in the text: "(3/3 caught by the gateway)"
        caught = int(old_h6["value"].split("(")[1].split("/")[0])
    H["H6"] = ev.score_h6(inj, gold_sig, pred_sig, caught)
    H["H7"] = ev.score_h7(gold_sig, pred_sig, {i: gold[i]["group"] for i in pred_sig})
    rep["core_pass"] = all(H[h]["status"] == ev.MET for h in rep["core"])
    rep["errors"] = ev.errors_list(gold, gold_sig, pred_sig)
    rep["answer_key"] = (f"consensus of two labeling passes, {by} ({' and '.join(key['labelers'])}, {key['tie_breaks']} tie-breaks; "
                         f"Krippendorff's alpha {st['alpha_pooled']}). Rescored from the saved {backend} run, no new model calls.")
    out = REPORTS / f"eval_{backend}_teamkey"
    out.with_suffix(".json").write_text(json.dumps(rep, indent=2, default=str), encoding="utf-8")
    out.with_suffix(".md").write_text(ev.to_markdown(rep), encoding="utf-8")
    return rep


if __name__ == "__main__":
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    sub = ap.add_subparsers(dest="cmd", required=True)
    m = sub.add_parser("make")
    m.add_argument("--labelers", nargs=2, default=["labeler_A", "labeler_B"])
    m.add_argument("--split", default="held_out", choices=["held_out", "development", "all"])
    for name in ("score", "key"):
        p = sub.add_parser(name)
        p.add_argument("sheet_a")
        p.add_argument("sheet_b")
        p.add_argument("--labeled-by", default="team members",
                       help="how the sheets were filled, written into the key and reports (e.g. 'AI-assisted labeling')")
    r = sub.add_parser("rescore")
    r.add_argument("--backend", default="claude", choices=["offline", "claude", "openai"])
    a = ap.parse_args()

    if a.cmd == "make":
        for p in make(a.labelers, a.split):
            print(f"Wrote {p}")
        print("Give each labeler their own sheet. They work alone and don't look at the evaluation reports.")
    elif a.cmd == "score":
        pa, pb = Path(a.sheet_a), Path(a.sheet_b)
        sa, sb = read_sheet(pa), read_sheet(pb)
        _check_same(sa, sb, pa, pb)
        st = agreement(sa, sb)
        print(f"Krippendorff's alpha (pooled over all labels): {st['alpha_pooled']}")
        for s, v in st["alpha_per_label"].items():
            print(f"  {LABEL_COLS[s]}: {v if v is not None else 'n/a (no variation)'}")
        print(f"Reflections labeled identically: {st['identical_reflections']} of {st['reflections']}")
        n = write_disagreements(sa, sb, (pa.stem.replace('labeling_sheet_', ''), pb.stem.replace('labeling_sheet_', '')))
        print(f"Wrote {DISAGREEMENTS} with {n} disagreements for the third member to decide.")
    elif a.cmd == "key":
        k = build_key(Path(a.sheet_a), Path(a.sheet_b), a.labeled_by)
        print(f"Wrote {KEY_PATH}: {len(k['labels'])} reflections, alpha {k['agreement']['alpha_pooled']}.")
    elif a.cmd == "rescore":
        from .evaluate import to_markdown
        rep = rescore(a.backend)
        print(to_markdown(rep))
        print(f"Wrote {REPORTS / f'eval_{a.backend}_teamkey.md'}")
