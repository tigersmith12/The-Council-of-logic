# Reports

Run artefacts (`*.json`, `*.md`) are written here by `python -m council_engine.cli run`
and are git-ignored by default, so a run never commits machine output or model text
by accident. Use `--out` to write elsewhere.

To publish a specific run deliberately, copy the two files to a tracked path and say
in the commit message that they are recorded evidence, including the codex digest and
the exact models used.
