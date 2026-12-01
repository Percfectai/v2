"""Unified Percfect credit wallet.

One balance for everything. Five tiers:
  • Standard image: 5 credits flat
  • Standard video: 10 credits per second
  • Spicy image: 10 credits (includes 1 reference) + 2 per additional ref, capped at model max
  • Spicy video: 15 credits per second
  • Trading card: 20 credits flat
  • Build Your Character: 50 credits flat

Credit packs (Stripe live):
  • $10 = 100 credits  (price_1Ui0SJBERYAsj2fvegCxNCMV)
  • $20 = 200 credits  (price_1Ui0SKBERYAsj2fvpmTQKFWI)
  • $30 = 300 credits  (price_1Ui0SKBERYAsj2fvFnqDzszD)
  • $50 = 550 credits  (price_1Ui0SLBERYAsj2fvkTIRL09P)

Legacy DB columns picture_credits + video_credits are merged for display and spend.
New purchases add to the unified credits balance.
"""

from __future__ import annotations

import os
from typing import Any, Dict, Optional

# —— Five-tier rate card ——
STANDARD_IMAGE_CREDITS = 5
STANDARD_VIDEO_CREDITS_PER_SEC = 10
SPICY_IMAGE_CREDITS = 10
SPICY_IMAGE_EXTRA_REF_CREDITS = 2
SPICY_VIDEO_CREDITS_PER_SEC = 15
TRADING_CARD_CREDITS = 20
BUILD_YOUR_CHARACTER_CREDITS = 50

# Photos still: each attached reference photo adds this on top of the base generate
REFERENCE_PHOTO_CREDIT_COST = 1
MAX_REFERENCE_PHOTOS = 3
MAX_VIDEO_REFERENCE_PHOTOS = 4
# Default max for spicy image models if the caller does not pass the model's limit
DEFAULT_SPICY_IMAGE_MAX_REFS = 4


def character_generate_cost(num_reference_photos: int = 0, *, super_accuracy: bool = False) -> int:
    """Character front generate cost.

    - Regular Generate: 5 credits flat
    - Build Your Character (super_accuracy): 50 credits flat
    """
    if super_accuracy:
        return int(BUILD_YOUR_CHARACTER_CREDITS)
    return int(STANDARD_IMAGE_CREDITS)


def photo_generate_cost(num_reference_photos: int = 0) -> int:
    """Percfect Pictures — 5 base + 1 per ref (max 3 → 8)."""
    n = max(0, min(int(MAX_REFERENCE_PHOTOS), int(num_reference_photos or 0)))
    return STANDARD_IMAGE_CREDITS + (REFERENCE_PHOTO_CREDIT_COST * n)


def image_cost(count: int = 1) -> int:
    return STANDARD_IMAGE_CREDITS * max(1, int(count))


def video_rate_for_refs(num_reference_images: int = 0) -> int:
    return int(STANDARD_VIDEO_CREDITS_PER_SEC)


def video_cost(seconds: int, num_reference_images: int = 0) -> int:
    """Standard video generate cost. 10 credits per second."""
    return max(1, int(seconds)) * STANDARD_VIDEO_CREDITS_PER_SEC


def extend_video_cost(seconds: int) -> int:
    """Standard extend cost. 10 credits per second."""
    return max(1, int(seconds)) * STANDARD_VIDEO_CREDITS_PER_SEC


def spicy_image_cost(num_references: int = 0, max_refs: int = None) -> int:
    """Spicy image cost.

    10 credits includes the image and the first reference.
    Each additional reference is +2 credits.
    Clamped to the model's max reference count (default 4).
    """
    cap = int(max_refs) if max_refs is not None else DEFAULT_SPICY_IMAGE_MAX_REFS
    n = max(0, min(cap, int(num_references or 0)))
    extra = max(0, n - 1)
    return SPICY_IMAGE_CREDITS + (SPICY_IMAGE_EXTRA_REF_CREDITS * extra)


def spicy_video_cost(seconds: int) -> int:
    return max(1, int(seconds)) * SPICY_VIDEO_CREDITS_PER_SEC


def trading_card_cost() -> int:
    return TRADING_CARD_CREDITS


# Battle Cards tickets (separate from credits)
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


# Live Stripe price IDs (acct_1TjTOiBERYAsj2fv)
CREDIT_PACKAGES: Dict[str, Dict[str, Any]] = {
    "pack_10": {
        "name": "100 Credits",
        "price": 1000,
        "credits": 100,
        "tagline": "$10 · 100 credits",
        "price_id": "price_1Ui0SJBERYAsj2fvegCxNCMV",
    },
    "pack_20": {
        "name": "200 Credits",
        "price": 2000,
        "credits": 200,
        "tagline": "$20 · 200 credits",
        "price_id": "price_1Ui0SKBERYAsj2fvpmTQKFWI",
    },
    "pack_30": {
        "name": "300 Credits",
        "price": 3000,
        "credits": 300,
        "tagline": "$30 · 300 credits",
        "featured": True,
        "price_id": "price_1Ui0SKBERYAsj2fvFnqDzszD",
    },
    "pack_50": {
        "name": "550 Credits",
        "price": 5000,
        "credits": 550,
        "tagline": "$50 · 550 credits (best value)",
        "price_id": "price_1Ui0SLBERYAsj2fvkTIRL09P",
    },
}

SUBSCRIPTION_PLANS: Dict[str, Dict[str, Any]] = {
    "creator": {
        "name": "Creator",
        "price": 1900,
        "credits_per_month": 300,
        "topup_bonus_pct": 15,
        "tagline": "Steady creator flow",
        "price_id": None,
    },
    "pro": {
        "name": "Pro",
        "price": 3900,
        "credits_per_month": 750,
        "topup_bonus_pct": 25,
        "tagline": "Daily production",
        "featured": True,
        "price_id": None,
    },
    "studio": {
        "name": "Studio",
        "price": 7900,
        "credits_per_month": 2000,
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
    """Optional override from env. Live price IDs are already set above."""
    import os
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
    if not row:
        return 0
    if row.get("credits") is not None:
        return int(row.get("credits") or 0)
    return int(row.get("picture_credits") or 0) + int(row.get("video_credits") or 0)


def deduct_update(row: Dict[str, Any], amount: int) -> Optional[Dict[str, int]]:
    amount = int(amount)
    if amount <= 0:
        if row.get("credits") is not None:
            return {"credits": int(row.get("credits") or 0)}
        return {
            "picture_credits": int(row.get("picture_credits") or 0),
            "video_credits": int(row.get("video_credits") or 0),
        }
    if row.get("credits") is not None:
        cur = int(row.get("credits") or 0)
        if cur < amount:
            return None
        return {"credits": cur - amount}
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
    if row.get("credits") is not None:
        return {"credits": int(row.get("credits") or 0) + amount}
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
