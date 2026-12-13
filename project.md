# The Council of Logic — Project Definition

> Stable reference for what this project is. Changing work lives in `plan.md`.

## 1. Purpose

- **What this project does:** Defines one seed codex — a constitution for unbiased reasoning — and derives six equal members from it (Frame, Evidence, Possibility, Challenge, Impact, Action). It then runs a fixed experimental protocol over them: isolated answers, introductions to self, introductions to each other, independent ranking, then collective ranking.
- **Who it is for:** The project owner, as an auditable reasoning instrument; and anyone who wants to inspect how a six-lens council behaves under identical input.
- **Primary outcomes:** A reproducible run report, a verifiable claim that all six members come from one seed, and honest reporting of where the method fails.

## 2. Scope and boundaries

- **In scope:** The seed codex, member derivation, the fixed query sets (logical + political-nature), the six-phase protocol, deterministic scoring and ranking, OpenRouter as a provider, offline dry-runs.
- **Out of scope:** Real-world government politics, elections, parties, or current events. "Political nature" here means the governance of inquiry — authority, consensus, purpose, dissent — not partisan politics.
- **Non-negotiable constraints:**
  - The engine must never claim its codex delivers "absolute" or unbiased reasoning. Section 0 of the codex states this limit, and `codex.validate()` fails if it is removed.
  - No API key, in any form, may be committed. Only `.env.example` with a placeholder is tracked.
  - A failed model call is a missing observation, never evidence of agreement.

## 3. Technology and runtime

- **Languages / frameworks:** Python 3.10+ (standard library only for the engine and tests). Node 22.6+ **only** for the optional template naming/version checker.
- **Supported platforms:** Linux, macOS, Windows with CPython 3.10+.
- **External services / models:** OpenRouter (`https://openrouter.ai/api/v1/chat/completions`) when `--provider openrouter` is used. Models are passed explicitly on the command line; free-tier model ids are supported and expected to change over time.
- **Configuration and secrets:** `OPENROUTER_API_KEY` in the environment, or a git-ignored `.env.local`. Template: `.env.example`.

## 4. Architecture overview

```
codex.py      seed codex: preamble, boundary, 6 Articles x 4 clauses, prohibitions, fixed rubric
              -> canonical JSON -> sha256 digest (provenance for every member)
members.py    birth: one member per Article, all carrying the full codex + one mandate
              verify_birth() rejects hand-edited, missing, extra, or diverged members
queries.py    fixed logical and political-nature query sets (no live data, no partisanship)
providers.py  OfflineProvider (deterministic, synthetic, labelled) | OpenRouterProvider
              key loading, key scrubbing, bounded retries, temperature 0
scoring.py    untrusted-text parsing -> clamped 0-5 rubric scores -> deterministic ranking
runner.py     phases: seed -> birth -> isolation -> self -> peers -> ranking -> collective
report.py     Markdown report from the same JSON payload (no second source of truth)
```

Data flow is one direction: config → provider calls → untrusted text → parsed scores → JSON → Markdown. Nothing reads a report back in.

## 5. Important paths

| Path | Responsibility |
|---|---|
| `council_engine/codex.py` | Seed codex, digest, rubric, score clamping, ranking |
| `council_engine/members.py` | Member derivation and birth verification |
| `council_engine/providers.py` | OpenRouter client, offline provider, secret handling |
| `council_engine/queries.py` | Fixed query sets and introduction prompts |
| `council_engine/runner.py` | Phase orchestration, isolation guarantees |
| `council_engine/report.py` | Markdown rendering |
| `council_engine/cli.py` | `verify`, `codex`, `members`, `queries`, `run` |
| `tests/` | 45 standard-library tests, no network |
| `docs/` | Method notes and the OpenRouter runbook |
| `council_engine/recording.py` | Record/replay of model calls, scrubbing, validation |
| `records/` | Committed, replayable runs (see `records/README.md`) |
| `reports/` | Run output, git-ignored except its README |

## 6. Data and compatibility

- **Persistent data / formats:** `reports/*.json` (`council-engine/run/1`) and `records/*.json` (`council-engine/record/1`). Markdown is derived from the run payload. A record replays to a byte-identical run body.
- **Compatibility requirements:** The run schema is versioned; changing field meanings requires a schema bump. Codex changes require a version bump, which changes the digest — old reports stay valid because they carry the digest they were produced under.
- **Safe failure:** Malformed model output parses to zero scores rather than a pass. Missing key exits 2 with a message that contains no key material. No queries selected raises instead of producing an empty "success".

## 7. Development commands

```text
Verify seed + birth:  python3 -m council_engine.cli verify
Show members:         python3 -m council_engine.cli members
Test:                 python3 -m unittest discover -s tests -t . -p 'test_*.py' -v
Dry run (no network): python3 -m council_engine.cli run --provider offline --kinds logical --limit 1
Live run:             python3 -m council_engine.cli run --provider openrouter --models <free-model-id>
Naming check:         npm run check:naming        (Node 22.6+, optional)
```

## 8. Quality and safety requirements

- **Tests:** Any change to codex, scoring, isolation, or provider handling needs a test. Tests must not use the network, a real key, or a paid service.
- **Isolation is a test, not a promise:** `tests/test_runner.py` asserts all six members receive byte-identical user prompts in the isolation phase and distinct system prompts.
- **Security:** Model output is untrusted data. Keys are scrubbed from any text that is stored or printed. `repr()` of the provider never contains the key.
- **Resource bounds:** Retries are capped, HTTP has a timeout, `max_tokens` is clamped to 4096, and the query set is fixed in size.
- **Honesty:** No claim that the rubric measures truth. It measures conformance to six stated criteria, judged by models, which is a weaker thing.

## 9. Decisions and terminology

- **Seed codex** — the single constitution from which members are derived.
- **Member / shard** — one of six, each holding one Article as primary mandate while inheriting the whole codex.
- **Article** — one sixth of the codex; equal by clause count, verified at runtime.
- **Political nature** — governance of inquiry (authority, consensus, purpose, dissent), explicitly not partisan politics.
- **Failure** — an empty, errored, or offline-synthetic response. Recorded and counted, never scored.

## 10. Ownership and review

- **Project owner / approver:** tigersmith12.
- **Requires explicit approval:** version-line changes, codex changes that alter the digest, publishing run artefacts, repository settings, releases.
