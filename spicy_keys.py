"""
spicy_keys.py — round-robin rotator for the SpicyAPI key pool.

Keys come from Render environment variables, in this order:
  1. SPICY_API_KEYS   comma-separated list          -> labels SPICY_API_KEYS[0], [1], …
  2. SPICY_API_KEY    the original single key       -> label SPICY_API_KEY
  3. one key per variable named spicy, spicy2 … spicy10 (any case; also
     SPICY_API_KEY2 etc.)                           -> label = the variable name

Each key has a LABEL (never the key itself). A job remembers the label of the key
that created it, because SpicyAPI only lets the creating key look a task up again.
Rotation starts at a random slot per worker process so workers don't all hit key 1 first.
"""
from __future__ import annotations

import itertools
import os
import random
import re
import threading

_lock = threading.Lock()
_counter = None  # created on first use, at a random offset

_NAMED_KEY = re.compile(r"^spicy_?(?:api_?)?(?:key_?)?\d*$", re.IGNORECASE)


def _entries() -> list[tuple[str, str]]:
    """[(label, key)] with duplicates removed, in a stable order."""
    found: list[tuple[str, str]] = []
    raw = (os.environ.get("SPICY_API_KEYS") or "").strip()
    for i, k in enumerate(x.strip() for x in raw.split(",") if x.strip()):
        found.append((f"SPICY_API_KEYS[{i}]", k))
    single = (os.environ.get("SPICY_API_KEY") or "").strip()
    if single:
        found.append(("SPICY_API_KEY", single))

    def _order(name: str) -> int:
        digits = "".join(ch for ch in name if ch.isdigit())
        return int(digits) if digits else 1

    names = [n for n in os.environ if _NAMED_KEY.match(n) and n not in ("SPICY_API_KEY", "SPICY_API_KEYS")]
    for name in sorted(names, key=lambda n: (_order(n), n)):
        val = (os.environ.get(name) or "").strip()
        if val:
            found.append((name, val))
    out: list[tuple[str, str]] = []
    seen: set[str] = set()
    for label, k in found:
        if k not in seen:
            seen.add(k)
            out.append((label, k))
    return out


def _pool() -> list[str]:
    return [k for _, k in _entries()]


def use_key_labeled() -> tuple[str, str]:
    """Next (label, key) in rotation. Raises if no keys are configured."""
    global _counter
    entries = _entries()
    if not entries:
        raise RuntimeError("No SpicyAPI keys configured (spicy, spicy2 … spicy10, SPICY_API_KEYS or SPICY_API_KEY)")
    with _lock:
        if _counter is None:
            _counter = itertools.count(random.randrange(len(entries)))
        idx = next(_counter) % len(entries)
    return entries[idx]


def use_key() -> str:
    """Return the next key in rotation."""
    return use_key_labeled()[1]


def key_for_label(label: str | None) -> str | None:
    """The key a job was created with, or None if that key is gone."""
    if not label:
        return None
    for lab, k in _entries():
        if lab == label:
            return k
    return None


def next_key() -> str:
    """Alias used by batch-style callers that advance explicitly."""
    return use_key()


def describe() -> list[dict]:
    """Labels and the last 4 characters of each loaded key (never the key), for the admin check."""
    return [{"label": lab, "ends_with": k[-4:]} for lab, k in _entries()]


def reset() -> None:
    """Test helper — restart rotation at a new random slot."""
    global _counter
    with _lock:
        _counter = None
