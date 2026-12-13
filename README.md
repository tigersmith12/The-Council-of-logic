# The Council of Logic

A deterministic **Council Engine**: one seed codex, partitioned into six equal Articles,
born into six members — **Frame, Evidence, Possibility, Challenge, Impact, Action** — and
run through a fixed protocol of isolation, self-introduction, peer introduction,
independent ranking, and collective ranking.

It is a rule-based orchestration tool. The model, when one is used, is a provider behind
the architecture, not the architecture itself.

> **On the word "unbiased":** no procedure produces absolute or unbiased reasoning, and
> this project does not claim to. The codex's Section 0 states the limit, and the engine
> refuses to run if that section is removed. What the codex does is make its own rules
> public, symmetric, and checkable, so a reader can point at the clause that was broken.

## Quick start

No dependencies. Python 3.10+. Standard library only.

```bash
# Prove the seed and the six members are real
python3 -m council_engine.cli verify

# See the six members and their fingerprints
python3 -m council_engine.cli members

# Exercise the whole pipeline with no network and no key
python3 -m council_engine.cli run --provider offline --kinds logical --limit 1

# Run the tests
python3 -m unittest discover -s tests -t . -p 'test_*.py' -v
```

## Record once, replay forever

A live run can be captured and then re-run offline, with no key and no cost,
producing the identical report. This is how the engine is developed and audited
without depending on network access:

```bash
# Prove the endpoint, key, and model work — one call, not forty-eight
python3 -m council_engine.cli doctor --model "<free-model-id>"

python3 -m council_engine.cli record --models "<free-model-id>" --limit 2 --name baseline
python3 -m council_engine.cli replay baseline        # offline, no key
python3 -m council_engine.cli records                # list
python3 -m council_engine.cli commit-record baseline # local commit, no push
```

Details: [`records/README.md`](records/README.md).

The offline provider returns text explicitly labelled as synthetic. It proves the
mechanics; it does not pretend to reason.

## Run it against real models

```bash
cp .env.example .env.local      # then put your real key in .env.local
python3 -m council_engine.cli run --provider openrouter \
  --models "deepseek/deepseek-chat-v3-0324:free" \
  --kinds logical,political_nature --name live
```

Full instructions, model selection, and failure modes: [`docs/OPENROUTER.md`](docs/OPENROUTER.md).

## The claims this engine can actually defend

1. **One seed, six parts.** Every member is derived from the same codex digest. The
   Articles are equal by clause count, checked at runtime, not asserted in prose.
2. **Identical input during isolation.** All six members receive byte-identical prompts
   in the isolation phase. A test enforces it.
3. **Failures are visible.** An empty, errored, or synthetic response scores zero and is
   counted. It can never be mistaken for agreement.
4. **Failures explain themselves.** Every failed run reports the cause and the fix,
   not just a count. `doctor` catches a broken endpoint in one call.
5. **Replay is faithful.** A recorded run replays byte-identically offline; only
   the provenance line changes to say it was a replay. A test enforces this.

## What it does not claim

- That the rubric measures truth. It measures conformance to six stated criteria, judged
  by models.
- That temperature 0 makes a run reproducible across endpoints.
- That ten queries constitute evidence.

[`docs/METHOD.md`](docs/METHOD.md) covers the limitations in full.

## How a run works

```text
seed      the codex is validated: 6 Articles, 4 clauses each, digest recorded
birth     six members derived; verify_birth() rejects tampering, extras, divergence
isolation each member answers every query alone, with identical input
self      each member is introduced to its own mandate and its likely error
peers     each member is introduced to the other five and their jurisdictions
ranking   each member scores the others on the fixed rubric; ties break by id
collective one body, disagreement preserved rather than averaged away
```

Output: `reports/<name>.json` (schema `council-engine/run/1`) and a Markdown report
rendered from that same JSON. Reports are git-ignored by default.

## Layout

| Path | Purpose |
|---|---|
| `council_engine/` | the engine: codex, members, providers, scoring, runner, report, CLI |
| `tests/` | 103 standard-library tests, no network |
| `records/` | committed, replayable runs (key-scrubbed) |
| `docs/` | `OPENROUTER.md` runbook, `METHOD.md` limitations |
| `project.md` | stable project definition |
| `plan.md` | living plan and decisions |
| `AGENTS.md` | working agreement for AI agents on this repo |
| `GITHUB.md` | branch, PR, version, and approval workflow |

## Repository workflow

Adapted from [`tigersmith12/ai-workspace-template`](https://github.com/tigersmith12/ai-workspace-template).
Work happens on the workspace branch and merges to `main` after the owner approves;
CI passing is not approval. See [`GITHUB.md`](GITHUB.md) for the one rule this project
changes from the template default.

## Secrets

`.env.local` holds the key locally and is git-ignored. The only tracked key file is
`.env.example`, containing a placeholder. CI fails if a real-looking OpenRouter key or a
local env file is committed. If a key is ever committed, rotate it — deleting the commit
does not remove it from history.

## License

No license is selected yet. Choose one before redistributing.
