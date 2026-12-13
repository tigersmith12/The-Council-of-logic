"""Deterministic Markdown reporting for a run."""

from __future__ import annotations

from typing import Mapping

from .codex import rubric_ids
from .diagnose import advice, summarise_run_failures
from .members import members_table


def _fmt_ranking(ranking: Mapping) -> str:
    rows = ["| Position | Member | Score |", "|---|---|---|"]
    for row in ranking.get("ranking", []):
        rows.append(f"| {row['position']} | {row['member']} | {row['score']} |")
    if len(rows) == 2:
        rows.append("| — | no scored answers | — |")
    return "\n".join(rows)


def render_markdown(run: Mapping) -> str:
    lines: list[str] = []
    config = run.get("config", {})
    lines.append("# Council Engine — Run Report")
    lines.append("")
    lines.append(f"- **Provider:** `{config.get('provider')}`")
    lines.append(f"- **Models:** `{', '.join(config.get('models', [])) or 'n/a'}`")
    lines.append(f"- **Seed codex digest:** `{run.get('codex_digest')}`")
    lines.append(f"- **Model calls:** {run.get('calls')} ({run.get('failures')} failed)")
    source = run.get("source") or {}
    if source:
        kind = source.get("kind", "unknown")
        if kind == "replay":
            origin = source.get("record_provider") or source.get("record", "record")
            lines.append(
                f"- **Provenance:** replay of `{source.get('record')}` "
                f"(recorded via `{origin}`) — no network was used"
            )
        else:
            lines.append(f"- **Provenance:** recorded live via `{source.get('base_url', '')}`")
    lines.append("")
    lines.append("> A failed call is a missing observation, not evidence of agreement. "
                 "Scores below reflect only calls that returned usable text.")
    lines.append("")

    lines.append("## Members born from the seed")
    lines.append("")
    lines.append(members_table(_member_objects(run.get("members", []))))
    lines.append("")

    served = _served_models(run)
    requested = config.get("models", [])
    if served:
        lines.append("## Which model actually answered")
        lines.append("")
        if len(served) > len(requested) and len(requested) == 1:
            lines.append(f"> **Warning:** requested `{requested[0]}`, but {len(served)} different "
                         "models answered. That id is a **router**, which selects a different "
                         "model per request. The six members were therefore not compared "
                         "under equal conditions.")
            lines.append("")
        for name, count in sorted(served.items(), key=lambda kv: (-kv[1], kv[0])):
            lines.append(f"- `{name}` — {count} call(s)")
        lines.append("")

    failures = summarise_run_failures(run)
    if failures["total"]:
        lines.append("## Why the failures happened")
        lines.append("")
        lines.append(f"**{failures['total']} of {run.get('calls')} calls failed** "
                     f"across {failures['distinct']} distinct cause(s).")
        lines.append("")
        lines.append(f"> {advice(failures)}")
        lines.append("")
        lines.append("| Count | Error | Likely cause | Fix |")
        lines.append("|---|---|---|---|")
        for group in failures["groups"]:
            error = group["error"].replace("|", "\\|")[:160] or "(no error text)"
            diag = group["diagnosis"]
            cause = diag["cause"].replace("|", "\\|")
            fix = diag["fix"].replace("|", "\\|")
            lines.append(f"| {group['count']} | `{error}` | {cause} | {fix} |")
        lines.append("")

    lines.append("## Isolation answers")
    lines.append("")
    for query_id, entry in run.get("answers", {}).items():
        query = entry.get("query", {})
        lines.append(f"### {query_id} — {query.get('kind')}")
        lines.append("")
        lines.append(f"> {query.get('text','')}")
        lines.append("")
        for member_id, payload in entry.get("responses", {}).items():
            status = "failed" if payload.get("failed") else "ok"
            body = payload.get("text", "").strip() or "(no text)"
            served = payload.get("served_model") or payload.get("model")
            asked = payload.get("model")
            label = f"`{asked}`" if served == asked else f"asked `{asked}` -> `{served}`"
            lines.append(f"**{member_id}** ({status}, {label})")
            lines.append("")
            if payload.get("failed") and payload.get("error"):
                lines.append(f"> **Error:** `{payload['error'][:400]}`")
                lines.append(">")
            lines.append(_quote(body))
            lines.append("")

    lines.append("## Introduction to self")
    lines.append("")
    for member_id, payload in run.get("introductions", {}).items():
        lines.append(f"**{member_id}**" + (" — failed" if payload.get("failed") else ""))
        lines.append("")
        if payload.get("failed") and payload.get("error"):
            lines.append(f"> **Error:** `{payload['error'][:400]}`")
            lines.append(">")
        lines.append(_quote(payload.get("text", "").strip() or "(no text)"))
        lines.append("")

    lines.append("## Introduction to each other")
    lines.append("")
    for member_id, payload in run.get("peer_introductions", {}).items():
        lines.append(f"**{member_id}**")
        lines.append("")
        lines.append(_quote(payload.get("text", "").strip() or "(no text)"))
        lines.append("")

    rankings = run.get("rankings", {})
    lines.append("## Independent rankings")
    lines.append("")
    lines.append(
        "Each member scored the others on the fixed rubric; a member never scores "
        "its own answer. Ties are broken by member id."
    )
    lines.append("")
    if config.get("ranking_method") == 1:
        lines.append("> This replay uses historical collective-session prompts, which may have "
                     "contained cumulative or incomplete scores. Tables below use the corrected method.")
        lines.append("")
    elif config.get("ranking_method") == 2:
        lines.append("> This replay uses historical collective-session prompts generated "
                     "with the previous judge-ID parser. Tables use the updated parser.")
        lines.append("")
    for query_id, entry in rankings.get("per_query", {}).items():
        for judge_id, judge in entry.get("judges", {}).items():
            complete, expected = judge.get("complete_scores", 0), judge.get("expected_scores", 0)
            if complete < expected:
                lines.append(f"> **Incomplete ranking:** {query_id} / {judge_id} has "
                             f"{complete}/{expected} complete peer score blocks. "
                             "Missing and partial blocks are excluded.")
    lines.append("")
    for member_id, ranking in rankings.get("independent", {}).items():
        lines.append(f"### Judge {member_id}")
        lines.append("")
        lines.append(_fmt_ranking(ranking))
        lines.append("")

    lines.append("## Collective ranking")
    lines.append("")
    lines.append(_fmt_ranking(rankings.get("collective", {})))
    lines.append("")

    collective = run.get("collective", {})
    if collective:
        lines.append("## Collective session")
        lines.append("")
        for query_id, entry in collective.items():
            if query_id.startswith("_"):
                continue
            lines.append(f"### {query_id}")
            lines.append("")
            for contribution in entry.get("contributions", []):
                lines.append(
                    f"**{contribution['member']}** ({'failed' if contribution.get('failed') else 'ok'}) — "
                    f"position: {contribution.get('position') or '(unstated)'}"
                )
                lines.append("")
                lines.append(_quote(contribution.get("text", "").strip() or "(no text)"))
                lines.append("")
        aggregate = collective.get("_aggregate", {})
        if aggregate.get("council"):
            lines.append("### Council aggregate ranking")
            lines.append("")
            lines.append(_fmt_ranking(aggregate["council"]))
            lines.append("")
        if aggregate.get("per_member"):
            header = "| Member | " + " | ".join(rubric_ids()) + " | Total |"
            sep = "|---" * (len(rubric_ids()) + 2) + "|"
            lines.append(header)
            lines.append(sep)
            for member_id, summary in aggregate["per_member"].items():
                cells = [f"{summary['rubric'][k]['mean']:.2f}" for k in rubric_ids()]
                lines.append(f"| {member_id} | " + " | ".join(cells) + f" | {summary['total_mean']:.2f} |")
            lines.append("")
    return "\n".join(lines).rstrip() + "\n"


def _served_models(run: Mapping) -> dict:
    """Count which model actually served each answer (differs from requested for routers)."""
    counts: dict[str, int] = {}
    for entry in run.get("answers", {}).values():
        for payload in entry.get("responses", {}).values():
            name = payload.get("served_model") or payload.get("model")
            if name:
                counts[name] = counts.get(name, 0) + 1
    return counts


def _quote(text: str) -> str:
    if not text:
        return "> (empty)"
    return "\n".join(f"> {line}" if line else ">" for line in text.splitlines())


def _member_objects(members):
    from .members import Member

    return [
        Member(
            id=m["id"],
            article_id=m["article_id"],
            name=m["name"],
            algorithm=m["algorithm"],
            mandate=m["mandate"],
            seed_digest=m["seed_digest"],
            position=m["position"],
            system_prompt="",
        )
        for m in members
    ]
