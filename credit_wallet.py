"""Unified Percfect credit wallet.

ONE credit pool. ONE rate card. No picture_credits vs video_credits split for users.

Standard (xAI / Replicate, public bucket):
  • Image: 5 credits flat
  • Video: 10 credits per second
  • Trading card: 20 credits flat
  • Extend: 10 credits per second

Spicy (SpicyAPI, vault-only, pornvault.si):
  • Image: 10 credits flat
  • Video: 15 credits per second
  • Extend: 15 credits per second

DB still has legacy picture_credits + video_credits columns; credit_balance()
merges them for display and spend. New purchases land in picture_credits.
"""

from __future__ import annotations

import os
from typing import Any, Dict, Optional

# ── Standard rates ──
STANDARD_IMAGE_COST = 5
STANDARD_VIDEO_CREDITS_PER_SECOND = 10
TRADING_CARD_COST = 20
STANDARD_EXTEND_CREDITS_PER_SECOND = 10

# ── Spicy rates (vault-only) ──
SPICY_IMAGE_COST = 10
SPICY_VIDEO_CREDITS_PER_SECOND = 15
SPICY_EXTEND_CREDITS_PER_SECOND = 15

# Photos reference surcharge (standard only)
REFERENCE_PHOTO_CREDIT_COST = 1
MAX_REFERENCE_PHOTOS = 3
MAX_VIDEO_REFERENCE_PHOTOS = 4

# Percfect Precision (character super-accuracy) — flat, no per-ref surcharge
PERCFECT_PRECISION_COST = 5


def is_spicy_model(model: str) -> bool:
    return "spicy" in (model or "").strip().lower()


def character_generate_cost(num_reference_photos: int = 0, *, super_accuracy: bool = False) -> int:
    if super_accuracy:
        return int(PERCFECT_PRECISION_COST)
    return int(STANDARD_IMAGE_COST)


def photo_generate_cost(num_reference_photos: int = 0) -> int:
    """Standard photo generate: 5 base. Refs do not add (Nick)."""
    return int(STANDARD_IMAGE_COST)


def trading_card_cost() -> int:
    return int(TRADING_CARD_COST)


def _std_video_rate() -> int:
    try:
        return max(1, int(os.getenv("PERCFECT_VIDEO_CREDITS_PER_SECOND", str(STANDARD_VIDEO_CREDITS_PER_SECOND))))
    except (TypeError, ValueError):
        return STANDARD_VIDEO_CREDITS_PER_SECOND


def _spicy_video_rate() -> int:
    try:
        return max(1, int(os.getenv("PERCFECT_SPICY_VIDEO_CREDITS_PER_SECOND", str(SPICY_VIDEO_CREDITS_PER_SECOND))))
    except (TypeError, ValueError):
        return SPICY_VIDEO_CREDITS_PER_SECOND


def video_rate_for_refs(num_reference_images: int = 0, *, spicy: bool = False) -> int:
    if spicy:
        return int(_spicy_video_rate())
    return int(_std_video_rate())


def video_cost(seconds: int, num_reference_images: int = 0, *, spicy: bool = False) -> int:
    """Generate cost per second. Standard 10/s, spicy 15/s."""
    return max(1, int(seconds)) * video_rate_for_refs(num_reference_images, spicy=spicy)


def extend_video_cost(seconds: int, *, spicy: bool = False) -> int:
    rate = SPICY_EXTEND_CREDITS_PER_SECOND if spicy else STANDARD_EXTEND_CREDITS_PER_SECOND
    return max(1, int(seconds)) * int(rate)


def image_cost(count: int = 1, *, spicy: bool = False) -> int:
    unit = SPICY_IMAGE_COST if spicy else STANDARD_IMAGE_COST
    return unit * max(1, int(count))


# ── Battle Cards tickets (separate from credits) ──
BATTLE_TICKET_COST = {6: 5, 10: 7, 15: 15}
BATTLE_TICKET_WIN = {6: 8, 10: 12, 15: 24}
TICKET_GAP_MULT = {3: 3.0, 2: 2.0, 1: 1.5, 0: 1.0, -1: 0.6, -2: 0.4, -3: 0.25}
DAILY_FREE_TICKETS = 2
CREDITS_PER_TICKET = 5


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


# ── One-time packs (no subscription) ──
# $10 = 1000 credits (1 cent per credit)
CREDIT_PACKAGES: Dict[str, Dict[str, Any]] = {
    "starter": {
        "name": "Starter",
        "price": 1000,      # $10
        "credits": 1000,
        "tagline": "One thousand credits",
        "price_id": None,
    },
    "try": {
        "name": "Try",
        "price": 700,       # $7
        "credits": 75,
        "tagline": "Quick taste",
        "price_id": None,
    },
    "session": {
        "name": "Session Pass",
        "price": 2900,      # $29
        "credits": 400,
        "tagline": "~5-hour creative session",
        "featured": True,
        "price_id": None,
    },
    "power": {
        "name": "Power",
        "price": 5900,      # $59
        "credits": 900,
        "tagline": "Weekend warrior",
        "price_id": None,
    },
    "marathon": {
        "name": "Marathon",
        "price": 9900,      # $99
        "credits": 1800,
        "tagline": "Maximum runway",
        "price_id": None,
    },
}

# ── Monthly subscriptions ──
SUBSCRIPTION_PLANS: Dict[str, Dict[str, Any]] = {
    "creator": {
        "name": "Creator",
        "price": 1900,      # $19/mo
        "credits_per_month": 300,
        "topup_bonus_pct": 15,
        "tagline": "Steady creator flow",
        "price_id": None,
    },
    "pro": {
        "name": "Pro",
        "price": 3900,      # $39/mo
        "credits_per_month": 750,
        "topup_bonus_pct": 25,
        "tagline": "Daily production",
        "featured": True,
        "price_id": None,
    },
    "studio": {
        "name": "Studio",
        "price": 7900,      # $79/mo
        "credits_per_month": 2000,
        "topup_bonus_pct": 35,
        "tagline": "Team-scale output",
        "price_id": None,
    },
}

_LEGACY_PRICE_ENV = {
    "try": "STRIPE_PRICE_STARTER",
    "session": "STRIPE_PRICE_CREATOR",
    "power": "STRIPE_PRICE_PRO",
}


def attach_stripe_price_ids() -> None:
    import os
    raw = (os.getenv("STRIPE_USE_DASHBOARD_PRICE_IDS") or "").strip().lower()
    if raw not in ("1", "true", "yes"):
        for pkg in CREDIT_PACKAGES.values():
            pkg["price_id"] = None
        for plan in SUBSCRIPTION_PLANS.values():
            plan["price_id"] = None
        return
    for key, env_name in _LEGACY_PRICE_ENV.items():
        if key in CREDIT_PACKAGES:
            pid = (os.getenv(env_name) or "").strip()
            if pid:
                CREDIT_PACKAGES[key]["price_id"] = pid
    for key in SUBSCRIPTION_PLANS:
        pid = (os.getenv(f"STRIPE_SUB_{key.upper()}") or "").strip()
        if pid:
            SUBSCRIPTION_PLANS[key]["price_id"] = pid


def credit_balance(row: Optional[Dict[str, Any]]) -> int:
    """One pool: merge legacy columns."""
    if not row:
        return 0
    return int(row.get("picture_credits") or 0) + int(row.get("video_credits") or 0)


def deduct_update(row: Dict[str, Any], amount: int) -> Optional[Dict[str, int]]:
    """Spend from the merged pool, draining picture first."""
    amount = int(amount)
    if amount <= 0:
        return {
            "picture_credits": int(row.get("picture_credits") or 0),
            "video_credits": int(row.get("video_credits") or 0),
        }
    pic = int(row.get("picture_credits") or 0)
    vid = int(row.get("video_credits") or 0)
    total = pic + vid
    if total < amount:
        return None
    from_pic = min(pic, amount)
    from_vid = amount - from_pic
    return {
        "picture_credits": pic - from_pic,
        "video_credits": vid - from_vid,
    }


def add_credits_update(row: Dict[str, Any], amount: int) -> Dict[str, int]:
    amount = int(amount)
    pic = int(row.get("picture_credits") or 0) + int(row.get("video_credits") or 0) + amount
    return {"picture_credits": pic, "video_credits": 0}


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
                "name": f"PercfectAI — {pkg['name']} ({pkg['credits']} credits)",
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
