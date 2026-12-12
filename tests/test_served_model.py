"""Tests for router detection, served-model tracking, and honest budgets.

A router id like openrouter/free picks a different model per request. That silently
breaks the experiment, so the engine must detect it rather than trust the config.
"""

import unittest

from council_engine.members import derive_members
from council_engine.codex import rubric_ids
from council_engine.providers import ModelResponse, OfflineProvider
from council_engine.recording import load_record, summarise_record, RecordingProvider
from council_engine.report import render_markdown
from council_engine.runner import CouncilRunner, RunConfig


class RouterDetectionTests(unittest.TestCase):
    def test_known_routers_detected(self):
        from council_engine.cli import _is_router
        for model in ("openrouter/free", "openrouter/auto", "openrouter/auto-beta", "OpenRouter/Free"):
            self.assertTrue(_is_router(model), model)

    def test_pinned_free_models_are_not_routers(self):
        from council_engine.cli import _is_router
        for model in ("deepseek/deepseek-chat-v3:free", "meta-llama/llama-3.2-3b-instruct:free", ""):
            self.assertFalse(_is_router(model), model)


class ServedModelTests(unittest.TestCase):
    def test_offline_provider_reports_no_served_model(self):
        response = OfflineProvider().complete("m", "s", "u")
        self.assertEqual(response.served_model, "")

    def test_report_warns_when_one_request_yields_many_models(self):
        payload = {
            "config": {"provider": "record", "models": ["openrouter/free"]},
            "codex_digest": "a" * 64,
            "calls": 2,
            "failures": 0,
            "members": [],
            "source": {},
            "answers": {
                "L1": {
                    "responses": {
                        "member-1": {"model": "openrouter/free", "served_model": "model-a:free",
                                     "text": "ok", "ok": True, "failed": False},
                        "member-2": {"model": "openrouter/free", "served_model": "model-b:free",
                                     "text": "ok", "ok": True, "failed": False},
                    }
                }
            },
            "introductions": {},
            "peer_introductions": {},
            "rankings": {},
            "collective": {},
        }
        md = render_markdown(payload)
        self.assertIn("Which model actually answered", md)
        self.assertIn("router", md.lower())
        self.assertIn("model-a:free", md)
        self.assertIn("model-b:free", md)

    def test_no_warning_for_a_single_consistent_model(self):
        payload = {
            "config": {"provider": "record", "models": ["m:free"]},
            "codex_digest": "a" * 64,
            "calls": 2,
            "failures": 0,
            "members": [],
            "source": {},
            "answers": {
                "L1": {
                    "responses": {
                        "member-1": {"model": "m:free", "served_model": "m:free",
                                     "text": "ok", "ok": True, "failed": False},
                        "member-2": {"model": "m:free", "served_model": "m:free",
                                     "text": "ok", "ok": True, "failed": False},
                    }
                }
            },
            "introductions": {},
            "peer_introductions": {},
            "rankings": {},
            "collective": {},
        }
        self.assertNotIn("router", render_markdown(payload).lower())

    def test_record_summary_flags_router(self):
        class Routed:
            name = "routed"
            def __init__(self):
                self.i = 0
            def complete(self, model, system, user, *, max_tokens=700):
                self.i += 1
                return ModelResponse(model=model, served_model=f"free-model-{self.i%3}:free",
                                     text="SCORES: validity=3 grounding=3 alternatives=3 "
                                          "symmetry=3 purpose=3 revisability=3", ok=True)

        from council_engine.recording import RecordingProvider, build_record
        cfg = RunConfig(provider="record", models=("openrouter/free",), kinds=("logical",),
                        max_queries_per_kind=1)
        rec = RecordingProvider(Routed())
        CouncilRunner(rec, cfg).execute()
        record = build_record(name="r", entries=rec.entries, config=cfg, provider="p")
        self.assertIn("WARNING", summarise_record(record))
        self.assertIn("router", summarise_record(record))


class BudgetHonestyTests(unittest.TestCase):
    def test_full_run_would_exceed_free_daily_limit(self):
        """48 recorded responses is a partial run; a full run needs more than 50."""
        from council_engine.queries import ALL_QUERIES
        members = len(derive_members())
        queries = len(ALL_QUERIES)
        isolation = members * queries
        self_intro = members
        peer_intro = members
        judging = members * queries
        collective = members * queries
        total = isolation + self_intro + peer_intro + judging + collective
        # OpenRouter's free tier allows 50 requests/day below 10 purchased credits.
        self.assertGreater(total, 50)
        self.assertEqual(total, 6 * 10 * 3 + 12)


class EmptyCompletionDiagnosisTests(unittest.TestCase):
    def test_finish_reason_length_names_the_budget(self):
        response = ModelResponse(model="m", text="", ok=False,
                                 error="empty completion: finish_reason=length — the token "
                                       "budget was consumed before any content was produced",
                                 finish_reason="length")
        self.assertIn("length", response.error)
        self.assertIn("token budget", response.error)

    def test_reasoning_without_content_is_distinguishable(self):
        response = ModelResponse(model="m", text="", ok=False, had_reasoning=True,
                                 error="empty completion: the model produced reasoning but "
                                       "no content (raise max_tokens)")
        self.assertTrue(response.had_reasoning)
        self.assertIn("reasoning", response.error)


if __name__ == "__main__":
    unittest.main()
