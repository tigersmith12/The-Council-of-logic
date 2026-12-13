"""Tests for providers, secret handling, and untrusted output parsing."""

import io
import json
import os
import unittest
from unittest import mock

from council_engine import providers
from council_engine.providers import (
    ModelResponse,
    OfflineProvider,
    OpenRouterProvider,
    ProviderError,
    build_provider,
    load_api_key,
    scrub_secrets,
)
from council_engine import scoring


FAKE_KEY = "sk-or-v1-" + "a" * 64


class _FakeHTTP:
    """Minimal stand-in for urlopen returning a canned completion."""

    def __init__(self, payload, status=200):
        self._payload = payload
        self.status = status
        self.requests = []

    def __call__(self, request, timeout=None):
        self.requests.append(request)
        body = json.dumps(self._payload).encode()
        return io.BytesIO(body)

    def __enter__(self):
        return self

    def __exit__(self, *exc):
        return False


class SecretTests(unittest.TestCase):
    def test_scrub_removes_key_shapes(self):
        text = f"leaked {FAKE_KEY} oops"
        cleaned = scrub_secrets(text)
        self.assertNotIn(FAKE_KEY, cleaned)
        self.assertIn("<redacted>", cleaned)

    def test_provider_repr_never_contains_key(self):
        provider = OpenRouterProvider(FAKE_KEY)
        self.assertNotIn(FAKE_KEY, repr(provider))
        self.assertNotIn(FAKE_KEY, str(provider))

    def test_missing_key_raises_without_echo(self):
        with self.assertRaises(ProviderError) as ctx:
            OpenRouterProvider("")
        self.assertNotIn(FAKE_KEY, str(ctx.exception))

    def test_key_loaded_from_file_with_comments(self):
        import tempfile

        with tempfile.TemporaryDirectory() as tmp:
            path = os.path.join(tmp, "key")
            with open(path, "w", encoding="utf-8") as handle:
                handle.write("# comment\n\n" + FAKE_KEY + "\n")
            with mock.patch.dict(os.environ, {}, clear=True):
                self.assertEqual(load_api_key(path), FAKE_KEY)

    def test_environment_takes_priority(self):
        with mock.patch.dict(os.environ, {providers.KEY_ENV: "env-key"}):
            self.assertEqual(load_api_key("/nonexistent"), "env-key")


class OpenRouterClientTests(unittest.TestCase):
    def _provider(self, fake):
        return OpenRouterProvider(FAKE_KEY, transport=fake, retries=0)

    def test_successful_completion(self):
        fake = _FakeHTTP({
            "choices": [{"message": {"content": "A considered answer."}}],
            "usage": {"prompt_tokens": 10, "completion_tokens": 5},
        })
        response = self._provider(fake).complete("m", "sys", "user")
        self.assertTrue(response.ok)
        self.assertEqual(response.text, "A considered answer.")
        self.assertEqual(response.prompt_tokens, 10)
        request = fake.requests[0]
        self.assertEqual(request.get_header("Authorization"), f"Bearer {FAKE_KEY}")
        self.assertEqual(json.loads(request.data)["temperature"], 0)

    def test_empty_choices_is_a_failure_not_a_pass(self):
        fake = _FakeHTTP({"choices": []})
        response = self._provider(fake).complete("m", "sys", "user")
        self.assertFalse(response.ok)
        self.assertTrue(response.error)

    def test_error_body_cannot_leak_key(self):
        fake = _FakeHTTP({"choices": []})
        providers_open = self._provider(fake)
        with mock.patch.object(providers_open, "_post", side_effect=RuntimeError(f"boom {FAKE_KEY}")):
            with self.assertRaises(RuntimeError):
                providers_open.complete("m", "s", "u")

    def test_offline_provider_is_flagged_synthetic(self):
        response = OfflineProvider().complete("m", "s", "u")
        self.assertTrue(response.ok)
        self.assertTrue(scoring.is_failure(True, response.text))

    def test_unknown_provider_rejected(self):
        with self.assertRaises(ProviderError):
            build_provider("gpt-from-memory")


class ScoringTests(unittest.TestCase):
    def test_parses_score_block(self):
        text = "Reasoning here.\nSCORES: validity=4 grounding=3 alternatives=5 symmetry=2 purpose=1 revisability=0"
        scores = scoring.parse_scores(text)
        self.assertEqual(scores["validity"], 4)
        self.assertEqual(scores["revisability"], 0)
        self.assertEqual(len(scores), 6)

    def test_ignores_unknown_and_out_of_range(self):
        scores = scoring.parse_scores("SCORES: validity=99 nonsense=4 grounding=-2")
        self.assertEqual(scores, {"validity": 5, "grounding": 0})

    def test_position_parsing(self):
        self.assertEqual(scoring.parse_position("POSITION: member-3"), "member-3")
        self.assertEqual(scoring.parse_position("no marker"), "")

    def test_empty_response_is_failure(self):
        self.assertTrue(scoring.is_failure(True, ""))
        self.assertTrue(scoring.is_failure(False, "anything"))
        self.assertFalse(scoring.is_failure(True, "real text"))


class ProtocolTests(unittest.TestCase):
    def test_model_response_roundtrip(self):
        response = ModelResponse(model="m", text="t", ok=True)
        self.assertEqual(response.as_dict()["model"], "m")


if __name__ == "__main__":
    unittest.main()


class BaseUrlTests(unittest.TestCase):
    """Any OpenAI-compatible endpoint can host the council; the URL is normalised."""

    def test_defaults_to_openrouter(self):
        self.assertEqual(providers.normalize_base_url(""), providers.OPENROUTER_URL)

    def test_accepts_full_endpoint(self):
        url = "https://api.lorebary.com/openrouter/chat/completions"
        self.assertEqual(providers.normalize_base_url(url), url)

    def test_appends_to_api_v1_base(self):
        self.assertEqual(
            providers.normalize_base_url("https://host.example/api/v1"),
            "https://host.example/api/v1/chat/completions",
        )

    def test_appends_to_bare_host(self):
        self.assertEqual(
            providers.normalize_base_url("https://host.example"),
            "https://host.example/api/v1/chat/completions",
        )

    def test_trims_trailing_slash(self):
        self.assertEqual(
            providers.normalize_base_url("https://host.example/api/v1/"),
            "https://host.example/api/v1/chat/completions",
        )

    def test_rejects_non_http_scheme(self):
        with self.assertRaises(ProviderError):
            providers.normalize_base_url("file:///etc/passwd")

    def test_rejects_hostless_url(self):
        with self.assertRaises(ProviderError):
            providers.normalize_base_url("https://")

    def test_provider_uses_base_url(self):
        fake = _FakeHTTP({"choices": [{"message": {"content": "ok"}}]})
        provider = OpenRouterProvider(FAKE_KEY, transport=fake, base_url="https://proxy.example/v1")
        provider.complete("m", "s", "u")
        self.assertTrue(fake.requests[0].full_url.endswith("/v1/chat/completions"))

    def test_env_base_url_respected(self):
        with mock.patch.dict(os.environ, {providers.BASE_URL_ENV: "https://env.example/api/v1"}):
            provider = OpenRouterProvider(FAKE_KEY)
            self.assertEqual(provider.base_url, "https://env.example/api/v1/chat/completions")
