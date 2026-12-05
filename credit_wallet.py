"""Unified Percfect credit wallet.

One balance for everything. 1 credit = 1 US cent (CREDIT_USD = 0.01).
Regular and spicy generations are priced at 4x the actual provider cost
for that specific API call, rounded up to the nearest credit.

Regular (xAI):
  • Image: 8 credits  (4x $0.02)
  • Video: 8 credits/s (4x $0.02)
  • Multi-ref video: 32 credits/s (4x $0.08)
  • Extend: 20 credits/s (4x $0.05)

Spicy prices are computed live from the provider catalog in studio_jobs_spicy.py
(also 4x, same rule).

Credit packs (Stripe):
  • $5 trial = 500 credits
  • $10 = 1,000 · $20 = 2,000 · $30 = 3,000 · $50 = 5,500
  • Custom: 100 credits per dollar

All balances live in the single `credits` column on users.
Legacy picture_credits / video_credits are ignored.
"""

from __future__ import annotations

import os
import math as _math
from typing import Any, Dict, Optional

# 1 credit = 1 US cent.
CREDIT_USD = 0.01

# Every generation = 4x the provider's actual cost for that call.
GENERATION_MARKUP = 4


def _xai_credits(usd: float) -> int:
    """4x provider cost, in credits (1 credit = 1 cent), rounded up."""
    return int(_math.ceil(round(usd * GENERATION_MARKUP / CREDIT_USD, 6)))


XAI_IMAGE_USD = 0.02
XAI_VIDEO_USD_PER_SEC = 0.02
XAI_VIDEO_MULTIREF_USD_PER_SEC = 0.08
XAI_EXTEND_USD_PER_SEC = 0.05

STANDARD_IMAGE_CREDITS = _xai_credits(XAI_IMAGE_USD)                 # 8
STANDARD_VIDEO_CREDITS_PER_SEC = _xai_credits(XAI_VIDEO_USD_PER_SEC)  # 8
MULTIREF_VIDEO_CREDITS_PER_SEC = _xai_credits(XAI_VIDEO_MULTIREF_USD_PER_SEC)  # 32
EXTEND_CREDITS_PER_SEC = _xai_credits(XAI_EXTEND_USD_PER_SEC)         # 20

# Spicy rates are calculated dynamically in studio_jobs_spicy.py from live catalog prices × 4.
# These constants remain only for any legacy callers; prefer the spicy quote functions.
SPICY_IMAGE_CREDITS = 5
SPICY_IMAGE_EXTRA_REF_CREDITS = 8
SPICY_VIDEO_CREDITS_PER_SEC = 60

TRADING_CARD_CREDITS = 200
BUILD_YOUR_CHARACTER_CREDITS = 500
PERCFECT_PRECISION_COST = BUILD_YOUR_CHARACTER_CREDITS
IMAGE_CREDIT_COST = STANDARD_IMAGE_CREDITS

REFERENCE_PHOTO_CREDIT_COST = 0
MAX_REFERENCE_PHOTOS = 3
MAX_VIDEO_REFERENCE_PHOTOS = 4
DEFAULT_SPICY_IMAGE_MAX_REFS = 4


def character_generate_cost(num_reference_photos: int = 0, *, super_accuracy: bool = False) -> int:
    if super_accuracy:
        return int(BUILD_YOUR_CHARACTER_CREDITS)
    return int(STANDARD_IMAGE_CREDITS)


def photo_generate_cost(num_reference_photos: int = 0) -> int:
    n = max(0, min(int(MAX_REFERENCE_PHOTOS), int(num_reference_photos or 0)))
    return STANDARD_IMAGE_CREDITS + (REFERENCE_PHOTO_CREDIT_COST * n)


def image_cost(count: int = 1) -> int:
    return STANDARD_IMAGE_CREDITS * max(1, int(count))


def video_rate_for_refs(num_reference_images: int = 0) -> int:
    if int(num_reference_images or 0) >= 2:
        return int(MULTIREF_VIDEO_CREDITS_PER_SEC)
    return int(STANDARD_VIDEO_CREDITS_PER_SEC)


def video_cost(seconds: int, num_reference_images: int = 0) -> int:
    return max(1, int(seconds)) * video_rate_for_refs(num_reference_images)


def extend_video_cost(seconds: int) -> int:
    return max(1, int(seconds)) * EXTEND_CREDITS_PER_SEC


def spicy_image_cost(num_references: int = 0, max_refs: int = None) -> int:
    """Fallback only. Prefer studio_jobs_spicy.image_quote for real pricing."""
    return SPICY_IMAGE_CREDITS


def spicy_video_cost(seconds: int) -> int:
    """Fallback only. Prefer studio_jobs_spicy.video_quote for real pricing."""
    return max(1, int(seconds)) * SPICY_VIDEO_CREDITS_PER_SEC


def trading_card_cost() -> int:
    return TRADING_CARD_CREDITS


BATTLE_TICKET_COST = {6: 5, 10: 7, 15: 15}
BATTLE_TICKET_WIN = {6: 8, 10: 12, 15: 24}
TICKET_GAP_MULT = {3: 3.0, 2: 2.0, 1: 1.5, 0: 1.0, -1: 0.6, -2: 0.4, -3: 0.25}
DAILY_FREE_TICKETS = 2
CREDITS_PER_TICKET = 50


def battle_ticket_cost(duration: int) -> int:
    d = int(duration or 6)
    if d <= 6:
        return BATTLE_TICKET_COST[6]
    if d <= 10:
        return BATTLE_TICKET_COST[10]
    return BATTLE_TICKET_COST[15]


def battle_ticket_win(duration: int) -> int:
    d = int(duration or 6)
    if d <= 6:
        return BATTLE_TICKET_WIN[6]
    if d <= 10:
        return BATTLE_TICKET_WIN[10]
    return BATTLE_TICKET_WIN[15]


def battle_ticket_payout(duration: int, my_level: int, opp_level: int) -> int:
    gap = max(-3, min(3, int(opp_level) - int(my_level)))
    return int(battle_ticket_win(duration) * TICKET_GAP_MULT[gap] + 0.5)


def battle_loss_refund(duration: int, my_level: int, opp_level: int) -> int:
    return battle_ticket_cost(duration) // 2 if int(opp_level) > int(my_level) else 0


VIDEO_DURATION_OPTIONS = (6, 10, 15)
VIDEO_EXTEND_OPTIONS = (6, 8, 10)
REGULAR_VIDEO_MAX_SECONDS = 15
REGULAR_EXTEND_MAX_SECONDS = 10
REGULAR_MAX_RESOLUTION = "720p"


def snap_video_duration(seconds, default: int = 6) -> int:
    try:
        s = int(seconds)
    except (TypeError, ValueError):
        return 6 if default not in VIDEO_DURATION_OPTIONS else int(default)
    if s in VIDEO_DURATION_OPTIONS:
        return s
    return min(VIDEO_DURATION_OPTIONS, key=lambda x: abs(x - s))


def snap_extend_duration(seconds, default: int = 6) -> int:
    try:
        s = int(seconds)
    except (TypeError, ValueError):
        return 6 if default not in VIDEO_EXTEND_OPTIONS else int(default)
    if s in VIDEO_EXTEND_OPTIONS:
        return s
    return min(VIDEO_EXTEND_OPTIONS, key=lambda x: abs(x - s))


CREDIT_PACKAGES: Dict[str, Dict[str, Any]] = {
    "pack_10": {
        "name": "1,000 Credits",
        "price": 1000,
        "credits": 1000,
        "tagline": "$10 · 1,000 credits",
        "price_id": None,
    },
    "pack_20": {
        "name": "2,000 Credits",
        "price": 2000,
        "credits": 2000,
        "tagline": "$20 · 2,000 credits",
        "price_id": None,
    },
    "pack_30": {
        "name": "3,000 Credits",
        "price": 3000,
        "credits": 3000,
        "tagline": "$30 · 3,000 credits",
        "featured": True,
        "price_id": None,
    },
    "pack_50": {
        "name": "5,500 Credits",
        "price": 5000,
        "credits": 5500,
        "tagline": "$50 · 5,500 credits (best value)",
        "price_id": None,
    },
}

TRIAL_PACKAGE_KEY = "trial_5"
TRIAL_PACKAGE: Dict[str, Any] = {
    "name": "Trial · 500 Credits",
    "price": 500,
    "credits": 500,
    "tagline": "$5 trial · 500 credits · see the magic",
    "price_id": None,
}
TRIAL_CODE = (os.environ.get("TRIAL_CODE") or "SEETHEMAGIC").strip().upper()

CUSTOM_PACKAGE_KEY = "custom"
CUSTOM_MIN_USD = 10
CUSTOM_MAX_USD = 500


def custom_package(usd: int) -> Optional[Dict[str, Any]]:
    try:
        usd = int(usd)
    except (TypeError, ValueError):
        return None
    if usd < CUSTOM_MIN_USD or usd > CUSTOM_MAX_USD:
        return None
    credits = int(round(usd / CREDIT_USD))
    return {
        "name": f"{credits:,} Credits",
        "price": usd * 100,
        "credits": credits,
        "tagline": f"${usd} · {credits:,} credits",
        "price_id": None,
    }

SUBSCRIPTION_PLANS: Dict[str, Dict[str, Any]] = {
    "creator": {
        "name": "Creator",
        "price": 1900,
        "credits_per_month": 3000,
        "topup_bonus_pct": 15,
        "tagline": "Steady creator flow",
        "price_id": None,
    },
    "pro": {
        "name": "Pro",
        "price": 3900,
        "credits_per_month": 7500,
        "topup_bonus_pct": 25,
        "tagline": "Daily production",
        "featured": True,
        "price_id": None,
    },
    "studio": {
        "name": "Studio",
        "price": 7900,
        "credits_per_month": 20000,
        "topup_bonus_pct": 35,
        "tagline": "Team-scale output",
        "price_id": None,
    },
}

_LEGACY_PRICE_ENV = {
    "pack_10": "STRIPE_PRICE_STARTER",
    "pack_20": "STRIPE_PRICE_CREATOR",
    "pack_30": "STRIPE_PRICE_PRO",
    "pack_50": "STRIPE_PRICE_MARATHON",
}


def attach_stripe_price_ids() -> None:
    raw = (os.getenv("STRIPE_USE_DASHBOARD_PRICE_IDS") or "").strip().lower()
    if raw not in ("1", "true", "yes"):
        return
    for key, env_name in _LEGACY_PRICE_ENV.items():
        if key in CREDIT_PACKAGES:
            pid = (os.environ.get(env_name) or "").strip()
            if pid:
                CREDIT_PACKAGES[key]["price_id"] = pid
    for key in SUBSCRIPTION_PLANS:
        pid = (os.environ.get(f"STRIPE_SUB_{key.upper()}") or "").strip()
        if pid:
            SUBSCRIPTION_PLANS[key]["price_id"] = pid


def credit_balance(row: Optional[Dict[str, Any]]) -> int:
    """Return the unified credits balance."""
    if not row:
        return 0
    return int(row.get("credits") or 0)


def deduct_update(row: Dict[str, Any], amount: int) -> Optional[Dict[str, int]]:
    """Return update dict that subtracts amount from credits, or None if insufficient."""
    amount = int(amount)
    cur = int(row.get("credits") or 0)
    if amount <= 0:
        return {"credits": cur}
    if cur < amount:
        return None
    return {"credits": cur - amount}


def add_credits_update(row: Dict[str, Any], amount: int) -> Dict[str, int]:
    """Return update dict that adds amount to the unified credits balance."""
    amount = int(amount)
    return {"credits": int(row.get("credits") or 0) + amount}


def topup_bonus_credits(base_credits: int, bonus_pct: int) -> int:
    if bonus_pct <= 0:
        return int(base_credits)
    return int(base_credits) + int(round(int(base_credits) * bonus_pct / 100))


def package_line_item(pkg: Dict[str, Any]) -> Dict[str, Any]:
    if pkg.get("price_id"):
        return {"price": pkg["price_id"], "quantity": 1}
    return {
        "price_data": {
            "currency": "usd",
            "unit_amount": int(pkg["price"]),
            "product_data": {
                "name": f"PercfectAI — {pkg['name']}",
                "description": pkg.get("tagline") or "One-time credit top-up",
            },
        },
        "quantity": 1,
    }


def subscription_line_item(plan: Dict[str, Any]) -> Dict[str, Any]:
    if plan.get("price_id"):
        return {"price": plan["price_id"], "quantity": 1}
    return {
        "price_data": {
            "currency": "usd",
            "unit_amount": int(plan["price"]),
            "recurring": {"interval": "month"},
            "product_data": {
                "name": f"PercfectAI {plan['name']} — {plan['credits_per_month']} credits/mo",
                "description": plan.get("tagline") or "Monthly subscription",
            },
        },
        "quantity": 1,
    }
