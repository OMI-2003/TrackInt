"""Measure category suggestions on a labelled test set (evaluation only, never training).

`cheqworld eval-categories` compares keyword rules, the zero-shot model at several thresholds,
and both together (union). Metrics are micro precision / recall / F1 over category labels, plus
the share of non-hazard sentences that wrongly got any label ("false alarms").
"""

import json
from collections import defaultdict
from pathlib import Path
from typing import Any

from cheqworld.classification.keywords import suggest_categories
from cheqworld.config_files import Taxonomy


def load_rows(path: Path) -> list[dict[str, Any]]:
    return [json.loads(line) for line in path.read_text(encoding="utf-8").splitlines() if line]


def keyword_labels(text: str, taxonomy: Taxonomy) -> set[str]:
    return {c.label for c in suggest_categories(text, taxonomy)} - {taxonomy.fallback}


def score(rows: list[dict], predictions: list[set[str]]) -> dict[str, Any]:
    tp = fp = fn = 0
    by_group: dict[str, list[int]] = defaultdict(lambda: [0, 0, 0])
    false_alarms = negatives = 0
    for row, pred in zip(rows, predictions, strict=True):
        gold = set(row["labels"])
        t, f, n = len(pred & gold), len(pred - gold), len(gold - pred)
        tp, fp, fn = tp + t, fp + f, fn + n
        for g in (row["lang"], row["kind"]):
            by_group[g][0] += t
            by_group[g][1] += f
            by_group[g][2] += n
        if not gold:
            negatives += 1
            false_alarms += bool(pred)

    def prf(t: int, f: int, n: int) -> dict[str, float]:
        p = t / (t + f) if t + f else 0.0
        r = t / (t + n) if t + n else 0.0
        return {"precision": round(p, 3), "recall": round(r, 3),
                "f1": round(2 * p * r / (p + r), 3) if p + r else 0.0}

    return {**prf(tp, fp, fn), "false_alarms": f"{false_alarms}/{negatives}",
            "by_group": {g: prf(*v)["f1"] for g, v in sorted(by_group.items())}}


def evaluate(rows: list[dict], taxonomy: Taxonomy, model_scores: list[dict[str, float]] | None,
             thresholds: list[float]) -> dict[str, Any]:
    kw = [keyword_labels(r["text"], taxonomy) for r in rows]
    out: dict[str, Any] = {"sentences": len(rows), "keywords": score(rows, kw)}
    for t in thresholds if model_scores else []:
        model = [{k for k, s in sc.items() if s >= t} for sc in model_scores]
        out[f"model>={t}"] = score(rows, model)
        out[f"keywords+model>={t}"] = score(rows, [a | b for a, b in zip(kw, model,
                                                                        strict=True)])
    return out


def evaluate_same_event(rows: list[dict], categories) -> dict[str, Any]:
    """Report pairs assumed to be in the same place and time window ("other place" pairs are
    left out: the place filter removes them). Linked = the two share a hazard category."""
    rows = [r for r in rows if r["same"] or "other place" not in r["kind"]]
    found = wrong = 0
    for r in rows:
        linked = bool(categories(r["a"]) & categories(r["b"]))
        found += linked and r["same"]
        wrong += linked and not r["same"]
    pos = sum(r["same"] for r in rows)
    return {"pairs": len(rows), "same_event_found": f"{found}/{pos}",
            "wrong_links": f"{wrong}/{len(rows) - pos}"}
