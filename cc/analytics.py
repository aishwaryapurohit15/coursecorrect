"""Aggregation for the faculty dashboard: topic x week counts, small-group hiding,
the escalation rule, recurring-issue flags and suggested topics to revisit.

Everything is counted in distinct students (pseudonyms), not reflections, so a student who
writes twice or also asks the tutor about the same topic is counted once.
"""
from collections import defaultdict

import pandas as pd

from .config import ESCALATION_MIN_STUDENTS, ESCALATION_SHARE, ISSUE_SIGNALS, MIN_GROUP_SIZE
from .course_model import concept_by_id


def class_sizes(results: list[dict], tutor_tags: list[dict] | None = None) -> dict[int, int]:
    """Students active each week: anyone who submitted a reflection or used the tutor."""
    active = defaultdict(set)
    for r in results:
        active[r["week"]].add(r["pseudonym"])
    for t in tutor_tags or []:
        active[t["week"]].add(t["pseudonym"])
    return {w: len(s) for w, s in active.items()}


def topic_week_table(results: list[dict], tutor_tags: list[dict] | None = None) -> pd.DataFrame:
    """One row per (week, concept).

    responses  students who mentioned the topic (reflection or tutor)
    issues     students still struggling: an issue label in a reflection, or a tutor
               conversation on the topic they marked as still unclear
    tutor_unresolved  students whose tutor conversation on the topic stayed unresolved
    class_size students active that week; share = issues / class_size
    """
    concepts = concept_by_id()
    sizes = class_sizes(results, tutor_tags)
    cells = defaultdict(lambda: defaultdict(set))
    for r in results:
        if r["low_effort"] or r["support"] and not r["concepts"]:
            continue
        who = r["pseudonym"]
        for cid in r["concepts"]:
            if cid in concepts:
                cells[(r["week"], cid)]["mentions"].add(who)
        for f in r["findings"]:
            if f["concept"] in concepts and f["signal"] != "support_need":
                cell = cells[(r["week"], f["concept"])]
                cell["mentions"].add(who)
                cell[f["signal"]].add(who)
                if f["signal"] in ISSUE_SIGNALS:
                    cell["issue"].add(who)
    for t in tutor_tags or []:
        if t["concept"] not in concepts:
            continue
        cell = cells[(t["week"], t["concept"])]
        cell["mentions"].add(t["pseudonym"])
        cell["tutor"].add(t["pseudonym"])
        if t["resolved"] is False:
            cell["tutor_unresolved"].add(t["pseudonym"])
            cell["issue"].add(t["pseudonym"])
    rows = []
    for (week, cid), d in cells.items():
        c = concepts[cid]
        n = len(d["mentions"])
        rows.append({
            "week": week, "concept": cid, "topic": c["name"], "module": c["module"], "responses": n,
            "issues": len(d["issue"]), "confusion": len(d["conceptual_confusion"]),
            "transfer": len(d["transfer_difficulty"]), "recurring": len(d["recurring_issue"]),
            "pacing": len(d["pacing_concern"]), "comprehension": len(d["comprehension"]),
            "tutor_students": len(d["tutor"]), "tutor_unresolved": len(d["tutor_unresolved"]),
            "class_size": sizes.get(week, 0), "hidden": n < MIN_GROUP_SIZE,
        })
    df = pd.DataFrame(rows)
    if df.empty:
        return df
    df["issue_rate"] = (df["issues"] / df["responses"]).round(2)
    df["share"] = (df["issues"] / df["class_size"].clip(lower=1)).round(2)
    return add_flags(df.sort_values(["week", "issues"], ascending=[True, False]).reset_index(drop=True))


def escalates(issues: int, class_size: int) -> bool:
    """The 40%-and-at-least-five rule."""
    return issues >= ESCALATION_MIN_STUDENTS and issues >= ESCALATION_SHARE * class_size - 1e-9


def add_flags(df: pd.DataFrame) -> pd.DataFrame:
    """Escalated: the 40%-and-five rule, on visible topics only.
    Recurring: issues on the same topic in 2+ visible weeks, or 3+ recurring-issue labels."""
    vis = df[~df["hidden"]]
    df["escalated"] = df.apply(lambda r: (not r["hidden"]) and escalates(r["issues"], r["class_size"]), axis=1)
    weeks_with_issues = vis[vis["issues"] >= 2].groupby("concept")["week"].apply(set).to_dict()
    df["recurring_flag"] = df.apply(
        lambda r: (not r["hidden"]) and r["issues"] >= 2 and (
            r["recurring"] >= 3 or any(w < r["week"] for w in weeks_with_issues.get(r["concept"], set()))),
        axis=1,
    )
    return df


def visible(df: pd.DataFrame) -> pd.DataFrame:
    return df[~df["hidden"]] if not df.empty else df


def top_topics(df: pd.DataFrame, week: int, n: int = 3) -> pd.DataFrame:
    w = visible(df)
    if w.empty:
        return w
    w = w[(w["week"] == week) & (w["issues"] > 0)]
    return w.sort_values(["issues", "issue_rate"], ascending=False).head(n)


def escalated_topics(df: pd.DataFrame, week: int) -> pd.DataFrame:
    if df.empty:
        return df
    return df[(df["week"] == week) & df["escalated"]].sort_values("issues", ascending=False)


def evidence_for(results: list[dict], week: int, concept: str, limit: int = 8) -> list[dict]:
    """Paraphrased evidence only (never quotes), for a visible topic."""
    out = []
    for r in results:
        if r["week"] != week or r["support"]:
            continue
        for f in r["findings"]:
            if f["concept"] == concept and f["signal"] != "support_need":
                out.append({"signal": f["signal"], "paraphrase": f["paraphrase"], "confidence": f["confidence"]})
    order = {"conceptual_confusion": 0, "recurring_issue": 1, "transfer_difficulty": 2, "pacing_concern": 3, "comprehension": 4}
    out.sort(key=lambda x: order.get(x["signal"], 9))
    seen, uniq = set(), []
    for e in out:
        k = (e["signal"], e["paraphrase"])
        if k not in seen:
            seen.add(k)
            uniq.append({**e, "count": sum(1 for x in out if (x["signal"], x["paraphrase"]) == k)})
    return uniq[:limit]


def suggestions(df: pd.DataFrame, results: list[dict], week: int) -> list[str]:
    """AI-suggested topics to revisit. Always labeled as suggestions; faculty decide."""
    concepts = concept_by_id()
    tips = []
    for _, r in top_topics(df, week).iterrows():
        if r["issue_rate"] < 0.3:
            continue
        c = concepts[r["concept"]]
        kinds = []
        if r["confusion"]:
            kinds.append(f"{r['confusion']} unsure or holding a misconception")
        if r["transfer"]:
            kinds.append(f"{r['transfer']} unsure how to apply it at work")
        if r["pacing"]:
            kinds.append(f"{r['pacing']} felt it moved too fast")
        if r["recurring"]:
            kinds.append(f"{r['recurring']} still confused from an earlier week")
        if r["tutor_unresolved"]:
            kinds.append(f"{r['tutor_unresolved']} still stuck after asking the tutor")
        tip = f"**{c['name']}** ({r['responses']} students: {'; '.join(kinds)})."
        mis = [f for x in results if x["week"] == week for f in x["findings"]
               if f["concept"] == r["concept"] and "misconception" in f["paraphrase"].lower()]
        if mis and c.get("misconceptions"):
            tip += f" A common misconception is showing up: *{c['misconceptions'][0]['text']}*. Correct version: {c['description']}"
        elif r["pacing"] > max(r["confusion"], r["transfer"]):
            tip += " Consider slowing down: a five-minute recap at the start of next class, or moving some slides to a short video."
        elif r["transfer"] > r["confusion"]:
            tip += " Consider a short worked example of applying it to a workplace problem."
        else:
            tip += " Consider a five-minute review at the start of next class."
        tips.append(tip)
    return tips
