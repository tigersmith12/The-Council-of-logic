"""Record and replay of model calls.

Why this exists: the engine can only be developed against real model output where
network access exists. Recording captures a live run into a single auditable file;
replay re-runs the identical protocol from that file with no network, no key, and
no cost, producing byte-identical reports.

Design rules
------------
* A record stores *responses keyed by a digest of the exact request*. It does not
  store prompts, so it stays small, and no prompt text (which may quote a user's
  private question) is duplicated into a tracked file.
* A short ``prompt_preview`` is kept purely for human auditing.
* Replay is *strict* by default: a missing entry raises instead of silently
  becoming a failure. A partial record must not look like a completed run.
* The record carries the config it was made with, so replay reproduces the same
  call sequence rather than guessing.
* Nothing key-shaped is ever written. Every stored string passes scrub_secrets().
"""

from __future__ import annotations

import hashlib
import json
import subprocess
from dataclasses import dataclass
from pathlib import Path
from typing import Iterable, Mapping

from .codex import digest as codex_digest
from .providers import ModelResponse, Provider, ProviderError, scrub_secrets
from .runner import RunConfig

RECORD_SCHEMA = "council-engine/record/1"
RECORDS_DIR = Path("records")
PREVIEW_CHARS = 120


def prompt_key(model: str, system: str, user: str, max_tokens: int) -> str:
    """Digest of the exact request. Any change to model, prompt, or cap changes it."""
    payload = json.dumps(
        {
            "model": model,
            "system": system,
            "user": user,
            "max_tokens": int(max_tokens),
        },
        sort_keys=True,
        separators=(",", ":"),
        ensure_ascii=False,
    )
    return hashlib.sha256(payload.encode("utf-8")).hexdigest()


def _scrub_entry(entry: Mapping) -> dict:
    """Return an entry with every string field scrubbed of key-shaped text."""
    cleaned = {}
    for field_name, value in entry.items():
        cleaned[field_name] = scrub_secrets(value) if isinstance(value, str) else value
    return cleaned


def _preview(user: str) -> str:
    flat = " ".join(str(user).split())
    return scrub_secrets(flat[:PREVIEW_CHARS])


class ReplayMiss(ProviderError):
    """A request was made that the record does not contain."""


class RecordingProvider:
    """Wraps a live provider and accumulates every response."""

    name = "recording"

    def __init__(self, inner: Provider):
        self.inner = inner
        self.entries: dict[str, dict] = {}
        self.duplicates = 0

    def complete(self, model: str, system: str, user: str, *, max_tokens: int = 700) -> ModelResponse:
        response = self.inner.complete(model, system, user, max_tokens=max_tokens)
        key = prompt_key(model, system, user, max_tokens)
        if key in self.entries:
            self.duplicates += 1
        self.entries[key] = {
            "model": model,
            "served_model": response.served_model or model,
            "max_tokens": int(max_tokens),
            "prompt_preview": _preview(user),
            "text": scrub_secrets(response.text),
            "ok": bool(response.ok),
            "error": scrub_secrets(response.error),
            "latency_ms": int(response.latency_ms),
            "prompt_tokens": int(response.prompt_tokens),
            "completion_tokens": int(response.completion_tokens),
            "finish_reason": response.finish_reason,
            "had_reasoning": bool(response.had_reasoning),
        }
        return response


class ReplayProvider:
    """Serves recorded responses. Never touches the network."""

    name = "replay"

    def __init__(self, entries: Mapping[str, dict], *, strict: bool = True):
        self.entries = dict(entries)
        self.strict = strict
        self.hits = 0
        self.misses = 0

    def complete(self, model: str, system: str, user: str, *, max_tokens: int = 700) -> ModelResponse:
        key = prompt_key(model, system, user, max_tokens)
        entry = self.entries.get(key)
        if entry is None:
            self.misses += 1
            detail = f"record has no response for model={model!r} preview={_preview(user)!r}"
            if self.strict:
                raise ReplayMiss(f"Replay miss: {detail}. The record is incomplete or was made "
                                 "with a different config/codex.")
            return ModelResponse(model=model, text="", ok=False, error=f"replay miss: {detail}")
        self.hits += 1
        return ModelResponse(
            model=entry.get("model", model),
            served_model=entry.get("served_model", ""),
            text=entry.get("text", ""),
            ok=bool(entry.get("ok", False)),
            error=entry.get("error", ""),
            latency_ms=int(entry.get("latency_ms", 0)),
            prompt_tokens=int(entry.get("prompt_tokens", 0)),
            completion_tokens=int(entry.get("completion_tokens", 0)),
            finish_reason=entry.get("finish_reason", ""),
            had_reasoning=bool(entry.get("had_reasoning", False)),
        )


@dataclass
class Record:
    """A saved run: manifest + entries, in one file."""

    name: str
    codex_digest: str
    provider: str
    base_url: str
    config: dict
    entries: dict[str, dict]
    created: str = ""
    note: str = ""

    def as_dict(self) -> dict:
        return {
            "schema": RECORD_SCHEMA,
            "name": self.name,
            "created": self.created,
            "note": scrub_secrets(self.note),
            "codex_digest": self.codex_digest,
            "provider": scrub_secrets(self.provider),
            "base_url": scrub_secrets(self.base_url),
            "config": self.config,
            "entry_count": len(self.entries),
            # Scrub on the way out, not only on the way in. A record is committed
            # to git, so the file itself must be safe regardless of how an entry
            # reached it.
            "entries": {
                key: _scrub_entry(entry) for key, entry in sorted(self.entries.items())
            },
        }

    def save(self, directory: Path = RECORDS_DIR) -> Path:
        directory.mkdir(parents=True, exist_ok=True)
        path = directory / f"{self.name}.json"
        path.write_text(
            json.dumps(self.as_dict(), indent=2, sort_keys=True, ensure_ascii=False) + "\n",
            encoding="utf-8",
        )
        return path

    def to_run_config(self) -> RunConfig:
        config = self.config or {}
        return RunConfig(
            provider="replay",
            models=tuple(config.get("models", ())),
            kinds=tuple(config.get("kinds", ("logical", "political_nature"))),
            max_queries_per_kind=int(config.get("max_queries_per_kind", 0)),
            max_tokens=int(config.get("max_tokens", 600)),
            ranking_max_tokens=int(config.get("ranking_max_tokens", 500)),
            legacy_collective_prompt=int(config.get("ranking_method", 1)) == 1,
            legacy_parser_collective_prompt=int(config.get("ranking_method", 1)) == 2,
            collective=bool(config.get("collective", True)),
        )


def build_record(
    *,
    name: str,
    entries: Mapping[str, dict],
    config: RunConfig,
    provider: str,
    base_url: str = "",
    created: str = "",
    note: str = "",
) -> Record:
    return Record(
        name=name,
        codex_digest=codex_digest(),
        provider=provider,
        base_url=base_url,
        config={
            "models": list(config.models),
            "kinds": list(config.kinds),
            "max_queries_per_kind": config.max_queries_per_kind,
            "max_tokens": config.max_tokens,
            "ranking_max_tokens": config.ranking_max_tokens,
            "ranking_method": (1 if config.legacy_collective_prompt else
                               2 if config.legacy_parser_collective_prompt else 3),
            "collective": config.collective,
        },
        entries=dict(entries),
        created=created,
        note=note,
    )


def load_record(path: Path) -> Record:
    data = json.loads(Path(path).read_text(encoding="utf-8"))
    problems = validate_record(data)
    if problems:
        raise ValueError(f"Record {path} is invalid: " + "; ".join(problems))
    return Record(
        name=data["name"],
        codex_digest=data["codex_digest"],
        provider=data.get("provider", ""),
        base_url=data.get("base_url", ""),
        config=data.get("config", {}),
        entries=data.get("entries", {}),
        created=data.get("created", ""),
        note=data.get("note", ""),
    )


def resolve_record(name_or_path: str, directory: Path = RECORDS_DIR) -> Path:
    """Accept either a record name or an explicit path."""
    candidate = Path(name_or_path)
    if candidate.suffix == ".json" and candidate.exists():
        return candidate
    named = directory / f"{name_or_path}.json"
    if named.exists():
        return named
    stem = Path(name_or_path).stem
    by_stem = directory / f"{stem}.json"
    if by_stem.exists():
        return by_stem
    raise FileNotFoundError(
        f"No record named {name_or_path!r}. Looked for {candidate} and {named}. "
        f"Run `python3 -m council_engine.cli records` to list what exists."
    )


_REQUIRED_ENTRY_FIELDS = ("model", "text", "ok")


def validate_record(data: Mapping) -> list[str]:
    """Return structural defects. Empty means the record can be trusted to replay."""
    problems: list[str] = []
    if data.get("schema") != RECORD_SCHEMA:
        problems.append(f"schema must be {RECORD_SCHEMA!r}, found {data.get('schema')!r}")
    if not data.get("name"):
        problems.append("record has no name")
    codex = str(data.get("codex_digest", ""))
    if len(codex) != 64 or any(c not in "0123456789abcdef" for c in codex):
        problems.append("codex_digest must be a 64-character lowercase hex digest")

    method = data.get("config", {}).get("ranking_method", 1)
    if method not in (1, 2, 3):
        problems.append(f"unsupported ranking_method {method!r}")

    entries = data.get("entries")
    if not isinstance(entries, dict) or not entries:
        problems.append("record has no entries")
        return problems
    if data.get("entry_count") != len(entries):
        problems.append(
            f"entry_count {data.get('entry_count')} does not match {len(entries)} entries"
        )

    for key, entry in entries.items():
        if len(key) != 64:
            problems.append(f"entry key {key[:12]}... is not a sha256 digest")
            break
        missing = [field for field in _REQUIRED_ENTRY_FIELDS if field not in entry]
        if missing:
            problems.append(f"entry {key[:12]}... missing fields {missing}")
            break

    # A record is committed to git, so it must never carry a secret.
    blob = json.dumps(data)
    if "sk-or-v1-" in blob and "<redacted>" not in blob:
        problems.append("record appears to contain an unredacted API key")
    return problems


def summarise_record(record: Record) -> str:
    ok = sum(1 for entry in record.entries.values() if entry.get("ok"))
    failed = len(record.entries) - ok
    models = ", ".join(record.config.get("models", [])) or "unknown"
    served = {
        entry.get("served_model") or entry.get("model")
        for entry in record.entries.values()
    } - {None, ""}
    warning = ""
    if len(record.config.get("models", [])) == 1 and len(served) > 1:
        warning = (
            f"\n  WARNING: requested one model but {len(served)} different models served "
            "these requests.\n  That id is a router. The council's members were not "
            "compared under equal conditions."
        )
    return (
        f"{record.name}: {len(record.entries)} entries ({ok} ok, {failed} failed), "
        f"models={models}, provider={record.provider}, codex={record.codex_digest[:12]}, "
        f"served_by={len(served)} model(s){warning}"
    )


def commit_record(path: Path, *, message: str, push: bool = False) -> tuple[bool, str]:
    """Stage and locally commit a record. Never pushes unless asked.

    The commit message is derived from package.json's version so it stays
    consistent with the naming workflow. This does not open a PR.
    """
    path = Path(path)
    if not path.exists():
        return False, f"cannot commit: {path} does not exist"
    try:
        subprocess.run(["git", "add", str(path)], check=True, capture_output=True, text=True)
        result = subprocess.run(
            ["git", "commit", "-m", message, "--", str(path)],
            check=True, capture_output=True, text=True,
        )
    except subprocess.CalledProcessError as error:
        detail = (error.stderr or error.stdout or "").strip()
        return False, f"git commit failed: {detail[:300]}"
    if push:
        try:
            subprocess.run(["git", "push"], check=True, capture_output=True, text=True)
        except subprocess.CalledProcessError as error:
            return True, f"committed, but push failed: {(error.stderr or '').strip()[:200]}"
        return True, "committed and pushed"
    return True, result.stdout.strip().splitlines()[0] if result.stdout.strip() else "committed"
