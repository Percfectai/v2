"""Spicy Videos: the model buttons on the Videos page (Tier 1, Tier 2, Tier 3).

The models, their prices, lengths and resolutions live in studio_jobs_spicy.py (VIDEO_MODELS and
VIDEO_TIER_MODELS), the same table the server charges with. This file only adds what the page shows:
a name per tier id and the order. The page has no copy of any of it; it reads `video_models` from /api/price.

ADD A VIDEO MODEL: add it to VIDEO_MODELS + VIDEO_TIER_MODELS in studio_jobs_spicy.py, then add one line
to VIDEO_TIER_LAYOUT below. The default is studio_jobs_spicy.DEFAULT_VIDEO_TIER (LTX 2.3 Spicy LoRA).

Pricing rule (owner, 2026-12-06): provider cost x 4, rounded UP to a whole credit, 1 credit = 1 cent
(studio_jobs_spicy.usd_to_credits). The price changes with length and resolution, so the page asks again
whenever either changes. With 2 or more photos the server picks a reference-to-video model itself, so the
buttons are shown but can't be chosen.
"""
from __future__ import annotations

# (tier id in VIDEO_TIER_MODELS, tier number, name shown on the button, one-line note or "")
VIDEO_TIER_LAYOUT = [
    ("t1_high", 1, "Seedance 2.5 Spicy", ""),
    ("t1_low", 1, "Wan 2.7 Spicy", "Needs a prompt. Starts at 720p."),
    ("t2_high", 2, "Wan 3.0 Spicy", ""),
    ("t2_low", 2, "Seedance 2.0 Mini Spicy", "Up to 720p."),
    ("t3_lora", 3, "LTX 2.3 Spicy LoRA", "Up to 20 seconds. One photo."),
    ("t3_low", 3, "LTX 2.3 Spicy", "Up to 20 seconds. One photo."),
    ("t3_high", 3, "MiniMax H3 Spicy", "Up to 15 seconds."),
]


def _usd_text(usd):
    s = ("%.4f" % float(usd)).rstrip("0")
    if s.endswith("."):
        s += "0"
    if len(s.split(".")[1]) < 2:
        s += "0" * (2 - len(s.split(".")[1]))
    return "$" + s


def catalog(n_refs=0, duration=6, resolution="480p"):
    """The buttons for the current photos / length / resolution, grouped by tier.

    {"default": id, "multi_photo": bool,
     "tiers": [{"tier": 1, "label": "Tier 1", "models": [{id, name, usd, usd_text, credits, seconds,
                                                          resolution, enabled, hint, note, default}]}]}"""
    from studio_jobs_spicy import DEFAULT_VIDEO_TIER, VIDEO_MODELS, VIDEO_TIER_MODELS, video_quote

    multi = int(n_refs or 0) >= 2
    tiers = {}
    for tid, tier, name, note in VIDEO_TIER_LAYOUT:
        if tid not in VIDEO_TIER_MODELS:
            continue
        q = video_quote(1, duration, resolution, tier_id=tid)
        lo, hi = VIDEO_MODELS[VIDEO_TIER_MODELS[tid]]["secs"]
        tiers.setdefault(tier, []).append({
            "id": tid, "name": name, "usd": q["usd"], "usd_text": _usd_text(q["usd"]),
            "credits": q["credits"], "seconds": q["duration"], "resolution": q["resolution"],
            "min_seconds": lo, "max_seconds": hi,
            "enabled": not multi,
            "hint": "With 2 or more photos the video model is chosen for you." if multi else "",
            "note": note, "default": tid == DEFAULT_VIDEO_TIER,
        })
    return {
        "default": DEFAULT_VIDEO_TIER,
        "multi_photo": multi,
        "tiers": [{"tier": t, "label": "Tier %d" % t, "models": ms} for t, ms in sorted(tiers.items()) if ms],
    }
