"""Promo and offers — discounts, campaigns, referral codes."""
from flask import Blueprint, request, jsonify, redirect, url_for, flash, render_template, current_app, session, Response, send_file, abort
from flask_login import login_required, current_user
import os
import re
import datetime
import json
import base64
import requests
import stripe
from app_shared import supabase
from typing import Optional
bp = Blueprint("promo_offers", __name__)

def init_app(app):
    if bp.name not in getattr(app, "blueprints", {}):
        app.register_blueprint(bp)

# ── Promo / Offers ────────────────────────────────────────
# Typos / spoken forms → real code in promo_codes
_PROMO_ALIASES = {
    "LAUNCHMOTION": "MOTIONLAUNCH",
    "MOTIONLAUCH": "MOTIONLAUNCH",
    "MOTIONLAUNH": "MOTIONLAUNCH",
    "MOITIONLAUNCH": "MOTIONLAUNCH",
    # Common typos Nick/users type: double-M, LUNCH not LAUNCH
    "MOTIONLUNCH": "MOTIONLAUNCH",
    "MMOTIONLUNCH": "MOTIONLAUNCH",
    "MMOTIONLAUNCH": "MOTIONLAUNCH",
    "MOTIONLAUNC": "MOTIONLAUNCH",
    "MOTION": "MOTIONLAUNCH",
    "LAUNCHWEEK": "LAUNCH",
    "SULTAN": "SULTANSPECIAL",
    "SULTANS": "SULTANSPECIAL",
    "DEVIANT": "DEVIANTVIP",
    "DEVIANTART": "DEVIANTVIP",
    "DAVIP": "DEVIANTVIP",
    "400TEST": "TEST400",
    "500TEST": "TEST500",
}

# Free promo codes — private (never list on public pages).
# One unified wallet: image_credits = total credits granted (video_credits always 0).
# 1 credit = 1 cent. Image 50 credits, video 100 credits/s.
_CANONICAL_PROMO_CODES = {
    "300": {
        "description": "Test code — 300 wallet credits ($3.00)",
        "image_credits": 300,
        "video_credits": 0,
        "max_uses": None,
        "max_uses_per_user": 1,
        "active": True,
    },
    "300TEST": {
        "description": "Test code — 300 wallet credits ($3.00)",
        "image_credits": 300,
        "video_credits": 0,
        "max_uses": None,
        "max_uses_per_user": 1,
        "active": True,
    },
    # Owner test codes. "test 400", "TEST400", "Test 400" all normalize to TEST400.
    "TEST400": {
        "description": "Test code — 400 wallet credits ($4.00)",
        "image_credits": 400,
        "video_credits": 0,
        "max_uses": None,
        "max_uses_per_user": 1,
        "active": True,
    },
    "TEST500": {
        "description": "Test code — 500 wallet credits ($5.00)",
        "image_credits": 500,
        "video_credits": 0,
        "max_uses": None,
        "max_uses_per_user": 1,
        "active": True,
    },
    "LAUNCH": {
        "description": "Launch welcome — 250 wallet credits",
        "image_credits": 250,  # ~1/3 of Try pack
        "video_credits": 0,
        "max_uses": None,
        "max_uses_per_user": 1,
        "active": True,
    },
    "SULTANSPECIAL": {
        "description": "Sultan VIP — 500 wallet credits",
        "image_credits": 500,
        "video_credits": 0,
        "max_uses": None,
        "max_uses_per_user": 1,
        "active": True,
    },
    "DEVIANTVIP": {
        "description": "DeviantArt VIP — 750 wallet credits",
        "image_credits": 750,  # equals Try pack
        "video_credits": 0,
        "max_uses": None,
        "max_uses_per_user": 1,
        "active": True,
    },
    "MOTIONLAUNCH": {
        "description": "Motion launch — 600 wallet credits",
        "image_credits": 600,  # 10 × 6 credits/sec video rate
        "video_credits": 0,
        "max_uses": None,
        "max_uses_per_user": 1,
        "active": True,
    },
}


def _normalize_promo_code(code: str) -> str:
    """Uppercase, strip spaces/quotes/punctuation → letters+digits only."""
    raw = (code or "").upper()
    cleaned = re.sub(r"[^A-Z0-9]+", "", raw)
    if not cleaned:
        return ""
    return _PROMO_ALIASES.get(cleaned, cleaned)


def _ensure_canonical_promo(code: str) -> Optional[dict]:
    """Upsert product-truth promo so DB amounts always match the ladder."""
    spec = _CANONICAL_PROMO_CODES.get(code)
    if not spec:
        return None
    row = {
        "code": code,
        "description": spec["description"],
        "image_credits": int(spec["image_credits"]),
        "video_credits": int(spec.get("video_credits") or 0),
        "max_uses": spec.get("max_uses"),
        "max_uses_per_user": int(spec.get("max_uses_per_user") or 1),
        "active": True,
    }
    try:
        # Prefer update-if-exists so we don't zero uses_count
        existing = (
            supabase.table("promo_codes")
            .select("id,uses_count")
            .eq("code", code)
            .limit(1)
            .execute()
        )
        rows = (existing.data if existing else None) or []
        if rows:
            supabase.table("promo_codes").update({
                "description": row["description"],
                "image_credits": row["image_credits"],
                "video_credits": row["video_credits"],
                "max_uses": row["max_uses"],
                "max_uses_per_user": row["max_uses_per_user"],
                "active": True,
            }).eq("code", code).execute()
        else:
            row["uses_count"] = 0
            supabase.table("promo_codes").insert(row).execute()
    except Exception as e:
        try:
            supabase.table("promo_codes").upsert({**row, "uses_count": 0}, on_conflict="code").execute()
        except Exception as e2:
            current_app.logger.warning("promo seed upsert failed %s: %s / %s", code, e, e2)
            return None
    try:
        res = (
            supabase.table("promo_codes")
            .select("*")
            .eq("code", code)
            .eq("active", True)
            .limit(1)
            .execute()
        )
        rows = (res.data if res else None) or []
        return rows[0] if rows else None
    except Exception as e:
        current_app.logger.warning("promo seed re-read failed %s: %s", code, e)
        return None


def _lookup_stripe_promo(code: str):
    if not stripe.api_key:
        return None
    try:
        promos = stripe.PromotionCode.list(code=_normalize_promo_code(code), active=True, limit=1)
        if promos.data:
            return promos.data[0].id
    except Exception:
        pass
    return None


def _redeem_db_promo(user_id, code: str):
    normalized = _normalize_promo_code(code)
    if not normalized:
        return None, "Enter a promo code."

    # Avoid maybe_single() — empty result raises on some PostgREST clients → 500 Internal Error
    try:
        res = (
            supabase.table("promo_codes")
            .select("*")
            .eq("code", normalized)
            .eq("active", True)
            .limit(1)
            .execute()
        )
        rows = res.data if res and getattr(res, "data", None) is not None else []
        if not isinstance(rows, list):
            rows = [rows] if rows else []
        promo = rows[0] if rows else None
    except Exception as e:
        current_app.logger.warning("promo lookup failed for %s: %s", normalized, e)
        return None, "Could not look up promo codes right now. Try again or email support@percfectai.com."

    if not promo and normalized in _CANONICAL_PROMO_CODES:
        promo = _ensure_canonical_promo(normalized)

    if not promo:
        # Friendly message — show what they typed (normalized) when useful
        typed = (code or "").strip() or normalized
        return None, f"The code “{typed}” doesn’t exist."

    if promo.get("expires_at"):
        try:
            expires = datetime.datetime.fromisoformat(str(promo["expires_at"]).replace("Z", "+00:00"))
            if expires.tzinfo is None:
                expires = expires.replace(tzinfo=datetime.timezone.utc)
            if expires < datetime.datetime.now(datetime.timezone.utc):
                return None, f"The code “{normalized}” is expired."
        except Exception:
            pass

    max_uses = promo.get("max_uses")
    if max_uses is not None and (promo.get("uses_count") or 0) >= max_uses:
        return None, f"The code “{normalized}” is no longer available."

    try:
        prior = (
            supabase.table("promo_redemptions")
            .select("id")
            .eq("user_id", user_id)
            .eq("promo_code_id", promo["id"])
            .execute()
        )
        prior_rows = (prior.data if prior else None) or []
        if prior_rows and len(prior_rows) >= (promo.get("max_uses_per_user") or 1):
            return None, f"You already redeemed “{normalized}”."
    except Exception as e:
        current_app.logger.warning("promo prior check failed: %s", e)

    # Canonical product codes always grant the ladder amounts (fixes stale DB rows).
    canon = _CANONICAL_PROMO_CODES.get(normalized)
    if canon:
        img = int(canon["image_credits"])
        vid = int(canon.get("video_credits") or 0)
        # Keep DB row in sync so admin views match what users get
        try:
            supabase.table("promo_codes").update({
                "image_credits": img,
                "video_credits": vid,
                "description": canon["description"],
                "active": True,
                "max_uses_per_user": int(canon.get("max_uses_per_user") or 1),
            }).eq("id", promo["id"]).execute()
        except Exception as e:
            current_app.logger.warning("promo amount sync failed %s: %s", normalized, e)
    else:
        img = int(promo.get("image_credits") or 0)
        vid = int(promo.get("video_credits") or 0)
    if img <= 0 and vid <= 0:
        return None, f"The code “{normalized}” doesn’t exist."

    try:
        from credit_wallet import add_credits_update
        row = supabase.table("users").select("*").eq("id", user_id).single().execute()
        update = add_credits_update(row.data or {}, img + vid)
        supabase.table("users").update(update).eq("id", user_id).execute()
    except Exception as e:
        current_app.logger.exception("promo grant failed user=%s code=%s: %s", user_id, normalized, e)
        return None, "Could not add credits. Try again or email support@percfectai.com."

    try:
        supabase.table("promo_redemptions").insert({
            "user_id": user_id,
            "promo_code_id": promo["id"],
        }).execute()
        supabase.table("promo_codes").update({
            "uses_count": (promo.get("uses_count") or 0) + 1,
        }).eq("id", promo["id"]).execute()
    except Exception as e:
        current_app.logger.warning("promo redemption row failed (credits may already be granted): %s", e)

    total = img + vid
    msg = f"Code {normalized} redeemed! Added {total} credits to your wallet."
    if promo.get("description"):
        msg = f"{promo['description']} — {msg}"
    return {"ok": True, "message": msg, "image_credits": img, "video_credits": vid, "code": normalized, "credits": total}, None


def _redeem_promo(user_id, code: str):
    try:
        result, db_err = _redeem_db_promo(user_id, code)
    except Exception as e:
        current_app.logger.exception("promo redeem crash: %s", e)
        return None, "Something went wrong redeeming that code. Try again or email support@percfectai.com."
    if result:
        return result, None
    if db_err:
        return None, db_err

    stripe_id = _lookup_stripe_promo(code)
    if stripe_id:
        session["stripe_promo_id"] = stripe_id
        session["stripe_promo_code"] = _normalize_promo_code(code)
        session.modified = True
        return {
            "ok": True,
            "checkout_only": True,
            "message": f"Discount code {_normalize_promo_code(code)} will apply at checkout.",
        }, None

    typed = (code or "").strip() or _normalize_promo_code(code)
    return None, f"The code “{typed}” doesn’t exist."


def _promo_return_url(*, ok: bool = False, message: str = "") -> str:
    """Safe post-redeem redirect. Never send users to a dead / blocked path."""
    dest = (request.form.get("redirect") or "").strip()
    # Settings offers tab
    if dest.startswith("/settings") or "settings" in (request.referrer or ""):
        base = url_for("account_settings.account_settings") + "#offers"
        if message and not ok:
            # query before hash
            from urllib.parse import quote
            return url_for("account_settings.account_settings") + "?promo_error=" + quote(message[:240]) + "#offers"
        if message and ok:
            from urllib.parse import quote
            return url_for("account_settings.account_settings") + "?promo_ok=" + quote(message[:240]) + "#offers"
        return base
    # Default: buy credits offers block
    from urllib.parse import quote
    if message and not ok:
        return url_for("stripe_credits.buy_credits") + "?promo_error=" + quote(message[:240])
    if message and ok:
        return url_for("stripe_credits.buy_credits") + "?promo_ok=" + quote(message[:240])
    return url_for("stripe_credits.buy_credits")


@bp.route("/redeem-promo", methods=["POST"])
@bp.route("/studios/redeem-promo", methods=["POST"])
@login_required
def redeem_promo():
    code = request.form.get("code", "").strip()
    if request.is_json:
        code = (request.get_json() or {}).get("code", code).strip()

    try:
        result, err = _redeem_promo(current_user.id, code)
    except Exception as e:
        current_app.logger.exception("redeem-promo route crash: %s", e)
        result, err = None, "Something went wrong. Try again or email support@percfectai.com."

    wants_json = request.is_json or "application/json" in request.headers.get("Accept", "")

    if err:
        if wants_json:
            return jsonify({"error": err}), 400
        flash(err, "danger")
        return redirect(_promo_return_url(ok=False, message=err))

    if wants_json:
        return jsonify(result)

    msg = (result or {}).get("message") or "Code redeemed."
    flash(msg, "success")
    return redirect(_promo_return_url(ok=True, message=msg))



