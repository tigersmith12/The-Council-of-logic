"""Turn an opaque provider error into a cause and a next action.

A run that fails 48 times and says only "failed" is worse than useless: it hides
the one fact the operator needs. This module maps the errors the client can
actually produce onto a short cause, a fix, and whether retrying could help.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Iterable, Mapping


@dataclass(frozen=True)
class Diagnosis:
    cause: str
    fix: str
    retryable: bool
    category: str

    def as_dict(self) -> dict:
        return {
            "cause": self.cause,
            "fix": self.fix,
            "retryable": self.retryable,
            "category": self.category,
        }


_RULES: tuple[tuple[str, Diagnosis], ...] = (
    (
        "ssl",
        Diagnosis(
            "TLS/SSL handshake failed before any HTTP exchange. The host was likely "
            "unreachable from that machine, or a proxy/firewall intercepted the connection.",
            "Check the host is reachable: `curl -sS -o /dev/null -w '%{http_code}' "
            "https://openrouter.ai/api/v1/models`. If that also fails, the network is the "
            "problem, not the key. A VPN, corporate proxy, or DNS filter causes this.",
            True,
            "network",
        ),
    ),
    (
        "eof",
        Diagnosis(
            "The connection closed mid-handshake (EOF). Usually an intercepting proxy, a "
            "VPN dropping TLS, or an egress firewall refusing the destination.",
            "Try from a different network. If you are behind a proxy, set HTTPS_PROXY.",
            True,
            "network",
        ),
    ),
    (
        "timed out",
        Diagnosis(
            "The request timed out. The endpoint may be slow, rate-limited, or blocked "
            "silently by a firewall that drops rather than rejects.",
            "Retry once; if it persists, test with `--limit 1` and a different model.",
            True,
            "network",
        ),
    ),
    (
        "name or service not known",
        Diagnosis(
            "DNS resolution failed.",
            "Check your DNS and that the hostname is spelled correctly.",
            True,
            "network",
        ),
    ),
    (
        "missing authentication header",
        Diagnosis(
            "OpenRouter received no Authorization header, or an empty one. The request "
            "reached the server, so the network is fine — the header was dropped or the "
            "key value was malformed. A proxy or VPN doing TLS inspection can strip it; "
            "so can a key value containing quotes, spaces, or a pasted 'KEY=' prefix.",
            "Run `doctor` again: it now validates the key shape before sending. If the "
            "shape is valid, your proxy/VPN is stripping the header — try another network "
            "or set HTTPS_PROXY to the proxy explicitly.",
            False,
            "auth",
        ),
    ),
    (
        "http 401",
        Diagnosis(
            "The server rejected the credentials. The key is revoked, belongs to another "
            "account, or has no access to this model.",
            "Confirm the key starts with `sk-or-v1-` and is current at "
            "openrouter.ai/keys. Rotate it if it was ever exposed.",
            False,
            "auth",
        ),
    ),
    (
        "http 403",
        Diagnosis(
            "Forbidden. The key is valid but not permitted for this model or endpoint.",
            "Check model access and account status on OpenRouter.",
            False,
            "auth",
        ),
    ),
    (
        "unavailable for free",
        Diagnosis(
            "This model has no working free variant any more. The response names the paid "
            "slug, which means free routing for that model was withdrawn — the id still "
            "exists, but not at zero cost.",
            "Do not use the paid slug unless you intend to pay. Switch to a different "
            "model that is currently free; check "
            "https://openrouter.ai/models?max_price=0 and copy a current id exactly.",
            False,
            "model-availability",
        ),
    ),
    (
        "use this slug instead",
        Diagnosis(
            "The free variant is gone; the provider suggests the paid slug.",
            "Using the paid slug will bill you. Pick a different currently-free model "
            "instead, and confirm with `openrouter models`.",
            False,
            "model-availability",
        ),
    ),
    (
        "http 404",
        Diagnosis(
            "Model or endpoint not found. Free model ids change frequently and get retired.",
            "Pick a current id from https://openrouter.ai/models?max_price=0 and copy it "
            "exactly, including the `:free` suffix.",
            False,
            "request",
        ),
    ),
    (
        "http 402",
        Diagnosis(
            "Payment required. The model is not free, or credit is exhausted.",
            "Use a `:free` model id, or add credit.",
            False,
            "billing",
        ),
    ),
    (
        "http 429",
        Diagnosis(
            "Rate limited. Free tiers have tight per-minute limits.",
            "Reduce load (`--limit 1`, one kind at a time), wait a minute, or add credit.",
            True,
            "rate-limit",
        ),
    ),
    (
        "http 400",
        Diagnosis(
            "Bad request. The model may not support the parameters sent, or the id is wrong.",
            "Check the model id and its provider requirements.",
            False,
            "request",
        ),
    ),
    (
        "http 5",
        Diagnosis(
            "The provider returned a server error.",
            "Retry after a pause; if it persists, switch models.",
            True,
            "upstream",
        ),
    ),
    (
        "no choices",
        Diagnosis(
            "The endpoint answered with valid JSON but no completion. Some proxies and "
            "free endpoints do this when overloaded or when a request is filtered.",
            "Retry, or switch models.",
            True,
            "upstream",
        ),
    ),
    (
        "empty completion",
        Diagnosis(
            "The model returned an empty message. Often a max_tokens or filter issue.",
            "Raise `--max-tokens`, or switch models.",
            True,
            "upstream",
        ),
    ),
)


def classify(error: str) -> Diagnosis:
    """Map an error string to a diagnosis. Unknown errors stay honest."""
    text = (error or "").lower()
    for needle, diagnosis in _RULES:
        if needle in text:
            return diagnosis
    return Diagnosis(
        "Unrecognised error.",
        "Read the raw error text above; it is the most reliable signal.",
        True,
        "unknown",
    )


def summarise_failures(answers: Mapping[str, Mapping]) -> dict:
    """Group every failure by its message and classify it.

    Returns counts so one dominant cause is obvious rather than buried.
    """
    counts: dict[str, int] = {}
    for entry in answers.values():
        for payload in entry.get("responses", {}).values():
            if not payload.get("failed"):
                continue
            message = (payload.get("error") or "empty or synthetic response").strip()
            counts[message] = counts.get(message, 0) + 1

    grouped = []
    for message, count in sorted(counts.items(), key=lambda item: (-item[1], item[0])):
        diagnosis = classify(message)
        grouped.append({"error": message, "count": count, "diagnosis": diagnosis.as_dict()})

    dominant = grouped[0]["diagnosis"]["category"] if grouped else ""
    return {
        "total": sum(counts.values()),
        "distinct": len(grouped),
        "dominant_category": dominant,
        "groups": grouped,
    }


def summarise_run_failures(run: Mapping) -> dict:
    """Summarise failed provider calls from all phases, not just isolation."""
    entries = list(run.get("answers", {}).values())
    for phase in ("introductions", "peer_introductions"):
        entries.append({"responses": run.get(phase, {})})
    for query in run.get("rankings", {}).get("per_query", {}).values():
        entries.append({"responses": query.get("judges", {})})
    for query in run.get("collective", {}).values():
        entries.append({"responses": {
            str(i): contribution for i, contribution in enumerate(query.get("contributions", []))
        }})
    # The run's call failure count measures provider errors, not parsing failures.
    responses = {}
    for entry in entries:
        for payload in entry.get("responses", {}).values():
            if payload.get("ok") is False or ("ok" not in payload and payload.get("failed")):
                responses[str(len(responses))] = {"failed": True, "error": payload.get("error", "")}
    return summarise_failures({"all": {"responses": responses}})


def advice(summary: Mapping) -> str:
    """One-line next action for a failed run."""
    if not summary or not summary.get("total"):
        return ""
    dominant = summary.get("dominant_category", "")
    groups = summary.get("groups", [])
    if not groups:
        return ""
    fix = groups[0]["diagnosis"]["fix"]
    if summary["distinct"] > 1:
        return (
            f"{summary['total']} failures across {summary['distinct']} distinct causes; "
            f"the dominant one is '{dominant}'. Start with: {fix}"
        )
    return f"All {summary['total']} failures share one cause ('{dominant}'). Next: {fix}"
