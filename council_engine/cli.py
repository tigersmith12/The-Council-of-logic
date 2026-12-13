"""Command line interface for the Council Engine.

Examples
--------
    python -m council_engine.cli codex
    python -m council_engine.cli members
    python -m council_engine.cli run --provider offline --kinds logical --limit 1
    python -m council_engine.cli run --provider openrouter --models qwen/qwen3-235b-a22b:free
"""

from __future__ import annotations

import argparse
import json
import os
import sys
import urllib.request
from pathlib import Path

from .codex import BOUNDARY, CODEX_VERSION, seed_codex
from .members import derive_members, members_table, verify_birth
from .providers import (
    BASE_URL_ENV,
    KEY_ENV,
    ProviderError,
    build_provider,
    clean_key,
    load_api_key,
    validate_key_shape,
)
from .queries import ALL_QUERIES
from .recording import (
    RECORDS_DIR,
    RecordingProvider,
    ReplayMiss,
    ReplayProvider,
    build_record,
    commit_record,
    load_record,
    resolve_record,
    summarise_record,
)
from .diagnose import advice, summarise_run_failures
from .report import render_markdown
from .runner import CouncilRunner, RunConfig

DEFAULT_OUT = Path("reports")
DEFAULT_KEY_FILE = Path(".env.local")


def _print(message: str) -> None:
    print(message, flush=True)


def cmd_codex(args: argparse.Namespace) -> int:
    codex = seed_codex()
    if args.json:
        _print(codex.to_prompt())
        return 0
    _print(codex.to_prompt())
    _print("")
    _print(f"digest: {codex.digest}")
    _print(f"structural problems: {codex.validate() or 'none'}")
    return 0


def cmd_members(args: argparse.Namespace) -> int:
    codex = seed_codex()
    members = derive_members(codex)
    problems = verify_birth(members, codex)
    if args.json:
        _print(json.dumps([m.__dict__ | {"fingerprint": m.fingerprint()} for m in members], indent=2))
        return 0
    _print(members_table(members))
    _print("")
    _print(f"seed digest: {codex.digest}")
    _print(f"birth verification: {'PASS' if not problems else 'FAIL: ' + '; '.join(problems)}")
    return 0 if not problems else 1


def cmd_queries(args: argparse.Namespace) -> int:
    for query in ALL_QUERIES:
        _print(f"{query.id} [{query.kind}] {query.text}")
    return 0


def cmd_verify(args: argparse.Namespace) -> int:
    codex = seed_codex()
    members = derive_members(codex)
    report = {
        "codex_version": CODEX_VERSION,
        "codex_digest": codex.digest,
        "articles": [a.id for a in codex.equal_parts()],
        "clause_counts": [len(a.clauses) for a in codex.articles],
        "articles_equal": len({len(a.clauses) for a in codex.articles}) == 1,
        "codex_problems": codex.validate(),
        "birth_problems": verify_birth(members, codex),
        "boundary": BOUNDARY,
    }
    _print(json.dumps(report, indent=2))
    return 0 if not report["codex_problems"] and not report["birth_problems"] else 1


def cmd_run(args: argparse.Namespace) -> int:
    kinds = tuple(k.strip() for k in args.kinds.split(",") if k.strip())
    models = tuple(m.strip() for m in (args.models or "").split(",") if m.strip())
    if args.provider == "openrouter" and not models:
        _print("error: --models is required for the openrouter provider")
        return 2
    if args.provider == "openrouter" and not models:
        return 2

    api_key = ""
    if args.provider == "openrouter":
        api_key = load_api_key(args.key_file)
        if not api_key:
            _print(
                f"error: no API key found. Set {KEY_ENV} or put the key in {args.key_file} "
                "(git-ignored). Never commit the key."
            )
            return 2
        _print("provider: openrouter (key loaded, value not shown)")

    try:
        provider = build_provider(args.provider, api_key=api_key, base_url=args.base_url)
    except ProviderError as error:
        _print(f"error: {error}")
        return 2

    config = RunConfig(
        provider=args.provider,
        models=models,
        kinds=kinds,
        max_queries_per_kind=args.limit,
        max_tokens=args.max_tokens,
        ranking_max_tokens=args.max_tokens,
        collective=not args.no_collective,
    )
    runner = CouncilRunner(provider, config, progress=_print)
    try:
        run = runner.execute()
    except ValueError as error:
        _print(f"error: {error}")
        return 2

    payload = run.as_dict()
    out_dir = Path(args.out)
    out_dir.mkdir(parents=True, exist_ok=True)
    stem = args.name
    json_path = out_dir / f"{stem}.json"
    md_path = out_dir / f"{stem}.md"
    json_path.write_text(json.dumps(payload, indent=2, sort_keys=True) + "\n", encoding="utf-8")
    md_path.write_text(render_markdown(payload), encoding="utf-8")
    _print(f"wrote {json_path}")
    _print(f"wrote {md_path}")
    if run.failures:
        _print(f"warning: {run.failures}/{run.calls} model calls failed; see the report")
    return 0



def _run_and_write(runner, args: argparse.Namespace):
    """Execute a runner and write both artefacts. Returns (run, exit_code)."""
    run = runner.execute()
    payload = run.as_dict()
    out_dir = Path(args.out)
    out_dir.mkdir(parents=True, exist_ok=True)
    json_path = out_dir / f"{args.name}.json"
    md_path = out_dir / f"{args.name}.md"
    json_path.write_text(json.dumps(payload, indent=2, sort_keys=True) + "\n", encoding="utf-8")
    md_path.write_text(render_markdown(payload), encoding="utf-8")
    _print(f"wrote {json_path}")
    _print(f"wrote {md_path}")
    if run.failures:
        summary = summarise_run_failures(payload)
        _print("")
        _print(f"warning: {run.failures}/{run.calls} model calls failed")
        for group in summary.get("groups", [])[:3]:
            _print(f"  {group['count']}x {group['error'][:120]}")
            _print(f"     cause: {group['diagnosis']['cause']}")
        if summary.get("total"):
            _print(f"  => {advice(summary)}")
        _print(f"     full detail: {md_path}")
    for query_id, entry in run.rankings.get("per_query", {}).items():
        for judge_id, judge in entry.get("judges", {}).items():
            complete, expected = judge.get("complete_scores", 0), judge.get("expected_scores", 0)
            if complete < expected:
                _print(f"warning: {query_id} {judge_id}: {complete}/{expected} complete peer scores; "
                       "missing or partial scores excluded")
    return run, 0


def cmd_record(args: argparse.Namespace) -> int:
    """Live run that also saves every response to a replayable record."""
    kinds = tuple(k.strip() for k in args.kinds.split(",") if k.strip())
    models = tuple(m.strip() for m in (args.models or "").split(",") if m.strip())
    if not models:
        _print("error: --models is required (use a free model id to keep it at zero cost)")
        return 2

    api_key = load_api_key(args.key_file)
    if not api_key:
        _print(f"error: no API key found. Set {KEY_ENV} or put it in {args.key_file}.")
        return 2

    try:
        live = build_provider("openrouter", api_key=api_key, base_url=args.base_url)
    except ProviderError as error:
        _print(f"error: {error}")
        return 2

    routers = [m for m in models if _is_router(m)]
    if routers and not args.allow_router:
        _print(f"error: {routers[0]!r} is a router, not a model. It picks a different")
        _print("       free model per request, so the six members would not be compared")
        _print("       under equal conditions. Use a pinned ':free' id, or pass --allow-router.")
        return 2

    recorder = RecordingProvider(live)
    base_url = getattr(live, "base_url", "") or ""
    config = RunConfig(
        provider="record",
        models=models,
        kinds=kinds,
        max_queries_per_kind=args.limit,
        max_tokens=args.max_tokens,
        ranking_max_tokens=args.max_tokens,
        collective=not args.no_collective,
    )
    _print(f"provider: {base_url} (key loaded, value not shown)")
    _print(f"preflight: probing {len(models)} model(s) with one request each")
    ok, _ = _preflight(live, models, force=args.skip_preflight)
    if not ok:
        return 2
    _print("recording: every response is captured for replay")

    runner = CouncilRunner(
        recorder, config, progress=_print,
        source={"kind": "record", "base_url": base_url, "models": list(models)},
    )
    try:
        run, code = _run_and_write(runner, args)
    except ValueError as error:
        _print(f"error: {error}")
        return 2

    record = build_record(
        name=args.name,
        entries=recorder.entries,
        config=config,
        provider=base_url,
        base_url=base_url,
        note=args.note,
    )
    path = record.save(Path(args.records_dir))
    _print(f"wrote {path} ({len(recorder.entries)} unique requests, "
           f"{recorder.duplicates} repeated)")
    if recorder.duplicates > 1:
        _print(f"note: {recorder.duplicates} repeated requests reused identical prompts; "
               "each distinct request is stored once")
    if run.failures:
        _print("warning: the record contains failed calls; replay will reproduce them as failures")
        _print("         (that is honest, but it will not make a failed run succeed)")
    _print(f"next: python3 -m council_engine.cli replay {args.name}")
    return code


def cmd_replay(args: argparse.Namespace) -> int:
    """Re-run the identical protocol from a record. No network, no key."""
    try:
        path = resolve_record(args.record, Path(args.records_dir))
        record = load_record(path)
    except (FileNotFoundError, ValueError) as error:
        _print(f"error: {error}")
        return 2

    from .codex import digest as current_digest

    if record.codex_digest != current_digest():
        _print("error: the record was made with a different codex "
               f"({record.codex_digest[:12]} vs {current_digest()[:12]}).")
        _print("       Re-record, or check out the codex version the record was made with.")
        _print("       Replaying across a codex change would compare two different councils.")
        return 2

    _print(f"replay source: {path}")
    _print(f"record: {summarise_record(record)}")

    replay = ReplayProvider(record.entries, strict=not args.lenient)
    config = record.to_run_config()
    if args.name:
        out_name = args.name
    else:
        out_name = f"{record.name}-replay"
    runner = CouncilRunner(
        replay, config, progress=_print,
        source={
            "kind": "replay",
            "record": path.name,
            "record_created": record.created,
            "record_provider": record.provider,
        },
    )
    try:
        run, code = _run_and_write(runner, argparse.Namespace(**{**vars(args), "name": out_name}))
    except ReplayMiss as error:
        _print(f"error: {error}")
        _print("       The record does not cover this configuration. Use --lenient to treat")
        _print("       misses as failures instead of stopping.")
        return 2
    _print(f"replay hits: {replay.hits}, misses: {replay.misses}")
    return code


def cmd_records(args: argparse.Namespace) -> int:
    directory = Path(args.records_dir)
    if not directory.exists():
        _print(f"no records yet ({directory}/ does not exist)")
        return 0
    paths = sorted(directory.glob("*.json"))
    if not paths:
        _print(f"no records in {directory}/")
        return 0
    for path in paths:
        try:
            record = load_record(path)
        except (ValueError, json.JSONDecodeError) as error:
            _print(f"{path.name}: INVALID — {error}")
            continue
        _print(summarise_record(record))
    return 0


def cmd_commit_record(args: argparse.Namespace) -> int:
    """Stage and locally commit a record. Does not push and does not open a PR."""
    try:
        path = resolve_record(args.record, Path(args.records_dir))
    except FileNotFoundError as error:
        _print(f"error: {error}")
        return 2
    try:
        record = load_record(path)
    except (ValueError, json.JSONDecodeError) as error:
        _print(f"error: record is invalid, refusing to commit — {error}")
        return 2

    message = args.message or (
        f"[v{_current_version()}] test: add recorded council run {record.name}\n\n"
        f"{len(record.entries)} recorded responses, {record.config.get('models')} "
        f"via {record.provider}.\nCodex {record.codex_digest[:12]}. Replay with:\n"
        f"  python3 -m council_engine.cli replay {record.name}"
    )
    ok, detail = commit_record(path, message=message, push=False)
    _print(detail)
    return 0 if ok else 1


# Reasoning models spend tokens on hidden reasoning before emitting any content.
# A 16-token probe makes them look dead: content is empty, finish_reason=length.
_PROBE_TOKENS = 300

ROUTER_IDS = {"openrouter/free", "openrouter/auto", "openrouter/auto-beta"}


def _is_router(model: str) -> bool:
    """Router ids pick a different model per request; unusable for a controlled study."""
    return (model or "").strip().lower() in ROUTER_IDS


def _current_version() -> str:
    try:
        pkg = json.loads(Path("package.json").read_text(encoding="utf-8"))
        parts = str(pkg.get("version", "0.1.0")).split(".")
        return f"{parts[0]}.{int(parts[1]):02d}.{int(parts[2]):03d}"
    except (OSError, ValueError, IndexError):
        return "0.01.001"




def _preflight(provider, models, *, force: bool) -> tuple[bool, list[dict]]:
    """Probe each model once before an expensive run.

    A dead model id fails every call identically. Discovering that on call 1 costs
    one request; discovering it on call 36 costs the whole daily free allowance.
    """
    results = []
    for model in models:
        response = provider.complete(
            model,
            "You are a connectivity probe. Reply with the single word: ready.",
            "Reply with the single word: ready.",
            max_tokens=_PROBE_TOKENS,
        )
        results.append({"model": model, "response": response})
        status = "ok" if response.ok else "FAIL"
        note = ""
        if response.finish_reason == "length" and response.had_reasoning:
            note = ("  [model reasoned but produced no answer within the probe budget; "
                    "it is reachable, but needs a higher --max-tokens for the real run]")
        _print(f"      preflight {status}  {model}"
               + ("" if response.ok else f"  ({response.error[:90]})") + note)
        if response.served_model:
            _print(f"        served by: {response.served_model}")
    failed = [r for r in results if not r["response"].ok]
    if failed and not force:
        first = failed[0]["response"]
        from .diagnose import classify

        diag = classify(first.error)
        _print("")
        _print("refusing to run: a model failed its probe, so every call would fail too.")
        _print(f"  model:  {failed[0]['model']}")
        _print(f"  class:  {diag.category}")
        _print(f"  cause:  {diag.cause}")
        _print(f"  fix:    {diag.fix}")
        _print("  use --skip-preflight to override (NOT recommended: it spends requests)")
        return False, results
    return True, results

def cmd_doctor(args: argparse.Namespace) -> int:
    """One cheap call to prove the endpoint, key, and model actually work.

    Run this before a full experiment: it costs one request instead of forty-eight.
    """
    api_key = load_api_key(args.key_file)
    if not api_key:
        _print(f"FAIL  key: none found. Set {KEY_ENV} or put it in {args.key_file}.")
        return 2
    ok, problem, fix = validate_key_shape(api_key)
    if not ok:
        _print(f"FAIL  key: {problem}")
        _print(f"      fix: {fix}")
        _print("      Nothing was sent; this saves a failing request.")
        return 2
    _print(f"ok    key: shape valid ({len(api_key)} chars, prefix sk-or-v1-)")
    if _is_router(args.model):
        _print(f"WARN  model: {args.model!r} is a ROUTER, not a model.")
        _print("      It selects a different free model per request, so the six council")
        _print("      members would each be served by a different model. That silently")
        _print("      destroys the controlled comparison the experiment depends on.")
        _print("      Use one pinned id instead, e.g. 'deepseek/deepseek-chat-v3:free'.")
        if not args.allow_router:
            _print("      Refusing to continue. Pass --allow-router to override.")
            return 2

    try:
        provider = build_provider("openrouter", api_key=api_key, base_url=args.base_url)
    except ProviderError as error:
        _print(f"FAIL  endpoint: {error}")
        return 2
    _print(f"ok    endpoint: {getattr(provider, 'base_url', '(offline)')}")
    if hasattr(provider, "header_report"):
        _print(f"      {provider.header_report()}")

    _print(f"      trying model {args.model} ...")
    response = provider.complete(
        args.model,
        "You are a connectivity probe. Reply with the single word: ready.",
        "Reply with the single word: ready.",
        max_tokens=_PROBE_TOKENS,
    )
    if response.ok:
        _print(f"ok    model: replied {response.text[:60]!r} in {response.latency_ms} ms")
        _print("")
        _print("READY. The experiment should run. Next:")
        _print(f"  python3 -m council_engine.cli record --models {args.model} "
               "--kinds logical --limit 1 --name baseline")
        return 0

    from .diagnose import classify

    diag = classify(response.error)
    _print("FAIL  model: no usable response")
    _print(f"      error:  {response.error[:300]}")
    _print(f"      class:  {diag.category}")
    _print(f"      cause:  {diag.cause}")
    _print(f"      fix:    {diag.fix}")
    _print(f"      retryable: {'yes' if diag.retryable else 'no'}")
    _print("")
    _print("Do not run the full experiment until this passes; every call would fail the same way.")
    return 1


def cmd_models(args: argparse.Namespace) -> int:
    """List models currently free on the endpoint, straight from the API.

    Model ids change constantly. Guessing one from memory is how a run burns its
    whole daily allowance on 404s.
    """
    api_key = load_api_key(args.key_file)
    if not api_key:
        _print(f"error: no API key found. Set {KEY_ENV} or put it in {args.key_file}.")
        return 2

    base = args.base_url or os.environ.get(BASE_URL_ENV, "") or "https://openrouter.ai/api/v1"
    url = base.rstrip("/")
    if not url.endswith("/models"):
        url = url[:-len("/chat/completions")] if url.endswith("/chat/completions") else url
        url = f"{url}/models"

    request = urllib.request.Request(
        url, headers={"Authorization": f"Bearer {api_key}"}, method="GET"
    )
    try:
        with urllib.request.urlopen(request, timeout=30) as response:
            payload = json.loads(response.read().decode("utf-8", errors="replace"))
    except Exception as error:  # noqa: BLE001 - report, do not raise
        from .diagnose import classify

        diag = classify(f"{type(error).__name__}: {error}")
        _print(f"FAIL  could not list models from {url}")
        _print(f"      {type(error).__name__}: {error}")
        _print(f"      class: {diag.category}")
        _print(f"      fix:   {diag.fix}")
        return 1

    rows = payload.get("data") or []
    free = []
    for item in rows:
        pricing = item.get("pricing") or {}
        try:
            prompt = float(pricing.get("prompt", "1"))
            completion = float(pricing.get("completion", "1"))
        except (TypeError, ValueError):
            continue
        if prompt == 0 and completion == 0:
            free.append((item.get("id", ""), item.get("context_length") or 0))

    free.sort()
    _print(f"{len(free)} model(s) currently at zero cost on {url}")
    _print("")
    shown = free[: args.limit] if args.limit else free
    for model_id, context in shown:
        _print(f"  {model_id}   (context {context})")
    if args.limit and len(free) > args.limit:
        _print(f"  ... {len(free) - args.limit} more (raise --limit)")
    _print("")
    _print("Pick ONE id and copy it exactly. Do not use openrouter/free (a router).")
    if free:
        _print(f"Try: python3 -m council_engine.cli doctor --model {shown[0][0]!r}")
    return 0

def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(prog="council_engine", description="Deterministic Council Engine")
    sub = parser.add_subparsers(dest="command", required=True)

    p_codex = sub.add_parser("codex", help="print the seed codex")
    p_codex.add_argument("--json", action="store_true", help="no-op alias; codex is always text")
    p_codex.set_defaults(func=cmd_codex)

    p_members = sub.add_parser("members", help="list the six members born from the seed")
    p_members.add_argument("--json", action="store_true")
    p_members.set_defaults(func=cmd_members)

    p_queries = sub.add_parser("queries", help="list the fixed query set")
    p_queries.set_defaults(func=cmd_queries)

    p_verify = sub.add_parser("verify", help="verify the seed and member provenance")
    p_verify.set_defaults(func=cmd_verify)

    p_run = sub.add_parser("run", help="run the council experiment")
    p_run.add_argument("--provider", choices=["offline", "openrouter"], default="offline")
    p_run.add_argument("--models", default="", help="comma-separated OpenRouter model ids")
    p_run.add_argument("--kinds", default="logical,political_nature")
    p_run.add_argument("--limit", type=int, default=0, help="max queries per kind (0 = all)")
    p_run.add_argument("--max-tokens", type=int, default=600, help="token budget for all phases, including ranking (OpenRouter caps at 4096)")
    p_run.add_argument("--no-collective", action="store_true")
    p_run.add_argument("--out", default=str(DEFAULT_OUT))
    p_run.add_argument("--name", default="latest")
    p_run.add_argument("--key-file", default=str(DEFAULT_KEY_FILE))
    p_run.add_argument("--skip-preflight", action="store_true")
    p_run.add_argument(
        "--base-url",
        default="",
        help="Override the chat-completions endpoint (any OpenAI-compatible host). "
        "Defaults to OpenRouter; also read from COUNCIL_BASE_URL.",
    )
    p_run.set_defaults(func=cmd_run)

    p_rec = sub.add_parser("record", help="live run that saves responses for replay")
    p_rec.add_argument("--models", required=True, help="comma-separated model ids")
    p_rec.add_argument("--kinds", default="logical,political_nature")
    p_rec.add_argument("--limit", type=int, default=0)
    p_rec.add_argument("--max-tokens", type=int, default=600, help="token budget for all phases, including ranking (OpenRouter caps at 4096)")
    p_rec.add_argument("--no-collective", action="store_true")
    p_rec.add_argument("--out", default=str(DEFAULT_OUT))
    p_rec.add_argument("--name", default="live")
    p_rec.add_argument("--key-file", default=str(DEFAULT_KEY_FILE))
    p_rec.add_argument("--base-url", default="")
    p_rec.add_argument("--records-dir", default=str(RECORDS_DIR))
    p_rec.add_argument("--note", default="", help="short human note stored with the record")
    p_rec.add_argument("--allow-router", action="store_true")
    p_rec.add_argument("--skip-preflight", action="store_true",
                       help="run without probing each model first (spends requests blindly)")
    p_rec.set_defaults(func=cmd_record)

    p_rep = sub.add_parser("replay", help="re-run a recorded protocol with no network")
    p_rep.add_argument("record", help="record name (see `records`) or path to a .json")
    p_rep.add_argument("--out", default=str(DEFAULT_OUT))
    p_rep.add_argument("--name", default="", help="output name; defaults to <record>-replay")
    p_rep.add_argument("--records-dir", default=str(RECORDS_DIR))
    p_rep.add_argument("--lenient", action="store_true",
                       help="treat missing entries as failures instead of stopping")
    p_rep.set_defaults(func=cmd_replay)

    p_models = sub.add_parser("models", help="list models that are currently free")
    p_models.add_argument("--key-file", default=str(DEFAULT_KEY_FILE))
    p_models.add_argument("--base-url", default="")
    p_models.add_argument("--limit", type=int, default=40)
    p_models.set_defaults(func=cmd_models)

    p_doc = sub.add_parser("doctor", help="one cheap call to test endpoint, key, and model")
    p_doc.add_argument("--model", default="", help="model id to probe (required)")
    p_doc.add_argument("--key-file", default=str(DEFAULT_KEY_FILE))
    p_doc.add_argument("--base-url", default="")
    p_doc.add_argument("--allow-router", action="store_true",
                       help="proceed even if --model is a router id")
    p_doc.set_defaults(func=cmd_doctor)

    p_list = sub.add_parser("records", help="list recorded runs")
    p_list.add_argument("--records-dir", default=str(RECORDS_DIR))
    p_list.set_defaults(func=cmd_records)

    p_commit = sub.add_parser("commit-record", help="stage and locally commit a record")
    p_commit.add_argument("record", help="record name or path")
    p_commit.add_argument("--message", default="")
    p_commit.add_argument("--records-dir", default=str(RECORDS_DIR))
    p_commit.set_defaults(func=cmd_commit_record)
    return parser


def main(argv: list[str] | None = None) -> int:
    parser = build_parser()
    args = parser.parse_args(argv)
    if getattr(args, "command", "") == "doctor" and not args.model:
        _print("error: --model is required, for example --model deepseek/deepseek-chat-v3:free")
        return 2
    return int(args.func(args))


if __name__ == "__main__":
    sys.exit(main())
