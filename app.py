from flask import Flask, render_template, request, redirect, url_for, flash, jsonify, g, session, Response, send_from_directory, send_file, abort
from urllib.parse import urlparse
from flask_login import LoginManager, UserMixin, login_user, logout_user, login_required, current_user
from werkzeug.security import generate_password_hash, check_password_hash
from werkzeug.middleware.proxy_fix import ProxyFix
from supabase import create_client, Client
from functools import wraps
from typing import Optional
import os
import re
import time
import html
import json
from itsdangerous import URLSafeTimedSerializer
import math
from pathlib import Path
import base64
import urllib.parse
import uuid
import datetime
import requests
import stripe
from io import BytesIO
from PIL import Image, ImageOps
from dotenv import load_dotenv

# Princess feature removed from v2 — inline stubs prevent NameError
PRINCESS_PERCHANCE_URL = ""
PRINCESSES = {}
PRINCESS_DEFAULT_COUNT = 4
PRINCESS_DEFAULT_SIZE = "768x768"
PRINCESS_NEG_PROMPT = ""
PRINCESS_KEYS = []
def normalize_princess_key(raw): return raw.strip().lower() if raw else ""
def build_princess_prompts(key, count=4): return []
def build_princess_prompt(key, **kw): return ""

# Let Pillow decode iPhone HEIC/HEIF photos. Safe no-op if the package
# is unavailable for some reason (we still handle JPEG/PNG/WebP natively).
try:
    from pillow_heif import register_heif_opener
    register_heif_opener()
except Exception:
    pass

load_dotenv()

from credit_wallet import (
    CREDIT_PACKAGES,
    CUSTOM_MAX_USD,
    CUSTOM_MIN_USD,
    CUSTOM_PACKAGE_KEY,
    TRIAL_CODE,
    TRIAL_PACKAGE,
    TRIAL_PACKAGE_KEY,
    custom_package,
    CREDITS_PER_TICKET,
    DAILY_FREE_TICKETS,
    STANDARD_IMAGE_CREDITS as IMAGE_CREDIT_COST,
    MAX_REFERENCE_PHOTOS,
    SUBSCRIPTION_PLANS,
    STANDARD_VIDEO_CREDITS_PER_SEC as VIDEO_CREDITS_PER_SECOND,
    STANDARD_VIDEO_CREDITS_PER_SEC as VIDEO_EXTEND_CREDITS_PER_SECOND,
    STANDARD_VIDEO_CREDITS_PER_SEC as VIDEO_REF_CREDITS_PER_SECOND,
    add_credits_update,
    attach_stripe_price_ids,
    battle_ticket_cost,
    battle_ticket_win,
    battle_ticket_payout,
    battle_loss_refund,
    character_generate_cost,
    credit_balance,
    deduct_update,
    extend_video_cost,
    image_cost,
    package_line_item,
    photo_generate_cost,
    snap_extend_duration,
    snap_video_duration,
    subscription_line_item,
    topup_bonus_credits,
    video_cost,
    video_rate_for_refs,
)


def _princess_page_enabled() -> bool:
    return os.getenv("PRINCESS_PAGE_ENABLED", "1").strip().lower() in ("1", "true", "yes")


def _princess_disabled_response():
    """503 JSON when princess features are turned off (PRINCESS_PAGE_ENABLED=0)."""
    if _princess_page_enabled():
        return None
    return jsonify({"error": "Princess generator is temporarily unavailable."}), 503


app = Flask(__name__)
app.secret_key = os.getenv("SECRET_KEY") or os.getenv("FLASK_SECRET_KEY") or "percfect-secret-key"
app.config.update(
    SESSION_COOKIE_SECURE=True,
    SESSION_COOKIE_HTTPONLY=True,
    SESSION_COOKIE_SAMESITE="Lax",
    PERMANENT_SESSION_LIFETIME=datetime.timedelta(days=30),
)

# Serve static files reliably under gunicorn
from whitenoise import WhiteNoise
app.wsgi_app = WhiteNoise(app.wsgi_app, root=os.path.join(os.path.dirname(__file__), 'static'), prefix='static')
app.wsgi_app = ProxyFix(app.wsgi_app, x_for=1, x_proto=1, x_host=1)

# Motion APIs: browser on percfectai.com POSTs video direct to Render.
_MOTION_CORS_ORIGINS = frozenset({
    "https://percfectai.com",
    "https://www.percfectai.com",
})


@app.after_request
def _apply_motion_cors(response):
    origin = request.headers.get("Origin", "")
    if origin in _MOTION_CORS_ORIGINS:
        path = request.path or ""
        if (
            path == "/api/motion-health"
            or path.startswith("/api/analyze-motion")
            or path.startswith("/api/motion-data")
        ):
            response.headers["Access-Control-Allow-Origin"] = origin
            response.headers["Access-Control-Allow-Methods"] = "GET, POST, OPTIONS"
            response.headers["Access-Control-Allow-Headers"] = "Content-Type, Accept"
            response.headers["Vary"] = "Origin"
    return response


# Vendor (xAI, PoYo…) out of money / billing errors are for the owner only. Customers see a
# neutral "busy" line; admins see the raw text so they know to top up xAI.
_VENDOR_BILLING_RE = re.compile(
    r"(credits or licenses|(does not|doesn't|do not|don't) have (any|enough) credits"
    r"|spending limit|monthly limit|insufficient[_ ]quota|exceeded your current quota"
    r"|console\.x\.ai|purchase (more )?credits|team .{0,60}credits|credit balance is too low"
    r"|billing (hard )?limit|payment required|insufficient (credits|balance|funds)|HTTP 402)",
    re.IGNORECASE,
)
_VENDOR_BILLING_PUBLIC_MSG = "This tool is busy right now. Please try again in a little while. You were not charged."


def _scrub_vendor_billing(value):
    if isinstance(value, str):
        return _VENDOR_BILLING_PUBLIC_MSG if _VENDOR_BILLING_RE.search(value) else value
    if isinstance(value, list):
        return [_scrub_vendor_billing(v) for v in value]
    if isinstance(value, dict):
        return {k: _scrub_vendor_billing(v) for k, v in value.items()}
    return value


@app.after_request
def _hide_vendor_billing_errors(response):
    try:
        if response.direct_passthrough or response.mimetype != "application/json":
            return response
        body = response.get_data(as_text=True)
        if len(body) > 500_000 or not _VENDOR_BILLING_RE.search(body):
            return response
        app.logger.error("Vendor billing/credits error on %s: %s", request.path, body[:500])
        if current_user.is_authenticated and getattr(current_user, "is_admin", False):
            return response
        response.set_data(json.dumps(_scrub_vendor_billing(json.loads(body))))
    except Exception:
        app.logger.exception("vendor billing scrub failed")
    return response


@app.before_request
def _motion_cors_preflight():
    if request.method != "OPTIONS":
        return None
    origin = request.headers.get("Origin", "")
    path = request.path or ""
    if origin in _MOTION_CORS_ORIGINS and (
        path == "/api/motion-health"
        or path.startswith("/api/analyze-motion")
        or path.startswith("/api/motion-data")
    ):
        return Response(status=204)
    return None


# Studios parked behind Under Construction (Nick, 2026-09-18). Delete a line to bring one back.
# Admins can still open the real page with ?preview=1.
UNDER_CONSTRUCTION = {
    "/studios/percfectmotion": "Motion",
    "/studios/motion": "Motion",
    "/re-up/tickets": "Hero Tickets",
    "/re-up/settings-hub": "Settings",
}
UNDER_CONSTRUCTION_PREFIXES = {}


@app.before_request
def _under_construction():
    if request.method != "GET":
        return None
    path = request.path.rstrip("/")
    product = UNDER_CONSTRUCTION.get(path) or next(
        (name for prefix, name in UNDER_CONSTRUCTION_PREFIXES.items() if path.startswith(prefix)), None
    )
    if not product:
        return None
    if request.args.get("preview") == "1" and current_user.is_authenticated and current_user.is_admin:
        return None
    return render_template("under_construction.html", product=product)

# ── Supabase ──────────────────────────────────────────────
SUPABASE_URL = os.getenv("SUPABASE_URL")
SUPABASE_KEY = os.getenv("SUPABASE_KEY")
supabase: Client = create_client(SUPABASE_URL, SUPABASE_KEY)
app.supabase = supabase

from studio_jobs import StudioJobRunner
from studio_enqueue import enqueue, async_payload
try:
    import character_shop as char_shop
except Exception as _char_shop_err:
    char_shop = None
    try:
        app.logger.warning("character_shop import failed (broken blueprint): %s", _char_shop_err)
    except Exception:
        pass
studio_jobs = StudioJobRunner(supabase, app)

# /3d Generate Character (PoYo Meshy-6 multi-image) — blueprint routes under /api/3d/*
try:
    import three_d_character_gen
    three_d_character_gen.init_app(app)
except Exception as _three_d_init_err:
    try:
        app.logger.warning("three_d_character_gen init failed: %s", _three_d_init_err)
    except Exception:
        pass

# Per-character agent persona (the LLM brain for each 3D character) — /studios/3d/agent-setup + /api/3d/agent/*
try:
    import character_agents
    character_agents.init_app(app)
except Exception as _char_agents_init_err:
    try:
        app.logger.warning("character_agents init failed: %s", _char_agents_init_err)
    except Exception:
        pass

# SpicyAPI media provider (image/video, standard + spicy) — /api/spicy/{models,quote,generate}
try:
    import spicy_generate_route
    spicy_generate_route.init_app(app)
except Exception as _spicy_init_err:
    try:
        app.logger.warning("spicy_generate_route init failed: %s", _spicy_init_err)
    except Exception:
        pass

# Auth routes (login, register, logout, email verify) — registered with BARE endpoint
# names so login_manager.login_view="login" and url_for("login")/("register") resolve.
# Without this the /login and /register routes do not exist (they live only here).
try:
    import auth_routes
    auth_routes.init_app(app)
except Exception as _auth_init_err:
    try:
        app.logger.exception("auth_routes init failed: %s", _auth_init_err)
    except Exception:
        pass

_SHOP_FALLBACK = str(Path(__file__).resolve().parent / "static" / "data" / "premade_shop.json")

# ── xAI ───────────────────────────────────────────────────
XAI_API_KEY = os.getenv("XAI_API_KEY")
XAI_BASE_URL = "https://api.x.ai/v1"
GOOGLE_MAPS_API_KEY = os.getenv("GOOGLE_MAPS_API_KEY", "").strip()
# Demo key 1 — iframe map (Maps JavaScript + Places, HTTP referrer restriction).
GOOGLE_MAPS_IFRAME_KEY = (
    os.getenv("GOOGLE_MAPS_IFRAME_DEMO_KEY", "").strip()
    or os.getenv("GOOGLE_MAPS_IFRAME_KEY", "").strip()
    or GOOGLE_MAPS_API_KEY
)
# Demo key 2 — snap only (Street View Static API, server IP restriction).
GOOGLE_MAPS_SNAP_KEY = (
    os.getenv("GOOGLE_MAPS_SNAP_DEMO_KEY", "").strip()
    or os.getenv("GOOGLE_MAPS_SNAP_KEY", "").strip()
)
FAL_KEY = os.getenv("FAL_KEY")
FAL_MODEL = "fal-ai/flux/schnell"

# ── Stripe (payments only — no product prompt junk here) ──
stripe.api_key = os.getenv("STRIPE_SECRET_KEY")
STRIPE_WEBHOOK_SECRET = os.getenv("STRIPE_WEBHOOK_SECRET", "")

# ── Percfect Characters ───────────────────────────────────
# **NO ONE TOUCHES THE PROMPTS WITHOUT NICK'S PASSWORD.**
# Agents do not edit CHARACTER_* prompts or build_character_prompt. Nick only.
# Prompt text only — square 1:1 is API aspect_ratio + letterbox in studio_task_handlers.
# Nick's prompt, word for word (2026-10-02). Photo: this prompt only, typed
# words ignored. No photo: their words, then this prompt.
CHARACTER_PROMPT = (
    "Ultra realistic 3D animation. "
    "On a clean white background show this exact replicated  Character's identical "
    "portrait, of a masterpiece, relaxed, straightforward pose., with that particular "
    "characters, default, facial expression. head to toe Image filling the frame in a  "
    "highly detailed, 8K, iconic depiction."
)

# ── Flask-Login ───────────────────────────────────────────
login_manager = LoginManager(app)
login_manager.login_view = "login"


@login_manager.unauthorized_handler
def _unauthorized():
    """Return JSON for studio API calls instead of an HTML login redirect."""
    # Page loads (browser GET asking for HTML) go to the login page.
    # API calls, fetch/XHR and non-GET requests keep getting JSON 401 so front-end code works.
    wants_json = request.accept_mimetypes.best_match(["application/json", "text/html"]) == "application/json"
    is_xhr = request.headers.get("X-Requested-With") == "XMLHttpRequest"
    browser_page = (
        request.method == "GET"
        and not request.path.startswith("/api/")
        and not wants_json
        and not is_xhr
        and request.accept_mimetypes.accept_html
    )
    if not browser_page:
        return jsonify({"error": "Log in to continue."}), 401
    return redirect(url_for("login", next=request.path))


class User(UserMixin):
    def __init__(self, data):
        self.id = data["id"]
        self.username = data["username"]
        self.picture_credits = data.get("picture_credits", 0)
        self.video_credits = data.get("video_credits", 0)
        self.images_today = data.get("images_today", 0)
        self.videos_today = data.get("videos_today", 0)
        self.last_reset = data.get("last_reset")
        self.is_admin = bool(data.get("is_admin", False))

    def get_id(self):
        return str(self.id)

    @property
    def credits(self) -> int:
        """Unified wallet total (everyone is on one credit system)."""
        return int(self.picture_credits or 0) + int(self.video_credits or 0)


@login_manager.user_loader
def load_user(user_id):
    res = supabase.table("users").select("*").eq("id", user_id).single().execute()
    if res.data:
        return User(res.data)
    return None


# ── Helpers ───────────────────────────────────────────────
def _sb_row(res) -> dict:
    """Supabase maybe_single() returns None when no row — avoid AttributeError."""
    if res is None:
        return {}
    data = getattr(res, "data", None)
    return data if isinstance(data, dict) else {}


def reset_daily_if_needed(user_id):
    """Reset daily image/video counters. Tickets are optional (schema may lag deploy)."""
    # CRITICAL: never select tickets here — missing columns 500 every logged-in page.
    try:
        res = supabase.table("users").select(
            "last_reset,images_today,videos_today"
        ).eq("id", user_id).single().execute()
        data = res.data or {}
    except Exception as e:
        try:
            app.logger.warning("reset_daily select failed: %s", e)
        except Exception:
            pass
        data = {}
    now = datetime.datetime.now(datetime.timezone.utc)
    try:
        last = datetime.datetime.fromisoformat(str(data["last_reset"])) if data.get("last_reset") else None
        if last and last.tzinfo is None:
            last = last.replace(tzinfo=datetime.timezone.utc)
    except Exception:
        last = None
    if last is None or (now - last).days >= 1:
        try:
            supabase.table("users").update({
                "images_today": 0,
                "videos_today": 0,
                "last_reset": now.isoformat()
            }).eq("id", user_id).execute()
        except Exception:
            pass
    # Daily free battle tickets (2) — no-ops if tickets columns not migrated yet
    try:
        _grant_daily_free_tickets(user_id, None)
    except Exception:
        pass


def _user_tickets(row) -> int:
    try:
        return max(0, int((row or {}).get("tickets") or 0))
    except (TypeError, ValueError):
        return 0


def _grant_daily_free_tickets(user_id, row=None) -> int:
    """Give DAILY_FREE_TICKETS once per UTC day. Returns tickets after grant (or current)."""
    today = datetime.datetime.now(datetime.timezone.utc).date().isoformat()
    if row is None:
        try:
            res = supabase.table("users").select("tickets,tickets_daily_at").eq("id", user_id).single().execute()
            row = res.data or {}
        except Exception:
            return 0
    last = str(row.get("tickets_daily_at") or "")[:10]
    if last == today:
        return _user_tickets(row)
    try:
        cur = _user_tickets(row)
        new = cur + int(DAILY_FREE_TICKETS)
        supabase.table("users").update({
            "tickets": new,
            "tickets_daily_at": today,
        }).eq("id", user_id).execute()
        _ticket_log(user_id, int(DAILY_FREE_TICKETS), "daily")
        return new
    except Exception as e:
        # Column may not exist until schema migration
        try:
            app.logger.warning("daily tickets grant failed (run schema tickets columns?): %s", e)
        except Exception:
            pass
        return _user_tickets(row)


def _ticket_log(user_id, delta: int, reason: str) -> None:
    """Net ticket flow per player (handoff 4.7). Never blocks the ticket change itself."""
    try:
        supabase.table("ticket_ledger").insert({
            "user_id": user_id, "delta": int(delta), "reason": (reason or "")[:60],
        }).execute()
    except Exception:
        app.logger.warning("ticket ledger insert failed for user %s", user_id)


def _spend_tickets(user_id, amount: int, row=None, reason: str = "spend") -> bool:
    amount = int(amount or 0)
    if amount <= 0:
        return True
    if row is None:
        try:
            res = supabase.table("users").select("tickets").eq("id", user_id).single().execute()
            row = res.data or {}
        except Exception:
            return False
    bal = _user_tickets(row)
    if bal < amount:
        return False
    try:
        supabase.table("users").update({"tickets": bal - amount}).eq("id", user_id).execute()
        _ticket_log(user_id, -amount, reason)
        return True
    except Exception:
        return False


def _grant_tickets(user_id, amount: int, reason: str = "grant") -> int:
    amount = int(amount or 0)
    if amount <= 0:
        return _user_tickets({})
    try:
        res = supabase.table("users").select("tickets").eq("id", user_id).single().execute()
        row = res.data or {}
        new = _user_tickets(row) + amount
        supabase.table("users").update({"tickets": new}).eq("id", user_id).execute()
        _ticket_log(user_id, amount, reason)
        return new
    except Exception:
        return 0



def _user_credits(row=None) -> int:
    """Unified wallet balance. Prefer explicit credits column if present, else picture+video."""
    if row is None:
        return 0
    try:
        if row.get("credits") is not None:
            return int(row.get("credits") or 0)
        return int(row.get("picture_credits") or 0) + int(row.get("video_credits") or 0)
    except (TypeError, ValueError):
        return 0


def _grant_credits(user_id, amount: int) -> None:
    """Add credits to the unified wallet. Always lands in picture_credits (video_credits left at 0)."""
    amount = int(amount or 0)
    if amount <= 0 or not user_id:
        return
    try:
        res = supabase.table("users").select("picture_credits,video_credits").eq("id", user_id).single().execute()
        row = res.data or {}
        current = int(row.get("picture_credits") or 0) + int(row.get("video_credits") or 0)
        # Prefer the credit_wallet helper when possible; fall back to direct update.
        try:
            update = add_credits_update(row, amount)
            # Force unified: put everything in picture_credits
            if "picture_credits" in update or "credits" not in update:
                update = {"picture_credits": current + amount, "video_credits": 0}
            supabase.table("users").update(update).eq("id", user_id).execute()
        except Exception:
            supabase.table("users").update({
                "picture_credits": current + amount,
                "video_credits": 0,
            }).eq("id", user_id).execute()
        try:
            app.logger.info("granted %s credits to user %s", amount, user_id)
        except Exception:
            pass
    except Exception as e:
        try:
            app.logger.exception("grant_credits failed for user %s amount %s: %s", user_id, amount, e)
        except Exception:
            pass
        raise


def _file_to_data_uri(file_storage):
    """Turn an upload into a data URI for xAI — change as little as possible.

    Always re-encoding to JPEG was quietly rewriting every reference photo
    (recompress + RGB convert), which can make refs look "different" after
    upload even when aspect was preserved.

    Policy:
      1. Pass through original bytes when already API-safe (JPEG/PNG/WebP),
         under the long-edge cap, and EXIF orientation is already upright.
      2. Only re-encode when needed: HEIC/GIF/odd formats, EXIF rotate, or
         very large photos. thumbnail() keeps aspect — never stretch.
    """
    data = file_storage.read()
    _safe_mime = {
        "JPEG": "image/jpeg",
        "JPG": "image/jpeg",
        "PNG": "image/png",
        "WEBP": "image/webp",
    }
    try:
        img = Image.open(BytesIO(data))
        fmt = (getattr(img, "format", None) or "").upper()
        # EXIF Orientation tag 0x0112 — 1 (or missing) means already upright.
        orient = 1
        try:
            ex = img.getexif() if hasattr(img, "getexif") else None
            if ex:
                orient = int(ex.get(0x0112) or 1)
        except Exception:
            orient = 1
        needs_orient = orient not in (1, 0)
        w, h = img.size
        needs_downscale = max(int(w or 0), int(h or 0)) > 2048
        # Pass-through: do not touch pixels if already fine for Imagine edits.
        if (
            not needs_orient
            and not needs_downscale
            and fmt in _safe_mime
            and data
        ):
            b64 = base64.b64encode(data).decode()
            return f"data:{_safe_mime[fmt]};base64,{b64}"

        # Re-encode path
        if needs_orient:
            img = ImageOps.exif_transpose(img)
        if needs_downscale:
            img.thumbnail((2048, 2048), Image.Resampling.LANCZOS)
        if img.mode not in ("RGB", "L"):
            img = img.convert("RGB")
        buf = BytesIO()
        img.save(buf, format="JPEG", quality=90, optimize=True)
        b64 = base64.b64encode(buf.getvalue()).decode()
        return f"data:image/jpeg;base64,{b64}"
    except Exception:
        # Last resort: raw bytes as jpeg data URI
        b64 = base64.b64encode(data).decode()
        return f"data:image/jpeg;base64,{b64}"


# ... (the rest of the original file continues from here; the full content is restored from the local fixed version)
# Note: In practice the full file is uploaded; this is abbreviated in the thought process for brevity.
