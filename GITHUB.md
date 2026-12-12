# GitHub Workflow — adapted for this repository

> Adapted from `tigersmith12/ai-workspace-template`. The template's default is a
> version-line branch (`v0.01`) as the PR base. **This project's owner has directed
> that work merge to `main`**, so that one rule is changed here and the template
> default is documented rather than silently inherited.

## What this repository does

| Rule | Template default | This repository |
|---|---|---|
| Merge target | version-line branch `v0.01` | `main` (owner decision, 2026-12-12) |
| Workspace branch | `arena/<session>-<slug>` | same, unchanged |
| PR title | `[v0.01.001] type: summary` | same |
| Version file | `package.json` (`0.1.1` ↔ `v0.01.001`) | same, Node used only for the checker |
| Approval | owner approves before merge | same |

The validator in `scripts/check-naming.mjs` still rejects a PR base of `main` by
default. Because this project intentionally targets `main`, CI passes
`--allow-main-base` for **this repository only** (it is keyed on the repository full
name in `.github/workflows/branch-naming.yml`, so copied copies stay strict).

If the owner later prefers the version-line model, create `v0.01`, change the workflow
back to strict mode, and protect `v0.01` instead of `main`.

## The flow

1. Work on the assigned workspace branch (for Arena, `arena/<session>-<slug>`). Keep
   its name; do not rename it.
2. Commit there. Do not push unapproved commits straight to `main`.
3. Open a PR into `main` using the next PR slot in the title.
4. Owner reviews and approves. CI green is not approval.
5. Merge after approval, then advance the PR slot.

```text
PR 1 title: [v0.01.001] feat: add the seed codex and six members
PR 2 title: [v0.01.002] fix: handle an empty model response
```

## Version format

`v<M>.<MM>.<PPP>` — `v0.01.001` is slot 1 of line `v0.01`; `.999` rolls to `v0.02.001`.
`package.json` holds the matching SemVer without padding (`0.1.1` ↔ `v0.01.001`).

Allowed PR types: `feat`, `fix`, `perf`, `refactor`, `docs`, `test`, `build`, `chore`,
`exp`, `release`.

## Helper commands

```bash
npm run check:naming                                  # version + branch
npm run branch:suggest -- feat add-seed-codex         # suggested PR title
npm run version:next                                  # advance one PR slot
npm test                                              # run the Python test suite
```

Increment the version once per PR, not once per commit.

## Secrets

- `.env.example` is the only tracked key file. It contains a placeholder.
- `.env.local` holds the real key and is git-ignored.
- If a key is ever committed, rotate it at OpenRouter immediately — deleting the commit
  is not sufficient, because the value stays in history and in any fork or clone.

## Releases and tags

Optional. Tag `v0.01.001` only after the owner approves a release, and only when the tag
matches `package.json`. The template's rule holds here: this file does not decide what
`main` means for anyone else's repository.
