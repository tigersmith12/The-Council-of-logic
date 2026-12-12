# Agent Working Agreement

> Adapted from `tigersmith12/ai-workspace-template` for The Council of Logic.
> The project owner's explicit instructions override this file.

## Start each session

1. Read `README.md`, `project.md`, and `plan.md` before changing anything.
2. Check the branch, working tree, and test status. Do not assume a previous session's
   files, dependencies, or key exist.
3. Inspect the real implementation before describing it. Several prior sessions have
   claimed a `council_engine/` existed when it did not.
4. Identify the requested outcome and acceptance criteria. If an ambiguity would change
   the result materially, ask instead of guessing.

## Project-specific rules

- **Never claim the codex is absolute or unbiased.** The codex's Section 0 states its
  own limit and `codex.validate()` enforces the wording. Any text, README line, commit
  message, or report that promises perfect reasoning is a defect.
- **Never commit a key.** `.env.local`, `.env`, and `secrets/` are git-ignored. Only
  `.env.example` with a placeholder is tracked. When a key is supplied in conversation,
  it goes into `.env.local` and nowhere else — not into code, tests, docs, or commits.
- **Never weaken isolation to make a run easier.** All six members must receive
  identical input in the isolation phase. `tests/test_runner.py` enforces this.
- **Never let a failure become a pass.** Empty, errored, or synthetic responses score
  zero and are counted in `failures`. Do not filter them out of the report to make
  results look cleaner.
- **No partisan politics.** The `political_nature` queries are about the governance of
  inquiry. Do not add queries about real governments, parties, elections, or officials.

## Make focused changes

- Smallest coherent change. No unrelated refactors or rewrites.
- Preserve the run schema (`council-engine/run/1`) unless the change requires a bump.
- Keep the engine standard-library only. Adding a dependency needs a stated reason.
- Bound anything that waits or grows: retries, timeouts, query counts, token caps.

## Correctness and tests

- Every change to `codex.py`, `scoring.py`, `providers.py`, or `runner.py` needs a test.
- Tests never touch the network, a real key, or a paid service. Use `ScriptedProvider`
  or `OfflineProvider`.
- Run `python3 -m unittest discover -s tests -t . -p 'test_*.py'` before reporting done.
  If something could not be run, say so plainly.

## Repository and user control

- Commit and push only when the owner asks. Do not change repository settings,
  branch protection, or release tags without explicit instruction.
- Do not discard unrelated user work. Inspect before replacing files.
- CI passing is not approval. The owner approves.

## Finish with a useful handoff

State what changed, the commands run and their real results, what remains unverified,
and what decision the owner needs to make next.
