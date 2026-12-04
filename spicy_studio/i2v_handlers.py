"""
Spicy Studio – Image-to-Video task handlers (v2)
================================================
6 anonymized tiers. 0 moderation. Real model IDs server-side only.

Billing (locked):
  customer_usd = spicyapi_price_per_sec × duration × 4
  $0.010 = 1 credit; always round UP to nearest cent

Core settings mapped per model:
  image_url, prompt, duration_seconds, resolution,
  last_image_url (if supported), generate_audio (if supported), seed
"""

from __future__ import annotations

import math
import os
import time
import uuid
from typing import Any, Dict, Optional

import requests

BASE = "https://api.spicyapi.ai/api/v1"
API_KEY = os.environ.get("SPICY_API_KEY", "")
CREDIT_USD = 0.01
CUSTOMER_MULTIPLIER = 4

TIERS: Dict[str, Dict[str, Any]] = {
    "t1_low": {
        "ui_label": "Tier 1 · $",
        "model": "alibaba/wan-3.0-spicy/image-to-video",
        "spicyapi_price_per_sec": 0.057,
        "default_resolution": "480p",
        "resolutions": {"480p": 0.057, "720p": 0.114, "1080p": 0.228},
        "duration_range": (2, 30),
        "supports_audio": True,
        "supports_last_frame": True,
        "requires_prompt": False,
    },
    "t1_high": {
        "ui_label": "Tier 1 · $$",
        "model": "minimax/h3-spicy/image-to-video",
        "spicyapi_price_per_sec": 0.038,
        "default_resolution": "480p",
        "resolutions": {"480p": 0.038, "540p": 0.057, "768p": 0.076, "1080p": 0.152},
        "duration_range": (3, 15),
        "supports_audio": False,
        "supports_last_frame": True,
        "requires_prompt": False,
    },
    "t2_low": {
        "ui_label": "Tier 2 · $",
        "model": "lightricks/ltx-2.3-spicy/image-to-video",
        "spicyapi_price_per_sec": 0.019,
        "default_resolution": "480p",
        "resolutions": {"480p": 0.019, "720p": 0.038, "1080p": 0.076},
        "duration_range": (3, 20),
        "supports_audio": False,
        "supports_last_frame": False,
        "requires_prompt": False,
    },
    "t2_high": {
        "ui_label": "Tier 2 · $$",
        "model": "bytedance/seedance-2.5-spicy/image-to-video",
        "spicyapi_price_per_sec": 0.216,
        "default_resolution": "480p",
        "resolutions": {"480p": 0.216, "720p": 0.432, "1080p": 1.08, "4k": 2.16},
        "duration_range": (4, 30),
        "supports_audio": True,
        "supports_last_frame": True,
        "requires_prompt": False,
    },
    "t3_low": {
        "ui_label": "Tier 3 · $",
        "model": "bytedance/seedance-2.0-mini-spicy/image-to-video",
        "spicyapi_price_per_sec": 0.0387,
        "default_resolution": "480p",
        "resolutions": {"480p": 0.0387, "720p": 0.0821},
        "duration_range": (4, 15),
        "supports_audio": True,
        "supports_last_frame": True,
        "requires_prompt": False,
    },
    "t3_high": {
        "ui_label": "Tier 3 · $$",
        "model": "alibaba/wan-2.7-spicy/image-to-video",
        "spicyapi_price_per_sec": 0.1235,
        "default_resolution": "720p",
        "resolutions": {"720p": 0.1235, "1080p": 0.19},
        "duration_range": (5, 15),
        "supports_audio": True,
        "supports_last_frame": False,
        "requires_prompt": True,
    },
}

UI_ORDER = ["t1_low", "t1_high", "t2_low", "t2_high", "t3_low", "t3_high"]


def round_up_cents(usd: float) -> float:
    return math.ceil(usd * 100) / 100.0


def estimate_usd(tier_id: str, duration_seconds: int, resolution: Optional[str] = None) -> float:
    tier = TIERS[tier_id]
    res = resolution or tier["default_resolution"]
    rate = tier["resolutions"].get(res, tier["spicyapi_price_per_sec"])
    return rate * duration_seconds * CUSTOMER_MULTIPLIER


def estimate_credits(tier_id: str, duration_seconds: int, resolution: Optional[str] = None) -> int:
    usd = estimate_usd(tier_id, duration_seconds, resolution)
    return max(1, math.ceil(round_up_cents(usd) / CREDIT_USD))


def get_ui_options() -> list:
    return [{"id": tid, "label": TIERS[tid]["ui_label"]} for tid in UI_ORDER]


def build_input(
    tier_id: str,
    image_url: str,
    prompt: str = "",
    duration_seconds: int = 5,
    resolution: Optional[str] = None,
    last_image_url: Optional[str] = None,
    generate_audio: Optional[bool] = None,
    seed: Optional[int] = None,
) -> Dict[str, Any]:
    """Map core UI settings to fields the chosen model accepts. Drop unsupported ones."""
    if tier_id not in TIERS:
        raise ValueError(f"Unknown tier_id: {tier_id}")

    tier = TIERS[tier_id]
    res = resolution or tier["default_resolution"]
    if res not in tier["resolutions"]:
        res = tier["default_resolution"]

    lo, hi = tier["duration_range"]
    duration_seconds = max(lo, min(hi, int(duration_seconds)))

    if tier["requires_prompt"] and not (prompt or "").strip():
        raise ValueError(f"{tier['ui_label']} requires a prompt")

    inp: Dict[str, Any] = {
        "image_url": image_url,
        "duration_seconds": duration_seconds,
        "resolution": res,
    }

    if prompt and prompt.strip():
        inp["prompt"] = prompt.strip()

    if last_image_url and tier["supports_last_frame"]:
        inp["last_image_url"] = last_image_url

    if generate_audio is not None and tier["supports_audio"]:
        inp["generate_audio"] = bool(generate_audio)

    if seed is not None:
        try:
            inp["seed"] = int(seed)
        except (TypeError, ValueError):
            pass

    return inp


def _headers(extra: Optional[Dict[str, str]] = None) -> Dict[str, str]:
    h = {"Authorization": f"Bearer {API_KEY}", "Content-Type": "application/json"}
    if extra:
        h.update(extra)
    return h


def _call(method: str, path: str, **kwargs) -> Dict[str, Any]:
    url = f"{BASE}{path}"
    resp = requests.request(method, url, headers=_headers(kwargs.pop("headers", None)), timeout=60, **kwargs)
    body = resp.json()
    if body.get("code") != 200:
        raise RuntimeError(f'{body.get("code")} {body.get("msg")} (request_id={body.get("request_id")})')
    return body["data"]


def create_i2v_task(
    tier_id: str,
    image_url: str,
    prompt: str = "",
    duration_seconds: int = 5,
    resolution: Optional[str] = None,
    last_image_url: Optional[str] = None,
    generate_audio: Optional[bool] = None,
    seed: Optional[int] = None,
    poll: bool = True,
    timeout_sec: int = 600,
) -> Dict[str, Any]:
    if not API_KEY:
        raise RuntimeError("SPICY_API_KEY not set")

    tier = TIERS[tier_id]
    inp = build_input(
        tier_id=tier_id,
        image_url=image_url,
        prompt=prompt,
        duration_seconds=duration_seconds,
        resolution=resolution,
        last_image_url=last_image_url,
        generate_audio=generate_audio,
        seed=seed,
    )

    res = inp["resolution"]
    dur = inp["duration_seconds"]
    credits = estimate_credits(tier_id, dur, res)

    idem = str(uuid.uuid4())
    data = _call(
        "POST",
        "/jobs/createTask",
        headers={"Idempotency-Key": idem},
        json={"model": tier["model"], "input": inp},
    )
    task_id = data["taskId"]

    out: Dict[str, Any] = {
        "task_id": task_id,
        "tier_id": tier_id,
        "ui_label": tier["ui_label"],
        "credits_estimated": credits,
        "input_sent": inp,
        "status": "queued",
    }

    if not poll:
        return out

    deadline = time.monotonic() + timeout_sec
    delay = 2.0
    while time.monotonic() < deadline:
        task = _call("GET", f"/jobs/{task_id}")
        state = task.get("state") or task.get("status")
        out["status"] = state
        if state in ("succeeded", "completed", "success"):
            out["result"] = task
            actual_dur = task.get("durationSeconds") or dur
            out["credits_charged"] = estimate_credits(tier_id, int(actual_dur), res)
            return out
        if state in ("failed", "error", "cancelled"):
            out["error"] = task.get("errorMessage") or task.get("error")
            raise RuntimeError(f"Task {task_id} {state}: {out['error']}")
        time.sleep(delay)
        delay = min(delay * 1.5, 15.0)

    raise TimeoutError(f"Task {task_id} timed out after {timeout_sec}s")


def quote_i2v(
    tier_id: str,
    image_url: str,
    prompt: str = "",
    duration_seconds: int = 5,
    resolution: Optional[str] = None,
    last_image_url: Optional[str] = None,
    generate_audio: Optional[bool] = None,
    seed: Optional[int] = None,
) -> Dict[str, Any]:
    tier = TIERS[tier_id]
    inp = build_input(
        tier_id=tier_id,
        image_url=image_url,
        prompt=prompt,
        duration_seconds=duration_seconds,
        resolution=resolution,
        last_image_url=last_image_url,
        generate_audio=generate_audio,
        seed=seed,
    )
    quote = _call("POST", "/jobs/quote", json={"model": tier["model"], "input": inp})
    res = inp["resolution"]
    dur = inp["duration_seconds"]
    return {
        "spicyapi_estimated_cost": quote.get("estimatedCost"),
        "spicyapi_max_charge": quote.get("maxCharge"),
        "our_credits": estimate_credits(tier_id, dur, res),
        "our_usd_rounded": round_up_cents(estimate_usd(tier_id, dur, res)),
        "input_sent": inp,
    }
