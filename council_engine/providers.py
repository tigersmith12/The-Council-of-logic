"""Model providers.

Only the standard library is used, so the project keeps zero runtime
dependencies. Two providers exist:

* ``OfflineProvider`` — deterministic, no network, used by tests and by the
  dry-run path. It does not fake intelligence; it returns clearly-labelled
  synthetic text so pipeline mechanics can be exercised without pretending a
  model answered.
* ``OpenRouterProvider`` — the real path. It requires OPENROUTER_API_KEY and
  network access to openrouter.ai.
"""

from __future__ import annotations

import hashlib
import json
import os
import re
import time
import urllib.error
import urllib.request
from dataclasses import dataclass
from typing import Protocol, Sequence

OPENROUTER_URL = "https://openrouter.ai/api/v1/chat/completions"
KEY_ENV = "OPENROUTER_API_KEY"
BASE_URL_ENV = "COUNCIL_BASE_URL"
OFFLINE_KEY_SENTINEL = "offline-provider"

# Keys are sk-or-v1-... ; this lets a leaked key be scrubbed from any text.
_KEY_PATTERN = re.compile(r"sk-or-v1-[0-9a-f]{32,}")


class ProviderError(RuntimeError):
    """Raised when a provider cannot be used. Message never contains the key."""


def scrub_secrets(text: str) -> str:
    """Remove anything matching an API-key shape before text is stored or shown."""
    return _KEY_PATTERN.sub("sk-or-v1-<redacted>", str(text))


@dataclass(frozen=True)
class ModelResponse:
    model: str
    text: str
    ok: bool
    error: str = ""
    latency_ms: int = 0
    prompt_tokens: int = 0
    completion_tokens: int = 0
    # The model that actually served the request. Router ids such as
    # "openrouter/free" pick a different model per request, so `model` (what we
    # asked for) is not necessarily what answered. Without this field the council
    # cannot tell whether its six members were served by six different models.
    served_model: str = ""
    finish_reason: str = ""
    had_reasoning: bool = False

    def as_dict(self) -> dict:
        return {
            "model": self.model,
            "served_model": self.served_model,
            "text": self.text,
            "ok": self.ok,
            "error": self.error,
            "latency_ms": self.latency_ms,
            "prompt_tokens": self.prompt_tokens,
            "completion_tokens": self.completion_tokens,
            "finish_reason": self.finish_reason,
            "had_reasoning": self.had_reasoning,
        }


class Provider(Protocol):
    name: str

    def complete(self, model: str, system: str, user: str, *, max_tokens: int = 700) -> ModelResponse:
        ...


PLACEHOLDER_MARKERS = ("REPLACE", "YOUR_OWN_KEY", "YOUR_KEY", "xxxx", "<", ">")


def clean_key(raw: str) -> str:
    """Normalise a key value pasted by a human.

    Handles the mistakes that actually happen: a whole ``KEY=value`` env line
    copied in, surrounding quotes, an inline ``# comment``, and stray whitespace.
    """
    value = (raw or "").strip()
    if not value:
        return ""
    # An entire env line: OPENROUTER_API_KEY=sk-or-v1-...
    if "=" in value and not value.startswith("sk-or-v1-"):
        value = value.split("=", 1)[1].strip()
    # Trailing inline comment
    for marker in (" #", "\t#"):
        if marker in value:
            value = value.split(marker, 1)[0].strip()
    # Surrounding quotes of any flavour
    value = value.strip().strip("\"'").strip()
    return value


def validate_key_shape(key: str) -> tuple[bool, str, str]:
    """Return (ok, problem, fix). Never includes the key itself in output."""
    if not key:
        return False, "no key value", f"Set {KEY_ENV} or put the key in .env.local."
    if not key.startswith("sk-or-v1-"):
        return (
            False,
            f"does not start with 'sk-or-v1-' (got {len(key)} chars starting {key[:6]!r})",
            "Copy only the key itself, not the surrounding 'OPENROUTER_API_KEY=' text or quotes.",
        )
    body = key[len("sk-or-v1-"):]
    if any(ch.isspace() for ch in key):
        return False, "contains whitespace", "Remove spaces or line breaks from the key."
    if not body:
        return False, "has no value after 'sk-or-v1-'", "The key was truncated when copied."
    if any(marker in key.upper() for marker in PLACEHOLDER_MARKERS):
        return (
            False,
            "is still the example placeholder from .env.example",
            "Replace the placeholder with your real key from openrouter.ai/keys.",
        )
    if len(body) < 32:
        return (
            False,
            f"looks truncated ({len(body)} chars after the prefix, expected 32+)",
            "Recopy the full key; a partial paste is the usual cause.",
        )
    return True, "", ""


def load_api_key(path: str | None = None) -> str:
    """Read the key from the environment first, then from a local key file.

    The value is normalised with clean_key(). The key is never logged and never
    written by this module.
    """
    value = clean_key(os.environ.get(KEY_ENV, ""))
    if value:
        return value
    if path and os.path.exists(path):
        with open(path, "r", encoding="utf-8") as handle:
            for line in handle:
                line = line.strip()
                if line and not line.startswith("#"):
                    return clean_key(line)
    return ""


class OfflineProvider:
    """Deterministic stand-in. Answers are synthetic and labelled as such."""

    name = OFFLINE_KEY_SENTINEL

    def complete(self, model: str, system: str, user: str, *, max_tokens: int = 700) -> ModelResponse:
        seed = hashlib.sha256(f"{model}|{system}|{user}".encode("utf-8")).hexdigest()
        score = int(seed[:8], 16) % 6
        body = (
            "[OFFLINE SYNTHETIC RESPONSE — not produced by a language model]\n"
            f"model: {model}\n"
            f"query digest: {seed[:12]}\n"
            "analysis: pipeline mechanics exercised without network access.\n"
            f"SCORES: validity={score} grounding={score} alternatives={score} "
            f"symmetry={score} purpose={score} revisability={score}\n"
            "POSITION: unranked (offline provider does not reason)."
        )
        return ModelResponse(model=model, text=body, ok=True)


class OpenRouterProvider:
    """Minimal OpenRouter chat-completions client with bounded retries."""

    name = "openrouter"

    def __init__(
        self,
        api_key: str,
        *,
        timeout: float = 60.0,
        retries: int = 2,
        backoff: float = 1.5,
        app_title: str = "The Council of Logic",
        app_referer: str = "https://github.com/tigersmith12/The-Council-of-logic",
        transport: object | None = None,
        base_url: str = "",
    ):
        if not api_key:
            raise ProviderError(
                f"{KEY_ENV} is not set. Copy .env.example to .env, put your key in, "
                "and load it into the environment. Do not commit .env."
            )
        self._api_key = api_key
        self.timeout = max(1.0, float(timeout))
        self.retries = max(0, int(retries))
        self.backoff = max(0.0, float(backoff))
        self.app_title = app_title
        self.app_referer = app_referer
        self._transport = transport or urllib.request.urlopen
        self.base_url = normalize_base_url(base_url or os.environ.get(BASE_URL_ENV, "") or OPENROUTER_URL)

    def header_report(self) -> str:
        """Describe the Authorization header without revealing the key."""
        header = f"Bearer {self._api_key}"
        return (
            f"Authorization header prepared: {len(header)} chars, "
            f"starts 'Bearer sk-or-v1-', key length {len(self._api_key)}"
        )

    def __repr__(self) -> str:  # never leak the key through repr/logs
        return f"OpenRouterProvider(base_url={self.base_url!r}, timeout={self.timeout}, retries={self.retries})"

    def _post(self, payload: dict) -> dict:
        data = json.dumps(payload).encode("utf-8")
        request = urllib.request.Request(
            self.base_url,
            data=data,
            headers={
                "Authorization": f"Bearer {self._api_key}",
                "Content-Type": "application/json",
                "HTTP-Referer": self.app_referer,
                "X-Title": self.app_title,
            },
            method="POST",
        )
        with self._transport(request, timeout=self.timeout) as response:
            raw = response.read().decode("utf-8", errors="replace")
        return json.loads(raw)

    def complete(self, model: str, system: str, user: str, *, max_tokens: int = 700) -> ModelResponse:
        payload = {
            "model": model,
            "messages": [
                {"role": "system", "content": system},
                {"role": "user", "content": user},
            ],
            "max_tokens": max(16, min(int(max_tokens), 4096)),
            "temperature": 0,
        }
        last_error = ""
        for attempt in range(self.retries + 1):
            started = time.monotonic()
            try:
                body = self._post(payload)
                latency = int((time.monotonic() - started) * 1000)
                choices = body.get("choices") or []
                if not choices:
                    last_error = scrub_secrets(f"no choices in response: {str(body)[:300]}")
                else:
                    choice = choices[0]
                    message = choice.get("message") or {}
                    text = message.get("content") or ""
                    # Some reasoning models put their output in a separate field and
                    # leave content empty. That is not a failure of the request; it is
                    # a truncation, and it needs a different fix.
                    reasoning = message.get("reasoning") or message.get("reasoning_content") or ""
                    finish = str(choice.get("finish_reason") or "")
                    usage = body.get("usage") or {}
                    served = str(body.get("model") or "") or model
                    error = ""
                    if not text.strip():
                        if finish == "length":
                            error = ("empty completion: finish_reason=length — the token "
                                     "budget was consumed before any content was produced")
                        elif finish == "content_filter":
                            error = ("empty completion: finish_reason=content_filter — the "
                                     "provider blocked the response")
                        elif reasoning:
                            error = ("empty completion: the model produced reasoning but no "
                                     "content (raise max_tokens)")
                        else:
                            error = f"empty completion (finish_reason={finish or 'none'})"
                    return ModelResponse(
                        model=model,
                        served_model=served,
                        text=scrub_secrets(text).strip(),
                        ok=bool(text.strip()),
                        error=error,
                        latency_ms=latency,
                        prompt_tokens=int(usage.get("prompt_tokens") or 0),
                        completion_tokens=int(usage.get("completion_tokens") or 0),
                        finish_reason=finish,
                        had_reasoning=bool(reasoning),
                    )
            except urllib.error.HTTPError as error:
                detail = ""
                try:
                    detail = error.read().decode("utf-8", errors="replace")[:300]
                except Exception:  # noqa: BLE001 - best effort only
                    detail = ""
                last_error = scrub_secrets(f"HTTP {error.code}: {detail}")
                if error.code == 401:
                    # Distinguish "header never arrived" from "credentials rejected":
                    # the operator needs to know which side to fix.
                    last_error += (
                        " [diagnostic: Authorization header WAS prepared with a "
                        f"{len(self._api_key)}-character key; if the server reports it as "
                        "missing, the header was stripped in transit]"
                    )
                if error.code in (400, 401, 403, 404):
                    break  # retrying will not fix a bad key or unknown model
            except (urllib.error.URLError, TimeoutError, OSError, json.JSONDecodeError) as error:
                last_error = scrub_secrets(f"{type(error).__name__}: {error}")
            if attempt < self.retries:
                time.sleep(self.backoff * (attempt + 1))
        return ModelResponse(model=model, text="", ok=False, error=last_error)


def normalize_base_url(url: str) -> str:
    """Return a full chat-completions endpoint from a user-supplied base URL.

    Accepts either the endpoint itself (``.../chat/completions``) or a bare base
    (``https://host/api/v1`` or ``https://host``). Only http(s) is allowed, so a
    mistyped scheme cannot make urllib read a local file.
    """
    raw = (url or "").strip().rstrip("/")
    if not raw:
        return OPENROUTER_URL
    if not raw.lower().startswith(("http://", "https://")):
        raise ProviderError("base URL must start with http:// or https://")
    path = raw.split("://", 1)[1]
    if not path.strip("/"):
        raise ProviderError("base URL must include a host")
    if raw.endswith("/chat/completions"):
        return raw
    if raw.endswith("/api/v1") or raw.endswith("/v1"):
        return f"{raw}/chat/completions"
    return f"{raw}/api/v1/chat/completions"


def build_provider(
    kind: str,
    *,
    api_key: str = "",
    transport: object | None = None,
    base_url: str = "",
) -> Provider:
    if kind == "offline":
        return OfflineProvider()
    if kind == "openrouter":
        return OpenRouterProvider(api_key, transport=transport, base_url=base_url)
    raise ProviderError(f"Unknown provider kind {kind!r}; use 'openrouter' or 'offline'.")
