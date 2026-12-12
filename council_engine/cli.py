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
from pathlib import Path

from .codex import BOUNDARY, CODEX_VERSION, seed_codex
from .members import derive_members, members_table, verify_birth
from .providers import KEY_ENV, ProviderError, build_provider, load_api_key
from .queries import ALL_QUERIES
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
    p_run.add_argument("--max-tokens", type=int, default=600)
    p_run.add_argument("--no-collective", action="store_true")
    p_run.add_argument("--out", default=str(DEFAULT_OUT))
    p_run.add_argument("--name", default="latest")
    p_run.add_argument("--key-file", default=str(DEFAULT_KEY_FILE))
    p_run.add_argument(
        "--base-url",
        default="",
        help="Override the chat-completions endpoint (any OpenAI-compatible host). "
        "Defaults to OpenRouter; also read from COUNCIL_BASE_URL.",
    )
    p_run.set_defaults(func=cmd_run)
    return parser


def main(argv: list[str] | None = None) -> int:
    parser = build_parser()
    args = parser.parse_args(argv)
    return int(args.func(args))


if __name__ == "__main__":
    sys.exit(main())
