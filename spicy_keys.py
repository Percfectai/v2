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
import re
import threading

_lock = threading.Lock()
_counter = itertools.count()


_NAMED_KEY = re.compile(r"^spicy(?:_?api_?key)?_?\d*$", re.IGNORECASE)


def _pool() -> list[str]:
    """Every SpicyAPI key on Render: SPICY_API_KEYS (comma list), SPICY_API_KEY,
    and one-per-variable names like spicy, spicy2 … spicy10 (any case)."""
    keys: list[str] = []
    raw = (os.environ.get("SPICY_API_KEYS") or "").strip()
    keys += [k.strip() for k in raw.split(",") if k.strip()]
    single = (os.environ.get("SPICY_API_KEY") or "").strip()
    if single:
        keys.append(single)

    def _order(name):
        digits = "".join(ch for ch in name if ch.isdigit())
        return int(digits) if digits else 1

    for name in sorted((n for n in os.environ if _NAMED_KEY.match(n)), key=_order):
        val = (os.environ.get(name) or "").strip()
        if val:
            keys.append(val)
    out = []
    for k in keys:
        if k not in out:
            out.append(k)
    return out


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
