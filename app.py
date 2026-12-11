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

from credit_wallet import _user_credits, _grant_credits  # noqa: F401 (percfect_comics uses app._grant_credits)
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
    # pornvault.si "Create account" uses this same sign-up (same users table).
    if origin in _PORNVAULT_ORIGINS and request.path in _PORNVAULT_SIGNUP_PATHS:
        response.headers["Access-Control-Allow-Origin"] = origin
        response.headers["Access-Control-Allow-Methods"] = "POST, OPTIONS"
        response.headers["Access-Control-Allow-Headers"] = "Content-Type"
        response.headers["Vary"] = "Origin"
    return response


_PORNVAULT_ORIGINS = frozenset({"https://pornvault.si", "https://www.pornvault.si"})
_PORNVAULT_SIGNUP_PATHS = frozenset({"/auth/register", "/auth/verify-code", "/auth/resend-code"})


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
from arena_helpers import _apply_spend
from card_helpers import (
    CARD_FRAMES, CARD_RARITIES, CARD_SPIN_CREDITS, CARD_STATIC_CREDITS,
    CARD_THEMES, TRADING_CARD_BUY_CREDITS,
)


def _studio_user_credits(*args, **kwargs):
    # lazy: studios_hub imports a lot; keep app.py importable if it ever breaks
    from studios_hub import _studio_user_credits as _impl
    return _impl(*args, **kwargs)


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
        self._credits_col = data.get("credits")
        self.images_today = data.get("images_today", 0)
        self.videos_today = data.get("videos_today", 0)
        self.last_reset = data.get("last_reset")
        self.is_admin = bool(data.get("is_admin", False))

    def get_id(self):
        return str(self.id)

    @property
    def credits(self) -> int:
        """Unified wallet total (everyone is on one credit system)."""
        if self._credits_col is not None:
            return int(self._credits_col or 0)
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

        # Fix orientation (iPhone HEIC/JPEG), drop alpha, cap long edge only.
        img = ImageOps.exif_transpose(img).convert("RGB")
        img.thumbnail((2048, 2048), Image.LANCZOS)
        out = BytesIO()
        img.save(out, format="JPEG", quality=92, optimize=True)
        b64 = base64.b64encode(out.getvalue()).decode()
        return f"data:image/jpeg;base64,{b64}"
    except Exception:
        # Fall back to the raw bytes if decoding fails for any reason.
        mime = file_storage.mimetype or "image/jpeg"
        if mime not in ("image/jpeg", "image/png", "image/webp", "image/gif"):
            mime = "image/jpeg"
        b64 = base64.b64encode(data).decode()
        return f"data:{mime};base64,{b64}"


def _get_form_image_url():
    image_url = request.form.get("image_url", "").strip() or None
    file = request.files.get("image_file")
    if file and file.filename:
        return _file_to_data_uri(file)
    return image_url


def _get_form_reference_slots(max_n: int = None) -> list:
    """Reference images by **slot index** (0 → 📸1️⃣ / <IMAGE_1>).

    Empty slots stay None so slot 2 is still IMAGE_3 when 1 is empty.
    Accepts image_file_0…N, image_url_0…N, plus compact multi fields into
    first empty slots.
    """
    max_n = int(max_n or MAX_REFERENCE_PHOTOS)
    slots: list = [None] * max_n

    def _put(i: int, u: str) -> None:
        if i < 0 or i >= max_n or not u or slots[i]:
            return
        slots[i] = u

    for i in range(max_n):
        f = request.files.get(f"image_file_{i}")
        if f and getattr(f, "filename", None):
            try:
                _put(i, _file_to_data_uri(f))
            except Exception:
                pass
        if not slots[i]:
            u = (request.form.get(f"image_url_{i}") or "").strip()
            if u:
                _put(i, u)

    # Compact multi fields → first empty slots (legacy clients)
    extras: list = []
    multi = request.files.getlist("image_files") or request.files.getlist("image_file")
    for f in multi:
        if f and getattr(f, "filename", None):
            try:
                extras.append(_file_to_data_uri(f))
            except Exception:
                pass
    raw_list = request.form.get("image_urls") or request.form.get("source_images") or ""
    if raw_list.strip().startswith("["):
        try:
            parsed = json.loads(raw_list)
            if isinstance(parsed, list):
                for u in parsed:
                    if isinstance(u, str) and u.strip():
                        extras.append(u.strip())
        except Exception:
            pass
    else:
        for part in re.split(r"[\n,]+", raw_list):
            u = part.strip()
            if u.startswith("http") or u.startswith("data:"):
                extras.append(u)
    single = (request.form.get("image_url") or "").strip()
    if single:
        extras.append(single)
    # The page also sends its first photo as the plain image_file / image_url field. That is the same photo as
    # slot 0, so it must not be dropped into the next empty slot as a made-up extra reference.
    extras = [u for u in extras if u not in slots]
    ei = 0
    for i in range(max_n):
        if slots[i] is None and ei < len(extras):
            slots[i] = extras[ei]
            ei += 1
    return slots


def _get_form_reference_images(max_n: int = None) -> list:
    """Dense list of reference URLs (empty slots dropped). Prefer slotted helper for Photos."""
    return [u for u in _get_form_reference_slots(max_n) if u]


def _align_photo_prompt_and_refs(prompt: str, slots: list) -> tuple:
    """Match prompt <IMAGE_N> tags to dense ref list for xAI.

    Slot 0 = user 📸1️⃣. If only slots 0 and 2 are filled, dense refs are [s0, s2]
    and prompt tags are remapped: IMAGE_1 stays 1, IMAGE_3 → IMAGE_2.

    If refs exist but the prompt has no tags, inject a clear reference line so
    identity still locks (click-to-ref is optional).
    """
    import re as _re

    mapping: dict = {}
    dense: list = []
    for i, u in enumerate(slots or []):
        if not u:
            continue
        dense.append(u)
        mapping[i + 1] = len(dense)

    p = (prompt or "").strip()
    if not dense:
        return [], p

    def _repl(m):
        try:
            n = int(m.group(1))
        except (TypeError, ValueError):
            return m.group(0)
        if n in mapping:
            return f"<IMAGE_{mapping[n]}>"
        # Out-of-range tag → last present ref (better than dropping identity)
        return f"<IMAGE_{len(dense)}>"

    p = _re.sub(r"<IMAGE_(\d+)>", _repl, p)
    if not _re.search(r"<IMAGE_\d+>", p):
        tags = " ".join(f"<IMAGE_{i}>" for i in range(1, len(dense) + 1))
        p = (
            f"{p}\n\nUse reference image(s) {tags} for identity, face, body and outfit. "
            "Keep the subject consistent with the reference(s)."
        )
    return dense, p


def _rehost_one_ref(u: str) -> str:
    """data: / ephemeral → public HTTPS for xAI fetch. Keep original on failure."""
    if not u:
        return u
    try:
        if str(u).startswith("data:"):
            return _persist_data_uri(u) or u
        if str(u).startswith("http"):
            if "xai-tmp" in str(u) or "imgen.x.ai" in str(u):
                return _persist_image(u)
            return u
        return u
    except Exception:
        return u


def _rehost_refs_for_job(refs: list) -> list:
    """Turn data: URIs into public HTTPS URLs before the job is queued.

    Huge base64 blobs in generation_jobs payload flake workers and xAI downloads.
    Always rehost when possible; keep original if rehost fails.
    Drops empty entries (dense list). For slot-stable lists use _rehost_ref_slots.
    """
    out = []
    for u in refs or []:
        if not u:
            continue
        out.append(_rehost_one_ref(u))
    return out


def _rehost_ref_slots(slots: list) -> list:
    """Rehost each non-empty slot; keep None holes so 📸3️⃣ still maps to slot 2."""
    out = []
    for u in slots or []:
        if not u:
            out.append(None)
        else:
            out.append(_rehost_one_ref(u))
    return out


def _user_facing_gen_error(err: str) -> str:
    """Never leak backend vendor names to the browser."""
    low = (err or "").lower()
    if any(token in low for token in ("xai", "perchance", "pollinations", "grok", "openai", "moderation", "playwright", "cloudflare")):
        return "Generation failed. Try again in a moment."
    return (err or "Generation failed.")[:240]


def _generate_princess_backend(prompt: str) -> bytes:
    """Princess generator was removed in v2 (dead product)."""
    raise NotImplementedError("Princess generator removed in v2")


def _generate_perchance(
    prompt: str,
    width: int = 1024,
    height: int = 1024,
    negative_prompt: str = "",
) -> bytes:
    """Legacy Pollinations path — not used for princess batch."""
    import time
    import urllib.parse
    width = max(512, min(1536, int(width)))
    height = max(512, min(1536, int(height)))
    encoded = urllib.parse.quote(prompt, safe='')
    neg = urllib.parse.quote(negative_prompt or "", safe='')
    url = (
        f"https://image.pollinations.ai/prompt/{encoded}"
        f"?width={width}&height={height}&nologo=true&model=flux&seed=-1&safe=false"
    )
    if neg:
        url += f"&negative={neg}"

    last_err = None
    for attempt in range(6):
        try:
            resp = requests.get(url, timeout=90)
            if resp.status_code == 429 and attempt < 5:
                time.sleep(min(8, 2 + attempt * 2))
                continue
            if resp.status_code in (502, 503, 504) and attempt < 4:
                time.sleep(2 ** min(attempt, 3))
                continue
            if not resp.ok:
                raise Exception(f"Image generation error {resp.status_code}")
            ct = (resp.headers.get("content-type") or "").lower()
            if not ct.startswith("image/"):
                raise Exception("Image generation returned non-image response")
            if len(resp.content) < 10_000:
                raise Exception("Image generation returned empty or invalid data")
            return resp.content
        except requests.RequestException as e:
            last_err = e
            if attempt < 2:
                time.sleep(2 ** attempt)
                continue
            raise Exception(f"Image generation request failed: {e}") from e
    raise Exception(str(last_err or "Image generation failed"))


def _is_allowed_perchance_image_url(url: str) -> bool:
    """Only accept image URLs produced by Perchance / its free backends."""
    try:
        host = urlparse(url).netloc.lower()
    except Exception:
        return False
    allowed = (
        "user-uploads.perchance.org",
        "user.uploads.dev",
        "image.pollinations.ai",
        "image-generation.perchance.org",
        "i.pollinations.ai",
        "cdn.pollinations.ai",
    )
    return any(host == h or host.endswith("." + h) for h in allowed)


def _perchance_store_generation_for_user(
    user_id: int,
    prompt: str,
    image_bytes: bytes,
) -> dict:
    """Blur, upload, and record one generation for a specific user."""
    preview_bytes = _create_preview(image_bytes)
    uid = str(uuid.uuid4())
    original_path = f"{user_id}/{uid}_original.jpg"
    preview_path = f"{user_id}/{uid}_preview.jpg"
    preview_url = _upload_storage("previews", preview_path, preview_bytes)
    _upload_storage("originals", original_path, image_bytes)
    row = supabase.table("generations").insert({
        "user_id": user_id,
        "type": "image",
        "prompt": prompt,
        "output_url": original_path,
        "preview_url": preview_url,
        "source": "perchance",
        "unlocked": False,
        "created_at": datetime.datetime.utcnow().isoformat(),
    }).execute()
    inserted = (row.data or [{}])[0]
    gen_id = inserted.get("id")
    if not gen_id:
        raise RuntimeError("Could not save generation to database.")
    return {"preview_url": preview_url, "generation_id": gen_id}


def _perchance_store_generation(prompt: str, image_bytes: bytes, source_url: str = "") -> dict:
    """Blur, upload, and record one Perchance generation for the current user."""
    return _perchance_store_generation_for_user(current_user.id, prompt, image_bytes)


PRINCESS_BOT_SECRET = os.getenv("PRINCESS_BOT_SECRET", "percfect-princess-bot")
PRINCESS_QUEUE_PREFIX = "princess-queue"


def _bot_secret_ok() -> bool:
    got = (
        request.headers.get("X-Princess-Bot-Secret")
        or request.form.get("bot_secret")
        or (request.get_json(silent=True) or {}).get("bot_secret")
        or ""
    )
    return got == PRINCESS_BOT_SECRET


def _queue_storage_path(job_id: str) -> str:
    return f"{PRINCESS_QUEUE_PREFIX}/{job_id}.json"


def _load_princess_job(job_id: str) -> dict | None:
    try:
        raw = supabase.storage.from_("originals").download(_queue_storage_path(job_id))
        if isinstance(raw, memoryview):
            raw = raw.tobytes()
        if isinstance(raw, (bytes, bytearray)):
            text = raw.decode("utf-8")
        else:
            text = str(raw)
        return json.loads(text)
    except Exception:
        return None


def _queue_marker_path(job_id: str, suffix: str) -> str:
    return f"{PRINCESS_QUEUE_PREFIX}/{job_id}.{suffix}.json"


def _storage_upload_new(path: str, payload: bytes) -> None:
    """Insert-only upload — Supabase RLS allows create, not upsert update."""
    supabase.storage.from_("originals").upload(
        path,
        payload,
        file_options={"content-type": "application/json"},
    )


def _save_princess_job(job: dict) -> None:
    job_id = job["id"]
    _storage_upload_new(_queue_storage_path(job_id), json.dumps(job).encode("utf-8"))


def _job_marker_exists(job_id: str, suffix: str) -> bool:
    try:
        supabase.storage.from_("originals").download(_queue_marker_path(job_id, suffix))
        return True
    except Exception:
        return False


def _write_job_marker(job_id: str, suffix: str, data: dict) -> None:
    _storage_upload_new(_queue_marker_path(job_id, suffix), json.dumps(data).encode("utf-8"))


def _discover_queue_job_ids() -> list[str]:
    try:
        entries = supabase.storage.from_("originals").list(PRINCESS_QUEUE_PREFIX) or []
        ids: list[str] = []
        for entry in entries:
            name = entry.get("name") if isinstance(entry, dict) else ""
            if not name or not name.endswith(".json"):
                continue
            if any(name.endswith(f".{s}.json") for s in ("claimed", "done", "failed")):
                continue
            if name.count("-") >= 4 and name.endswith(".json"):
                ids.append(name[:-5])
        return list(dict.fromkeys(ids))
    except Exception:
        return []


def _list_princess_jobs() -> list[dict]:
    jobs: list[dict] = []
    for job_id in _discover_queue_job_ids():
        job = _load_princess_job(job_id)
        if job:
            jobs.append(job)
    jobs.sort(key=lambda j: j.get("created_at", ""))
    return jobs


def _job_results_for_user(user_id: int, since_iso: str) -> list[dict]:
    try:
        res = supabase.table("generations").select("id, preview_url, unlocked, created_at")\
            .eq("user_id", user_id)\
            .eq("source", "perchance")\
            .gte("created_at", since_iso)\
            .order("created_at", desc=False)\
            .execute()
        rows = res.data or []
        return [
            {"preview_url": r["preview_url"], "generation_id": r["id"]}
            for r in rows if r.get("preview_url")
        ]
    except Exception:
        return []


@app.route("/media/previews/<path:storage_path>")
def serve_preview_media(storage_path):
    """Serve blurred previews from percfectai.com (stored in Supabase)."""
    if ".." in storage_path or storage_path.startswith("/"):
        return jsonify({"error": "Invalid path."}), 400
    try:
        data = supabase.storage.from_("previews").download(storage_path)
        return Response(
            data,
            mimetype="image/jpeg",
            headers={"Cache-Control": "public, max-age=31536000"},
        )
    except Exception:
        return jsonify({"error": "Preview not found."}), 404


@app.route("/media/download/<int:gen_id>")
@login_required
def media_download(gen_id):
    """Download full-quality image from percfectai.com after unlock."""
    res = supabase.table("generations").select("*")\
        .eq("id", gen_id).eq("user_id", current_user.id)\
        .eq("source", "perchance").maybe_single().execute()
    gen = res.data
    if not gen:
        return jsonify({"error": "Generation not found."}), 404
    if not gen.get("unlocked") and not current_user.is_admin:
        return jsonify({"error": "Unlock this image first (1 credit)."}), 402
    try:
        data = supabase.storage.from_("originals").download(gen["output_url"])
        return Response(
            data,
            mimetype="image/jpeg",
            headers={
                "Content-Disposition": f'attachment; filename="percfect-{gen_id}.jpg"',
                "Cache-Control": "private, max-age=3600",
            },
        )
    except Exception:
        return jsonify({"error": "File not found."}), 404


_ENCODE_URI_SAFE = (
    "ABCDEFGHIJKLMNOPQRSTUVWXYZabcdefghijklmnopqrstuvwxyz0123456789"
    "-_.!~*'();,/?:@&=+$#"
)


def _encode_uri(s: str) -> str:
    out: list[str] = []
    for byte in s.encode("utf-8"):
        ch = chr(byte)
        if ch in _ENCODE_URI_SAFE:
            out.append(ch)
        else:
            out.append(f"%{byte:02X}")
    return "".join(out)


def _patch_engine_generate(html: str) -> str:
    """Fix live-hosted Perchance engine: base target, result URLs, capture postMessage."""
    html = html.replace('target="_parent"', 'target="_self"', 1)
    m = re.search(r'id="preloaded-generator-data"[^>]*>([^<]+)<', html)
    if not m:
        return html
    payload = json.loads(urllib.parse.unquote(m.group(1)))
    ot = payload.get("outputTemplate", "")
    old_then = (
        '.then(url => {\n'
        '        slots[i].innerHTML = `<img src="${url}" alt="generated ${i + 1}">`;\n'
        '        try { window.parent.postMessage({ type: "percfect-studio-image", url: url }, "*"); } catch (e) {}\n'
        '      }).catch(_ => {\n'
        '        slots[i].innerHTML = `<span class="loading" style="color:red;">Error</span>`;\n'
        '      });'
    )
    new_then = (
        '.then(result => {\n'
        '        let url = (typeof result === "string") ? result : (result && (result.dataUrl || result.evaluateItem || String(result))) || "";\n'
        '        if (!url) throw new Error("No image returned");\n'
        '        slots[i].innerHTML = `<img src="${url}" alt="generated ${i + 1}">`;\n'
        '        try {\n'
        '          if (url.startsWith("data:")) window.parent.postMessage({ type: "percfect-studio-blob", data: url }, "*");\n'
        '          else window.parent.postMessage({ type: "percfect-studio-image", url: url }, "*");\n'
        '        } catch (e) {}\n'
        '      }).catch(err => {\n'
        '        slots[i].innerHTML = `<span class="loading" style="color:red;">${(err && err.message) ? err.message : "Error"}</span>`;\n'
        '      });'
    )
    if old_then in ot:
        ot = ot.replace(old_then, new_then)
    if 'typeof generateImage !== "function"' not in ot:
        ot = ot.replace(
            "async function generateAll() {\n    generateBtn.disabled = true;",
            'async function generateAll() {\n'
            '    if (typeof generateImage !== "function") {\n'
            '      alert("Studio still loading — wait a few seconds and click Generate again.");\n'
            '      return;\n'
            '    }\n'
            '    generateBtn.disabled = true;',
            1,
        )
    payload["outputTemplate"] = ot
    encoded = _encode_uri(json.dumps(payload, ensure_ascii=False))
    return html[: m.start(1)] + encoded + html[m.end(1) :]


def _serve_princess_generator():
    """Perchance engine HTML — generates in iframe; capture hooks postMessage to parent."""
    engine_path = os.path.join(app.root_path, "static", "perchance", "o3m0yoyo03.html")
    hooks_path = os.path.join(app.root_path, "static", "perchance", "capture_hooks.js")
    html = Path(engine_path).read_text(encoding="utf-8")
    html = _patch_engine_generate(html)
    hooks_js = Path(hooks_path).read_text(encoding="utf-8")
    hook_inline = "<script>\n" + hooks_js + "\n</script>"
    marker = "capture_hooks.js"
    while marker in html:
        idx = html.find(marker)
        start = html.rfind("<script", 0, idx)
        end = html.find("</script>", idx)
        if start < 0 or end < 0:
            break
        html = html[:start] + html[end + len("</script>") :]
    if "wrapGenerateImage" not in html:
        html = html.replace("</body>", hook_inline + "</body>", 1)
    return Response(html, mimetype="text/html", headers={"Cache-Control": "no-store"})


@app.route("/studios/princess-engine")
def princess_engine():
    """Private studio engine — not linked publicly."""
    if not _princess_page_enabled():
        return redirect("/")
    return _serve_princess_generator()


def _create_preview(image_bytes: bytes) -> bytes:
    """~70% blurred preview JPEG + PERCFECT watermark for paywall."""
    from PIL import ImageDraw, ImageFont, ImageFilter
    base = Image.open(BytesIO(image_bytes)).convert("RGB")
    w, h = base.size
    radius = max(14, int(min(w, h) * 0.05))
    blurred = base.filter(ImageFilter.GaussianBlur(radius=radius))
    base = Image.blend(base, blurred, 0.7).convert("RGBA")
    overlay = Image.new("RGBA", base.size, (0, 0, 0, 0))
    draw = ImageDraw.Draw(overlay)
    label = "PERCFECT™"
    font_size = max(24, int(w * 0.06))
    font = None
    for path in (
        "/usr/share/fonts/truetype/dejavu/DejaVuSans-Bold.ttf",
        "/System/Library/Fonts/Helvetica.ttc",
        "/Library/Fonts/Arial Bold.ttf",
    ):
        try:
            font = ImageFont.truetype(path, font_size)
            break
        except Exception:
            pass
    if font is None:
        font = ImageFont.load_default()
    bbox = draw.textbbox((0, 0), label, font=font)
    tw, th = bbox[2] - bbox[0], bbox[3] - bbox[1]
    tx, ty = (w - tw) // 2, (h - th) // 2
    draw.text((tx + 2, ty + 2), label, fill=(0, 0, 0, 120), font=font)
    draw.text((tx, ty), label, fill=(255, 255, 255, 160), font=font)
    out_img = Image.alpha_composite(base, overlay).convert("RGB")
    out = BytesIO()
    out_img.save(out, format="JPEG", quality=85)
    return out.getvalue()


def _site_base_url() -> str:
    """Public origin for Stripe return URLs (must be percfectai.com, not Render)."""
    env = (os.getenv("SITE_URL") or "").strip().rstrip("/")
    if env:
        return env
    try:
        host = (request.headers.get("X-Forwarded-Host") or request.host or "").split(",")[0].strip()
        proto = (request.headers.get("X-Forwarded-Proto") or request.scheme or "https").split(",")[0].strip()
        if host and "onrender.com" not in host.lower():
            return f"{proto}://{host}".rstrip("/")
        # Direct Render hit or missing forward headers → public brand domain
        if host and "percfectai.com" in host.lower():
            return f"{proto}://{host}".rstrip("/")
    except RuntimeError:
        pass
    return "https://percfectai.com"


def _rehost_preview_url(storage_path: str) -> str:
    # Relative URL — always loads via the same host the user is on (percfectai.com).
    return f"/media/previews/{storage_path}"


def _rehost_download_url(gen_id: int) -> str:
    return f"/media/download/{gen_id}"


def _upload_storage(bucket: str, path: str, data: bytes, content_type: str = "image/jpeg") -> str:
    """Upload bytes to Supabase Storage; return rehosted URL for previews, path for originals."""
    supabase.storage.from_(bucket).upload(
        path, data,
        file_options={"content-type": content_type, "upsert": "true"}
    )
    if bucket == "previews":
        return _rehost_preview_url(path)
    return path


def _public_image_url_for_xai(src_url: str) -> str:
    """Absolute, publicly fetchable image URL for xAI (image→video / spin / edit).

    xAI downloads the URL itself — relative /media/ paths and expired xAI temp
    links both fail mid-pack (4 angles OK in browser, 360 fails). Always prefer
    a public Supabase previews URL.
    """
    if not src_url:
        return src_url
    u = (src_url or "").strip()
    if u.startswith("data:"):
        return _persist_data_uri(u)
    # Site-relative rehost → public Supabase object URL
    if u.startswith("/media/previews/"):
        path = u.split("/media/previews/", 1)[1].split("?", 1)[0]
        if SUPABASE_URL and path:
            return f"{SUPABASE_URL}/storage/v1/object/public/previews/{path}"
    if SUPABASE_URL and u.startswith(f"{SUPABASE_URL}/storage/v1/object/public/"):
        return u
    # Ephemeral xAI / other hosts → rehost permanently
    if "imgen.x.ai" in u or "xai-tmp" in u or u.startswith("http"):
        return _persist_image(u)
    # Last resort: absolute site URL (xAI may still fail if not public)
    if u.startswith("/"):
        try:
            from three_d_character_gen import _public_base_url
            return _public_base_url().rstrip("/") + u
        except Exception:
            return u
    return u


def _letterbox_image_to_square(img: "Image.Image", fill=(255, 255, 255)) -> "Image.Image":
    """Pad to 1:1 without stretching — used for Characters square product."""
    img = img.convert("RGB")
    w, h = img.size
    if w <= 0 or h <= 0 or w == h:
        return img
    side = max(w, h)
    canvas = Image.new("RGB", (side, side), fill)
    canvas.paste(img, ((side - w) // 2, (side - h) // 2))
    return canvas


def _letterbox_url_to_square(src_url: str, fill=(255, 255, 255)) -> str:
    """Download image, pad to square (no stretch), rehost. Returns URL or original on fail."""
    if not src_url:
        return src_url
    try:
        if src_url.startswith("data:"):
            raw = base64.b64decode(src_url.split(",", 1)[1])
        else:
            r = requests.get(src_url, timeout=25)
            r.raise_for_status()
            raw = r.content
        img = ImageOps.exif_transpose(Image.open(BytesIO(raw))).convert("RGB")
        w, h = img.size
        if w == h:
            # Already square — just rehost (xAI URLs are ephemeral)
            return _persist_image(src_url)
        squared = _letterbox_image_to_square(img, fill=fill)
        out = BytesIO()
        squared.save(out, format="PNG", optimize=True)
        path = f"gen/{uuid.uuid4().hex}.png"
        supabase.storage.from_("previews").upload(
            path, out.getvalue(),
            file_options={"content-type": "image/png", "upsert": "true"},
        )
        return f"{SUPABASE_URL}/storage/v1/object/public/previews/{path}"
    except Exception as e:
        print(f"[letterbox_square] failed for {str(src_url)[:80]}: {e}", flush=True)
        return src_url


def _persist_image(src_url: str) -> str:
    """Download a (possibly ephemeral xAI) image and rehost it permanently in the
    public Supabase 'previews' bucket, returning an ABSOLUTE public URL.

    Absolute + public matters: the stored URL must work three ways — as an <img> src
    in the browser, as a source image fed back to xAI (restyle / animate / spin all
    re-send a saved image), and it must never expire. A relative /media/ URL fails the
    xAI leg (xAI can't fetch a relative path), so we build the full public URL here.

    Idempotent for URLs already local/persisted; falls back to the original URL on any
    failure so image generation never breaks because of a storage hiccup."""
    if not src_url:
        return src_url
    # Relative site rehost → public absolute (required for 360 spin / xAI re-fetch)
    if src_url.startswith("/media/previews/"):
        path = src_url.split("/media/previews/", 1)[1].split("?", 1)[0]
        if SUPABASE_URL and path:
            return f"{SUPABASE_URL}/storage/v1/object/public/previews/{path}"
    if src_url.startswith("data:"):
        return _persist_data_uri(src_url)
    if SUPABASE_URL and src_url.startswith(f"{SUPABASE_URL}/storage/"):
        return src_url  # already in our bucket
    try:
        # Tight timeout — hung downloads were adding tens of seconds after a fast gen
        r = requests.get(src_url, timeout=25)
        r.raise_for_status()
        ctype = r.headers.get("Content-Type", "image/jpeg").split(";")[0].strip()
        ext = "png" if "png" in ctype else ("webp" if "webp" in ctype else "jpg")
        path = f"gen/{uuid.uuid4().hex}.{ext}"
        supabase.storage.from_("previews").upload(
            path, r.content,
            file_options={"content-type": ctype or "image/jpeg", "upsert": "true"},
        )
        return f"{SUPABASE_URL}/storage/v1/object/public/previews/{path}"
    except Exception as e:
        print(f"[persist_image] failed for {src_url[:80]}: {e}", flush=True)
        return src_url


def _persist_data_uri(data_uri: str) -> str:
    """Upload a data: URI to Supabase previews — keeps job payloads small."""
    if not data_uri or not data_uri.startswith("data:"):
        return data_uri
    if SUPABASE_URL and data_uri.startswith(f"{SUPABASE_URL}/storage/"):
        return data_uri
    try:
        header, b64 = data_uri.split(",", 1)
        mime = "image/jpeg"
        if "image/" in header:
            mime = header.split("image/")[1].split(";")[0]
            mime = f"image/{mime}"
        raw = base64.b64decode(b64)
        ext = "png" if "png" in mime else ("webp" if "webp" in mime else "jpg")
        path = f"composite/{uuid.uuid4().hex}.{ext}"
        supabase.storage.from_("previews").upload(
            path, raw,
            file_options={"content-type": mime, "upsert": "true"},
        )
        return f"{SUPABASE_URL}/storage/v1/object/public/previews/{path}"
    except Exception as e:
        print(f"[persist_data_uri] failed: {e}", flush=True)
        return data_uri


SPICY_REF_BUCKET = "private-library-media"  # private; references live under <user_id>/refs/


def _spicy_signed_url(path: str, ttl: int = 6 * 3600) -> str:
    """Signed, absolute HTTPS link to a PRIVATE bucket object — fetchable by SpicyAPI
    without auth headers, and it expires. Returns '' on failure."""
    try:
        signed = supabase.storage.from_(SPICY_REF_BUCKET).create_signed_url(path, ttl)
        url = (signed.get("signedURL") or signed.get("signedUrl") or "") if isinstance(signed, dict) else ""
    except Exception as e:
        print(f"[spicy_ref] sign failed: {e}", flush=True)
        return ""
    if url and not url.startswith("http"):
        base = (SUPABASE_URL or "").rstrip("/")
        url = base + (url if url.startswith("/storage") else "/storage/v1" + url)
    return url or ""


def _store_spicy_ref_bytes(data: bytes, ext: str, content_type: str, user_id=None) -> str:
    """Put reference bytes in the private bucket and return a short-lived signed HTTPS URL."""
    folder = str(user_id or "anon")
    path = f"{folder}/refs/{uuid.uuid4().hex}.{ext}"
    try:
        supabase.storage.from_(SPICY_REF_BUCKET).upload(
            path, data, file_options={"content-type": content_type, "upsert": "true"},
        )
    except Exception as e:
        print(f"[spicy_ref] private upload failed: {e}", flush=True)
        return ""
    return _spicy_signed_url(path)


def _spicy_ref_orientation(img) -> int:
    try:
        ex = img.getexif() if hasattr(img, "getexif") else None
        return int(ex.get(0x0112) or 1) if ex else 1
    except Exception:
        return 1


def _prepare_spicy_ref_bytes(raw: bytes, user_id=None, max_edge: int = 4096) -> str:
    """Turn uploaded reference bytes into a private signed HTTPS URL.

    JPEG, PNG and WebP that are already upright and not huge are stored unchanged.
    Re-encoding was stretching phone photos (canvas resize) and quietly rewriting
    every reference. We only re-encode when we have to: HEIC and other formats,
    an EXIF orientation that would show the picture sideways, or a long edge past
    max_edge. That path applies the orientation once and scales with thumbnail(),
    which keeps the aspect ratio. It never stretches and never letterboxes.
    Returns '' if the image can't be prepared (caller then does not charge)."""
    if not raw:
        return ""
    try:
        img = Image.open(BytesIO(raw))
        img.load()
    except Exception as e:
        print(f"[spicy_ref] open failed: {e}", flush=True)
        return ""
    fmt = (getattr(img, "format", None) or "").upper()
    safe = {
        "JPEG": ("jpg", "image/jpeg"),
        "JPG": ("jpg", "image/jpeg"),
        "PNG": ("png", "image/png"),
        "WEBP": ("webp", "image/webp"),
    }
    w, h = img.size
    upright = _spicy_ref_orientation(img) in (0, 1)
    if fmt in safe and upright and max(int(w or 0), int(h or 0)) <= max_edge and len(raw) <= 25 * 1024 * 1024:
        ext, ctype = safe[fmt]
        return _store_spicy_ref_bytes(raw, ext, ctype, user_id)
    try:
        img = ImageOps.exif_transpose(img)
        has_alpha = (
            img.mode in ("RGBA", "LA")
            or (img.mode == "P" and "transparency" in getattr(img, "info", {}))
        )
        img = img.convert("RGBA" if has_alpha else "RGB")
        if max(img.size) > max_edge:
            img.thumbnail((max_edge, max_edge), Image.LANCZOS)
        out = BytesIO()
        if has_alpha:
            img.save(out, format="PNG", optimize=True)
            ext, ctype = "png", "image/png"
        else:
            img.save(out, format="JPEG", quality=92, optimize=True)
            ext, ctype = "jpg", "image/jpeg"
        return _store_spicy_ref_bytes(out.getvalue(), ext, ctype, user_id)
    except Exception as e:
        print(f"[spicy_ref] convert failed: {e}", flush=True)
        return ""


def _own_spicy_ref_path(u: str) -> str:
    """Object path when this URL already points at our private reference bucket."""
    from urllib.parse import unquote
    for kind in ("sign", "authenticated", "public"):
        marker = f"/object/{kind}/{SPICY_REF_BUCKET}/"
        if marker in u:
            return unquote(u.split(marker, 1)[1].split("?", 1)[0])
    return ""


def _prepare_spicy_ref(u: str, user_id=None) -> str:
    """Turn a data: URI or a remote URL into a signed HTTPS URL for the model.

    A reference we already stored is not downloaded and not re-encoded — that second
    pass was rewriting the photo. Only a fresh signature is returned. Anything that
    is not http(s) or a data URI (blob URLs, bare base64, file objects) is refused.
    """
    u = (u or "").strip()
    if not u or u.startswith("blob:"):
        return ""
    own = _own_spicy_ref_path(u)
    if own:
        return _spicy_signed_url(own) or (u if u.startswith("https://") else "")
    try:
        if u.startswith("data:") and "," in u:
            raw = base64.b64decode(u.split(",", 1)[1])
        elif u.startswith("http://") or u.startswith("https://"):
            r = requests.get(u, timeout=25)
            r.raise_for_status()
            raw = r.content
        else:
            return ""
    except Exception as e:
        print(f"[spicy_ref] load failed: {e}", flush=True)
        return ""
    return _prepare_spicy_ref_bytes(raw, user_id=user_id)


def _persist_video(src_url: str) -> str:
    """Download a (possibly ephemeral xAI) video and rehost it permanently in the
    public Supabase 'previews' bucket, returning an ABSOLUTE public URL — so a
    generated/arena/extended video survives past xAI's ~1-day URL expiry instead of
    silently dying. Falls back to the original URL on any failure so generation never
    breaks on a storage hiccup."""
    if not src_url:
        return src_url
    if src_url.startswith("data:") or src_url.startswith("/media/"):
        return src_url
    if SUPABASE_URL and src_url.startswith(f"{SUPABASE_URL}/storage/"):
        return src_url  # already ours
    try:
        r = requests.get(src_url, timeout=45)
        r.raise_for_status()
        path = f"vid/{uuid.uuid4().hex}.mp4"
        supabase.storage.from_("previews").upload(
            path, r.content,
            file_options={"content-type": "video/mp4", "upsert": "true"},
        )
        return f"{SUPABASE_URL}/storage/v1/object/public/previews/{path}"
    except Exception as e:
        print(f"[persist_video] failed for {src_url[:80]}: {e}", flush=True)
        return src_url


def _persist_video_bytes(content: bytes, *, content_type: str = "video/mp4") -> str:
    """Upload raw video bytes to Supabase previews — for BYO extend uploads."""
    path = f"vid/{uuid.uuid4().hex}.mp4"
    supabase.storage.from_("previews").upload(
        path,
        content,
        file_options={"content-type": content_type, "upsert": "true"},
    )
    return f"{SUPABASE_URL}/storage/v1/object/public/previews/{path}"


def _ensure_mp4_bytes(content: bytes, *, filename: str = "") -> bytes:
    """Free local remux/transcode to H.264 MP4 (ffmpeg). Never calls xAI.

    Browser trim often produces WebM; xAI extend requires real .mp4.
    """
    import shutil
    import subprocess
    import tempfile

    if not content or len(content) < 32:
        return content
    name = (filename or "").lower()
    # EBML / webm magic
    is_webm = content[:4] == b"\x1a\x45\xdf\xa3" or name.endswith(".webm") or "webm" in name
    is_mp4 = b"ftyp" in content[:64] or name.endswith(".mp4")
    if is_mp4 and not is_webm:
        return content
    ffmpeg = shutil.which("ffmpeg")
    if not ffmpeg:
        return content
    try:
        with tempfile.TemporaryDirectory() as td:
            src_ext = ".webm" if is_webm else ".bin"
            src = os.path.join(td, "in" + src_ext)
            dst = os.path.join(td, "out.mp4")
            with open(src, "wb") as f:
                f.write(content)
            for cmd in (
                [ffmpeg, "-y", "-i", src, "-c", "copy", "-movflags", "+faststart", dst],
                [
                    ffmpeg, "-y", "-i", src,
                    "-c:v", "libx264", "-pix_fmt", "yuv420p",
                    "-c:a", "aac", "-movflags", "+faststart", dst,
                ],
            ):
                try:
                    r = subprocess.run(cmd, capture_output=True, timeout=120)
                    if r.returncode == 0 and os.path.isfile(dst) and os.path.getsize(dst) > 1000:
                        with open(dst, "rb") as f:
                            return f.read()
                except Exception:
                    continue
    except Exception:
        app.logger.exception("local mp4 remux failed")
    return content


def _ffmpeg_trim_mp4(content: bytes, start: float, end: float) -> bytes:
    """Cut [start, end) seconds with ffmpeg. Free, local, no xAI."""
    import shutil
    import subprocess
    import tempfile

    ffmpeg = shutil.which("ffmpeg")
    if not ffmpeg:
        raise Exception("Trim isn't available on this server (ffmpeg missing).")
    start = max(0.0, float(start))
    end = float(end)
    if end <= start + 0.05:
        raise Exception("End time must be after start.")
    dur = end - start
    if dur > 180:
        raise Exception("Trim window is too long.")
    with tempfile.TemporaryDirectory() as td:
        src = os.path.join(td, "in.mp4")
        dst = os.path.join(td, "out.mp4")
        with open(src, "wb") as f:
            f.write(content)
        ss = f"{start:.3f}"
        t = f"{dur:.3f}"
        for cmd in (
            [ffmpeg, "-y", "-ss", ss, "-t", t, "-i", src, "-c", "copy", "-movflags", "+faststart", dst],
            [
                ffmpeg, "-y", "-ss", ss, "-t", t, "-i", src,
                "-c:v", "libx264", "-pix_fmt", "yuv420p",
                "-c:a", "aac", "-movflags", "+faststart", dst,
            ],
        ):
            r = subprocess.run(cmd, capture_output=True, timeout=180)
            if r.returncode == 0 and os.path.isfile(dst) and os.path.getsize(dst) > 1000:
                with open(dst, "rb") as f:
                    return f.read()
        err = (r.stderr or b"").decode("utf-8", "replace")[-240:]
        raise Exception(err or "Trim failed.")


def _ffmpeg_concat_mp4(parts: list) -> bytes:
    """Join MP4 clips in order. Free, local ffmpeg, no xAI."""
    import shutil
    import subprocess
    import tempfile

    ffmpeg = shutil.which("ffmpeg")
    if not ffmpeg:
        raise Exception("Merge isn't available on this server (ffmpeg missing).")
    if len(parts) < 2:
        raise Exception("Add at least two clips to merge.")
    if len(parts) > 16:
        raise Exception("Too many clips (max 16).")
    with tempfile.TemporaryDirectory() as td:
        lines = []
        for i, blob in enumerate(parts):
            p = os.path.join(td, f"c{i:02d}.mp4")
            with open(p, "wb") as f:
                f.write(blob)
            lines.append(f"file '{p}'")
        lst = os.path.join(td, "list.txt")
        with open(lst, "w", encoding="utf-8") as f:
            f.write("\n".join(lines) + "\n")
        dst = os.path.join(td, "out.mp4")
        for cmd in (
            [ffmpeg, "-y", "-f", "concat", "-safe", "0", "-i", lst, "-c", "copy", "-movflags", "+faststart", dst],
            [
                ffmpeg, "-y", "-f", "concat", "-safe", "0", "-i", lst,
                "-c:v", "libx264", "-pix_fmt", "yuv420p", "-c:a", "aac",
                "-movflags", "+faststart", dst,
            ],
        ):
            r = subprocess.run(cmd, capture_output=True, timeout=300)
            if r.returncode == 0 and os.path.isfile(dst) and os.path.getsize(dst) > 1000:
                with open(dst, "rb") as f:
                    return f.read()
        err = (r.stderr or b"").decode("utf-8", "replace")[-240:]
        raise Exception(err or "Merge failed.")


def _ffmpeg_still_jpg(content: bytes, at_sec: float) -> bytes:
    """Grab one JPEG frame at at_sec."""
    import shutil
    import subprocess
    import tempfile

    ffmpeg = shutil.which("ffmpeg")
    if not ffmpeg:
        raise Exception("Frame grab isn't available (ffmpeg missing).")
    at_sec = max(0.0, float(at_sec))
    with tempfile.TemporaryDirectory() as td:
        src = os.path.join(td, "in.mp4")
        dst = os.path.join(td, "frame.jpg")
        with open(src, "wb") as f:
            f.write(content)
        cmd = [
            ffmpeg, "-y", "-ss", f"{at_sec:.3f}", "-i", src,
            "-frames:v", "1", "-q:v", "2", dst,
        ]
        r = subprocess.run(cmd, capture_output=True, timeout=60)
        if r.returncode == 0 and os.path.isfile(dst) and os.path.getsize(dst) > 200:
            with open(dst, "rb") as f:
                return f.read()
        raise Exception("Could not grab that frame.")


# ── Health ping (UptimeRobot keeps Render awake) ─────────
SHARE_MEDIA_HOST_SUFFIXES = ("x.ai", "supabase.co")


def _twitter_handle(user_data):
    raw = (user_data or {}).get("social_twitter", "")
    if not raw:
        return ""
    raw = raw.strip()
    if raw.startswith("http"):
        part = raw.rstrip("/").split("/")[-1]
        return part.lstrip("@")
    return raw.lstrip("@")


def _is_allowed_share_url(url: str) -> bool:
    try:
        parsed = urlparse(url)
        if parsed.scheme not in ("http", "https"):
            return False
        host = parsed.netloc.lower()
        return any(host == suffix or host.endswith("." + suffix) for suffix in SHARE_MEDIA_HOST_SUFFIXES)
    except Exception:
        return False


@app.route("/share/fetch")
def share_fetch_media():
    """Same-origin proxy so mobile Web Share can attach image/video files."""
    url = request.args.get("url", "").strip()
    if not url or not _is_allowed_share_url(url):
        return jsonify({"error": "Invalid media URL."}), 400
    try:
        upstream = requests.get(url, timeout=60, stream=True)
        if not upstream.ok:
            return jsonify({"error": "Could not fetch media."}), 502
        content_type = upstream.headers.get("Content-Type", "application/octet-stream")
        return Response(upstream.content, mimetype=content_type)
    except Exception:
        return jsonify({"error": "Fetch failed."}), 500


@app.route("/ping")
def ping():
    return "ok", 200


# ── Self keep-alive ───────────────────────────────────────
# Render's free tier sleeps after ~15 min with no inbound traffic, which
# gives the next visitor a 30–50s cold start. A background thread pings our
# own public URL every 10 min so inbound traffic never stops and it stays warm.
def _self_keepalive():
    import time
    base = os.environ.get("RENDER_EXTERNAL_URL", "https://percfectai-v2.onrender.com").rstrip("/")
    url = f"{base}/ping"
    while True:
        time.sleep(600)  # 10 min — comfortably beats the ~15 min idle window
        try:
            requests.get(url, timeout=30)
        except Exception:
            pass


if os.environ.get("ENABLE_KEEPALIVE", "1") == "1":
    import threading
    threading.Thread(target=_self_keepalive, daemon=True).start()


# ── Main Pages ────────────────────────────────────────────
def _layout_page_html(folder: str) -> str:
    """Load new diner/hub layout HTML and inject live credits/tickets when logged in."""
    path = os.path.join(app.root_path, "static", "layouts", "percfect-site", folder, "index.html")
    with open(path, "r", encoding="utf-8") as f:
        html = f.read()
    credits, tickets = 0, 0
    if current_user.is_authenticated:
        try:
            reset_daily_if_needed(current_user.id)
            row = (
                supabase.table("users")
                .select("credits,picture_credits,video_credits,tickets")
                .eq("id", current_user.id)
                .limit(1)
                .execute()
            )
            data = (row.data or [None])[0] or {}
            credits = _user_credits(data)
            tickets = int(data.get("tickets") or 0)
        except Exception:
            try:
                u = _studio_user_credits() or {}
                credits = _user_credits(u)
            except Exception:
                pass
    # Sample chips in the design mock → live wallet
    import re as _re
    html = _re.sub(
        r'(<span class="chip cr"><span class="dot cr"></span>)\d+(</span>)',
        rf'\g<1>{credits}\g<2>',
        html,
        count=1,
    )
    html = _re.sub(
        r'(<span class="chip tk"><span class="dot tk"></span>)\d+(</span>)',
        rf'\g<1>{tickets}\g<2>',
        html,
        count=1,
    )
    return html


# Hub pages (/ , /create, /build, /play, /re-up, /credits) live in hub_pages.py


@app.route("/welcome")
@app.route("/marketing")
def marketing_landing():
    """Old long marketing landing (was /). Optional signup story page."""
    return render_template(
        "landing_live.html",
        user=_studio_user_credits() if current_user.is_authenticated else None,
    )


@app.route("/home-legacy")
@app.route("/homebase-legacy")
def home_legacy():
    """Previous hub_live homebase (kept for rollback)."""
    return render_template("hub_live.html", user=_studio_user_credits())


# ── Site pages (percfectai.com points straight at Render) ──
@app.route("/tv")
def site_tv():
    return send_from_directory("static/site", "tv.html")


@app.route("/app")
def site_app():
    return send_from_directory("static/site", "app.html")


@app.route("/connect")
def site_connect():
    return send_from_directory("static/site", "connect.html")


@app.route("/assets/<path:filename>")
def site_assets(filename):
    return send_from_directory("static/assets", filename)


@app.route("/kodi")
@app.route("/kodi/")
def kodi_index():
    return send_from_directory("static/kodi", "index.html")


@app.route("/kodi/<path:filename>")
def kodi_files(filename):
    return send_from_directory("static/kodi", filename)


@app.route("/k")
def kodi_shortlink():
    return send_from_directory("static/kodi", "repository.percfectai-1.0.11.zip")


@app.route("/plugin.zip")
@app.route("/repository.zip")
@app.route("/repository.percfectai-1.0.7.zip")
@app.route("/repository.percfectai-1.0.9.zip")
@app.route("/repository.percfectai-1.0.11.zip")
def kodi_zip_aliases():
    name = request.path.lstrip("/")
    return send_from_directory("static/kodi", name)


@app.route("/proto/cards")
@app.route("/prototype/cards")
@app.route("/studios/trading-cards")
def proto_trading_cards():
    """Percfect Cards studio — roster → framed card · static 2 cr · spin 5 cr.

    Free to preview. Stats feed Battle Cards fights.
    """
    user_data = None
    bal = 0
    tickets = 0
    if current_user.is_authenticated:
        reset_daily_if_needed(current_user.id)
        try:
            res = supabase.table("users").select(
                "credits,picture_credits,video_credits,tickets"
            ).eq("id", current_user.id).single().execute()
            user_data = res.data
            bal = _user_credits(user_data)
            tickets = int((user_data or {}).get("tickets") or 0)
        except Exception:
            try:
                res = supabase.table("users").select(
                    "credits,picture_credits,video_credits"
                ).eq("id", current_user.id).single().execute()
                user_data = res.data
                bal = _user_credits(user_data)
            except Exception:
                user_data = None
    return render_template(
        "trading_cards.html",
        user=user_data,
        balance=bal,
        tickets=tickets,
        logged_in=bool(current_user.is_authenticated),
        card_static_credits=CARD_STATIC_CREDITS,
        card_spin_credits=CARD_SPIN_CREDITS,
        card_frames=CARD_FRAMES,
        card_themes=CARD_THEMES,
        card_rarities=CARD_RARITIES,
        buy_credits=TRADING_CARD_BUY_CREDITS,
    )


# ── API key auth decorator ────────────────────────────────
def require_api_key(f):
    @wraps(f)
    def decorated(*args, **kwargs):
        key = request.headers.get("X-API-Key") or (request.get_json(silent=True) or {}).get("api_key")
        if not key:
            return jsonify({"error": "API key required"}), 401
        res = supabase.table("users").select("*")\
            .or_(f"api_key1.eq.{key},api_key2.eq.{key}")\
            .limit(1).execute()
        if not res.data:
            return jsonify({"error": "Invalid API key"}), 401
        g.api_user = res.data[0]
        return f(*args, **kwargs)
    return decorated


# ── Community chatroom ────────────────────────────────────
import re as _re

CHAT_RATE_MAX = 5          # max messages per window
CHAT_RATE_WINDOW = 10      # seconds
CHAT_AUTO_HIDE_REPORTS = 3 # hide a message once this many distinct users report it
_CHAT_URL_RE = _re.compile(r"(https?://|www\.)\S+", _re.IGNORECASE)
# Minimal slur/garbage screen — extend as needed.
CHAT_BANNED_WORDS = {"nigger", "faggot", "retard", "kike", "spic", "chink", "tranny"}


def _chat_clean(body: str):
    """Scrub links and screen banned words. Returns (clean_text, error)."""
    text = (body or "").strip()[:500]
    if not text:
        return None, "Empty message."
    low = text.lower()
    if any(w in low for w in CHAT_BANNED_WORDS):
        return None, "Your message was blocked for inappropriate language."
    text = _CHAT_URL_RE.sub("[link removed]", text)
    return text, None


def _chat_rate_limited(user_id) -> bool:
    try:
        cutoff = (datetime.datetime.now(datetime.timezone.utc)
                  - datetime.timedelta(seconds=CHAT_RATE_WINDOW)).isoformat()
        res = supabase.table("chat_messages").select("id", count="exact").eq(
            "user_id", user_id).gte("created_at", cutoff).execute()
        return (res.count or 0) >= CHAT_RATE_MAX
    except Exception:
        return False


@app.route("/studios/chatroom")
def chatroom():
    user_data = None
    if current_user.is_authenticated:
        reset_daily_if_needed(current_user.id)
        res = supabase.table("users").select("credits,picture_credits,video_credits").eq("id", current_user.id).single().execute()
        user_data = res.data
    return render_template("chatroom.html", user=user_data,
                           is_admin=bool(current_user.is_authenticated and current_user.is_admin))


@app.route("/studios/chatroom/messages")
def chatroom_messages():
    """Poll endpoint. ?after=<id> returns only newer messages."""
    try:
        res = supabase.table("chat_messages").select(
            "id,username,body,type,media_url,created_at"
        ).eq("hidden", False).order("id", desc=True).limit(60).execute()
        msgs = list(reversed(res.data or []))
        after = request.args.get("after")
        if after:
            try:
                aid = int(after)
                msgs = [m for m in msgs if m["id"] > aid]
            except ValueError:
                pass
        return jsonify(msgs)
    except Exception:
        return jsonify([])


@app.route("/studios/chatroom/send", methods=["POST"])
@login_required
def chatroom_send():
    body, err = _chat_clean(request.form.get("body", ""))
    if err:
        return jsonify({"error": err}), 400
    if not current_user.is_admin and _chat_rate_limited(current_user.id):
        return jsonify({"error": "You're sending messages too fast — slow down a moment."}), 429
    try:
        row = supabase.table("chat_messages").insert({
            "user_id": current_user.id, "username": current_user.username,
            "body": body, "type": "text",
        }).execute()
        return jsonify(row.data[0])
    except Exception as e:
        return jsonify({"error": str(e)}), 500


@app.route("/studios/chatroom/fight", methods=["POST"])
@login_required
def chatroom_fight():
    """Generate a fight clip between 2 of the user's characters and post it to the room."""
    reset_daily_if_needed(current_user.id)
    res = supabase.table("users").select(
        "credits,picture_credits,video_credits,videos_today"
    ).eq("id", current_user.id).single().execute()
    u = res.data or {}

    ids = [i.strip() for i in request.form.get("character_ids", "").split(",") if i.strip()]
    if len(ids) != 2:
        return jsonify({"error": "Pick exactly 2 characters to fight."}), 400

    duration = 6
    cost = video_cost(duration)
    bal = _user_credits(u)
    if not current_user.is_admin and bal < cost:
        return jsonify({
            "error": f"You're out of credits — a fight needs {cost}, you have {bal}.",
            "needed": cost,
            "redirect": "/buy-credits",
        }), 402

    cres = supabase.table("characters").select("*").in_("id", ids).eq("user_id", current_user.id).execute()
    rows = {str(c["id"]): c for c in (cres.data or [])}
    primaries = [rows[i]["primary_image_url"] for i in ids if i in rows and rows[i].get("primary_image_url")]
    names = [(rows[i].get("name") or "Character") for i in ids if i in rows]
    if len(primaries) != 2:
        return jsonify({"error": "Couldn't load both characters."}), 400

    payload = {
        "character_ids": ids,
        "is_admin": current_user.is_admin,
        "cost": cost,
        "duration": duration,
    }
    return jsonify(async_payload(enqueue(studio_jobs, current_user.id, "fight", payload)))


@app.route("/studios/chatroom/report", methods=["POST"])
@login_required
def chatroom_report():
    try:
        mid = int(request.form.get("message_id", "0"))
    except ValueError:
        return jsonify({"error": "Bad message."}), 400
    if mid <= 0:
        return jsonify({"error": "Bad message."}), 400
    try:
        # One report per user per message (unique constraint).
        try:
            supabase.table("chat_reports").insert(
                {"message_id": mid, "reporter_user_id": current_user.id}).execute()
        except Exception:
            return jsonify({"ok": True, "already": True})  # already reported by this user

        cnt = supabase.table("chat_reports").select("id", count="exact").eq("message_id", mid).execute().count or 0
        update = {"report_count": cnt}
        if cnt >= CHAT_AUTO_HIDE_REPORTS:
            update["hidden"] = True
        supabase.table("chat_messages").update(update).eq("id", mid).execute()
        return jsonify({"ok": True, "hidden": cnt >= CHAT_AUTO_HIDE_REPORTS})
    except Exception as e:
        return jsonify({"error": str(e)}), 500


@app.route("/studios/chatroom/delete", methods=["POST"])
@login_required
def chatroom_delete():
    if not current_user.is_admin:
        return jsonify({"error": "Admins only."}), 403
    try:
        mid = int(request.form.get("message_id", "0"))
    except ValueError:
        return jsonify({"error": "Bad message."}), 400
    supabase.table("chat_messages").update({"hidden": True}).eq("id", mid).execute()
    return jsonify({"ok": True})


# ══════════════════════════════════════════════════════════════════
# PICTURE PERCFECT — watermark + upscale + split, all in one (2026-07-06)
# Engine ported from Nick's proven local pipeline (SPLIT_SMART.py).
# ══════════════════════════════════════════════════════════════════
# picture_percfect removed in v2 — no watermark feature on site
def _pp_process(*a, **kw): raise NotImplementedError("Not available in v2")

PP_MAX_UPLOAD_MB = 25


@app.route("/studios/picturepercfect")
def picture_percfect_page():
    return render_template("picture_percfect.html",
                           user=current_user if current_user.is_authenticated else None)


@app.route("/studios/picturepercfect/process", methods=["POST"])
@login_required
def picture_percfect_process():
    """Process ONE photo (1 credit): optional smart split, upscale, watermark.
    Returns finished JPEGs as data URIs — nothing is stored server-side."""
    reset_daily_if_needed(current_user.id)
    res = supabase.table("users").select(
        "credits,picture_credits,video_credits,images_today"
    ).eq("id", current_user.id).single().execute()
    user_data = res.data or {}
    bal = _user_credits(user_data)
    if not current_user.is_admin and bal < 1:
        return jsonify({"error": f"You're out of credits (you have {bal}).", "redirect": "/buy-credits"}), 402

    photo = request.files.get("photo")
    logo = request.files.get("logo")
    logo_url = request.form.get("logo_url", "").strip()
    if not photo:
        return jsonify({"error": "No photo uploaded."}), 400
    photo_bytes = photo.read()
    if len(photo_bytes) > PP_MAX_UPLOAD_MB * 1024 * 1024:
        return jsonify({"error": f"Photo too large (max {PP_MAX_UPLOAD_MB}MB)."}), 400

    if logo:
        logo_bytes = logo.read()
    elif logo_url:
        # a logo the user just generated with us — only fetch our own rehosted copy
        if not logo_url.startswith(_site_base_url()):
            return jsonify({"error": "Bad logo URL."}), 400
        r = requests.get(logo_url, timeout=30)
        if not r.ok:
            return jsonify({"error": "Could not load the generated logo."}), 400
        logo_bytes = r.content
    else:
        return jsonify({"error": "Upload a logo or generate one first."}), 400

    try:
        results = _pp_process(
            photo_bytes, logo_bytes,
            do_split=request.form.get("split", "1") == "1",
            do_upscale=request.form.get("upscale", "1") == "1",
            opacity=float(request.form.get("opacity", "0.75")),
            position=request.form.get("position", "bottom_right"),
            size_percent=int(request.form.get("size_percent", "25")),
        )
    except ValueError as e:
        return jsonify({"error": str(e)}), 400
    except Exception:
        return jsonify({"error": "Processing failed — is the photo a valid image?"}), 422

    if not current_user.is_admin:
        if not _apply_spend(
            current_user.id, user_data, 1,
            {"images_today": int(user_data.get("images_today") or 0) + 1},
        ):
            return jsonify({"error": "No credits remaining.", "redirect": "/buy-credits"}), 402

    images = ["data:image/jpeg;base64," + base64.b64encode(b).decode() for b in results]
    return jsonify({"ok": True, "count": len(images), "images": images,
                    "split_detected": len(images) > 1})


@app.route("/studios/picturepercfect/generate-logo", methods=["POST"])
@login_required
def picture_percfect_generate_logo():
    """Generate a watermark logo with AI (1 credit) — same engine as image gen."""
    reset_daily_if_needed(current_user.id)
    res = supabase.table("users").select(
        "credits,picture_credits,video_credits,images_today"
    ).eq("id", current_user.id).single().execute()
    user_data = res.data or {}
    bal = _user_credits(user_data)
    if not current_user.is_admin and bal < 1:
        return jsonify({"error": f"No credits remaining (you have {bal}).", "redirect": "/buy-credits"}), 402

    brand = request.form.get("brand", "").strip()
    style = request.form.get("logo_style", "clean minimal").strip()
    if not brand:
        return jsonify({"error": "Tell us the brand/name for the logo."}), 400

    prompt = (f"professional watermark logo for '{brand}', {style} style, "
              f"high contrast, legible text, simple shapes, "
              f"designed to overlay on photos, plain solid background")
    payload = {"prompt": prompt, "is_admin": current_user.is_admin}
    return jsonify(async_payload(enqueue(studio_jobs, current_user.id, "picture_logo", payload)))



# ── Thin navigation hubs (buttons only — real work lives in blueprints) ──
@app.route("/")
def index():
    """Homepage."""
    return Response(_layout_page_html("home"), mimetype="text/html")

@app.route("/create")
@app.route("/studios/create")
def create_hub_page():
    """Create buttons → Pics · Productions · Vids."""
    return Response(_layout_page_html("create"), mimetype="text/html")

_STUDIOS_OLD = {"/percfectstudios": "pictures", "/percfectstudios/photos": "pictures", "/studios/photos": "pictures",
                "/percfectstudios/videos": "videos", "/studios/percfectcharacter": "characters"}


@app.before_request
def _old_studio_pages_to_studios():
    """Owner 2026-12-08: the old Photos / Videos / Character pages open Percfect Studios.
    Only a plain visit is moved: the Studios frames (?embed=...) and links that carry state
    (e.g. ?animate=1, ?image=...) still reach the page itself."""
    mode = _STUDIOS_OLD.get(request.path.rstrip("/") or "/")
    if mode and request.method == "GET" and not request.args:
        return redirect("/studios/all#" + mode)


@app.route("/studios/all")
def percfect_studios_all():
    """Percfect Studios: Pictures · Videos · Characters on one page (each mode is the full existing studio, skinned)."""
    return render_template("studio_all.html")

@app.route("/build")
@app.route("/studios/build")
def build_hub_page():
    """Build buttons → Cards · Comics · Character."""
    return Response(_layout_page_html("build-hub"), mimetype="text/html")

@app.route("/play")
@app.route("/studios/play")
def play_hub_page():
    """Play buttons → Arena · 3-D."""
    return Response(_layout_page_html("play"), mimetype="text/html")

@app.route("/re-up")
@app.route("/reup")
@app.route("/studios/re-up")
def reup_hub_page():
    """Re-Up hub."""
    return render_template("reup.html")

@app.route("/credits")
def credits_page():
    """Credits — send logged-out users to register, logged-in to buy-credits."""
    if not current_user.is_authenticated:
        return redirect(url_for("register", next="/credits"))
    return redirect(url_for("stripe_credits.buy_credits"))

# Page blueprints — app.py only registers; each page lives in its own .py
try:
    import percfect_pics as _pics
    _pics.init_app(app)
except Exception as _pics_err:
    app.logger.exception("percfect_pics init failed: %s", _pics_err)
try:
    import percfect_vids as _vids
    _vids.init_app(app)
except Exception as _vids_err:
    app.logger.exception("percfect_vids init failed: %s", _vids_err)
try:
    import percfect_comics as _comics
    _comics.init_app(app)
except Exception as _comics_err:
    app.logger.exception("percfect_comics init failed: %s", _comics_err)
try:
    import arena as _arena
    _arena.init_app(app)
except Exception as _arena_err:
    app.logger.exception("arena init failed: %s", _arena_err)
try:
    import studios_hub as _studios
    _studios.init_app(app)
except Exception as _studios_err:
    app.logger.exception("studios_hub init failed: %s", _studios_err)
try:
    import stripe_credits as _stripe_credits
    _stripe_credits.init_app(app)
except Exception as _stripe_err:
    app.logger.exception("stripe_credits init failed: %s", _stripe_err)
try:
    import promo_offers as _promo
    _promo.init_app(app)
except Exception as _promo_err:
    app.logger.exception("promo_offers init failed: %s", _promo_err)
try:
    import card_shop as _card_shop
    _card_shop.init_app(app)
except Exception as _shop_err:
    app.logger.exception("card_shop init failed: %s", _shop_err)
try:
    import saved_prompts as _saved_prompts
    _saved_prompts.init_app(app)
except Exception as _prompts_err:
    app.logger.exception("saved_prompts init failed: %s", _prompts_err)

from percfect_posts_bp import percfect_posts_bp
app.register_blueprint(percfect_posts_bp)
from percfect_productions_bp import percfect_productions_bp
app.register_blueprint(percfect_productions_bp)
from percfect_api import api_bp
import percfect_api_3d  # noqa: F401  adds /api/v1/3d routes to api_bp before it registers
app.register_blueprint(api_bp)


@app.route("/re-up/api-keys")
@login_required
def reup_api_keys_page():
    """Percfect API keys: create (shown once), list by prefix, revoke."""
    return render_template("api_keys.html")
app.config["PLATFORM_XAI_KEY"] = os.environ.get("XAI_API_KEY") or os.environ.get("PLATFORM_XAI_KEY")

# Card Press Studio API (skills / describe / save / poses…) — always register at boot
try:
    import card_studio as _card_studio_mod

    _card_studio_mod.init_app(app)
except Exception:
    app.logger.exception("card_studio.init_app failed")


# One-time: 10-cent credits → 1-cent credits (balances x10). Runs once, ever.
import credits_migration as _credits_migration  # noqa: E402

try:
    _credits_migration.run_once_on_startup(supabase)
except Exception as _cm_err:  # never block startup
    app.logger.warning("credits migration not started: %s", _cm_err)


@app.route("/admin/credits-migration", methods=["GET", "POST"])
@login_required
def admin_credits_migration():
    """Admin: GET shows status; POST resumes an interrupted conversion (never doubles)."""
    if not getattr(current_user, "is_admin", False):
        return jsonify({"error": "Not found."}), 404
    if request.method == "POST":
        return jsonify(_credits_migration.resume(supabase))
    return jsonify(_credits_migration.status(supabase))


# ── Share app-level helpers with the blueprint modules split out of app.py ──────
# studios_hub, card_shop, stripe_credits, arena, … reference shared

# helpers (supabase, reset_daily_if_needed, _reclaim_pending_videos, requests, …) as
# bare names. They are imported during startup (via studio_enqueue) BEFORE those
# helpers are defined here, and there is no other import wiring, so at request time
# those names would raise NameError (e.g. the /library gallery came up empty/500).
# Bind them now, after everything in this module exists. setdefault only fills a name
# the target module does not already define, so this never overrides a module's own
# functions, imports or constants — it can only fix a missing reference.
def _bind_shared_app_globals():
    import importlib

    # Build the shared pool from the modules that define the cross-module helpers
    # (arena holds _reclaim_pending_videos / _apply_style / generate_image_xai, etc.),
    # then let this module's own globals win on any name defined in both.
    merged = {}
    for _src in ("credit_wallet", "three_d_character_gen", "card_studio", "arena", "promo_offers"):
        try:
            merged.update({k: v for k, v in vars(importlib.import_module(_src)).items()
                           if not k.startswith("__")})
        except Exception:
            pass
    merged.update({k: v for k, v in globals().items() if not k.startswith("__")})

    for _name in (
        "studios_hub", "card_shop", "stripe_credits",
        "arena", "auth_routes", "account_settings", "promo_offers",
    ):
        try:
            _m = importlib.import_module(_name)
        except Exception as _e:
            app.logger.warning("shared-globals bind skipped %s: %s", _name, _e)
            continue
        for _k, _v in merged.items():
            _m.__dict__.setdefault(_k, _v)


try:
    _bind_shared_app_globals()
except Exception:
    app.logger.exception("shared-globals bind failed")


if __name__ == "__main__":
    app.run(host="0.0.0.0", port=int(os.environ.get("PORT", 5000)), debug=True)
