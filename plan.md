# The Council of Logic — Living Plan

> Active work plan. `project.md` is the stable definition; this file changes.

## Current status

- **Updated:** 2026-12-12
- **Current milestone:** Template adoption + seed codex + six-member protocol (complete)
- **Overall status:** ACTIVE — engine built and tested; live OpenRouter run blocked in this sandbox
- **Next checkpoint:** Owner runs the live OpenRouter experiment locally, then reviews results
- **Blockers / decisions needed:** See "Decisions needed" below

## Goals

- [x] Seed codex with a stated boundary against claims of absolute reasoning
- [x] Six equal parts, derived (not hand-written) into six members with provenance
- [x] Fixed logical and political-nature query sets
- [x] Isolation phase with identical input to every member
- [x] Introductions: each member to itself, then to the others
- [x] Independent ranking by each member, then collective ranking
- [x] OpenRouter provider, key handling, offline deterministic provider
- [x] Template governance files adapted to this project
- [ ] Live OpenRouter run executed and reviewed (owner machine)
- [ ] Decide whether any run report is published to the repo

## Work queue

### Now

- [ ] **Owner executes the live run** — Done when: `reports/live.json` exists with
      `"failures": 0` or a documented explanation of every failure.
- [ ] **Owner reviews model answers for coherence** — Done when: at least one member's
      answer is read in full and judged whether it actually reasons or only performs.

### Next

- [x] **Record and replay** — live runs can be captured and re-run offline,
      byte-identically, with no key. See `records/README.md`.
- [ ] **Judge-model separation** — Done when: ranking uses a different model than the
      one being scored, with a test proving it cannot self-score.
- [ ] **Repeat-run stability check** — Done when: two runs at temperature 0 are diffed
      and the observed variance is reported honestly (free endpoints are not stable).
- [ ] **Human spot-check rubric** — Done when: a human scores 3 answers and the
      disagreement with model judges is recorded.

### Later / optional

- [ ] Publish a curated run report — Reason to defer: a single run is not evidence of
      the method working; better after the stability check.
- [ ] Six independent provider adapters — Reason to defer: one provider is enough to
      test the thesis; six adds cost without adding proof.

## Completed

- 2026-12-12 — Verified `council_engine/` did **not** exist in this session despite the
  prior handoff; rebuilt from scratch rather than assuming.
- 2026-12-12 — Verified GitHub access (`gh` as `tigersmith12`) and located
  `ai-workspace-template`; cloned and read it before adapting.
- 2026-12-12 — Verified OpenRouter is unreachable from this sandbox (TLS refused on all
  attempts); built an offline provider so the pipeline is testable anyway.
- 2026-12-12 — Codex, six members, providers, scoring, runner, report, CLI.
- 2026-12-12 — Record/replay: `record`, `replay`, `records`, `commit-record`. 82 tests
  pass, including a test proving a replay reproduces the live run body exactly.
- 2026-12-12 — 45 standard-library tests pass (isolation, determinism, secret scrubbing,
  failure handling, birth tampering).

## Risks and open questions

| Risk / question | Impact | Mitigation / owner / due point |
|---|---|---|
| Six members share one base model; divergence comes only from mandate prompts | Results may show conflated output that looks like consensus | Judge separation + honest reporting of base-model identity |
| Free OpenRouter endpoints change or rate-limit without notice | A run fails mid-way | Failures counted and reported; `--limit` for cheap probes |
| Rubric is model-judged, not truth-tested | Scores measure conformance, not correctness | Stated in `project.md` §8; human spot-check queued |
| "Absolute and unbiased" is not achievable | Owner may read the boundary as a downgrade | Boundary is explicit in codex §0 and in the README |
| A key was pasted into chat | Exposure in conversation history | Rotate at OpenRouter if this transcript is shared |

## Decisions needed

1. **Merge to `main` vs. version line** — implemented as `main` per your instruction,
   with a documented switch back. Confirm you want it to stay that way.
2. **Which free models** — I cannot reach OpenRouter to list current free ids, so the
   CLI takes them as a parameter rather than hard-coding a stale list.
3. **Publishing run artefacts** — git-ignored by default. Confirm whether any run should
   be committed as recorded evidence.

## Decisions made during the work

| Date | Decision | Reason / consequence |
|---|---|---|
| 2026-12-12 | Codex expressed as 6 Articles × 4 clauses | Equal parts must be verifiable, not asserted; `equal_parts()` checks clause counts |
| 2026-12-12 | Engine uses only the Python standard library | Zero install friction; `urllib` is enough for one POST endpoint |
| 2026-12-12 | Offline provider returns text marked synthetic | Pipeline must be testable without pretending a model answered |
| 2026-12-12 | Failed calls score zero and are counted | Prevents "no answer" from reading as "no objection" |
| 2026-12-12 | Reports git-ignored | Model output should not enter history by accident |

## Handoff notes

- **What changed:** Full engine, tests, template governance files, secret scaffolding.
- **What should happen next:** Load the real key into `.env.local`, run one cheap probe
  (`--limit 1 --kinds logical`), inspect `reports/*.md`, then run the full set.
- **Useful commands:** see `docs/OPENROUTER.md` and `project.md` §7.
