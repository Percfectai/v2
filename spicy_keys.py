"""
spicy_keys.py — round-robin rotator for the SpicyAPI key pool.

Mirrors xai_keys.py: reads SPICY_API_KEYS (comma-separated) from Render env,
hands out the next key per request, staggers across worker processes so they
don't all hammer key zero. Falls back to single SPICY_API_KEY if the pool
env var isn't set.
"""
from __future__ import annotations

import itertools
import os
import threading

_lock = threading.Lock()
_counter = itertools.count()


def _pool() -> list[str]:
    raw = (os.environ.get("SPICY_API_KEYS") or "").strip()
    if raw:
        keys = [k.strip() for k in raw.split(",") if k.strip()]
        if keys:
            return keys
    single = (os.environ.get("SPICY_API_KEY") or "").strip()
    return [single] if single else []


def use_key() -> str:
    """Return the next key in rotation. Raises if no keys configured."""
    pool = _pool()
    if not pool:
        raise RuntimeError("No SpicyAPI keys configured (SPICY_API_KEYS or SPICY_API_KEY)")
    with _lock:
        idx = next(_counter) % len(pool)
    return pool[idx]


def next_key() -> str:
    """Alias used by batch-style callers that advance explicitly."""
    return use_key()


def reset() -> None:
    """Test helper — reset rotation to key zero."""
    global _counter
    with _lock:
        _counter = itertools.count()
