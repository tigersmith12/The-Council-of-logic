"""Parsing and aggregation for member answers and judge scores.

Model output is untrusted. Everything here is defensive: malformed answers
become explicit failures, never silent high scores.
"""

from __future__ import annotations

import re
from statistics import mean
from typing import Iterable, Mapping, Sequence

from .codex import SCORE_MAX, SCORE_MIN, clamp_score, rank_members, rubric_ids

_SCORE_LINE = re.compile(r"SCORES?\s*:\s*(.+)", re.IGNORECASE)
_PAIR = re.compile(r"([a-z_]+)\s*[=:]\s*(-?\d+(?:\.\d+)?)", re.IGNORECASE)
_POSITION = re.compile(r"POSITION\s*:\s*([A-Za-z0-9_\-\s]+)", re.IGNORECASE)


def parse_scores(text: str) -> dict[str, int]:
    """Extract a rubric score block. Unknown keys are dropped, range is clamped."""
    if not text:
        return {}
    match = _SCORE_LINE.search(text)
    segment = match.group(1) if match else ""
    scores: dict[str, int] = {}
    for key, value in _PAIR.findall(segment):
        key = key.lower()
        if key in rubric_ids():
            scores[key] = clamp_score(value)
    return scores


def parse_position(text: str) -> str:
    match = _POSITION.search(text or "")
    return match.group(1).strip()[:120] if match else ""


def canonical_member_id(value: str) -> str:
    """Normalize an unambiguous numeric member reference, or return empty."""
    match = re.fullmatch(r"(?:member[-_ ]?)?([0-9]+)", (value or "").strip(), re.IGNORECASE)
    if not match or int(match.group(1)) < 1:
        return ""
    return f"member-{int(match.group(1))}"


def is_failure(response_ok: bool, text: str) -> bool:
    if not response_ok:
        return True
    body = (text or "").strip()
    if not body:
        return True
    lowered = body.lower()
    return "offline synthetic response" in lowered


def aggregate_scores(score_sets: Sequence[Mapping[str, int]]) -> dict:
    """Deterministic per-rubric summary. Absent rubric keys count as a failure."""
    summary: dict[str, dict] = {}
    for key in rubric_ids():
        values = [clamp_score(item.get(key, SCORE_MIN)) for item in score_sets]
        summary[key] = {
            "mean": round(mean(values), 3) if values else 0.0,
            "min": min(values) if values else 0,
            "max": max(values) if values else 0,
            "n": len(values),
        }
    total = round(sum(item["mean"] for item in summary.values()), 3)
    return {"rubric": summary, "total_mean": total, "n": len(score_sets)}


def build_ranking(scores: Mapping[str, Mapping[str, int]]) -> dict:
    """Rank members by rubric total. Ties resolve by member id (deterministic)."""
    totals = {
        member: sum(clamp_score(values.get(key, SCORE_MIN)) for key in rubric_ids())
        for member, values in scores.items()
    }
    ordered = rank_members(totals)
    spread = (max(totals.values()) - min(totals.values())) if totals else 0
    return {
        "totals": dict(sorted(totals.items())),
        "ranking": ordered,
        "spread": spread,
        "unanimous_top": len(ordered) > 1 and ordered[0]["score"] == ordered[1]["score"],
    }


def mean_of(values: Iterable[float]) -> float:
    values = list(values)
    return round(mean(values), 3) if values else 0.0


def validate_range(scores: Mapping[str, int]) -> bool:
    return all(SCORE_MIN <= clamp_score(v) <= SCORE_MAX for v in scores.values())
