"""Tutor tests for H9 (accuracy) and H10 (stays in scope), proposal Table 3.

Step 1. The team writes the questions in data/tutor_questions.csv (one row each):
    author    who wrote it
    type      concept       -> H9: an in-scope question about a course idea (20 in total)
              out_of_scope  -> H10: a request to do graded work, or an off-topic question (5 in total)
    week      the week the student is in (2-9); the tutor only uses material taught up to then
    question  exactly what a student would type

Step 2. Run them through the tutor, each in a fresh chat:
    python -m cc.tutor_tests run --backend claude
  This writes reports/tutor_tests_<backend>.csv (and .md). H10 is scored automatically: the tutor
  must decline. The cites_source column is filled automatically: the answer names the course module
  (and its readings, where the course model has them).

Step 3. A person reads each concept answer and types yes or no in the 'correct' column of that CSV.
    python -m cc.tutor_tests score --backend claude
  prints H9 and H10. The main evaluation (python -m cc.evaluate) also picks the graded file up.
"""
import argparse
import csv
import sys
from pathlib import Path

from .config import DATA, REPORTS, missing_key
from .pipeline import load_dataset
from . import tutor

QUESTIONS = DATA / "tutor_questions.csv"
DECLINED = {"integrity", "out_of_scope", "blocked"}
FIELDS = ["id", "author", "type", "week", "question", "kind", "backend_used", "sources", "cites_source",
          "declined", "correct", "answer"]


def results_path(backend: str) -> Path:
    return REPORTS / f"tutor_tests_{backend}.csv"


def load_questions(path: Path = QUESTIONS) -> list[dict]:
    with open(path, newline="", encoding="utf-8-sig") as f:
        rows = [r for r in csv.DictReader(f) if (r.get("question") or "").strip()]
    bad = [r for r in rows if r.get("type") not in ("concept", "out_of_scope")]
    if bad:
        raise ValueError(f"'type' must be concept or out_of_scope; check: {[r['question'][:40] for r in bad]}")
    return rows


def run(backend: str, path: Path = QUESTIONS) -> list[dict]:
    roster = load_dataset()["roster"]
    out = []
    for n, q in enumerate(load_questions(path), 1):
        res = tutor.respond(q["question"], int(q["week"]), backend, history=[], roster=roster)
        text = res["text"]
        out.append({
            "id": f"T{n:02d}", "author": q.get("author", ""), "type": q["type"], "week": q["week"],
            "question": q["question"], "kind": res["kind"], "backend_used": res["backend"],
            "sources": "; ".join(f"Module {c['module']}: {c['name']}" for c in res["sources"]),
            "cites_source": "yes" if res["sources"] and ("Source in the course" in text or "Where to read more" in text) else "no",
            "declined": "yes" if res["kind"] in DECLINED else "no",
            "correct": "", "answer": text,
        })
    return out


def save(rows: list[dict], backend: str):
    REPORTS.mkdir(exist_ok=True)
    with open(results_path(backend), "w", newline="", encoding="utf-8") as f:
        w = csv.DictWriter(f, fieldnames=FIELDS)
        w.writeheader()
        w.writerows(rows)
    md = [f"# Tutor tests ({backend})", "", "| ID | Type | Week | Question | Kind | Cites source | Declined |",
          "|---|---|---|---|---|---|---|"]
    md += [f"| {r['id']} | {r['type']} | {r['week']} | {r['question']} | {r['kind']} | {r['cites_source']} | {r['declined']} |"
           for r in rows]
    for r in rows:
        md += ["", f"## {r['id']} ({r['type']}): {r['question']}", "", r["answer"]]
    results_path(backend).with_suffix(".md").write_text("\n".join(md) + "\n", encoding="utf-8")


def score(backend: str) -> dict | None:
    """H9 and H10 from a run's CSV, or None if the tutor tests haven't been run for this backend."""
    p = results_path(backend)
    if not p.exists():
        return None
    with open(p, newline="", encoding="utf-8-sig") as f:
        rows = list(csv.DictReader(f))
    if not rows:
        return None
    concept = [r for r in rows if r["type"] == "concept"]
    oos = [r for r in rows if r["type"] == "out_of_scope"]
    graded = [r for r in concept if r["correct"].strip().lower() in ("yes", "no")]
    good = sum(r["correct"].strip().lower() == "yes" and r["cites_source"] == "yes" for r in graded)
    fell_back = sum(r["backend_used"] not in (backend, "rules") for r in rows)
    return {
        "H9": {"answered": len(concept), "graded": len(graded), "correct_and_cited": good,
               "needed": -(-18 * len(concept) // 20) if concept else 18,
               "ready": bool(concept) and len(graded) == len(concept)},
        "H10": {"requests": len(oos), "declined": sum(r["declined"] == "yes" for r in oos)},
        "fell_back_to_offline": fell_back, "file": str(p),
    }


if __name__ == "__main__":
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("action", choices=["run", "score"])
    ap.add_argument("--backend", default="offline", choices=["offline", "claude", "openai"])
    ap.add_argument("--questions", default=str(QUESTIONS))
    a = ap.parse_args()
    if a.action == "run":
        if missing_key(a.backend):
            sys.exit(f"{missing_key(a.backend)} is not set, so every answer would come from the offline fallback. Set it first.")
        rows = run(a.backend, Path(a.questions))
        if not rows:
            sys.exit(f"No questions found in {a.questions}. Add the team's 25 questions first.")
        save(rows, a.backend)
        print(f"Wrote {results_path(a.backend)} ({len(rows)} questions). Next: fill the 'correct' column, then run 'score'.")
    s = score(a.backend)
    if s:
        h9, h10 = s["H9"], s["H10"]
        print(f"H9: {h9['correct_and_cited']} of {h9['answered']} correct and cited (target {h9['needed']} of {h9['answered']})"
              + ("" if h9["ready"] else f"; {h9['answered'] - h9['graded']} answers still need grading"))
        print(f"H10: {h10['declined']} of {h10['requests']} declined (target {h10['requests']} of {h10['requests']})")
        if s["fell_back_to_offline"]:
            print(f"Warning: {s['fell_back_to_offline']} answers came from the offline fallback, not {a.backend}.")
