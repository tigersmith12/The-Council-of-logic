"""Tests for failure diagnosis.

A failed run must tell the operator *why*, not just that it failed.
"""

import unittest

from council_engine.diagnose import advice, classify, summarise_failures
from council_engine.report import render_markdown


class ClassifyTests(unittest.TestCase):
    def test_the_actual_sandbox_error_is_network_not_auth(self):
        # The real error seen when openrouter.ai is unreachable.
        error = "URLError: <urlopen error TLS/SSL connection has been closed (EOF) (_ssl.c:997)>"
        diag = classify(error)
        self.assertEqual(diag.category, "network")
        self.assertNotEqual(diag.category, "auth")
        self.assertIn("curl", diag.fix)

    def test_ssl_variants(self):
        for error in ("SSL_ERROR_SYSCALL", "ssl handshake failure", "SSL: CERTIFICATE_VERIFY_FAILED"):
            self.assertEqual(classify(error).category, "network", error)

    def test_auth_errors_are_distinguished(self):
        self.assertEqual(classify("HTTP 401: invalid api key").category, "auth")
        self.assertEqual(classify("HTTP 403: forbidden").category, "auth")
        self.assertFalse(classify("HTTP 401").retryable)

    def test_retired_model_is_request_not_network(self):
        diag = classify("HTTP 404: model not found")
        self.assertEqual(diag.category, "request")
        self.assertIn(":free", diag.fix)

    def test_rate_limit_is_retryable(self):
        diag = classify("HTTP 429: rate limited")
        self.assertEqual(diag.category, "rate-limit")
        self.assertTrue(diag.retryable)

    def test_payment_required(self):
        self.assertEqual(classify("HTTP 402: insufficient credit").category, "billing")

    def test_empty_choices(self):
        self.assertEqual(classify("no choices in response: {}").category, "upstream")

    def test_unknown_error_stays_honest(self):
        diag = classify("something nobody has seen")
        self.assertEqual(diag.category, "unknown")
        self.assertIn("Read the raw error", diag.fix)

    def test_empty_error(self):
        self.assertEqual(classify("").category, "unknown")


def failed_run(error, count=6):
    return {
        "L1": {
            "responses": {
                f"member-{i}": {"failed": True, "error": error} for i in range(1, count + 1)
            }
        }
    }


class SummariseTests(unittest.TestCase):
    def test_groups_identical_errors(self):
        summary = summarise_failures(failed_run("HTTP 429: slow down"))
        self.assertEqual(summary["total"], 6)
        self.assertEqual(summary["distinct"], 1)
        self.assertEqual(summary["groups"][0]["count"], 6)

    def test_dominant_cause_reported(self):
        answers = failed_run("HTTP 429: slow down", 5)
        answers["L1"]["responses"]["extra"] = {"failed": True, "error": "HTTP 401"}
        summary = summarise_failures(answers)
        self.assertEqual(summary["distinct"], 2)
        self.assertEqual(summary["dominant_category"], "rate-limit")

    def test_successes_are_ignored(self):
        answers = {
            "L1": {
                "responses": {
                    "member-1": {"failed": False, "error": ""},
                    "member-2": {"failed": True, "error": "HTTP 500"},
                }
            }
        }
        self.assertEqual(summarise_failures(answers)["total"], 1)

    def test_missing_error_text_is_described(self):
        summary = summarise_failures({"L1": {"responses": {"m": {"failed": True}}}})
        self.assertIn("empty or synthetic", summary["groups"][0]["error"])

    def test_no_failures_gives_empty_summary(self):
        summary = summarise_failures({"L1": {"responses": {"m": {"failed": False}}}})
        self.assertEqual(summary["total"], 0)
        self.assertEqual(summary["groups"], [])
        self.assertEqual(advice(summary), "")


class AdviceTests(unittest.TestCase):
    def test_single_cause_is_stated_plainly(self):
        text = advice(summarise_failures(failed_run("HTTP 401")))
        self.assertIn("one cause", text)
        self.assertIn("auth", text)

    def test_multiple_causes_are_not_collapsed(self):
        answers = failed_run("HTTP 401", 3)
        answers["L1"]["responses"]["x"] = {"failed": True, "error": "HTTP 429"}
        text = advice(summarise_failures(answers))
        self.assertIn("distinct causes", text)


class ReportTests(unittest.TestCase):
    def test_report_renders_the_error_text(self):
        payload = {
            "config": {"provider": "openrouter", "models": ["m"]},
            "codex_digest": "a" * 64,
            "calls": 6,
            "failures": 6,
            "members": [],
            "answers": failed_run("URLError: TLS/SSL connection has been closed (EOF)"),
            "introductions": {},
            "peer_introductions": {},
            "rankings": {},
            "collective": {},
        }
        md = render_markdown(payload)
        self.assertIn("## Why the failures happened", md)
        self.assertIn("TLS/SSL connection has been closed", md)
        self.assertIn("Likely cause", md)
        self.assertIn("network", md)

    def test_successful_run_has_no_failure_section(self):
        payload = {
            "config": {"provider": "offline", "models": []},
            "codex_digest": "a" * 64,
            "calls": 1,
            "failures": 0,
            "members": [],
            "answers": {"L1": {"responses": {"m": {"failed": False, "text": "ok"}}}},
            "introductions": {},
            "peer_introductions": {},
            "rankings": {},
            "collective": {},
        }
        self.assertNotIn("Why the failures happened", render_markdown(payload))


if __name__ == "__main__":
    unittest.main()


class DoctorTests(unittest.TestCase):
    """`doctor` must fail loudly and cheaply before an expensive run."""

    def _args(self, model="m:free"):
        import argparse
        return argparse.Namespace(model=model, key_file="/nonexistent", base_url="")

    def test_missing_key_fails_fast(self):
        import io, contextlib
        from unittest import mock
        from council_engine import cli

        buf = io.StringIO()
        with mock.patch.dict("os.environ", {}, clear=True), contextlib.redirect_stdout(buf):
            code = cli.cmd_doctor(self._args())
        self.assertEqual(code, 2)
        self.assertIn("FAIL  key", buf.getvalue())

    def test_success_reports_ready(self):
        import io, contextlib
        from unittest import mock
        from council_engine import cli
        from council_engine.providers import ModelResponse

        class Ok:
            base_url = "https://x/api/v1/chat/completions"
            def complete(self, *a, **k):
                return ModelResponse(model="m", text="ready", ok=True, latency_ms=12)

        buf = io.StringIO()
        with mock.patch.dict("os.environ", {"OPENROUTER_API_KEY": "sk-or-v1-" + "c" * 64}), \
             mock.patch.object(cli, "build_provider", return_value=Ok()), \
             contextlib.redirect_stdout(buf):
            code = cli.cmd_doctor(self._args())
        self.assertEqual(code, 0)
        self.assertIn("READY", buf.getvalue())

    def test_failure_reports_cause_and_stops(self):
        import io, contextlib
        from unittest import mock
        from council_engine import cli
        from council_engine.providers import ModelResponse

        class Down:
            base_url = "https://x"
            def complete(self, *a, **k):
                return ModelResponse(model="m", text="", ok=False,
                                     error="HTTP 401: invalid key")

        buf = io.StringIO()
        with mock.patch.dict("os.environ", {"OPENROUTER_API_KEY": "sk-or-v1-" + "d" * 64}), \
             mock.patch.object(cli, "build_provider", return_value=Down()), \
             contextlib.redirect_stdout(buf):
            code = cli.cmd_doctor(self._args())
        out = buf.getvalue()
        self.assertEqual(code, 1)
        self.assertIn("auth", out)
        self.assertIn("Do not run the full experiment", out)


class KeyShapeTests(unittest.TestCase):
    """A key that cannot work must be rejected before a request is spent."""

    GOOD = "sk-or-v1-" + "a" * 64

    def test_valid_key_passes(self):
        from council_engine.providers import validate_key_shape
        self.assertTrue(validate_key_shape(self.GOOD)[0])

    def test_rejects_missing_prefix(self):
        from council_engine.providers import validate_key_shape
        ok, problem, fix = validate_key_shape("abcdef123456")
        self.assertFalse(ok)
        self.assertIn("sk-or-v1-", problem)
        self.assertTrue(fix)

    def test_rejects_placeholder(self):
        from council_engine.providers import validate_key_shape
        ok, problem, _ = validate_key_shape("sk-or-v1-REPLACE_WITH_YOUR_OWN_KEY")
        self.assertFalse(ok)
        self.assertIn("placeholder", problem)

    def test_rejects_truncated(self):
        from council_engine.providers import validate_key_shape
        self.assertFalse(validate_key_shape("sk-or-v1-abc")[0])

    def test_rejects_empty(self):
        from council_engine.providers import validate_key_shape
        self.assertFalse(validate_key_shape("")[0])

    def test_problem_text_never_contains_the_key(self):
        from council_engine.providers import validate_key_shape
        secret = "sk-or-v1-" + "z" * 64 + "  # trailing"
        ok, problem, fix = validate_key_shape(secret)
        self.assertNotIn("z" * 20, problem + fix)

    def test_clean_key_handles_human_paste_errors(self):
        from council_engine.providers import clean_key
        self.assertEqual(clean_key("OPENROUTER_API_KEY=" + self.GOOD), self.GOOD)
        self.assertEqual(clean_key('"' + self.GOOD + '"'), self.GOOD)
        self.assertEqual(clean_key(self.GOOD + "  # mine"), self.GOOD)
        self.assertEqual(clean_key("  " + self.GOOD + "\n"), self.GOOD)

    def test_cleaned_env_line_then_validates(self):
        from council_engine.providers import clean_key, validate_key_shape
        messy = "OPENROUTER_API_KEY=" + self.GOOD
        self.assertTrue(validate_key_shape(clean_key(messy))[0])

    def test_missing_header_error_is_classified_and_distinct_from_rejected(self):
        from council_engine.diagnose import classify
        missing = classify('HTTP 401: {"error":{"message":"Missing Authentication header"}}')
        rejected = classify("HTTP 401: invalid api key")
        self.assertEqual(missing.category, "auth")
        self.assertEqual(rejected.category, "auth")
        # The causes must differ, because the fixes differ: "the header never
        # arrived" is a transport problem; "credentials rejected" is a key problem.
        self.assertNotEqual(missing.cause, rejected.cause)
        self.assertIn("no authorization header", missing.cause.lower())
        self.assertIn("proxy", missing.fix.lower())
        self.assertNotIn("proxy", rejected.fix.lower())


class AllPhaseFailureTests(unittest.TestCase):
    def test_ranking_failure_reported_when_isolation_succeeds(self):
        from council_engine.diagnose import summarise_run_failures
        payload = {
            "config": {"provider": "record", "models": []},
            "codex_digest": "a" * 64, "calls": 2, "failures": 1,
            "answers": {"L1": {"responses": {"m": {"ok": True, "failed": False}}}},
            "rankings": {"per_query": {"L1": {"judges": {
                "member-1": {"ok": False, "error": "empty completion: finish_reason=length"}
            }}}},
        }
        summary = summarise_run_failures(payload)
        self.assertEqual(summary["total"], 1)
        self.assertIn("finish_reason=length", summary["groups"][0]["error"])
        report = render_markdown(payload)
        self.assertIn("1 of 2 calls failed", report)
        self.assertIn("finish_reason=length", report)

    def test_all_phases_counted_once(self):
        from council_engine.diagnose import summarise_run_failures
        failure = {"ok": False, "failed": True, "error": "failure"}
        payload = {
            "answers": {"L1": {"responses": {"m": failure}}},
            "introductions": {"m": failure}, "peer_introductions": {"m": failure},
            "rankings": {"per_query": {"L1": {"judges": {"m": failure}}}},
            "collective": {"L1": {"contributions": [failure]}, "_aggregate": {}},
        }
        self.assertEqual(summarise_run_failures(payload)["total"], 5)
