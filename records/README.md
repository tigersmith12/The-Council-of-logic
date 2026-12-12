# Records

A record is one live run, saved so it can be replayed forever without network,
without a key, and without cost.

```bash
# 1. Live run that also saves every response (needs network + key)
python3 -m council_engine.cli record --models "deepseek/deepseek-chat-v3:free" \
  --kinds logical --limit 2 --name baseline

# 2. Re-run the identical protocol from the file, offline
python3 -m council_engine.cli replay baseline

# 3. List what exists
python3 -m council_engine.cli records

# 4. Commit the record locally (does not push, does not open a PR)
python3 -m council_engine.cli commit-record baseline
```

## What is stored

One file per record: a manifest (codex digest, provider, base URL, config, entry
count) plus responses keyed by a SHA-256 of the exact request — model, system
prompt, user prompt, and token cap. Prompts themselves are **not** stored, only a
120-character preview for auditing. Entries are sorted, so the file is stable in
git and diffs cleanly.

## Guarantees

- **Replay reproduces the run.** Same answers, same scores, same ranking. Only
  provenance differs: `config.provider` becomes `replay` and the report says so.
- **Replay is strict by default.** A request the record does not contain raises
  rather than silently becoming a failure, so a partial record cannot look like a
  completed run. Use `--lenient` to treat misses as recorded failures instead.
- **Codex changes are refused.** If the codex digest differs, replay stops rather
  than comparing two different councils.
- **Failures stay failures.** A recorded error replays as an error. Recording does
  not launder a bad run into a good one.
- **No secrets.** Every field is scrubbed on save, so a key cannot land in a
  committed file even if it reached an entry.

## Size

Roughly 1 KB per recorded response. A full 10-query run across six members is ~192
requests, so expect ~200 KB per record. That is small enough to commit, and the
reason records are the auditable artefact while `reports/` stays git-ignored.
