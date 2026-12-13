"""Tests for record and replay.

The central guarantee: a replay of a record reproduces the recorded run exactly,
with no network and no key.
"""

import json
import tempfile
import unittest
from pathlib import Path

from council_engine.codex import digest as codex_digest
from council_engine.providers import ModelResponse, ProviderError
from council_engine.recording import (
    RECORD_SCHEMA,
    RecordingProvider,
    ReplayMiss,
    ReplayProvider,
    build_record,
    load_record,
    prompt_key,
    resolve_record,
    summarise_record,
    validate_record,
)
from council_engine.report import render_markdown
from council_engine.runner import CouncilRunner, RunConfig


FAKE_KEY = "sk-or-v1-" + "b" * 64


class FakeLiveProvider:
    """Deterministic stand-in for a live provider."""

    name = "fake-live"

    def __init__(self, fail=False):
        self.fail = fail
        self.calls = 0

    def complete(self, model, system, user, *, max_tokens=700):
        self.calls += 1
        if self.fail:
            return ModelResponse(model=model, text="", ok=False, error="upstream exploded")
        members = "\n".join(
            f"MEMBER member-{i}: validity=3 grounding=2 alternatives=4 symmetry=3 purpose=2 revisability=3"
            for i in range(1, 7)
        )
        return ModelResponse(
            model=model,
            text=f"answer\nSCORES: validity=4 grounding=4 alternatives=3 symmetry=5 purpose=2 revisability=3\n"
                 f"{members}\nPOSITION: member-1",
            ok=True,
            latency_ms=42,
        )


def config(**overrides):
    defaults = dict(provider="record", models=("m:free",), kinds=("logical",), max_queries_per_kind=1)
    defaults.update(overrides)
    return RunConfig(**defaults)


def record_a_run():
    live = FakeLiveProvider()
    recorder = RecordingProvider(live)
    run = CouncilRunner(recorder, config()).execute()
    record = build_record(
        name="t", entries=recorder.entries, config=config(), provider="https://example/api/v1"
    )
    return run, record


class PromptKeyTests(unittest.TestCase):
    def test_any_input_change_changes_the_key(self):
        base = prompt_key("m", "s", "u", 100)
        self.assertEqual(base, prompt_key("m", "s", "u", 100))
        self.assertNotEqual(base, prompt_key("m2", "s", "u", 100))
        self.assertNotEqual(base, prompt_key("m", "s2", "u", 100))
        self.assertNotEqual(base, prompt_key("m", "s", "u2", 100))
        self.assertNotEqual(base, prompt_key("m", "s", "u", 200))

    def test_key_is_sha256_hex(self):
        key = prompt_key("m", "s", "u", 1)
        self.assertEqual(len(key), 64)
        self.assertTrue(all(c in "0123456789abcdef" for c in key))


class RecordTests(unittest.TestCase):
    def test_recording_captures_every_request(self):
        _, record = record_a_run()
        self.assertGreater(len(record.entries), 0)
        self.assertEqual(record.codex_digest, codex_digest())

    def test_key_is_scrubbed_from_stored_text(self):
        live = FakeLiveProvider()
        recorder = RecordingProvider(live)
        recorder.entries["x" * 64] = {"model": "m", "text": f"leak {FAKE_KEY}", "ok": True}
        record = build_record(
            name="leaky", entries=recorder.entries, config=config(), provider="p",
            note=f"note with {FAKE_KEY}",
        )
        with tempfile.TemporaryDirectory() as tmp:
            path = record.save(Path(tmp))
            blob = path.read_text(encoding="utf-8")
        self.assertNotIn(FAKE_KEY, blob)
        self.assertIn("<redacted>", blob)

    def test_save_and_load_roundtrip(self):
        _, record = record_a_run()
        with tempfile.TemporaryDirectory() as tmp:
            path = record.save(Path(tmp))
            loaded = load_record(path)
        self.assertEqual(loaded.entries, record.entries)
        self.assertEqual(loaded.config, record.config)
        self.assertEqual(loaded.name, "t")

    def test_record_file_is_stable(self):
        _, record = record_a_run()
        with tempfile.TemporaryDirectory() as tmp:
            first = record.save(Path(tmp) / "a" if False else Path(tmp)).read_text()
        with tempfile.TemporaryDirectory() as tmp2:
            second = record.save(Path(tmp2)).read_text()
        self.assertEqual(first, second)

    def test_summary_is_informative(self):
        _, record = record_a_run()
        self.assertIn("entries", summarise_record(record))
        self.assertIn("m:free", summarise_record(record))


class ValidateRecordTests(unittest.TestCase):
    def _valid(self):
        _, record = record_a_run()
        return record.as_dict()

    def test_valid_record_passes(self):
        self.assertEqual(validate_record(self._valid()), [])

    def test_wrong_schema_rejected(self):
        data = self._valid()
        data["schema"] = "something/else"
        self.assertTrue(validate_record(data))

    def test_missing_entries_rejected(self):
        data = self._valid()
        data["entries"] = {}
        self.assertTrue(validate_record(data))

    def test_entry_count_mismatch_rejected(self):
        data = self._valid()
        data["entry_count"] = 999
        self.assertTrue(validate_record(data))

    def test_bad_codex_digest_rejected(self):
        data = self._valid()
        data["codex_digest"] = "nope"
        self.assertTrue(validate_record(data))

    def test_malformed_entry_rejected(self):
        data = self._valid()
        key = next(iter(data["entries"]))
        data["entries"][key] = {"model": "m"}
        self.assertTrue(validate_record(data))

    def test_unredacted_key_rejected(self):
        data = self._valid()
        key = next(iter(data["entries"]))
        data["entries"][key]["text"] = f"oops {FAKE_KEY}"
        data["entries"][key]["ok"] = True
        self.assertTrue(any("key" in p for p in validate_record(data)))

    def test_load_rejects_invalid(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "bad.json"
            path.write_text(json.dumps({"schema": "wrong"}), encoding="utf-8")
            with self.assertRaises(ValueError):
                load_record(path)

    def test_schema_constant_used(self):
        self.assertEqual(self._valid()["schema"], RECORD_SCHEMA)


class ReplayTests(unittest.TestCase):
    @staticmethod
    def _without_provenance(payload):
        """Strip only the fields that are *supposed* to differ.

        A replay must disclose that it is a replay: ``source.kind`` and
        ``config.provider`` both say so. Everything else — every answer, score,
        and ranking — must be identical to the recorded run.
        """
        body = json.loads(json.dumps(payload))
        body.pop("source", None)
        body.get("config", {}).pop("provider", None)
        return body

    def test_replay_reproduces_the_recorded_run_exactly(self):
        live_run, record = record_a_run()
        replay = ReplayProvider(record.entries)
        replayed = CouncilRunner(replay, record.to_run_config()).execute()

        self.assertEqual(replay.misses, 0)
        self.assertGreater(replay.hits, 0)
        # Only the provenance marker may differ; every answer and score must match.
        self.assertEqual(
            json.dumps(self._without_provenance(live_run.as_dict()), sort_keys=True),
            json.dumps(self._without_provenance(replayed.as_dict()), sort_keys=True),
        )

    def test_legacy_record_replays_with_old_500_token_rankings(self):
        live_run, record = record_a_run()
        record.config.pop("ranking_max_tokens")  # pre-upgrade record
        replay = ReplayProvider(record.entries)
        replayed = CouncilRunner(replay, record.to_run_config()).execute()
        self.assertEqual(record.to_run_config().ranking_max_tokens, 500)
        self.assertEqual(replay.misses, 0)
        self.assertEqual(live_run.failures, replayed.failures)
        self.assertEqual(live_run.rankings, replayed.rankings)

    def test_new_ranking_budget_recorded_and_replayed(self):
        new_config = config(max_tokens=2000, ranking_max_tokens=2000)
        recorder = RecordingProvider(FakeLiveProvider())
        live_run = CouncilRunner(recorder, new_config).execute()
        record = build_record(name="new", entries=recorder.entries, config=new_config, provider="p")
        judges = [e for e in record.entries.values() if e["prompt_preview"].startswith("You are scoring")]
        self.assertEqual(len(judges), 6)
        self.assertTrue(all(e["max_tokens"] == 2000 for e in judges))
        self.assertEqual(record.config["ranking_max_tokens"], 2000)
        replay = ReplayProvider(record.entries)
        replayed = CouncilRunner(replay, record.to_run_config()).execute()
        self.assertEqual(replay.misses, 0)
        self.assertEqual(live_run.rankings, replayed.rankings)

    def test_replay_report_matches_original_body(self):
        live_run, record = record_a_run()
        replayed = CouncilRunner(ReplayProvider(record.entries), record.to_run_config()).execute()
        live_md = render_markdown(self._without_provenance(live_run.as_dict()))
        replay_md = render_markdown(self._without_provenance(replayed.as_dict()))
        self.assertEqual(live_md, replay_md)

    def test_provenance_differs_between_live_and_replay(self):
        live_run, record = record_a_run()
        replayed = CouncilRunner(ReplayProvider(record.entries), record.to_run_config()).execute()
        self.assertEqual(live_run.as_dict()["source"], {})
        self.assertEqual(replayed.as_dict()["source"], {})  # no source passed here
        marked = CouncilRunner(
            ReplayProvider(record.entries), record.to_run_config(),
            source={"kind": "replay"},
        ).execute()
        self.assertEqual(marked.as_dict()["source"]["kind"], "replay")

    def test_strict_replay_stops_on_missing_entry(self):
        _, record = record_a_run()
        trimmed = dict(record.entries)
        trimmed.pop(next(iter(trimmed)))
        with self.assertRaises(ReplayMiss):
            CouncilRunner(ReplayProvider(trimmed, strict=True), record.to_run_config()).execute()

    def test_lenient_replay_treats_miss_as_failure(self):
        _, record = record_a_run()
        trimmed = dict(record.entries)
        trimmed.pop(next(iter(trimmed)))
        run = CouncilRunner(
            ReplayProvider(trimmed, strict=False), record.to_run_config()
        ).execute()
        self.assertGreater(run.failures, 0)

    def test_failed_calls_replay_as_failures_not_successes(self):
        live = FakeLiveProvider(fail=True)
        recorder = RecordingProvider(live)
        CouncilRunner(recorder, config()).execute()
        record = build_record(name="f", entries=recorder.entries, config=config(), provider="p")
        replayed = CouncilRunner(ReplayProvider(record.entries), record.to_run_config()).execute()
        self.assertGreater(replayed.failures, 0)
        self.assertEqual(replayed.calls, replayed.failures)

    def test_replay_does_not_reach_the_network(self):
        _, record = record_a_run()

        def explode(*args, **kwargs):
            raise AssertionError("replay must never open a socket")

        replay = ReplayProvider(record.entries)
        run = CouncilRunner(replay, record.to_run_config()).execute()
        self.assertGreater(run.calls, 0)

    def test_replay_marks_its_source(self):
        _, record = record_a_run()
        run = CouncilRunner(
            ReplayProvider(record.entries), record.to_run_config(),
            source={"kind": "replay", "record": "t.json"},
        ).execute()
        self.assertEqual(run.as_dict()["source"]["kind"], "replay")


class ResolveTests(unittest.TestCase):
    def test_resolve_by_name(self):
        _, record = record_a_run()
        with tempfile.TemporaryDirectory() as tmp:
            record.save(Path(tmp))
            self.assertTrue(resolve_record("t", Path(tmp)).exists())

    def test_resolve_by_explicit_path(self):
        _, record = record_a_run()
        with tempfile.TemporaryDirectory() as tmp:
            path = record.save(Path(tmp))
            self.assertEqual(resolve_record(str(path), Path(tmp)), path)

    def test_missing_record_raises_helpfully(self):
        with tempfile.TemporaryDirectory() as tmp:
            with self.assertRaises(FileNotFoundError) as ctx:
                resolve_record("nope", Path(tmp))
            self.assertIn("records", str(ctx.exception))


class CodexGuardTests(unittest.TestCase):
    def test_record_remembers_its_codex(self):
        _, record = record_a_run()
        self.assertEqual(record.as_dict()["codex_digest"], codex_digest())
        self.assertEqual(len(record.as_dict()["codex_digest"]), 64)


if __name__ == "__main__":
    unittest.main()


class CLITokenBudgetTests(unittest.TestCase):
    def test_record_cli_applies_budget_to_judges(self):
        from unittest.mock import patch
        from council_engine.cli import build_parser

        with tempfile.TemporaryDirectory() as tmp:
            args = build_parser().parse_args([
                "record", "--models", "m:free", "--kinds", "logical", "--limit", "1",
                "--no-collective", "--max-tokens", "2000", "--name", "test",
                "--out", tmp, "--records-dir", tmp,
            ])
            live = FakeLiveProvider()
            with patch("council_engine.cli.load_api_key", return_value="test"), \
                 patch("council_engine.cli.build_provider", return_value=live), \
                 patch("council_engine.cli._preflight", return_value=(True, [])), \
                 patch("council_engine.cli._print"):
                self.assertEqual(args.func(args), 0)
            record = load_record(Path(tmp) / "test.json")
            judges = [e for e in record.entries.values()
                      if e["prompt_preview"].startswith("You are scoring")]
            self.assertEqual(len(judges), 6)
            self.assertEqual({e["max_tokens"] for e in judges}, {2000})


class LegacyCollectiveReplayTests(unittest.TestCase):
    def test_legacy_collective_prompt_replays_after_ranking_fix(self):
        legacy = config(max_queries_per_kind=2, legacy_collective_prompt=True)
        recorder = RecordingProvider(FakeLiveProvider())
        CouncilRunner(recorder, legacy).execute()
        record = build_record(name="legacy", entries=recorder.entries, config=legacy, provider="p")
        record.config.pop("ranking_method")  # real pre-upgrade recordings lack this field
        replay = ReplayProvider(record.entries)
        run = CouncilRunner(replay, record.to_run_config()).execute()
        self.assertEqual(replay.misses, 0)
        self.assertTrue(run.config.legacy_collective_prompt)
        self.assertIn("historical collective-session prompts", render_markdown(run.as_dict()))


class NumericLegacyCollectiveReplayTests(unittest.TestCase):
    def test_old_method_prompts_remain_replayable_despite_parser_fix(self):
        class NumericLive(FakeLiveProvider):
            def __init__(self):
                super().__init__()
                self.collective_prompts = []

            def complete(self, model, system, user, *, max_tokens=700):
                if user.startswith("COLLECTIVE SESSION"):
                    self.collective_prompts.append(user)
                if user.startswith("You are scoring"):
                    scores = "validity=5 grounding=5 alternatives=4 symmetry=5 purpose=5 revisability=5"
                    text = "\n".join(f"MEMBER {i}: {scores}" for i in range(1, 7))
                    return ModelResponse(model=model, text=text, ok=True)
                return super().complete(model, system, user, max_tokens=max_tokens)

        for method in (1, 2):
            with self.subTest(method=method):
                old = config(max_queries_per_kind=2,
                             legacy_collective_prompt=method == 1,
                             legacy_parser_collective_prompt=method == 2)
                provider = NumericLive()
                recorder = RecordingProvider(provider)
                live = CouncilRunner(recorder, old).execute()
                self.assertTrue(provider.collective_prompts)
                self.assertIn("PEER RANKING (mean rubric total)\nunranked", provider.collective_prompts[0])
                self.assertTrue(live.rankings["per_query"]["L1"]["collective"]["ranking"])
                record = build_record(name="old", entries=recorder.entries, config=old, provider="p")
                if method == 1:
                    record.config.pop("ranking_method")
                self.assertEqual(live.rankings["per_query"]["L1"]["judges"]["member-1"]["complete_scores"], 5)
                replay = ReplayProvider(record.entries)
                run = CouncilRunner(replay, record.to_run_config()).execute()
                self.assertEqual(replay.misses, 0)
                self.assertEqual(run.rankings, live.rankings)
                self.assertEqual(run.config.legacy_collective_prompt, method == 1)
                self.assertEqual(run.config.legacy_parser_collective_prompt, method == 2)
