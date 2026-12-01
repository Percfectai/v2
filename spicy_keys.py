"""SpicyAPI keys — IMAGE / VIDEO generation only (spicy path).

Mirrors xai_keys.py: round-robin pool from SPICY_API_KEYS env on Render,
ContextVar binding per job thread, never exposed to the browser.
"""

from __future__ import annotations

import os
import threading
from contextvars import ContextVar
from typing import List

_current: ContextVar[str | None] = ContextVar("spicy_api_key", default=None)
_keys_cache: List[str] | None = None
_keys_lock = threading.Lock()
_rr_lock = threading.Lock()
_rr_index = 0


def _split_keys(raw: str) -> List[str]:
    if not raw:
        return []
    parts: List[str] = []
    for chunk in raw.replace("\n", ",").split(","):
        k = chunk.strip()
        if k and k not in parts:
            parts.append(k)
    return parts


def load_spicy_keys() -> List[str]:
    global _keys_cache
    with _keys_lock:
        if _keys_cache is not None:
            return _keys_cache
        keys: List[str] = []
        # Primary: SPICY_API_KEY (single) or SPICY_API_KEYS (pool)
        keys.extend(_split_keys(os.getenv("SPICY_API_KEYS") or ""))
        single = (os.getenv("SPICY_API_KEY") or "").strip()
        if single and single not in keys:
            keys.append(single)
        _keys_cache = keys
        return keys


def reload_spicy_keys() -> List[str]:
    global _keys_cache, _rr_index
    with _keys_lock:
        _keys_cache = None
    with _rr_lock:
        _rr_index = 0
    return load_spicy_keys()


def next_key() -> str:
    global _rr_index
    keys = load_spicy_keys()
    if not keys:
        raise RuntimeError(
            "No SPICY API keys configured. Set SPICY_API_KEY or SPICY_API_KEYS on Render."
        )
    with _rr_lock:
        if _rr_index == 0:
            import secrets
            _rr_index = secrets.randbelow(len(keys) * 1000)
        k = keys[_rr_index % len(keys)]
        _rr_index += 1
        return k


def use_key(key: str):
    return _current.set(key)


def reset_key(token) -> None:
    _current.reset(token)


def get_api_key() -> str:
    k = _current.get()
    if k:
        return k
    return next_key()


def spicy_headers() -> dict:
    return {
        "Authorization": f"Bearer {get_api_key()}",
        "Content-Type": "application/json",
    }
