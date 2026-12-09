"""Opt-in text-chat client for Pollinations (OpenAI-compatible).

Why: the paid xAI chat calls were burning provider credits. Pollinations
exposes an OpenAI-compatible /v1/chat/completions endpoint with per-token
pricing on a Pollinations balance, and a wide model catalog.

Off by default. It runs only when BOTH are set on Render:
  POLLINATIONS_API_KEY   secret key (sk_...) from enter.pollinations.ai/keys
  LLM_PRIMARY=pollinations

Optional: POLLINATIONS_TEXT_MODEL (default openai/gpt-5.4-nano).

Every failure returns None, so callers fall back to their existing path.
Customers never see the provider name (AGENTS.md rule 20).
"""

import logging
import os

import requests

log = logging.getLogger(__name__)

POLLINATIONS_CHAT_URL = "https://gen.pollinations.ai/v1/chat/completions"
DEFAULT_TEXT_MODEL = "openai/gpt-5.4-nano"


def pollinations_enabled() -> bool:
    key = (os.getenv("POLLINATIONS_API_KEY") or "").strip()
    primary = (os.getenv("LLM_PRIMARY") or "").strip().lower()
    return bool(key) and primary == "pollinations"


def pollinations_text(
    system: str,
    user: str,
    *,
    json_mode: bool = True,
    max_tokens: int = 900,
    temperature: float = 0.8,
    timeout: int = 60,
) -> str | None:
    """Return the model's text reply, or None if disabled or failed."""
    if not pollinations_enabled():
        return None
    key = (os.getenv("POLLINATIONS_API_KEY") or "").strip()
    messages = []
    if system:
        messages.append({"role": "system", "content": system})
    messages.append({"role": "user", "content": user})
    body = {
        "model": (os.getenv("POLLINATIONS_TEXT_MODEL") or "").strip() or DEFAULT_TEXT_MODEL,
        "messages": messages,
        "max_tokens": max_tokens,
        "temperature": temperature,
    }
    if json_mode:
        body["response_format"] = {"type": "json_object"}
    try:
        r = requests.post(
            POLLINATIONS_CHAT_URL,
            headers={"Authorization": f"Bearer {key}", "Content-Type": "application/json"},
            json=body,
            timeout=timeout,
        )
        r.raise_for_status()
        content = ((r.json().get("choices") or [{}])[0].get("message") or {}).get("content") or ""
        if not content.strip():
            raise ValueError("empty reply")
        return content
    except Exception as exc:  # fall back to the existing provider path
        log.warning("text client: Pollinations failed, falling back (%s)", type(exc).__name__)
        return None
