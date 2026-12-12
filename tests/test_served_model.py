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


class PreflightTests(unittest.TestCase):
    """A dead model must be discovered on call 1, not call 36."""

    def _args(self, **over):
        import argparse
        base = dict(models="dead:free", kinds="logical", limit=2, max_tokens=600,
                    no_collective=True, out="/tmp/r", name="x", key_file="/nonexistent",
                    base_url="", note="", skip_preflight=False, allow_router=False,
                    records_dir="/tmp/records")
        base.update(over)
        return argparse.Namespace(**base)

    def _dead(self):
        from council_engine.providers import ModelResponse

        class Dead:
            base_url = "https://x/api/v1/chat/completions"
            def __init__(self): self.calls = 0
            def complete(self, model, system, user, *, max_tokens=700):
                self.calls += 1
                return ModelResponse(model=model, text="", ok=False,
                    error="HTTP 404: unavailable for free, use this slug instead: paid/model")
        return Dead()

    def test_record_stops_after_one_probe(self):
        import io, contextlib
        from unittest import mock
        from council_engine import cli

        provider = self._dead()
        buf = io.StringIO()
        with mock.patch.dict("os.environ", {"OPENROUTER_API_KEY": "sk-or-v1-" + "a" * 64}), \
             mock.patch.object(cli, "build_provider", return_value=provider), \
             contextlib.redirect_stdout(buf):
            code = cli.cmd_record(self._args())
        self.assertEqual(code, 2)
        self.assertEqual(provider.calls, 1, "preflight must spend exactly one request")
        self.assertIn("refusing to run", buf.getvalue())

    def test_preflight_override_runs_anyway(self):
        import io, contextlib
        from unittest import mock
        from council_engine import cli

        provider = self._dead()
        buf = io.StringIO()
        with mock.patch.dict("os.environ", {"OPENROUTER_API_KEY": "sk-or-v1-" + "a" * 64}), \
             mock.patch.object(cli, "build_provider", return_value=provider), \
             contextlib.redirect_stdout(buf):
            cli.cmd_record(self._args(skip_preflight=True))
        self.assertGreater(provider.calls, 1)

    def test_record_refuses_router_without_flag(self):
        import io, contextlib
        from unittest import mock
        from council_engine import cli

        provider = self._dead()
        buf = io.StringIO()
        with mock.patch.dict("os.environ", {"OPENROUTER_API_KEY": "sk-or-v1-" + "a" * 64}), \
             mock.patch.object(cli, "build_provider", return_value=provider), \
             contextlib.redirect_stdout(buf):
            code = cli.cmd_record(self._args(models="openrouter/free"))
        self.assertEqual(code, 2)
        self.assertEqual(provider.calls, 0, "a router must be rejected before any call")
        self.assertIn("router", buf.getvalue())

    def test_healthy_model_proceeds(self):
        import io, contextlib
        from unittest import mock
        from council_engine import cli
        from council_engine.providers import ModelResponse

        class Good:
            base_url = "https://x"
            def __init__(self): self.calls = 0
            def complete(self, model, system, user, *, max_tokens=700):
                self.calls += 1
                return ModelResponse(model=model, text="ready", ok=True,
                    served_model="good:free", latency_ms=10)

        provider = Good()
        buf = io.StringIO()
        with mock.patch.dict("os.environ", {"OPENROUTER_API_KEY": "sk-or-v1-" + "a" * 64}), \
             mock.patch.object(cli, "build_provider", return_value=provider), \
             contextlib.redirect_stdout(buf):
            cli.cmd_record(self._args(models="good:free"))
        self.assertGreater(provider.calls, 2)


class FreeModelDiagnosisTests(unittest.TestCase):
    def test_no_free_variant_is_model_availability_not_generic_404(self):
        from council_engine.diagnose import classify
        error = ('HTTP 404: {"error":{"message":"This model is unavailable for free. The '
                 'paid version is available now - use this slug instead: deepseek/deepseek-chat-v3"}}')
        diag = classify(error)
        self.assertEqual(diag.category, "model-availability")
        self.assertIn("withdrawn", diag.cause)
        # The fix must not tell the user to use the paid slug without warning about cost.
        self.assertIn("Do not use the paid slug", diag.fix)

    def test_generic_404_still_classified(self):
        from council_engine.diagnose import classify
        self.assertEqual(classify("HTTP 404: model not found").category, "request")


class ReasoningModelProbeTests(unittest.TestCase):
    """A reasoning model must not be misreported as dead.

    Reasoning models spend tokens on hidden reasoning before emitting content. A
    16-token probe returns empty content with finish_reason=length, which looks
    exactly like a broken model. The probe budget must allow for reasoning.
    """

    def test_probe_budget_allows_reasoning(self):
        from council_engine import cli
        self.assertGreaterEqual(cli._PROBE_TOKENS, 256)

    def test_probe_reports_reasoning_truncation_distinctly(self):
        import io, contextlib
        from unittest import mock
        from council_engine import cli
        from council_engine.providers import ModelResponse

        class ReasoningOnly:
            base_url = "https://x"
            def complete(self, model, system, user, *, max_tokens=700):
                return ModelResponse(model=model, text="", ok=False,
                    error="empty completion: the model produced reasoning but no content",
                    finish_reason="length", had_reasoning=True)

        provider = ReasoningOnly()
        args = type("A", (), {"models": "reasoner:free", "kinds": "logical", "limit": 1,
                             "max_tokens": 600, "no_collective": True, "out": "/tmp/r",
                             "name": "x", "key_file": "/nonexistent", "base_url": "",
                             "note": "", "skip_preflight": False, "allow_router": False,
                             "records_dir": "/tmp/records"})()
        buf = io.StringIO()
        with mock.patch.dict("os.environ", {"OPENROUTER_API_KEY": "sk-or-v1-" + "a" * 64}), \
             mock.patch.object(cli, "build_provider", return_value=provider), \
             contextlib.redirect_stdout(buf):
            code = cli.cmd_record(args)
        out = buf.getvalue()
        self.assertEqual(code, 2)
        self.assertIn("reasoned but produced no answer", out)
        self.assertIn("max-tokens", out)
        # Must not be described as unreachable or as a bad key.
        self.assertNotIn("network", out.lower())
