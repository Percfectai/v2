"""Unified Percfect credit wallet.

One balance for everything. 1 credit = 1 US cent (CREDIT_USD).
  • Standard image: 20 credits (10x xAI's 2 cents)
  • Standard video: 20 credits per second (10x xAI's 2 cents/s)
  • Spicy (image/video/extend): 10x the provider's cost, see studio_jobs_spicy.py
  • Trading card: 200 credits flat
  • Build Your Character: 500 credits flat

Credit packs (Stripe Checkout, price_data from this file so the name/receipt match):
  • $5  = 500 credits    trial, needs the trial code, once per account
  • $10 = 1,000 credits
  • $20 = 2,000 credits
  • $30 = 3,000 credits
  • $50 = 5,500 credits
  • Custom: any whole-dollar amount from $10 to $500 = 100 credits per dollar

Legacy DB columns picture_credits + video_credits are merged for display and spend.
New purchases add to the unified credits balance.
"""

from __future__ import annotations

import os
from typing import Any, Dict, Optional

# 1 credit = 1 cent. Changed from 10 cents on the cents migration (all prices x10,
# balances x10 by migrations/20261202_credits_to_cents.sql).
CREDIT_USD = 0.01

# —— Rate card ——
# Every generation = 4x what it costs us, in cents (owner rule, 2026-12-05;
# lowered from 10x). Credits round up to the nearest cent.
GENERATION_MARKUP = 4
# xAI list prices (docs.grok.com/docs/pricing, 2026-12-02):
#   grok-imagine-image $0.02/image; grok-imagine-video-1.5-lite $0.02/s (same at 480p and 720p)
#   grok-imagine-video (the only one that can extend) $0.05/s
#   grok-imagine-video-1.5 (used for 2+ reference images) $0.08/s
import math as _math


def _xai_credits(usd: float) -> int:
    """GENERATION_MARKUP x our cost, in credits (1 credit = 1 cent), rounded up."""
    return int(_math.ceil(round(usd * GENERATION_MARKUP / CREDIT_USD, 6)))


XAI_IMAGE_USD = 0.02
XAI_VIDEO_USD_PER_SEC = 0.02          # one reference or none
XAI_VIDEO_MULTIREF_USD_PER_SEC = 0.08  # two or more references
XAI_EXTEND_USD_PER_SEC = 0.05
STANDARD_IMAGE_CREDITS = _xai_credits(XAI_IMAGE_USD)                 # 8
STANDARD_VIDEO_CREDITS_PER_SEC = _xai_credits(XAI_VIDEO_USD_PER_SEC)  # 8
MULTIREF_VIDEO_CREDITS_PER_SEC = _xai_credits(XAI_VIDEO_MULTIREF_USD_PER_SEC)  # 32
EXTEND_CREDITS_PER_SEC = _xai_credits(XAI_EXTEND_USD_PER_SEC)         # 20
# Spicy image: Z-Image Spicy ~1.2 cents/image → 5 credits base (4x).
# First reference included in base; each additional ref +2 cents → +8 credits.
SPICY_IMAGE_CREDITS = 5
SPICY_IMAGE_EXTRA_REF_CREDITS = 8
# Spicy video: set from studio_jobs_spicy.py live provider rate × 4.
SPICY_VIDEO_CREDITS_PER_SEC = 60
TRADING_CARD_CREDITS = 200
BUILD_YOUR_CHARACTER_CREDITS = 500
PERCFECT_PRECISION_COST = BUILD_YOUR_CHARACTER_CREDITS
IMAGE_CREDIT_COST = STANDARD_IMAGE_CREDITS  # percfect_api.edit_cost imports this name

# Photos still: each attached reference photo adds this on top of the base generate
REFERENCE_PHOTO_CREDIT_COST = 0  # references don't change xAI's price
MAX_REFERENCE_PHOTOS = 3
MAX_VIDEO_REFERENCE_PHOTOS = 4
# Default max for spicy image models if the caller does not pass the model's limit
DEFAULT_SPICY_IMAGE_MAX_REFS = 4


def character_generate_cost(num_reference_photos: int = 0, *, super_accuracy: bool = False) -> int:
    """Character front generate cost.

    - Regular Generate: 20 credits flat
    - Build Your Character (super_accuracy): 500 credits flat
    """
    if super_accuracy:
        return int(BUILD_YOUR_CHARACTER_CREDITS)
    return int(STANDARD_IMAGE_CREDITS)


def photo_generate_cost(num_reference_photos: int = 0) -> int:
    """Percfect Pictures — 20 credits; references are free."""
    n = max(0, min(int(MAX_REFERENCE_PHOTOS), int(num_reference_photos or 0)))
    return STANDARD_IMAGE_CREDITS + (REFERENCE_PHOTO_CREDIT_COST * n)


def image_cost(count: int = 1) -> int:
    return STANDARD_IMAGE_CREDITS * max(1, int(count))


def video_rate_for_refs(num_reference_images: int = 0) -> int:
    """Credits per second. 2+ reference images run on the pricier multi-reference model."""
    if int(num_reference_images or 0) >= 2:
        return int(MULTIREF_VIDEO_CREDITS_PER_SEC)
    return int(STANDARD_VIDEO_CREDITS_PER_SEC)


def video_cost(seconds: int, num_reference_images: int = 0) -> int:
    """Standard video generate cost: 20 credits/s, or 80/s with two or more references."""
    return max(1, int(seconds)) * video_rate_for_refs(num_reference_images)


def extend_video_cost(seconds: int) -> int:
    """Standard extend cost: 50 credits per second (extend runs on the original video model)."""
    return max(1, int(seconds)) * EXTEND_CREDITS_PER_SEC


def spicy_image_cost(num_references: int = 0, max_refs: int = None) -> int:
    """Spicy image cost.

    12 credits includes the image and the first reference (10x ~1.2 cent provider cost).
    Each additional reference is +20 credits (10x 2 cents).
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
# Regular Generate limits (shown to users without naming the provider).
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


# Live Stripe price IDs (acct_1TjTOiBERYAsj2fv)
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

# $5 trial: hidden until the buyer enters TRIAL_CODE, once per account.
TRIAL_PACKAGE_KEY = "trial_5"
TRIAL_PACKAGE: Dict[str, Any] = {
    "name": "Trial · 500 Credits",
    "price": 500,
    "credits": 500,
    "tagline": "$5 trial · 500 credits · see the magic",
    "price_id": None,
}
TRIAL_CODE = (os.environ.get("TRIAL_CODE") or "SEETHEMAGIC").strip().upper()

# Custom amount: whole dollars, 100 credits per dollar.
CUSTOM_PACKAGE_KEY = "custom"
CUSTOM_MIN_USD = 10
CUSTOM_MAX_USD = 500


def custom_package(usd: int) -> Optional[Dict[str, Any]]:
    """A one-off pack for a whole-dollar amount, or None if out of range."""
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
    "starter": {
        "name": "Starter",
        "price": 2500,
        "credits_per_month": 3000,
        "topup_bonus_pct": 10,
        "tagline": "Get started",
        "price_id": None,
    },
    "creator": {
        "name": "Creator",
        "price": 5000,
        "credits_per_month": 6000,
        "topup_bonus_pct": 15,
        "tagline": "Steady creator flow",
        "featured": True,
        "price_id": None,
    },
    "pro": {
        "name": "Pro",
        "price": 7500,
        "credits_per_month": 9000,
        "topup_bonus_pct": 20,
        "tagline": "Daily production",
        "price_id": None,
    },
    "studio": {
        "name": "Studio",
        "price": 10000,
        "credits_per_month": 12000,
        "topup_bonus_pct": 25,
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


def _wallet_cols(total: int) -> Dict[str, int]:
    """New balance for an account that uses the unified `credits` column.

    picture_credits is kept equal and video_credits at 0, so any code that still
    reads only the legacy columns sees the same balance as credit_balance().
    """
    total = int(total)
    return {"credits": total, "picture_credits": total, "video_credits": 0}


def deduct_update(row: Dict[str, Any], amount: int) -> Optional[Dict[str, int]]:
    amount = int(amount)
    if amount <= 0:
        if row.get("credits") is not None:
            return _wallet_cols(int(row.get("credits") or 0))
        return {
            "picture_credits": int(row.get("picture_credits") or 0),
            "video_credits": int(row.get("video_credits") or 0),
        }
    if row.get("credits") is not None:
        cur = int(row.get("credits") or 0)
        if cur < amount:
            return None
        return _wallet_cols(cur - amount)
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
        return _wallet_cols(int(row.get("credits") or 0) + amount)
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


# ── Shared wallet helpers (restored; removed from app.py in 39f2dd9 / 613b807) ──
# stripe_credits and percfect_comics call these
# by bare name; they now live here and are imported explicitly by those modules.
def _user_credits(row) -> int:
    return credit_balance(row)


def _grant_credits(user_id, amount: int) -> None:
    from flask import current_app
    add_credits(current_app.supabase, user_id, int(amount))


# ── Race-safe wallet moves ─────────────────────────────────────────────────────────────────────────────────────────────
# Reading a balance and writing back "balance - cost" lets two jobs that start together both pass the
# check and both write the same new balance, so the second video is free. These helpers write only if the
# balance is still what we just read (a compare-and-set on the row), and read again if it moved.
def _wallet_select(bump) -> str:
    cols = ["credits", "picture_credits", "video_credits"]
    for c in (bump or {}):
        if c not in cols:
            cols.append(c)
    return ",".join(cols)


def _cas_write(sb, user_id, row: Dict[str, Any], vals: Dict[str, Any]) -> bool:
    """Write `vals` only if the wallet columns still hold what `row` says. True when it was applied."""
    q = sb.table("users").update(vals).eq("id", user_id)
    if row.get("credits") is not None:
        q = q.eq("credits", int(row["credits"]))
    else:
        for col in ("picture_credits", "video_credits"):
            if row.get(col) is None:
                q = q.is_(col, "null")
            else:
                q = q.eq(col, int(row[col]))
    return bool(q.execute().data)


def _bumped(row: Dict[str, Any], vals: Dict[str, Any], bump) -> Dict[str, Any]:
    for col, delta in (bump or {}).items():
        vals[col] = max(0, int(row.get(col) or 0) + int(delta))
    return vals


def reserve_credits(sb, user_id, amount: int, bump: Optional[Dict[str, int]] = None, attempts: int = 8):
    """Take `amount` credits from the CURRENT balance (read fresh from the database, never a cached one).

    Returns (True, new_balance) when taken, (False, current_balance) when the balance is too low.
    `bump` adds to counter columns in the same write, e.g. {"videos_today": 1}.
    Raises RuntimeError if the balance kept changing under us (callers treat that as a refusal)."""
    amount = int(amount)
    if amount <= 0:
        return True, None
    for _ in range(max(1, int(attempts))):
        row = sb.table("users").select(_wallet_select(bump)).eq("id", user_id).single().execute().data or {}
        upd = deduct_update(row, amount)
        if upd is None:
            return False, credit_balance(row)
        if _cas_write(sb, user_id, row, _bumped(row, dict(upd), bump)):
            return True, credit_balance(upd)
    raise RuntimeError("wallet busy, try again")


def add_credits(sb, user_id, amount: int, bump: Optional[Dict[str, int]] = None, attempts: int = 8) -> int:
    """Add `amount` credits (refund, grant) to the CURRENT balance. Returns the new balance."""
    amount = int(amount)
    for _ in range(max(1, int(attempts))):
        row = sb.table("users").select(_wallet_select(bump)).eq("id", user_id).single().execute().data \
            or {"picture_credits": 0, "video_credits": 0}
        upd = add_credits_update(row, amount)
        if _cas_write(sb, user_id, row, _bumped(row, dict(upd), bump)):
            return credit_balance(upd)
    raise RuntimeError("wallet busy, try again")
