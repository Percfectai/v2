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
import character_shop as char_shop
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
    import spicy_routes
    spicy_routes.init_app(app)
except Exception as _spicy_init_err:
    try:
        app.logger.warning("spicy_routes init failed: %s", _spicy_init_err)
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

# ── Princess generator (kept far from Stripe; not mixed into checkout) ──
GUEST_PRINCESS_DAILY_LIMIT = 5

PRINCESS_CHARACTERS = {
    "ariel": "Ariel-inspired mermaid princess, flowing vibrant red hair, seashell crown, ocean sparkle",
    "belle": "Belle-inspired princess, golden ball gown, warm brown hair, elegant and bookish charm",
    "jasmine": "Jasmine-inspired princess, teal outfit, long black hair, Arabian palace aesthetic",
    "rapunzel": "Rapunzel-inspired princess, impossibly long golden braid, purple dress, lantern glow",
    "elsa": "Elsa-inspired ice queen princess, shimmering blue gown, snowflake magic, platinum braid",
    "aurora": "Aurora-inspired sleeping beauty princess, pink flowing gown, soft rose-gold hair",
    "cinderella": "Cinderella-inspired princess, sparkling blue ball gown, glass slippers, midnight magic",
    "moana": "Moana-inspired island princess, ocean waves, bold spirit, tropical flower accents",
    "tiana": "Tiana-inspired princess, emerald green gown, New Orleans elegance, warm golden lighting",
    "mulan": "Mulan-inspired warrior princess, crimson and gold, fierce grace, cherry blossom petals",
}

PRINCESS_SCENES = {
    "castle": "inside a grand fairy tale castle ballroom with crystal chandeliers",
    "forest": "enchanted forest clearing with glowing fireflies and magical mist",
    "garden": "royal rose garden at golden hour with butterflies and soft petals",
    "ocean": "moonlit ocean shore with bioluminescent waves and starry sky",
    "ballroom": "lavish palace ballroom during a royal celebration",
    "throne": "ornate throne room with stained glass windows and velvet banners",
}

PRINCESS_STYLES = {
    "3d": "highly detailed 3D CGI render, cinematic volumetric lighting, ultra realistic skin texture, 8k masterpiece",
    "anime": "anime illustration style, vibrant colors, clean linework, studio quality shading",
    "fantasy": "epic fantasy art, painterly brushstrokes, dramatic rim lighting, storybook illustration",
    "cinematic": "cinematic portrait photography, shallow depth of field, film grain, golden hour glow",
}

# Legacy multi-ref (unused by Character page — Characters allow 1 ref only).
# Kept for Motion/other callers that may still pass multiple seed frames.
CHARACTER_MULTI_REF_PROMPT = (
    "Using the reference images (addressed as <IMAGE_1>, <IMAGE_2>, …), redraw ONE "
    "consistent character as a clean high-quality 3D animated figure on a pure white "
    "background. Full body, casual standing pose. "
    "Combine identity from the references: prefer face/identity from <IMAGE_1>, "
    "and use later <IMAGE_N> tags for additional angles, outfit, or body detail when present. "
    "Do not invent a different person. High detail, sharp lines, consistent lighting, "
    "professional video-game character select render, no text, no watermark."
)

# Super accuracy / Precision: identity from seed photo only — typed name is for
# web search only (a portrait of {name}), never injected into xAI (named IPs warp/block).
CHARACTER_SUPER_ACCURACY_PROMPT = (
    "Using the reference photo as the single source of truth, redraw this exact person "
    "or character as a clean, high-quality 3D animated figure on a pure white background. "
    "Full body, standing straight in a casual pose. Match the reference as closely as "
    "possible: same face, same hairstyle, same skin tone, same body proportions, same "
    "outfit and colors. Do not invent a different person or change the identity. "
    "High detail, sharp lines, consistent lighting, professional video-game character "
    "select render, no text, no watermark."
)

# Prompt for the 360° character-select spin video.
# Keep PG / game-select framing — plain "rotation of the character" is often moderated.
CHARACTER_SPIN_PROMPT = (
    "Product turntable video of a stylized 3D video-game character figure on a clean white "
    "studio background. Smooth slow 360-degree yaw rotation like a character select screen "
    "preview, one full revolution. Keep the same face, outfit, colors, and proportions from "
    "the reference image. No text, no watermark, no camera shake, family-friendly game art."
)

# Motion extract → Arena / library background (image-edit, same photo system as Studio).
# Prefix "Motion filled background:" is how /api/my-library tags Backgrounds.
# Multi-image: start/mid/end plate stills are passed as references.
MOTION_BG_FILL_PROMPT = (
    "Using the reference images above, re-create a complete empty background of this scene "
    "to the best of your ability. Remove people, body cutouts, and especially the dark "
    "shadows left behind — do not leave soft shadow silhouettes on the floor or walls. "
    "Fill every black hole, removed-person shape, and shadow stain so the environment looks "
    "whole and natural as if nobody was ever there. Match the camera angle, lighting, colors, "
    "and textures from the references. Full-frame empty scene, seamless floor and walls, no "
    "people, no cutout edges, no black voids, no residual shadows."
)

# Two-character action videos. Each uses both approved character images (composited
# side-by-side into one frame) plus the action prompt below, sent to the video generator.
_ACTION_BASE = (
    "The characters from the image come together in a single shared scene {bg}. "
    "{action} Smooth cinematic animation, clean natural motion, keep each "
    "character perfectly consistent in face, body, clothing and proportions, high quality "
    "3D animated style."
)

_ACTION_BASE_SOLO = (
    "The character from the image performs in a single shared scene {bg}. "
    "{action} Smooth cinematic animation, clean natural motion, keep the "
    "character perfectly consistent in face, body, clothing and proportions, high quality "
    "3D animated style."
)

# Arena background presets shown in the dropdown. `scene` is woven into the video
# prompt. Drop a matching image at static/backgrounds/<key>.jpg to turn any preset
# into a real backdrop the characters get composited onto (auto-detected at runtime).
ARENA_BACKGROUNDS = [
    {"key": "green_stage", "label": "Green Coordinate Stage", "scene": "on a glowing green wireframe coordinate grid floor (chroma-key green stage), feet planted on grid lines, plain green grid room"},
    {"key": "studio", "label": "Clean Studio",     "scene": "in a clean, softly lit photo studio"},
    {"key": "arena",  "label": "Roman Colosseum",   "scene": "inside the ancient Roman Colosseum: sand floor, weathered stone arches and tiers packed with a roaring crowd, golden late-afternoon sun, dust in the air, monumental stone architecture (not a purple CGI void, not a clean studio)"},
    {"key": "throne", "label": "Throne Room",       "scene": "in an ornate royal throne room with banners and golden pillars"},
    {"key": "neon",   "label": "Neon City",         "scene": "on a futuristic neon-lit city street at night"},
    {"key": "forest", "label": "Enchanted Forest",  "scene": "in a lush enchanted forest with sunbeams through the trees"},
    {"key": "beach",  "label": "Beach Sunset",      "scene": "on a tropical beach at golden-hour sunset"},
    {"key": "space",  "label": "Outer Space",       "scene": "in deep outer space among stars and distant nebulae"},
    {"key": "ring",   "label": "Boxing Ring",       "scene": "in a professional boxing ring under bright spotlights"},
    {"key": "highway","label": "Open Highway",       "scene": "speeding down a wide open desert highway at sunset"},
    {"key": "track",  "label": "Race Track",         "scene": "on a professional race track with grandstands and checkered flags"},
    {"key": "snow",   "label": "Snowy Mountain",     "scene": "on a snowy mountain peak with falling snow and icy wind"},
    {"key": "slope",  "label": "Ski Slope",          "scene": "on a steep snowy ski slope carving through powder"},
    {"key": "desert", "label": "Desert Dunes",       "scene": "across vast desert sand dunes at golden sunset"},
    {"key": "court",  "label": "Basketball Court",   "scene": "on an outdoor basketball court under city lights"},
    {"key": "stadium","label": "Sports Stadium",     "scene": "in a packed sports stadium under bright floodlights"},
    {"key": "field",  "label": "Sports Field",       "scene": "on a lush green sports field"},
    {"key": "tennis", "label": "Tennis Court",       "scene": "on a professional tennis court"},
    {"key": "ballroom","label": "Grand Ballroom",    "scene": "in an elegant grand ballroom with glittering chandeliers"},
    {"key": "club",   "label": "Night Club",         "scene": "in a dark nightclub with colorful lights and a dance floor"},
    {"key": "rooftop","label": "City Rooftop",       "scene": "on a city rooftop at night with the skyline glowing behind"},
]
# Battle Cards arenas (Sync chamber), kept off the Arena page's list.
_BATTLE_ARENA_BGS = [  # scene wording is Claude's; Nick may replace it
    {"key": "neon_rooftop", "label": "Neon Rooftop", "scene": "on a rain-slick rooftop high above a neon city at night, glowing signs and skyscrapers all around"},
    {"key": "throne_hall",  "label": "Throne Hall",  "scene": "in a vast stone throne hall lit by torches, banners on the pillars and a towering throne behind"},
    {"key": "storm_coast",  "label": "Storm Coast",  "scene": "on black rocks at a stormy coastline, huge waves crashing, lightning across a dark sky"},
    {"key": "ice_citadel",  "label": "Ice Citadel",  "scene": "inside a glittering ice citadel, frozen pillars and blue light, snow drifting through the air"},
    {"key": "circuit_void", "label": "Circuit Void", "scene": "in a dark digital void with glowing cyan circuit lines racing across the floor and sky"},
]
BATTLE_ARENAS = [b["key"] for b in _BATTLE_ARENA_BGS]
ARENA_BG_BY_KEY = {b["key"]: b for b in ARENA_BACKGROUNDS + _BATTLE_ARENA_BGS}
ARENA_ACTIONS_MAIN = {
    "fight":    {"label": "Fight",      "emoji": "🥊", "bg": "arena",
                 "action": "They engage in an energetic, dynamic martial-arts fight with dodging, striking and acrobatic action poses."},
    "romance":  {"label": "Romance",    "emoji": "💕", "bg": "rooftop",
                 "action": "They share a tender romantic moment, drawing close and gazing at each other with gentle affectionate movement."},
    "dance":    {"label": "Dance",      "emoji": "💃", "bg": "ballroom",
                 "action": "They dance together joyfully and in sync, with flowing, graceful, rhythmic movement."},
    # Hug is intentionally NOT a wholesome hug (product secret) — only fix spellings, keep content.
    "hug":      {"label": "Hug",        "emoji": "🤗", "bg": "studio",
                 "action": "They walk towards each other and are immediately overcome with animalistic arousal."},
    # Default / male+male High Five: just a high five (never intimate).
    "highfive": {"label": "High Five",  "emoji": "🙌", "bg": "stadium",
                 "action": "They just give each other a high five — hands meet overhead in a simple, "
                           "friendly celebratory gesture, nothing romantic or intimate."},
    "faceoff":  {"label": "Face-Off",   "emoji": "⚔️", "bg": "arena",
                 "action": "They face off in a dramatic stare-down before an epic showdown, with intense cinematic tension."},
}
# High Five heated line — M+F or F+F only (never male+male). See arena_action_prompt.
HIGHFIVE_MF_ACTION = (
    "They attack each other, unleashing their arousal in a passionate display of affection, "
    "seeming somewhat unnecessarily and explicitly overdoing it to the viewer."
)
# "More" chips — paid heat scenes (+ARENA_EXTRA_SCENE_CREDITS). NICK PRODUCT — DO NOT DELETE.
# Innocent labels; suggestive action text. Bots keep scrubbing these; put them back.
# Each has a matching default background for stage + prompt scene.
ARENA_ACTIONS_OTHER = {
    "yoga":      {"label": "Partner yoga", "emoji": "🧘", "bg": "studio",
                  "action": "They guide each other through deep partner stretches, hips pressed close, breath syncing, slow flexing holds that turn heated and breathless."},
    "netflix":   {"label": "Movie night",  "emoji": "🍿", "bg": "studio",
                  "action": "They sink into the couch together, blankets tangled, bodies gravitating closer until the screen is forgotten and only close, restless cuddling remains."},
    "sunscreen": {"label": "Beach day",    "emoji": "🏖️", "bg": "beach",
                  "action": "One offers to help with sunscreen — slow hands tracing shoulders and back, lingering strokes, playful squirming and grateful leaning into the touch."},
    "massage":   {"label": "Shoulder rub", "emoji": "💆", "bg": "studio",
                  "action": "They trade a shoulder rub that starts professional then drifts lower, firmer pressure, soft sighs, neither asking the other to stop."},
    "rain":      {"label": "Caught in rain", "emoji": "🌧️", "bg": "neon",
                  "action": "Soaked shirts clinging, they duck under an awning pressed together for warmth, foreheads close, sharing heat until the storm feels like an excuse."},
    "cooking":   {"label": "Kitchen chemistry", "emoji": "👩‍🍳", "bg": "studio",
                  "action": "They cook side by side — reaching for the same spoon, hips brushing at the counter, tasting from the same spoon, laughter turning slow and hungry."},
    "photoshoot":{"label": "Photoshoot",   "emoji": "📸", "bg": "studio",
                  "action": "A flirty photoshoot — suggestive poses, come-hither glances, one adjusting the other's outfit with hands that stay too long, chemistry obvious between shutter clicks."},
    "sleepover": {"label": "Sleepover",    "emoji": "🛏️", "bg": "studio",
                  "action": "Pillow fight escalates to wrestling on the bed, tangled limbs, breathless giggling settling into stillness face-to-face, neither rolling away."},
    "wine":      {"label": "After the wine", "emoji": "🍷", "bg": "ballroom",
                  "action": "After the wine, the female attacks the male with animalistic arousal, hypnotized and in an immensely determined state, unable to stop herself."},
    "trampoline":{"label": "Invisible trampoline", "emoji": "🤸", "bg": "stadium",
                  "action": "She bounces on the invisible trampoline on the man's lap, joyously occupied with entertainment the whole time, playful rhythmic motion that never lets up."},
}
LEWD_ACTION_KEY = "lewd"
# Arena "More" / Lewd chips — same credit surcharge on top of video_cost(seconds).
# Site is moderated via xAI; no adult-product framing in UI.
ARENA_EXTRA_SCENE_CREDITS = 0  # Arena charges the same as Videos: 4x cost, no surcharge (owner, 2026-12-02)
ADULT_EXTRA_CREDITS = ARENA_EXTRA_SCENE_CREDITS  # back-compat alias
LEWD_EXTRA_CREDITS = ARENA_EXTRA_SCENE_CREDITS
ADULT_SCENE_EXTRA_CREDITS = ARENA_EXTRA_SCENE_CREDITS
LEWD_RANDOM_EXTRA_CREDITS = ARENA_EXTRA_SCENE_CREDITS
ARENA_TWO_MALE_LEWD_ACTION = (
    "The two men make contact seeming like they're about to get intimate for an ideal, cute moment, "
    "and then suddenly the more dominant character smacks the other and says, outraged, "
    "\"Do I look like I go that way?\" as the other party stands there shocked and slightly embarrassed."
)
CHARACTER_ACTIONS = {**ARENA_ACTIONS_MAIN, **ARENA_ACTIONS_OTHER}


def arena_adult_surcharge(action_key: str) -> int:
    """Credit surcharge for Arena More/Lewd chips (not an adult-store label)."""
    if not action_key:
        return 0
    k = str(action_key).strip().lower()
    if is_lewd_random_action(k) or k in ARENA_ACTIONS_OTHER:
        return int(ARENA_EXTRA_SCENE_CREDITS)
    return 0

# The Arena — curated cinematic 2-character scenarios (Combat/Sports/Dance/Racing). These keys
# resolve through character_action_prompt (below). Each has a default background key so picking
# a scene auto-suggests the right backdrop.
MOTION_SCENARIOS = {
    # ── Combat ──
    "fencing":   {"label": "Fencing Duel", "emoji": "🤺", "category": "Combat", "bg": "arena",
                  "action": "The two characters fight an intense fencing duel — advancing and retreating footwork, blades clashing, lunges, parries and quick ripostes, dramatic sword-fighting motion."},
    "boxing":    {"label": "Boxing Match", "emoji": "🥊", "category": "Combat", "bg": "ring",
                  "action": "a simple boxing fight"},
    "swordfight":{"label": "Sword Fight",  "emoji": "⚔️", "category": "Combat", "bg": "throne",
                  "action": "The two characters clash in an epic sword fight — swinging heavy blades, blocking, spinning strikes and dramatic slow-motion parries."},
    "kungfu":    {"label": "Kung-Fu",      "emoji": "🥋", "category": "Combat", "bg": "forest",
                  "action": "The two characters spar in a clean kung-fu battle — spinning kicks, blocks, sweeps and acrobatic martial-arts choreography."},
    "karate":    {"label": "Karate",       "emoji": "🥷", "category": "Combat", "bg": "studio",
                  "action": "The two characters face off in a disciplined karate match — sharp punches, high kicks, blocks and kiai stances with crisp explosive motion."},
    "wrestling": {"label": "Wrestling",    "emoji": "🤼", "category": "Combat", "bg": "ring",
                  "action": "intense wrestling match"},
    "mma":       {"label": "MMA Cage",     "emoji": "🥊", "category": "Combat", "bg": "arena",
                  "action": "intense MMA fight"},
    "lightsaber":{"label": "Lightsaber",   "emoji": "🔦", "category": "Combat", "bg": "space",
                  "action": "The two characters duel with glowing energy sabers — spinning strikes, blade locks, force-flung motion and cinematic sci-fi choreography."},
    "staff":     {"label": "Staff Fight",  "emoji": "🥢", "category": "Combat", "bg": "forest",
                  "action": "The two characters fight with long staffs — spinning twirls, blocks, sweeps and rapid strikes with martial-arts flair."},
    "standoff":  {"label": "Standoff",     "emoji": "😤", "category": "Combat", "bg": "neon",
                  "action": "The two characters hold a tense cinematic standoff — slow circling, locked eyes, dramatic wind and rising tension before an explosive clash."},
    # ── Sports ──
    "basketball":{"label": "Basketball",   "emoji": "🏀", "category": "Sports", "bg": "court",
                  "action": "The two characters play intense 1-on-1 basketball — dribbling, crossovers, jump shots, dunks and defense with athletic movement."},
    "football":  {"label": "Football",     "emoji": "🏈", "category": "Sports", "bg": "stadium",
                  "action": "The two characters play football — one charging with the ball, the other tackling, with explosive sprints, jukes and a hard hit."},
    "baseball":  {"label": "Baseball",     "emoji": "⚾", "category": "Sports", "bg": "stadium",
                  "action": "The two characters play baseball — one pitching a fast throw, the other swinging the bat and connecting with a powerful home-run hit."},
    "soccer":    {"label": "Soccer",       "emoji": "⚽", "category": "Sports", "bg": "field",
                  "action": "The two characters play soccer — dribbling, fancy footwork, a slide tackle and a powerful bicycle-kick shot on goal."},
    "tennis":    {"label": "Tennis",       "emoji": "🎾", "category": "Sports", "bg": "tennis",
                  "action": "The two characters play a fast tennis rally — sprinting, powerful serves, forehands, backhands and diving returns across the net."},
    "skiing":    {"label": "Skiing",       "emoji": "⛷️", "category": "Sports", "bg": "slope",
                  "action": "The two characters ski down a snowy slope side by side, carving fast turns, spraying powder, catching air off a jump."},
    "snowboard": {"label": "Snowboarding", "emoji": "🏂", "category": "Sports", "bg": "slope",
                  "action": "The two characters snowboard down a mountain, carving, spraying snow and launching off a jump with spinning tricks."},
    "dirtbike":  {"label": "Dirt Bikes",   "emoji": "🏍️", "category": "Sports", "bg": "desert",
                  "action": "The two characters ride dirt bikes across rough terrain, jumping dunes, kicking up dust and pulling airborne tricks."},
    "quad":      {"label": "Quad / ATV",   "emoji": "🛞", "category": "Sports", "bg": "desert",
                  "action": "The two characters race quad ATVs across dunes, drifting, jumping and throwing up sprays of sand."},
    "snowmobile":{"label": "Snowmobile",   "emoji": "🛷", "category": "Sports", "bg": "snow",
                  "action": "The two characters race snowmobiles across a snowy landscape, carving, jumping and blasting up sprays of snow."},
    "surfing":   {"label": "Surfing",      "emoji": "🏄", "category": "Sports", "bg": "beach",
                  "action": "The two characters surf a big ocean wave, carving the face, cutting back and riding through the barrel with clean motion."},
    "skate":     {"label": "Skateboarding","emoji": "🛹", "category": "Sports", "bg": "rooftop",
                  "action": "The two characters skateboard, ollieing, grinding rails and landing kickflips with dynamic street-style motion."},
    "golf":      {"label": "Golf",         "emoji": "⛳", "category": "Sports", "bg": "field",
                  "action": "The two characters play golf — winding up smooth powerful drives, following through and watching the ball soar."},
    # ── Dance ──
    "danceoff":  {"label": "Dance-Off",    "emoji": "🕺", "category": "Dance", "bg": "neon",
                  "action": "The two characters battle in a high-energy dance-off — synced then competing moves, spins, freezes and rhythmic flowing motion."},
    "tango":     {"label": "Tango",        "emoji": "💃", "category": "Dance", "bg": "ballroom",
                  "action": "The two characters dance a passionate tango — sharp dramatic steps, dips, spins and close intense partner movement."},
    "waltz":     {"label": "Ballroom Waltz","emoji": "🎩", "category": "Dance", "bg": "ballroom",
                  "action": "The two characters dance an elegant ballroom waltz — gliding, twirling and sweeping graceful partner motion."},
    "salsa":     {"label": "Salsa",        "emoji": "🌶️", "category": "Dance", "bg": "club",
                  "action": "The two characters dance energetic salsa — fast footwork, spins, dips and rhythmic hip movement."},
    "ballet":    {"label": "Ballet",       "emoji": "🩰", "category": "Dance", "bg": "studio",
                  "action": "The two characters perform graceful ballet — leaps, pirouettes, lifts and flowing elegant movement."},
    "breakdance":{"label": "Breakdance",   "emoji": "🤸", "category": "Dance", "bg": "neon",
                  "action": "The two characters break-dance battle — spins, windmills, freezes, footwork and acrobatic power moves."},
    "hiphop":    {"label": "Hip-Hop",      "emoji": "🧢", "category": "Dance", "bg": "club",
                  "action": "The two characters dance hip-hop — sharp popping, locking, grooves and synchronized street choreography."},
    "contemporary":{"label": "Contemporary","emoji": "🌀", "category": "Dance", "bg": "studio",
                  "action": "The two characters perform contemporary dance — clean expressive movement, extensions, lifts and emotional flowing motion."},
    "swing":     {"label": "Swing",        "emoji": "🎷", "category": "Dance", "bg": "ballroom",
                  "action": "The two characters dance lively swing — bouncy footwork, spins, flips and playful energetic partner motion."},
    # ── Racing ──
    "motorace":  {"label": "Motorcycle Race", "emoji": "🏍️", "category": "Racing", "bg": "highway",
                  "action": "The two characters race high-speed motorcycles side by side, leaning hard into the turns, weaving and jockeying for the lead, with motion blur, speed lines and roaring engines."},
    "carrace":   {"label": "Convertible Race", "emoji": "🏎️", "category": "Racing", "bg": "track",
                  "action": "The two characters race sleek open-top convertibles side by side, drifting around corners neck-and-neck, engines roaring, wind whipping, cinematic high-speed car-chase motion."},
}


def is_lewd_random_action(action_key: str) -> bool:
    return action_key in (LEWD_ACTION_KEY, "brandon")


def is_lustful_arena_action(action_key: str) -> bool:
    """Intimate / More / lewd-style chips (surcharge helpers + two-male slap routing)."""
    k = (action_key or "").strip().lower()
    return is_lewd_random_action(k) or k in ARENA_ACTIONS_OTHER or k in ("hug", "romance")


def is_two_male_slap_action(action_key: str) -> bool:
    """Male+male never gets heated/intimate video — they slap instead.

    High Five stays a plain high five for two males (not slap, not intimate).
    """
    k = (action_key or "").strip().lower()
    if k == "highfive":
        return False
    # Hug, romance, More chips, lewd-random → slap for M+M
    return is_lustful_arena_action(k)


def resolve_arena_action(action_key: str) -> str:
    import random
    if is_lewd_random_action(action_key):
        return random.choice(list(ARENA_ACTIONS_OTHER.keys()))
    return action_key


def _gender_word(gender: str) -> str:
    g = (gender or "").strip().lower()
    if g in ("male", "m", "man", "boy"):
        return "male"
    if g in ("female", "f", "woman", "girl"):
        return "female"
    return ""


def _is_two_male_arena_pair(rows: dict, ids: list) -> bool:
    if len(ids) != 2:
        return False
    genders = [_gender_word(rows[i].get("gender")) for i in ids if i in rows]
    return len(genders) == 2 and all(g == "male" for g in genders)


def _is_male_female_arena_pair(rows: dict, ids: list) -> bool:
    """True when exactly two characters: one male and one female."""
    if len(ids) != 2:
        return False
    genders = [_gender_word(rows[i].get("gender")) for i in ids if i in rows]
    return set(genders) == {"male", "female"}


def _is_highfive_heated_pair(rows: dict, ids: list) -> bool:
    """High Five heated line: M+F or F+F only. Never male+male."""
    if len(ids) != 2:
        return False
    genders = [_gender_word(rows[i].get("gender")) for i in ids if i in rows]
    if len(genders) != 2 or not all(genders):
        return False
    # Block male+male explicitly
    if genders[0] == "male" and genders[1] == "male":
        return False
    # Allow male+female or female+female
    return set(genders) <= {"male", "female"} and "female" in genders


def character_action_prompt(action_key: str, scene: str = None, char_count: int = 2,
                            custom_action: str = None) -> str:
    bg = scene.strip() if scene and scene.strip() else "on a clean background"
    # User-written interaction (Arena Custom)
    if (action_key or "").strip().lower() == "custom" or (custom_action and (action_key or "").strip().lower() in ("", "custom")):
        action = (custom_action or "").strip()
        if not action:
            return ""
        # Keep user direction but frame it for multi-character video
        if char_count == 1:
            if not action.lower().startswith("the character"):
                action = f"The character: {action}"
            return _ACTION_BASE_SOLO.format(action=action, bg=bg)
        if not any(action.lower().startswith(p) for p in ("the two", "they ", "the characters")):
            action = f"The characters: {action}"
        return _ACTION_BASE.format(action=action, bg=bg)

    action_key = resolve_arena_action(action_key)
    act = CHARACTER_ACTIONS.get(action_key) or MOTION_SCENARIOS.get(action_key)
    if not act:
        return ""
    action = act["action"]
    # Solo presets: rephrase dual language into singular performance.
    if char_count == 1:
        action = action.replace("The two characters", "The character").replace(
            "the two characters", "the character"
        )
        if action.startswith("They "):
            action = "The character " + action[5:]
        return _ACTION_BASE_SOLO.format(action=action, bg=bg)
    return _ACTION_BASE.format(action=action, bg=bg)


def arena_action_prompt(action_key: str, scene: str = None, *, rows: dict = None, ids: list = None,
                        custom_action: str = None) -> tuple:
    """Return (prompt, resolved_action_key). Lustful + two males uses ARENA_TWO_MALE_LEWD_ACTION.

    High Five heated line: male+female or female+female only — never male+male.
    """
    key = (action_key or "").strip().lower()
    if key == "custom":
        n = len(ids or []) or 2
        prompt = character_action_prompt("custom", scene, char_count=n, custom_action=custom_action)
        return prompt, "custom"
    bg = scene.strip() if scene and scene.strip() else "on a clean background"
    if key == "highfive" and rows and ids:
        # Male+male → plain high five only. Heated line only M+F or F+F.
        if _is_highfive_heated_pair(rows, ids):
            return _ACTION_BASE.format(action=HIGHFIVE_MF_ACTION, bg=bg), "highfive"
        # Explicit clean high five for two males (and any other non-heated pair)
        act = CHARACTER_ACTIONS.get("highfive") or {}
        clean = act.get("action") or (
            "They just give each other a high five — hands meet overhead in a simple, "
            "friendly celebratory gesture, nothing romantic or intimate."
        )
        return _ACTION_BASE.format(action=clean, bg=bg), "highfive"
    # Two guys: no intimate/hug/romance/More heat — they smack each other instead
    if is_two_male_slap_action(action_key) and rows and ids and _is_two_male_arena_pair(rows, ids):
        return _ACTION_BASE.format(action=ARENA_TWO_MALE_LEWD_ACTION, bg=bg), "two_male_lewd"
    picked = resolve_arena_action(action_key) if is_lewd_random_action(action_key) else action_key
    return character_action_prompt(picked, scene), picked


def _default_motion_profile() -> dict:
    """Normalized skeletal anchors when pose estimation is unavailable on the main app."""
    return {
        "version": 1,
        "source": "default",
        "anchor": {
            "feet_y": 0.92,
            "center_x": 0.5,
            "head_y": 0.12,
            "body_height_norm": 0.80,
        },
        "measurements": {
            "shoulder_width_norm": 0.22,
            "arm_length_norm": 0.35,
            "leg_length_norm": 0.45,
            "torso_length_norm": 0.32,
        },
        "bbox_norm": {"x_min": 0.2, "y_min": 0.08, "x_max": 0.8, "y_max": 0.96},
    }


def build_motion_profile(image_url: str = None) -> dict:
    """Build roster motion_profile anchors for character mapping / skeletal align.

    Main Render app does not ship MediaPipe — returns geometric defaults suitable for
    full-body white-card ortho shots. Analyzer motion_data.json remains the dynamic track.
    """
    profile = _default_motion_profile()
    if image_url:
        profile["source_image"] = True
    return profile


def _load_background_image(key: str):
    """Load static/backgrounds/<key>.jpg|.png if present."""
    if not key:
        return None
    for ext in (".jpg", ".jpeg", ".png", ".webp"):
        img_path = os.path.join(app.static_folder, "backgrounds", f"{key}{ext}")
        if os.path.exists(img_path):
            try:
                return Image.open(img_path)
            except Exception:
                return None
    return None


def _gender_word(gender: str) -> str:
    g = (gender or "").strip().lower()
    if g in ("male", "m", "man", "boy"):
        return "male"
    if g in ("female", "f", "woman", "girl"):
        return "female"
    return ""


# The 4 profile shots, in order. Index 0 (front) is the approved shot; the rest are
# image-edits of it so the character stays identical from every angle.
# MUST match UI labels: Front · Left side · Right side · Back (not front/back/left/right).
CHARACTER_POSES = [
    (
        "front",
        "full front view, body and face square to the camera, looking straight at the viewer",
    ),
    (
        "left",
        "strict LEFT-side orthographic profile: body turned 90 degrees, ONLY the left side "
        "of the head and body visible, face looking toward the LEFT edge of the frame "
        "(nose points left), right side of face completely hidden, pure silhouette profile "
        "not three-quarter, not facing the same way as a right profile",
    ),
    (
        "right",
        "strict RIGHT-side orthographic profile: body turned 90 degrees the OPPOSITE "
        "direction from left, ONLY the right side of the head and body visible, face "
        "looking toward the RIGHT edge of the frame (nose points right), left side of "
        "face completely hidden, pure silhouette profile not three-quarter — mirror "
        "opposite of a left profile so the two side shots face completely opposite ways",
    ),
    (
        "back",
        "full back view, turned 180 degrees facing directly away from the camera, "
        "showing the back of the head and body, face not visible",
    ),
]

# Full character pack after preview approve: 360° video first, then 4 stills snapped from video.
# Nick: 1 image credit + 1× 6s 480p video (same rate as studio video gen).
CHARACTER_SPIN_DURATION_SEC = 6


def character_pack_credit_cost() -> int:
    """Pack buy = 1 img + 6s 480p video credits (snapshots free after spin)."""
    return int(IMAGE_CREDIT_COST) + int(video_cost(CHARACTER_SPIN_DURATION_SEC))


# Legacy constant name (templates / motion pack) — always compute live
CHARACTER_PACK_CREDIT_COST = character_pack_credit_cost()  # e.g. 1+18=19 at 3 cr/s
# New look on the SAME roster entry (Version 2, 3, …) — not a separate product.
# No separate "prop" tier: any Version change is a full look at VERSION_FULL_COST.
VERSION_LIGHT_COST = 100  # legacy alias — treated as full (no prop tier)
VERSION_FULL_COST = 100   # outfit / look → Version 2+ on SAME player card
# Optional: promote active Version look to its own roster card + dedicated 360 spin
VERSION_SPLIT_COST = 300
CHARACTER_REGEN_CREDIT_COST = 10


def pose_edit_prompt(pose_desc: str) -> str:
    """Image-edit instruction for one ortho angle from the approved front still."""
    base = (
        "Show the EXACT same character — identical face, hairstyle, outfit, colors and "
        f"proportions — in a {pose_desc}. Full body, standing, plain white background, "
        "clean high-quality 3D animated style, consistent lighting, no distortion. "
        "Do not invent a different person or outfit."
    )
    low = (pose_desc or "").lower()
    if "left" in low and "right" not in low.split("left")[0]:
        base += (
            " CRITICAL: this is the LEFT profile only — character must face LEFT "
            "(nose to the left of the image). Not front, not right, not three-quarter."
        )
    elif "right" in low:
        base += (
            " CRITICAL: this is the RIGHT profile only — character must face RIGHT "
            "(nose to the right of the image), opposite of left. Not front, not left, "
            "not three-quarter."
        )
    return base


def _normalize_image_ref_tags(text: str) -> str:
    """Map user-facing ref emojis → xAI <IMAGE_N> (server-side only).

    Photos UI drops two emojis when you click a filled ref:
      📸1️⃣ → <IMAGE_1>   📸2️⃣ → <IMAGE_2>   📸3️⃣ → <IMAGE_3>
    Also accepts reverse order 1️⃣📸, plain 📸1, and legacy tags.
    """
    if not text:
        return text
    import re as _re

    out = text

    def _to_img(n):
        try:
            n = int(n)
        except (TypeError, ValueError):
            n = 1
        n = max(1, min(7, n))
        return f"<IMAGE_{n}>"

    # Already engine tags: leave as-is (normalize IMAGE1 → IMAGE_1)
    out = _re.sub(
        r"<\s*IMAGE\s*_?\s*(\d+)\s*>",
        lambda m: _to_img(m.group(1)),
        out,
        flags=_re.IGNORECASE,
    )

    # Camera FIRST then keycap digit — Photos click-to-ref: 📸1️⃣ 📸2️⃣ 📸3️⃣
    cam = r"[\U0001F4F7\U0001F4F8\U0001F5BC\U0001F4F9]\uFE0F?"
    keycap = r"([1-9])\uFE0F?\u20E3\uFE0F?"
    out = _re.sub(
        cam + r"[\u200D\uFE0F\s]*" + keycap,
        lambda m: _to_img(m.group(1)),
        out,
    )
    # Keycap digit FIRST then camera — 1️⃣📸  2️⃣📷  3️⃣🖼️
    out = _re.sub(
        keycap + r"[\u200D\uFE0F\s]*" + cam,
        lambda m: _to_img(m.group(1)),
        out,
    )
    # Camera + plain digit: 📸1 📸2 📸3
    out = _re.sub(
        cam + r"\s*([1-9])(?!\d)",
        lambda m: _to_img(m.group(1)),
        out,
    )
    # Plain digit + camera: 1📸 2📷
    out = _re.sub(
        r"(?<!\d)([1-9])\s*" + cam,
        lambda m: _to_img(m.group(1)),
        out,
    )
    # Bare cameras left → sequential (only if no digit paired)
    seq = [0]

    def _bare(_m):
        seq[0] += 1
        return _to_img(min(7, seq[0]))

    out = _re.sub(cam, _bare, out)
    # Legacy @Image 1 / Image_1
    out = _re.sub(
        r"@?\s*[Ii]mage[\s_]*(\d+)",
        lambda m: _to_img(m.group(1)),
        out,
    )
    return out


def user_facing_character_prompt(prompt: str) -> str:
    """Strip internal engine templates so roster/profile never show secret sauce text.

    Stored rows often have full xAI prompts ('Transform the character…'). Customers
    should only see their short description (or nothing).
    """
    import re

    p = (prompt or "").strip()
    if not p:
        return ""
    if CHARACTER_PROMPT in p:
        return p.split(CHARACTER_PROMPT)[0].strip(" .")[:280]
    # Peel common text-mode suffix: ", a male character, full body view, plain white…"
    p = re.sub(
        r",?\s*a (male|female) character\b.*$",
        "",
        p,
        flags=re.IGNORECASE | re.DOTALL,
    ).strip(" ,")
    low = p.lower()
    engine_markers = (
        "transform the character into",
        "using the reference photo as the single source",
        "using the reference images",
        "show the exact same character",
        "create a smooth, slow-motion 360",
        "product turntable video",
        "plain white background",
        "professional video-game character",
        "3d-style illustration on a pure white",
        "full body view, casual standing pose",
        "character select render",
        "bold clean outlines, vibrant saturated",
        "high detail, sharp lines",
        "masterpiece, best quality",
    )
    # Extract "User direction…: {desc}" or "user details…: {desc}" if present
    for sep in (
        "User direction (respect any <IMAGE_N> mentions):",
        "Also apply these user details (keep identity/face consistent with the <IMAGE_N> references):",
        "User direction:",
    ):
        if sep.lower() in low:
            idx = low.find(sep.lower())
            if idx >= 0:
                tail = p[idx + len(sep) :].strip(" :")
                if tail and len(tail) < 400:
                    return tail[:280]
    if any(m in low for m in engine_markers):
        return ""
    # Short user text is fine; long boilerplates aren't
    if len(p) > 220 and ("white background" in low or "full body" in low):
        return ""
    return p[:280]


def build_character_prompt(
    description: str,
    gender: str,
    has_image: bool,
    num_refs: int = 0,
) -> str:
    """Compose the image prompt from photo(s) and/or text description.

    Gender + 1:1 are code-only (roster + API). Never in prompt text.
    """
    # Strip anything techy a power-user might paste; keep plain description
    desc = _normalize_image_ref_tags((description or "").strip())
    # After normalize, strip tags back out of the *user* description so we
    # control image roles ourselves from the ordered photo list.
    import re as _re
    user_desc = _re.sub(r"<IMAGE_\d+>", "", desc).strip()
    user_desc = _re.sub(r"\s{2,}", " ", user_desc).strip()
    n = max(0, int(num_refs or 0))
    if has_image or n > 0:
        n = max(n, 1 if has_image else 0)
        if n > 1:
            tags = " ".join(f"<IMAGE_{i}>" for i in range(1, n + 1))
            roles = []
            for i in range(1, n + 1):
                if i == 1:
                    roles.append(f"<IMAGE_{i}> = primary face and identity")
                elif i == 2:
                    roles.append(f"<IMAGE_{i}> = second angle or full body / outfit")
                else:
                    roles.append(f"<IMAGE_{i}> = additional detail or style reference")
            prompt = CHARACTER_MULTI_REF_PROMPT
            prompt += f" Reference set: {tags}. " + "; ".join(roles) + "."
        else:
            # One photo: Nick's prompt only — typed words are ignored.
            return CHARACTER_PROMPT
        if user_desc:
            prompt += (
                f" Also apply these user details (keep identity/face consistent with "
                f"the reference photos): {user_desc}"
            )
        return prompt
    # No photo: their words, then Nick's prompt.
    base = (user_desc or "a character").rstrip(" .,;")
    return f"{base}. {CHARACTER_PROMPT}"


# Super-accuracy / Precision: 5 credits — search "picture of {name}" → first usable still.
SUPER_ACCURACY_COST = 50


def _looks_like_image_url(url: str) -> bool:
    if not url or not isinstance(url, str):
        return False
    u = url.strip().lower()
    if not u.startswith("http://") and not u.startswith("https://"):
        return False
    if any(bad in u for bad in ("javascript:", "data:", " ", "\n")):
        return False
    # Prefer real image hosts / extensions; allow CDN paths without extension
    if any(ext in u.split("?")[0] for ext in (".jpg", ".jpeg", ".png", ".webp", ".gif")):
        return True
    if any(h in u for h in (
        "imgur.com", "wikimedia.org", "pinimg.com", "twimg.com", "fbcdn.net",
        "googleusercontent.com", "ggpht.com", "bing.net", "wixmp.com", "cloudfront.net",
        "cdn.", "/image", "/img", "images.",
    )):
        return True
    return False


def _is_google_cloud_api_key(key: str) -> bool:
    """Custom Search JSON API expects classic Cloud API keys (AIza…), not OAuth/AQ tokens."""
    k = (key or "").strip()
    return k.startswith("AIza") and len(k) >= 30


def _google_cse_credentials():
    """Programmable Search (CSE) key + cx. Image search only."""
    cse_key = (
        os.getenv("GOOGLE_CSE_API_KEY")
        or os.getenv("GOOGLE_PSE_API_KEY")
        or os.getenv("GOOGLE_SEARCH_API_KEY")
        or os.getenv("GOOGLE_API_KEY")
        or ""
    ).strip()
    cse_cx = (
        os.getenv("GOOGLE_CSE_CX")
        or os.getenv("GOOGLE_PSE_CX")
        or os.getenv("GOOGLE_CSE_ID")
        or "550adf4c7106a4ee6"
    ).strip()
    return cse_key, cse_cx


def _google_cse_image_urls(query: str, limit: int = 10) -> list:
    """Ranked Google image links for q. First item = first Google Images hit.

    Does not filter hosts — CSE searchType=image already returns image URLs.
    """
    q = (query or "").strip()
    cse_key, cse_cx = _google_cse_credentials()
    if not q or not cse_key or not cse_cx:
        if not cse_key:
            app.logger.warning("Precision: no Google CSE/PSE API key (GOOGLE_CSE_API_KEY)")
        return []
    params = {
        "key": cse_key,
        "cx": cse_cx,
        "q": q,
        "searchType": "image",
        "num": min(10, max(1, limit)),
        "safe": "off",
    }
    try:
        r = requests.get(
            "https://www.googleapis.com/customsearch/v1",
            params=params,
            timeout=20,
        )
        if r.status_code == 400 and "safe" in (r.text or "").lower():
            params.pop("safe", None)
            r = requests.get(
                "https://www.googleapis.com/customsearch/v1",
                params=params,
                timeout=20,
            )
        if not r.ok:
            app.logger.warning(
                "Google CSE HTTP %s: %s", r.status_code, (r.text or "")[:220]
            )
            return []
        out = []
        for item in (r.json().get("items") or []):
            link = (item.get("link") or "").strip()
            if link:
                out.append(link)
                continue
            thumb = ((item.get("image") or {}).get("thumbnailLink") or "").strip()
            if thumb:
                out.append(thumb)
        if out:
            app.logger.info(
                "Precision search: Google CSE %s hits q=%r first=%s",
                len(out), q[:80], (out[0] or "")[:120],
            )
        else:
            app.logger.warning("Precision search: Google CSE 0 items q=%r", q[:80])
        return out
    except Exception as e:
        app.logger.warning("Google CSE image search failed: %s", e)
        return []


def _web_image_search_candidates(query: str, limit: int = 8) -> list:
    """Return candidate image URLs in engine rank order (first = best).

    Order: Google CSE → SerpAPI Google Images → Bing → Wikimedia.
    Do NOT re-rank hosts — first usable download is the seed (product used to work this way).
    """
    q = (query or "").strip()
    if not q:
        return []
    out = []
    headers = {
        "User-Agent": (
            "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
            "(KHTML, like Gecko) Chrome/122.0.0.0 Safari/537.36"
        ),
        "Accept-Language": "en-US,en;q=0.9",
        "Accept": "text/html,application/xhtml+xml,application/xml;q=0.9,*/*;q=0.8",
    }

    def _push(link: str):
        if link and _looks_like_image_url(link):
            out.append(link)

    # 1) Google Custom Search (ranked) — first Google Images hit stays first
    for u in _google_cse_image_urls(q, limit=min(10, limit)):
        if u not in out:
            out.append(u)
    cse_key, _cx = _google_cse_credentials()
    if cse_key and not _is_google_cloud_api_key(cse_key) and not out:
        app.logger.warning(
            "GOOGLE_CSE_API_KEY is not AIza… Custom Search key — using Bing/Serp fallback"
        )

    # 2) SerpAPI Google Images (ranked)
    serp = (os.getenv("SERPAPI_KEY") or "").strip()
    if serp and len(out) < limit:
        try:
            r = requests.get(
                "https://serpapi.com/search.json",
                params={
                    "engine": "google_images",
                    "q": q,
                    "api_key": serp,
                    "safe": "off",
                    "num": limit,
                },
                timeout=25,
            )
            if r.ok:
                for item in (r.json().get("images_results") or []):
                    _push(item.get("original") or item.get("thumbnail") or "")
                app.logger.info("Precision search: SerpAPI hits q=%r", q[:60])
        except Exception as e:
            app.logger.warning("SerpAPI image search failed: %s", e)

    # 3) Bing Images — first murls in page order (first usable download = seed)
    if len(out) < limit:
        try:
            r = requests.get(
                "https://www.bing.com/images/search",
                params={"q": q, "form": "HDRSC2", "first": 1, "tsc": "ImageBasicHover"},
                headers=headers,
                timeout=25,
            )
            if r.ok:
                found = re.findall(r"murl&quot;:&quot;(https?://[^&]+?)&quot;", r.text)
                if not found:
                    found = re.findall(r'"murl"\s*:\s*"(https?://[^"]+)"', r.text)
                if not found:
                    found = re.findall(r"murl\\u0022:\\u0022(https?://[^\\]+?)\\u0022", r.text)
                before = len(out)
                for raw in found:
                    link = html.unescape(raw.replace("\\u0026", "&").replace("\\/", "/"))
                    _push(link)
                    if len(out) >= limit * 2:
                        break
                app.logger.info(
                    "Precision search: Bing +%s murls q=%r first=%s",
                    max(0, len(out) - before),
                    q[:60],
                    (out[before] if len(out) > before else "")[:100],
                )
        except Exception as e:
            app.logger.warning("Bing image search failed: %s", e)

    # 4) Wikimedia fill
    if len(out) < limit:
        try:
            wiki_q = re.sub(
                r'^\s*(a\s+portrait\s+of|picture\s+of)\s+', "", q, flags=re.I
            ).strip().strip('"').strip("'") or q
            r = requests.get(
                "https://commons.wikimedia.org/w/api.php",
                params={
                    "action": "query",
                    "format": "json",
                    "generator": "search",
                    "gsrsearch": wiki_q[:120],
                    "gsrlimit": min(10, limit),
                    "gsrnamespace": 6,
                    "prop": "imageinfo",
                    "iiprop": "url|mime",
                    "iiurlwidth": 1024,
                },
                headers={"User-Agent": headers["User-Agent"] + " PercfectStudios/1.0"},
                timeout=20,
            )
            if r.ok:
                pages = ((r.json() or {}).get("query") or {}).get("pages") or {}
                for page in pages.values():
                    infos = page.get("imageinfo") or []
                    if not infos:
                        continue
                    info = infos[0]
                    mime = (info.get("mime") or "").lower()
                    if mime and not mime.startswith("image/"):
                        continue
                    _push(info.get("thumburl") or info.get("url") or "")
        except Exception as e:
            app.logger.warning("Wikimedia image search failed: %s", e)

    # Deduplicate preserving first-seen order (true first result stays first)
    seen = set()
    uniq = []
    for u in out:
        key = u.split("?")[0]
        if key in seen:
            continue
        seen.add(key)
        uniq.append(u)
        if len(uniq) >= max(limit, 8):
            break
    if not uniq:
        app.logger.warning("Precision search: zero candidates for %r", q[:80])
    return uniq


def _rehost_web_image_bytes(data: bytes, ctype: str = "image/jpeg") -> str:
    if not ctype or not ctype.startswith("image/"):
        ctype = "image/jpeg"
    ext = "png" if "png" in ctype else ("webp" if "webp" in ctype else "jpg")
    path = f"webref/{uuid.uuid4().hex}.{ext}"
    supabase.storage.from_("previews").upload(
        path, data,
        file_options={"content-type": ctype or "image/jpeg", "upsert": "true"},
    )
    return f"{SUPABASE_URL}/storage/v1/object/public/previews/{path}"


def find_picture_of_references(user_prompt: str, max_refs: int = 5) -> list:
    """Percfect Precision seed: Google Images first hit for the product query.

    Query is always: A portrait of {character name from the prompt bar}.
    First Google Custom Search image is tried first; if that URL will not
    download, the next Google hit is used. Other engines only if Google
    returns nothing.
    """
    text = (user_prompt or "").strip()
    if not text:
        raise ValueError("Percfect Precision needs a text prompt to search for a picture.")
    text = text[:200]
    low = text.lower()
    for prefix in ("portrait of ", "a portrait of ", "picture of ", "a picture of "):
        if low.startswith(prefix):
            text = text[len(prefix):].strip()
            break
    text = text[:200]
    query = f"A portrait of {text}"
    url_query = []
    seen = set()
    google_hits = _google_cse_image_urls(query, limit=10)
    for u in google_hits:
        key = u.split("?")[0]
        if key in seen:
            continue
        seen.add(key)
        url_query.append((query, u))
    if not url_query:
        for u in _web_image_search_candidates(query, limit=8):
            key = u.split("?")[0]
            if key in seen:
                continue
            seen.add(key)
            url_query.append((query, u))
    if not url_query:
        raise ValueError(
            "Could not find a web reference picture for that prompt. "
            "Try the character's real name or a short concrete description."
        )

    headers = {
        "User-Agent": (
            "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
            "(KHTML, like Gecko) Chrome/122.0.0.0 Safari/537.36"
        ),
        "Referer": "https://www.bing.com/",
    }
    refs = []
    last_err = None
    for q, src in url_query:
        if len(refs) >= max(1, max_refs):
            break
        try:
            r = requests.get(src, timeout=25, headers=headers, stream=True)
            r.raise_for_status()
            ctype = (r.headers.get("Content-Type") or "").split(";")[0].strip().lower()
            if ctype and not ctype.startswith("image/") and "octet-stream" not in ctype:
                continue
            data = r.content
            if not data or len(data) < 2000 or len(data) > 12 * 1024 * 1024:
                continue
            public = _rehost_web_image_bytes(data, ctype or "image/jpeg")
            refs.append({
                "url": public,
                "source_url": src,
                "search_query": q,
            })
            try:
                app.logger.info(
                    "Precision FIRST seed query=%r source=%s",
                    q[:80],
                    (src or "")[:160],
                )
            except Exception:
                pass
        except Exception as e:
            last_err = e
            continue
    if not refs:
        raise ValueError(
            f"Found search results but could not download a usable picture. "
            f"({last_err or 'try a different prompt'})"
        )
    return refs


def find_picture_of_reference(user_prompt: str) -> dict:
    """First usable web still for Super accuracy (backward-compatible helper)."""
    return find_picture_of_references(user_prompt, max_refs=1)[0]


def _load_image_any(url: str) -> Image.Image:
    """Load an image from a data: URI or an http(s) URL into a PIL image."""
    if url.startswith("data:"):
        _, b64 = url.split(",", 1)
        raw = base64.b64decode(b64)
    else:
        resp = requests.get(url, timeout=60)
        resp.raise_for_status()
        raw = resp.content
    return Image.open(BytesIO(raw)).convert("RGB")


def composite_characters(urls: list) -> str:
    """Place N approved character images side-by-side on a white frame and return a data URI.

    The video generator only accepts one source image, so multiple characters must share a
    single frame before they can be animated together.
    """
    target_h = 768
    frames = []
    for u in urls:
        if not u:
            continue
        im = _load_image_any(u)
        w = max(1, int(im.width * target_h / im.height))
        frames.append(im.resize((w, target_h)))
    if not frames:
        raise ValueError("No images to composite.")
    gap = 24
    total_w = sum(f.width for f in frames) + gap * (len(frames) - 1)
    canvas = Image.new("RGB", (total_w, target_h), (255, 255, 255))
    x = 0
    for f in frames:
        canvas.paste(f, (x, 0))
        x += f.width + gap
    buf = BytesIO()
    canvas.save(buf, format="JPEG", quality=90)
    return "data:image/jpeg;base64," + base64.b64encode(buf.getvalue()).decode()


def composite_two_characters(url_a: str, url_b: str) -> str:
    return composite_characters([url_a, url_b])


def _key_out_white(im: Image.Image, thresh: int = 32) -> Image.Image:
    """Make the border-connected near-white background transparent via flood-fill from
    the four corners. Interior white (e.g. white clothing) is preserved, so a character
    on a white card can be dropped onto a scene without an ugly white box."""
    from PIL import ImageDraw
    im = im.convert("RGBA")
    rgb = im.convert("RGB")
    SENT = (0, 255, 1)  # sentinel colour unlikely to occur in the art
    for corner in [(0, 0), (im.width - 1, 0), (0, im.height - 1), (im.width - 1, im.height - 1)]:
        try:
            ImageDraw.floodfill(rgb, corner, SENT, thresh=thresh)
        except Exception:
            pass
    pr, px = rgb.load(), im.load()
    for y in range(im.height):
        for x in range(im.width):
            if pr[x, y] == SENT:
                r, g, b, _ = px[x, y]
                px[x, y] = (r, g, b, 0)
    return im


def _fit_cover(im: Image.Image, w: int, h: int) -> Image.Image:
    """Resize + center-crop an image to exactly cover w×h (like CSS background-size:cover)."""
    im = im.convert("RGBA")
    scale = max(w / im.width, h / im.height)
    im = im.resize((max(1, int(im.width * scale)), max(1, int(im.height * scale))), Image.LANCZOS)
    x = (im.width - w) // 2
    y = (im.height - h) // 2
    return im.crop((x, y, x + w, y + h))


def composite_on_background(char_urls: list, bg_image: Image.Image) -> str:
    """Place the characters (white background keyed out) onto a scene image, standing
    side-by-side along the bottom, and return a data URI for the video generator."""
    W, H = 1024, 576
    canvas = _fit_cover(bg_image, W, H)
    char_h = int(H * 0.86)
    cut = []
    for u in char_urls:
        if not u:
            continue
        keyed = _key_out_white(_load_image_any(u))
        w = max(1, int(keyed.width * char_h / keyed.height))
        cut.append(keyed.resize((w, char_h), Image.LANCZOS))
    if not cut:
        raise ValueError("No images to composite.")
    gap = 24
    total_w = sum(c.width for c in cut) + gap * (len(cut) - 1)
    if total_w > W - 24:  # many fighters (teams): shrink them all to fit the frame
        k = (W - 24) / total_w
        cut = [c.resize((max(1, int(c.width * k)), max(1, int(c.height * k))), Image.LANCZOS) for c in cut]
        total_w = sum(c.width for c in cut) + gap * (len(cut) - 1)
    x = (W - total_w) // 2
    for c in cut:
        canvas.alpha_composite(c, (max(0, x), H - c.height))
        x += c.width + gap
    buf = BytesIO()
    canvas.convert("RGB").save(buf, format="JPEG", quality=90)
    return "data:image/jpeg;base64," + base64.b64encode(buf.getvalue()).decode()


def generate_character_shots(prompt: str, image_url: str = None, count: int = 4) -> list:
    """Generate `count` character shots (1:1 white-bg product, never warp).

    Upload/edit path: letterbox ref to square first, then multi-key parallel edits
    with force_aspect 1:1. Text path: force 1:1 on n=count then fill gaps.
    Photos studio is untouched — this helper is Characters-only.
    """
    from concurrent.futures import ThreadPoolExecutor
    from xai_keys import get_api_key, load_xai_keys, next_key

    count = max(1, int(count or 1))
    urls = []
    if image_url:
        # Pad (never stretch) so force 1:1 cannot squash a tall person
        image_url = _letterbox_url_to_square(image_url)
        pool = load_xai_keys()
        workers = max(1, min(count, len(pool) if pool else 1))

        def _one(_i):
            try:
                r = generate_image_xai(
                    prompt,
                    image_url,
                    aspect_ratio="1:1",
                    force_aspect=True,
                    api_key=next_key(),
                )
                data = (r or {}).get("data") or []
                return data[0]["url"] if data and data[0].get("url") else None
            except Exception as e:
                try:
                    app.logger.warning("generate_character_shots shot %s failed: %s", _i, e)
                except Exception:
                    pass
                return None

        with ThreadPoolExecutor(max_workers=workers) as ex:
            for u in ex.map(_one, range(count)):
                if u:
                    urls.append(u)
    else:
        try:
            r = generate_image_xai(
                prompt, None, n=count,
                aspect_ratio="1:1", force_aspect=True, api_key=get_api_key(),
            )
            urls = [d["url"] for d in (r.get("data") or []) if d.get("url")]
        except Exception:
            urls = []
        # Parallel fill remaining slots (multi-key), not a sequential next_key loop
        need = count - len(urls)
        if need > 0:
            pool = load_xai_keys()
            workers = max(1, min(need, len(pool) if pool else 1))

            def _fill(_i):
                try:
                    r2 = generate_image_xai(
                        prompt, None, n=1,
                        aspect_ratio="1:1", force_aspect=True, api_key=next_key(),
                    )
                    return r2["data"][0]["url"]
                except Exception:
                    return None

            with ThreadPoolExecutor(max_workers=workers) as ex:
                for u in ex.map(_fill, range(need)):
                    if u:
                        urls.append(u)
    if not urls:
        raise Exception("Image generation returned no shots.")
    return urls[:count]


attach_stripe_price_ids()


def _user_credits(row) -> int:
    return credit_balance(row)


def _spend_credits(user_id, amount: int, row=None) -> bool:
    """Deduct from unified wallet. Returns False if insufficient."""
    if row is None:
        res = supabase.table("users").select("picture_credits,video_credits").eq("id", user_id).single().execute()
        row = res.data or {}
    new_vals = deduct_update(row, amount)
    if new_vals is None:
        return False
    supabase.table("users").update(new_vals).eq("id", user_id).execute()
    return True


def _grant_credits(user_id, amount: int) -> None:
    res = supabase.table("users").select("picture_credits,video_credits").eq("id", user_id).single().execute()
    row = res.data or {"picture_credits": 0, "video_credits": 0}
    supabase.table("users").update(add_credits_update(row, amount)).eq("id", user_id).execute()


def _apply_spend(user_id, row: dict, amount: int, extra: dict = None) -> bool:
    new_vals = deduct_update(row, amount)
    if new_vals is None:
        return False
    if extra:
        new_vals.update(extra)
    supabase.table("users").update(new_vals).eq("id", user_id).execute()
    return True


def _subscription_bonus_pct(user_id) -> int:
    """Top-up bonus if user has an active subscription (checked via Stripe customer)."""
    try:
        res = supabase.table("users").select("stripe_customer_id").eq("id", user_id).single().execute()
        # stripe_subscription_plan is optional on V2 — probe separately
        plan_key = None
        try:
            r2 = supabase.table("users").select("stripe_subscription_plan").eq("id", user_id).single().execute()
            plan_key = (r2.data or {}).get("stripe_subscription_plan")
        except Exception:
            plan_key = None
        if plan_key and plan_key in SUBSCRIPTION_PLANS:
            return int(SUBSCRIPTION_PLANS[plan_key].get("topup_bonus_pct") or 0)
    except Exception:
        pass
    return 0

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


# ── Hidden prompt engine ("secret sauce") ─────────────────
# Users only see the short style label; the site invisibly wraps their prompt
# with the rich descriptor below + the base boost. Tweak this wording anytime —
# it's server-side, so customers can never see or copy it.
# Base boost on EVERY image. "mature adult proportions" pushes hard away from the
# bubbly/childlike look — characters read as grown adults, never kids.
STUDIO_BASE_BOOST = "bold clean outlines, vibrant saturated colors, dramatic cinematic lighting, mature adult proportions, highly detailed, masterpiece, best quality, 8k"
STYLE_PRESETS = {
    "GTA 5": "Grand Theft Auto V (GTA 5 / GTA V) loading-screen art style, Stephen Bliss, Rockstar Games illustration, bold black outlines, gritty stylized realism, not generic GTA, specifically GTA 5",
    "GTA V": "Grand Theft Auto V (GTA 5 / GTA V) loading-screen art style, Stephen Bliss, Rockstar Games illustration, bold black outlines, gritty stylized realism, not generic GTA, specifically GTA 5",
    "GTA": "Grand Theft Auto V (GTA 5 / GTA V) loading-screen art style, Stephen Bliss, Rockstar Games illustration, bold black outlines, gritty stylized realism, not generic GTA, specifically GTA 5",
    "Concept Art": "professional concept art, painterly detailed rendering, ArtStation trending, cinematic composition, moody",
    "3D Animation": "high-end 3D CGI animation render, realistic mature adult proportions, cinematic volumetric lighting, detailed textures, not 2D, not Pixar cartoon",
    "3D Pixar": "Pixar 3D animation style, Disney Pixar feature-film render, subsurface scattering, stylized but mature adult proportions, cinematic lighting, not 2D, not photoreal",
    "2D Animation": "2D animation feature-film style, hand-drawn 2D animated movie look, clean 2D line and paint, mature adult character design, not 3D, not anime",
    "Realistic": "hyper-realistic cinematic photograph, natural lighting, lifelike detailed skin, shallow depth of field",
    "Anime": "mature anime illustration, clean crisp linework, cel shading, adult character design",
}


def _photo_style_is_set(style: str) -> bool:
    """True when a real style chip is selected (not None / blank)."""
    s = (style or "").strip()
    if not s or s.lower() == "none":
        return False
    return s in STYLE_PRESETS or bool(s)


def _apply_style(prompt: str, style: str) -> str:
    """Wrap the user's prompt with the hidden style descriptor + base boost.
    'None' (or blank) = leave the prompt exactly as typed — no style, no boost —
    so image-to-image edits respect the source instead of getting repainted.

    Empty prompt + a style chip is allowed: we seed a generic subject line then
    append the preset (so Generate works with only a style selected).
    """
    style = (style or "").strip()
    if not style or style.lower() == "none":
        return (prompt or "").strip()
    user = (prompt or "").strip()
    if not user:
        user = "Create a striking, highly detailed image"
    parts = [user]
    desc = STYLE_PRESETS.get(style)
    if desc:
        parts.append(desc)
    parts.append(STUDIO_BASE_BOOST)
    return ", ".join(p for p in parts if p)


def _parse_split_n(raw) -> int:
    """Allowed multi-panel splits: 4, 6, or 8. Else 0 (off)."""
    try:
        n = int(raw or 0)
    except (TypeError, ValueError):
        return 0
    return n if n in (4, 6, 8) else 0


def _apply_split_screen_prompt(prompt: str, split_n: int) -> str:
    """Photos four-way / six-way / eight-way: user words, then parenthesis.

    a woman fighting, (four-way multi panel split screen)
    """
    n = _parse_split_n(split_n)
    user = (prompt or "").strip()
    if not n:
        return user
    words = {4: "four-way", 6: "six-way", 8: "eight-way"}
    way = words[n]
    tag = f"({way} multi panel split screen)"
    low = user.lower()
    if "multi panel split screen" in low or f"{way} split screen" in low:
        return user
    if user:
        return f"{user}, {tag}"
    return tag


def generate_image_gemini(
    prompt: str,
    image_url: str = None,
    image_urls: list = None,
    aspect_ratio: str = None,
) -> dict:
    """Generate image via Google Gemini 2.5 Flash Image with the exact unedited prompt."""
    import base64
    import urllib.request
    key = os.getenv("GEMINI_API_KEY")
    if not key:
        raise Exception("GEMINI_API_KEY not configured on server")
    url = f"https://generativelanguage.googleapis.com/v1beta/models/gemini-2.5-flash-image:generateContent?key={key}"
    parts = []
    refs = [u for u in (image_urls or ([image_url] if image_url else [])) if u]
    for r in refs[:3]:
        try:
            if r.startswith("data:"):
                hdr, b64data = r.split(",", 1)
                mime = hdr.split(";")[0].replace("data:", "")
                parts.append({"inline_data": {"mime_type": mime, "data": b64data}})
            elif r.startswith("http"):
                req = urllib.request.Request(r, headers={"User-Agent": "Percfect/1.0"})
                with urllib.request.urlopen(req, timeout=10) as resp:
                    data = resp.read()
                    ctype = resp.headers.get("Content-Type", "image/jpeg").split(";")[0].strip()
                    parts.append({"inline_data": {"mime_type": ctype, "data": base64.b64encode(data).decode("utf-8")}})
        except Exception as e:
            try:
                app.logger.warning("Gemini ref load error: %s", e)
            except Exception:
                pass
    parts.append({"text": prompt})
    payload = {
        "contents": [{"parts": parts}],
        "generationConfig": {"responseModalities": ["IMAGE"]}
    }
    req = urllib.request.Request(url, data=json.dumps(payload).encode("utf-8"), headers={"Content-Type": "application/json"})
    with urllib.request.urlopen(req, timeout=35) as resp:
        res = json.loads(resp.read())
        cand = res.get("candidates", [{}])[0]
        for p in cand.get("content", {}).get("parts", []):
            if "inlineData" in p:
                mime = p["inlineData"].get("mimeType", "image/png")
                b64 = p["inlineData"]["data"]
                return {"data": [{"url": f"data:{mime};base64,{b64}", "b64_json": b64}], "provider": "gemini"}
    raise Exception("Gemini returned no image.")


def generate_image_xai(
    prompt: str,
    image_url: str = None,
    n: int = 1,
    aspect_ratio: str = None,
    image_urls: list = None,
    api_key: str = None,
    force_aspect: bool = False,
    exact_prompt: bool = False,
    provider: str = None,
) -> dict:
    """Generate or edit via Grok Imagine (fast path first, fail fast), with Gemini fallback."""
    if provider == "gemini":
        return generate_image_gemini(prompt, image_url=image_url, image_urls=image_urls, aspect_ratio=aspect_ratio)
    if provider == "fal":
        fal_urls = generate_image_fal(prompt, num_images=1)
        if fal_urls:
            return {"data": [{"url": fal_urls[0]}], "provider": "fal"}

    from xai_keys import get_api_key, image_model_ids
    try:
        key = (api_key or get_api_key() or "").strip()
    except Exception:
        key = ""
    if not key:
        return generate_image_gemini(prompt, image_url=image_url, image_urls=image_urls, aspect_ratio=aspect_ratio)
    headers = {
        "Authorization": f"Bearer {key}",
        "Content-Type": "application/json",
    }
    # Size chip → xAI `aspect_ratio` JSON field (never stuffed into the prompt).
    # Characters: force_aspect=True + 1:1. Photos: send the chip, including with refs.
    ar_raw = (aspect_ratio if aspect_ratio is not None else "auto")
    ar_raw = str(ar_raw).strip().lower() or "auto"
    _ar_map = {
        "auto": "auto", "default": "auto", "none": "auto",
        "1:1": "1:1", "square": "1:1",
        "9:16": "9:16", "portrait": "9:16",
        "16:9": "16:9", "landscape": "16:9",
        "3:4": "3:4", "4:3": "4:3",
        "3:2": "3:2", "2:3": "2:3",
    }
    ar_norm = _ar_map.get(ar_raw) or (ar_raw if ":" in ar_raw else "auto")
    use_auto = ar_norm == "auto"
    if force_aspect and use_auto:
        ar_norm = "1:1"
        use_auto = False
    urls = []
    if image_urls:
        urls = [u for u in image_urls if u][:MAX_REFERENCE_PHOTOS]
    elif image_url:
        urls = [image_url]

    models = image_model_ids()
    last_err = None
    n = max(1, int(n or 1))

    def _with_aspect(payload: dict) -> dict:
        """xAI `aspect_ratio`: top-level JSON field, quoted string ("16:9", "auto").
        Per xAI's OpenAPI spec it applies to /images/generations and to MULTI-image
        edits (`images` array). A single-image edit (`image` / `image_url`) must NOT
        set it: the output shape is auto-detected from that photo (no warping).
        Never prompt text. Characters lock 1:1 via force_aspect."""
        payload.pop("aspect_ratio", None)
        if ("image" in payload or "image_url" in payload) and not force_aspect:
            return payload
        payload["aspect_ratio"] = "auto" if use_auto else ar_norm
        return payload

    def _is_model_unavailable(status: int, body: str) -> bool:
        b = (body or "").lower()
        if status == 404:
            return True
        if status not in (400, 403, 422):
            return False
        return any(
            k in b
            for k in (
                "model",
                "not found",
                "does not exist",
                "unknown model",
                "not available",
                "not supported",
                "access denied",
                "permission",
                "unauthorized",
            )
        )

    def _is_content_block(body: str) -> bool:
        b = (body or "").lower()
        return any(
            k in b
            for k in (
                "moderat",
                "safety",
                "policy",
                "nsfw",
                "rejected",
                "violat",
                "blocked",
                "content filter",
                "not allowed",
            )
        )

    for mi, model in enumerate(models):
        # Build one or more payload shapes. Image-edits: object form first, then
        # image_url field (some keys/models only accept one shape).
        attempts = []  # list of (shape_label, payload)
        if urls:
            endpoint = f"{XAI_BASE_URL}/images/edits"
            if len(urls) == 1:
                attempts.append(("single:image-obj", _with_aspect({
                    "model": model,
                    "prompt": prompt,
                    "image": {"url": urls[0], "type": "image_url"},
                })))
                attempts.append(("single:image_url", _with_aspect({
                    "model": model,
                    "prompt": prompt,
                    "image_url": urls[0],
                })))
            else:
                # Official REST API (docs.x.ai …/inference/images): multi-ref uses
                # field "images" (array, max 3), each item {url} or {file_id}.
                # Mutually exclusive with singular "image". Documented shape FIRST.
                attempts.append(("multi:images-url (documented)", _with_aspect({
                    "model": model,
                    "prompt": prompt,
                    "images": [{"url": u} for u in urls],
                })))
                # Same array field; each item also accepts image_url key (compat).
                attempts.append(("multi:images-image_url-key (compat)", _with_aspect({
                    "model": model,
                    "prompt": prompt,
                    "images": [{"image_url": u} for u in urls],
                })))
                # Pre-fix legacy: typed objects (single-edit curl style with type).
                attempts.append(("multi:images-url-typed (legacy)", _with_aspect({
                    "model": model,
                    "prompt": prompt,
                    "images": [{"url": u, "type": "image_url"} for u in urls],
                })))
                # Last resort: first ref only. Remap/strip <IMAGE_N> so no tag
                # references a missing image (same densify+remap as Photos).
                _, _p1 = _align_photo_prompt_and_refs(prompt or "", [urls[0]])
                attempts.append(("multi->single-ref fallback", _with_aspect({
                    "model": model,
                    "prompt": _p1,
                    "image": {"url": urls[0], "type": "image_url"},
                })))
        else:
            endpoint = f"{XAI_BASE_URL}/images/generations"
            attempts.append(("text-only", _with_aspect({
                "model": model,
                "prompt": prompt,
                "n": n,
            })))

        # GO-1 fail-fast: happy path ~5–15s. Never stack 70s+70s on shapes/models.
        # Text-only: 35s. Refs/edits: 45s. Multi-n: 55s. One timeout = fail (no 2nd wait).
        if n > 1 and not urls:
            timeout = 55
        elif urls:
            timeout = 45 if mi == 0 else 30
        else:
            timeout = 35 if mi == 0 else 25

        status_code = None
        body = ""
        timed_out = False
        for shape_label, payload in attempts:
            resp = None
            try:
                resp = requests.post(
                    endpoint, json=payload, headers=headers, timeout=timeout
                )
            except requests.Timeout:
                last_err = f"xAI image timeout model={model}"
                # FAIL FAST — do not try another payload shape for another full timeout
                # (that was stacking waits past 1 minute on a single photo).
                raise Exception(last_err)
            except requests.RequestException as e:
                last_err = f"xAI image network error model={model}: {e}"
                resp = None
                continue

            if resp is None:
                continue
            if resp.ok:
                try:
                    app.logger.info(
                        "xAI image payload shape succeeded: %s (model=%s, refs=%d, aspect_ratio_sent=%s)",
                        shape_label, model, len(urls), payload.get("aspect_ratio", "OMITTED"),
                    )
                except Exception:
                    pass
                return resp.json()

            status_code = resp.status_code
            body = resp.text or ""
            last_err = f"xAI image error {status_code} model={model}: {body}"

            # Content filter — fail immediately (retrying shape wastes a full gen)
            if _is_content_block(body):
                raise Exception(last_err)

            # Try next payload shape on 400/422 only (fast errors); otherwise stop
            if status_code not in (400, 422):
                break

        if timed_out and status_code is None:
            raise Exception(last_err or "xAI image timeout")

        if last_err and status_code is None:
            # network errors — only try next model if we still have one
            continue

        # multi-n not supported → stop model ladder, let batch handler parallel-fill
        if not urls and n > 1 and status_code in (400, 422):
            if _is_model_unavailable(status_code or 0, body):
                continue
            raise Exception(last_err)

        # Only fall through to next model when this key can't use *this* model id
        if _is_model_unavailable(status_code or 0, body):
            continue
        # Fallback to Gemini on 402 credits exhausted or moderation blocks
        if (status_code == 402 or "credit" in body.lower() or "limit" in body.lower() or _is_content_block(body)):
            try:
                app.logger.info("xAI error (%s); falling back to Gemini image generation", status_code or body[:60])
                return generate_image_gemini(prompt, image_url=image_url, image_urls=image_urls, aspect_ratio=aspect_ratio)
            except Exception as e:
                app.logger.warning("Gemini fallback failed: %s", e)
        # Real API error (bad request, rate limit after, etc.) — don't stack slow retries
        raise Exception(last_err)

    try:
        return generate_image_gemini(prompt, image_url=image_url, image_urls=image_urls, aspect_ratio=aspect_ratio)
    except Exception:
        raise Exception(last_err or "Image generation failed.")


def generate_image_fal(prompt: str, num_images: int = 10) -> list:
    """Generate images via fal.ai FLUX Schnell. Returns list of image URLs."""
    if not FAL_KEY:
        raise Exception("FAL_KEY not configured on server")
    num_images = max(1, min(10, int(num_images)))
    headers = {"Authorization": f"Key {FAL_KEY}", "Content-Type": "application/json"}
    payload = {
        "prompt": prompt,
        "num_images": num_images,
        "image_size": "square",
        "num_inference_steps": 4,
        "enable_safety_checker": False,
        "output_format": "jpeg",
    }

    resp = requests.post(f"https://queue.fal.run/{FAL_MODEL}", json=payload, headers=headers, timeout=30)
    if not resp.ok:
        raise Exception(f"fal submit error {resp.status_code}: {resp.text}")

    job = resp.json()
    if job.get("status") == "COMPLETED" or job.get("images"):
        images = job.get("images") or (job.get("response") or {}).get("images") or []
        return [img["url"] for img in images if img.get("url")]

    status_url = job.get("status_url")
    result_url = job.get("response_url")
    if not status_url or not result_url:
        raise Exception("fal queue did not return status/response URLs")

    import time
    for _ in range(90):
        time.sleep(2)
        st = requests.get(status_url, headers=headers, timeout=30)
        if not st.ok:
            continue
        status = st.json().get("status")
        if status == "COMPLETED":
            result = requests.get(result_url, headers=headers, timeout=60)
            if not result.ok:
                raise Exception(f"fal result error {result.status_code}: {result.text}")
            data = result.json()
            images = data.get("images") or (data.get("response") or {}).get("images") or []
            return [img["url"] for img in images if img.get("url")]
        if status in ("FAILED", "CANCELLED"):
            raise Exception(f"fal generation {status.lower()}")
    raise Exception("fal generation timed out")


class XaiVideoPending(Exception):
    """A video job timed out on our side but is (probably) still rendering on xAI.

    Carries the xAI job id + API key so the job can be recorded as `video_pending`
    in `generations` and reclaimed later by `_reclaim_pending_videos` — instead of
    the finished video being lost on xAI's side forever."""

    def __init__(self, job_id: str, key: str, message: str):
        super().__init__(message)
        self.job_id = job_id
        self.key = key


# Inline studio workers set this so xAI poll can write live progress onto the job.
try:
    from contextvars import ContextVar
    _video_job_progress_cb: "ContextVar" = ContextVar("video_job_progress_cb", default=None)
except Exception:  # pragma: no cover
    _video_job_progress_cb = None  # type: ignore


def _extract_video_url(result: dict) -> str:
    """xAI video responses have shipped 3 shapes — check them all."""
    return (
        (result.get("video") or {}).get("url")
        or result.get("url")
        or (result.get("data") or [{}])[0].get("url")
        or ""
    )


def _record_pending_video(user_id: int, prompt: str, job_id: str, key: str, cost: int = 0) -> None:
    """Save a timed-out-but-still-rendering xAI video job so the Library reclaim
    sweep can finish it later. Row is type=video_pending; output_url packs the
    xAI job id, key tail (to re-poll with the same key), and unpaid cost."""
    tail = (key or "")[-8:]
    supabase.table("generations").insert({
        "user_id": user_id,
        "type": "video_pending",
        "prompt": prompt or "",
        "output_url": f"xai-job://{job_id}#tail={tail}&cost={int(cost or 0)}",
        "created_at": datetime.datetime.utcnow().isoformat(),
    }).execute()


def _reclaim_pending_videos(user_id: int) -> int:
    """One-shot reconcile of this user's `video_pending` rows against xAI.

    For each pending row: re-poll the xAI job once with the same key; if the video
    finished, persist it to Supabase storage and flip the row to a real `video`
    (best-effort charging the recorded cost); if xAI reports failure, mark the row
    failed. Still-rendering rows are left alone. Returns how many were recovered.
    Called from the Library endpoints — cheap (one GET per pending row) and safe
    (every failure path just leaves the row for the next sweep)."""
    from xai_keys import load_xai_keys

    recovered = 0
    try:
        res = (
            supabase.table("generations")
            .select("id,prompt,output_url")
            .eq("user_id", user_id)
            .eq("type", "video_pending")
            .limit(20)
            .execute()
        )
        rows = res.data or []
    except Exception:
        return 0
    if not rows:
        return 0

    keys = load_xai_keys()
    for row in rows:
        try:
            ref = row.get("output_url") or ""
            if not ref.startswith("xai-job://"):
                continue
            body, _, frag = ref[len("xai-job://"):].partition("#")
            job_id = body
            params = dict(p.split("=", 1) for p in frag.split("&") if "=" in p)
            tail = params.get("tail") or ""
            cost = int(params.get("cost") or 0)
            key = next((k for k in keys if k.endswith(tail)), None) if tail else None
            if not job_id or not key:
                continue
            poll = requests.get(
                f"{XAI_BASE_URL}/videos/{job_id}",
                headers={"Authorization": f"Bearer {key}"},
                timeout=12,
            )
            if not poll.ok:
                continue
            result = poll.json() if poll.content else {}
            status = (result.get("status") or result.get("state") or "").lower()
            if status in ("failed", "cancelled", "canceled", "error"):
                supabase.table("generations").update(
                    {"type": "video_failed"}
                ).eq("id", row["id"]).execute()
                continue
            url = _extract_video_url(result)
            if status in ("done", "succeeded", "completed", "complete") and url:
                url = _persist_video(url)
                supabase.table("generations").update(
                    {"type": "video", "output_url": url}
                ).eq("id", row["id"]).execute()
                recovered += 1
                if cost > 0:
                    # Charge now — generation was never billed when it timed out.
                    # Best-effort: the video is delivered either way.
                    try:
                        ures = supabase.table("users").select(
                            "picture_credits,video_credits,videos_today"
                        ).eq("id", user_id).single().execute()
                        udata = ures.data or {}
                        _apply_spend(user_id, udata, cost, {
                            "videos_today": int(udata.get("videos_today") or 0) + 1,
                        })
                    except Exception:
                        app.logger.warning("reclaim: charge %s failed for user %s", cost, user_id)
            # any other status: still rendering — next sweep gets it
        except Exception as e:
            app.logger.warning("reclaim pending video row %s failed: %s", row.get("id"), e)
    return recovered


def _xai_poll_error_text(poll) -> str:
    """Best-effort extract of xAI poll error body for the user-facing message."""
    body = (getattr(poll, "text", None) or "").strip()
    try:
        data = poll.json() if getattr(poll, "content", None) else {}
    except Exception:
        data = {}
    if isinstance(data, dict):
        err_raw = (
            data.get("error")
            or data.get("message")
            or data.get("detail")
            or data.get("code")
        )
        if isinstance(err_raw, dict):
            err_txt = str(
                err_raw.get("message")
                or err_raw.get("error")
                or err_raw.get("code")
                or err_raw
            ).strip()
        else:
            err_txt = str(err_raw or "").strip()
        if err_txt:
            return err_txt
    return body[:400] if body else f"HTTP {getattr(poll, 'status_code', '?')}"


def _poll_xai_video_job(
    job_id: str,
    headers: dict,
    *,
    max_wait_sec: float = 480.0,
    label: str = "video",
    on_progress=None,
) -> dict:
    """Adaptive poll for xAI video jobs (GO-3).

    Fail FAST on terminal poll errors (HTTP 4xx/5xx with body, moderation,
    failed status) — never burn 8 minutes repeating a dead poll. That was
    Nick waiting ~2–8 min per try with no real reason on screen.

    Progress: when xAI returns progress 0–100, optional on_progress(pct, status)
    so the studio job can surface a live bar (not a fake timer).
    """
    import time

    t0 = time.time()
    last_err = ""
    first = True
    hard_fail_streak = 0
    last_progress = -1
    # Immediate first poll, then adaptive delay (never fixed 5s forever)
    while True:
        elapsed = time.time() - t0
        if elapsed >= max_wait_sec:
            break
        if not first:
            if elapsed < 20:
                delay = 1.0
            elif elapsed < 90:
                delay = 2.0
            else:
                delay = 3.0
            delay = min(delay, max(0.2, max_wait_sec - elapsed))
            time.sleep(delay)
        first = False
        try:
            # GET only needs auth — avoid Content-Type on poll (submit headers reused)
            poll_headers = {
                "Authorization": headers.get("Authorization") or headers.get("authorization") or "",
                "Accept": "application/json",
            }
            poll = requests.get(
                f"{XAI_BASE_URL}/videos/{job_id}",
                headers=poll_headers,
                timeout=12,
            )
        except requests.RequestException as e:
            last_err = f"poll network: {e}"
            hard_fail_streak = 0
            continue

        # 202 Accepted / 200 OK both carry status JSON — treat as success body
        if poll.status_code in (200, 202) or (poll.ok and poll.content):
            hard_fail_streak = 0
            result = poll.json() if poll.content else {}
            status = (result.get("status") or result.get("state") or "").lower()
            err_raw = result.get("error") or result.get("message") or result.get("detail")
            if isinstance(err_raw, dict):
                err_txt = str(err_raw.get("message") or err_raw.get("code") or err_raw)
            else:
                err_txt = str(err_raw or "").strip()

            # Live progress from xAI (0–100) — never invent from elapsed time
            try:
                prog = result.get("progress")
                if prog is not None:
                    p = float(prog)
                    if 0 < p <= 1:
                        p = p * 100.0
                    p = int(max(0, min(100, round(p))))
                    if p != last_progress and callable(on_progress):
                        last_progress = p
                        try:
                            on_progress(p, status or "pending")
                        except Exception:
                            pass
            except Exception:
                pass

            if status in ("done", "succeeded", "completed", "complete"):
                try:
                    app.logger.info(
                        "xAI %s done in %.1fs job=%s",
                        label, time.time() - t0, str(job_id)[:16],
                    )
                except Exception:
                    pass
                if callable(on_progress):
                    try:
                        on_progress(100, "done")
                    except Exception:
                        pass
                return result
            if status in ("failed", "cancelled", "canceled", "error"):
                raise Exception(f"{label} generation {status}: {err_txt or result}")
            if err_txt and status in ("", "none") and "pending" not in err_txt.lower():
                raise Exception(f"{label} generation failed: {err_txt}")
            if err_txt and any(
                k in err_txt.lower()
                for k in (
                    "moderation",
                    "moderated",
                    "rejected",
                    "safety",
                    "policy",
                    "blocked",
                    "disallowed",
                    "content",
                )
            ):
                # STOP immediately — show the reason; do not keep polling
                raise Exception(f"{label} generation failed: {err_txt}")
            # pending / processing / queued — keep waiting
            continue

        # Non-OK poll: extract body and fail fast (this was "poll HTTP 400" for 480s)
        err_body = _xai_poll_error_text(poll)
        last_err = f"poll HTTP {poll.status_code}: {err_body}"
        sc = int(poll.status_code or 0)
        low = (err_body or "").lower()
        terminal = sc in (400, 401, 403, 404, 422) or any(
            k in low
            for k in (
                "moderat",
                "rejected",
                "safety",
                "policy",
                "blocked",
                "disallowed",
                "not found",
                "invalid",
                "unauthorized",
                "forbidden",
                "content",
            )
        )
        if terminal:
            raise Exception(f"{label} generation failed: {err_body}")
        # Transient 5xx / odd codes — a few retries then fail with the body
        hard_fail_streak += 1
        if hard_fail_streak >= 3:
            raise Exception(f"{label} generation failed: {err_body}")
        continue

    # The xAI job is still rendering — it will very likely finish AFTER we stop
    # waiting. Raise a typed error carrying the job id + key so the worker can
    # record it and the Library reclaim sweep can pick the video up later,
    # instead of the finished video silently dying on xAI's side.
    key = (headers.get("Authorization") or "").replace("Bearer", "").strip()
    raise XaiVideoPending(
        job_id=str(job_id),
        key=key,
        message=(
            f"{label} generation timed out after {int(max_wait_sec)}s."
            + (f" ({last_err})" if last_err else "")
        ),
    )


def generate_video_xai(
    prompt: str,
    image_url: str = None,
    duration: int = 6,
    api_key: str = None,
    reference_images: list = None,
    resolution: str = "480p",
    aspect_ratio: str = "",
) -> dict:
    """Text / image-to-video / reference-to-video. GO-3 adaptive poll. Media keys only.

    Modes (xAI — never fake multi-ref):
      • 0 images → text-to-video
      • 1 image  → image-to-video (start frame via ``image``)
      • 2–4 images → reference-to-video (``reference_images`` + <IMAGE_N> in prompt)
        Cannot combine ``image`` + ``reference_images`` (xAI 400).
    """
    from xai_keys import get_api_key, video_model_ids

    key = (api_key or get_api_key() or "").strip()
    if not key:
        raise Exception("No xAI API key available for video generation.")
    headers = {
        "Authorization": f"Bearer {key}",
        "Content-Type": "application/json",
    }

    # Dense list of public HTTPS URLs for refs
    ref_urls: list = []
    for u in (reference_images or []):
        if not u:
            continue
        try:
            pu = _public_image_url_for_xai(str(u).strip())
        except Exception:
            pu = str(u).strip()
        if pu and pu not in ref_urls:
            ref_urls.append(pu)
        if len(ref_urls) >= 4:
            break

    safe_image = None
    if image_url and len(ref_urls) < 2:
        # Single start-frame path only when NOT doing multi-ref
        try:
            safe_image = _public_image_url_for_xai(image_url)
        except Exception:
            safe_image = image_url
    elif len(ref_urls) == 1 and not image_url:
        # One ref, no explicit image_url → treat as start-frame animate
        safe_image = ref_urls[0]
        ref_urls = []

    use_reference_to_video = len(ref_urls) >= 2

    # Prefer 1.5 for multi-ref (docs); fall back to default pool
    models = list(video_model_ids())
    if use_reference_to_video:
        preferred = []
        for m in (
            (os.getenv("XAI_VIDEO_MODEL_REF") or "").strip(),
            "grok-imagine-video-1.5",
            "grok-imagine-video",
        ):
            if m and m not in preferred:
                preferred.append(m)
        for m in models:
            if m not in preferred:
                preferred.append(m)
        models = preferred

    last_submit_err = None
    job = None
    mode_label = "reference-to-video" if use_reference_to_video else (
        "image-to-video" if safe_image else "text-to-video"
    )
    for model in models:
        payload = {
            "model": model,
            "prompt": prompt,
            "duration": duration,
            "resolution": resolution if resolution in ("480p", "720p") else "480p",
        }
        if aspect_ratio in ("16:9", "9:16", "1:1") and not safe_image:
            payload["aspect_ratio"] = aspect_ratio
        if use_reference_to_video:
            # Real multi-ref — xAI reference-to-video (no ``image`` field)
            payload["reference_images"] = [{"url": u} for u in ref_urls]
        elif safe_image:
            payload["image"] = {"url": safe_image}
        resp = requests.post(
            f"{XAI_BASE_URL}/videos/generations",
            json=payload,
            headers=headers,
            timeout=25,
        )
        if resp.ok:
            job = resp.json()
            break
        last_submit_err = f"xAI video error {resp.status_code} model={model}: {resp.text}"
        body = (resp.text or "").lower()
        if resp.status_code in (404, 400, 403) and any(
            k in body for k in ("model", "not found", "does not exist", "not available")
        ):
            continue
        # Multi-ref 400 on one model — try next model before giving up
        if use_reference_to_video and resp.status_code in (400, 422) and len(models) > 1:
            continue
        break

    if job is None:
        try:
            app.logger.error(
                "xAI video submit failed mode=%s key_tail=%s refs=%d image=%s err=%s",
                mode_label,
                (key or "")[-8:],
                len(ref_urls),
                (safe_image or "")[:120],
                (last_submit_err or "")[:600],
            )
        except Exception:
            pass
        raise Exception(last_submit_err or "xAI video generation failed (no model worked).")

    job_id = job.get("request_id") or job.get("id")
    if not job_id:
        return job

    try:
        app.logger.info(
            "xAI video submitted mode=%s job=%s key_tail=%s duration=%s refs=%d image=%s",
            mode_label,
            str(job_id)[:24],
            (key or "")[-8:],
            duration,
            len(ref_urls) if use_reference_to_video else 0,
            (safe_image or "")[:100],
        )
    except Exception:
        pass
    progress_cb = None
    try:
        if _video_job_progress_cb is not None:
            progress_cb = _video_job_progress_cb.get()
    except Exception:
        progress_cb = None
    return _poll_xai_video_job(
        job_id,
        headers,
        max_wait_sec=480.0,
        label="video",
        on_progress=progress_cb,
    )


# Each extend pass adds a fixed 6-second block (xAI allows 2–10s per extension;
# input clip must be 2–15s). 1 video credit = 1 second, so a pass costs 6 credits.
EXTEND_SECONDS = 6


def extend_video_xai(
    prompt: str,
    video_url: str,
    duration: int = EXTEND_SECONDS,
    api_key: str = None,
) -> dict:
    """Continue an existing video from its last frame via xAI's native extend.

    Schema confirmed against POST /videos/extensions:
        {"model": "grok-imagine-video", "prompt": ..., "video": {"url": ...}, "duration": N}
    GO-3 adaptive poll. Media keys only.
    """
    from xai_keys import get_api_key, video_model_ids

    key = (api_key or get_api_key() or "").strip()
    if not key:
        raise Exception("No xAI API key available for video extend.")
    headers = {
        "Authorization": f"Bearer {key}",
        "Content-Type": "application/json",
    }
    last_err = None
    job = None
    for model in video_model_ids():
        payload = {
            "model": model,
            "prompt": prompt,
            "video": {"url": video_url},
            "duration": duration,
        }
        resp = requests.post(
            f"{XAI_BASE_URL}/videos/extensions",
            json=payload,
            headers=headers,
            timeout=25,
        )
        if resp.ok:
            job = resp.json()
            break
        last_err = f"xAI extend error {resp.status_code} model={model}: {resp.text}"
        body = (resp.text or "").lower()
        if resp.status_code in (404, 400, 403) and any(
            k in body for k in ("model", "not found", "does not exist", "not available")
        ):
            continue
        break
    if job is None:
        raise Exception(last_err or "xAI extend failed (no model worked).")

    job_id = job.get("request_id") or job.get("id")
    if not job_id:
        return job  # already-complete synchronous response

    progress_cb = None
    try:
        if _video_job_progress_cb is not None:
            progress_cb = _video_job_progress_cb.get()
    except Exception:
        progress_cb = None
    return _poll_xai_video_job(
        job_id,
        headers,
        max_wait_sec=300.0,
        label="extend",
        on_progress=progress_cb,
    )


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
                .select("picture_credits,video_credits,tickets")
                .eq("id", current_user.id)
                .limit(1)
                .execute()
            )
            data = (row.data or [None])[0] or {}
            credits = int(data.get("picture_credits") or 0) + int(data.get("video_credits") or 0)
            tickets = int(data.get("tickets") or 0)
        except Exception:
            try:
                u = _studio_user_credits() or {}
                credits = int(u.get("picture_credits") or 0) + int(u.get("video_credits") or 0)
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


@app.route("/")
def index():
    """Homepage = new Percfect World diner hub (from site layouts). Old hub at /homebase-legacy."""
    return Response(_layout_page_html("home"), mimetype="text/html")


@app.route("/build")
def build_hub_page():
    """Build hub: Cards, Comics, Character."""
    return Response(_layout_page_html("build-hub"), mimetype="text/html")


@app.route("/studios/build")
def studios_build_redirect():
    return redirect("/build")


@app.route("/create")
@app.route("/studios/create")
def create_hub_page():
    """Create hub: Pictures · Productions · Videos."""
    return Response(_layout_page_html("create"), mimetype="text/html")


@app.route("/play")
@app.route("/studios/play")
def play_hub_page():
    """Play hub: Arena (live) · 3-D (under construction)."""
    return Response(_layout_page_html("play"), mimetype="text/html")


@app.route("/cards")
@app.route("/studios/cards")
def cards_hub_page():
    """Cards hub: Card Studio · Battle Cards · Card Shop."""
    return Response(_layout_page_html("cards"), mimetype="text/html")


@app.route("/re-up")
@app.route("/reup")
@app.route("/studios/re-up")
def reup_hub_page():
    """Re-Up hub: credits, library, profile, password, billing, API keys, support."""
    return render_template("reup.html")


@app.route("/credits")
@login_required
def credits_page():
    """Credits purchase UI (was Re-Up /buy-credits)."""
    return buy_credits()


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
                "picture_credits,video_credits,tickets"
            ).eq("id", current_user.id).single().execute()
            user_data = res.data
            bal = _user_credits(user_data)
            tickets = int((user_data or {}).get("tickets") or 0)
        except Exception:
            try:
                res = supabase.table("users").select(
                    "picture_credits,video_credits"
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


# ── Grok Build bridge (admin) ─────────────────────────────
def _require_admin_or_bridge():
    """Admin session OR GROK_BUILD_BRIDGE_TOKEN for local worker."""
    if current_user.is_authenticated and getattr(current_user, "is_admin", False):
        return True
    try:
        from build_bridge import bridge_token_ok
        if bridge_token_ok(request.headers.get("Authorization") or request.headers.get("X-Bridge-Token") or ""):
            return True
    except Exception:
        pass
    return False


@app.route("/studios/admin/build-tasks", methods=["GET", "POST"])
@app.route("/percfectstudios/admin/build-tasks", methods=["GET", "POST"])
def admin_build_tasks():
    """Level 1+3 bridge: queue architect prompts for Grok Build worker."""
    if not _require_admin_or_bridge():
        if request.method == "GET" and not current_user.is_authenticated:
            return jsonify({"error": "Log in as admin or pass GROK_BUILD_BRIDGE_TOKEN."}), 401
        return jsonify({"error": "Admin only."}), 403

    import build_bridge as bb

    if request.method == "GET":
        status = (request.args.get("status") or "").strip() or None
        try:
            limit = int(request.args.get("limit") or 30)
        except ValueError:
            limit = 30
        tasks = bb.list_tasks(limit=limit, status=status)
        return jsonify({"tasks": tasks, "count": len(tasks)})

    body = request.get_json(silent=True) or {}
    raw = (body.get("prompt") or body.get("text") or body.get("message") or "").strip()
    if not raw:
        return jsonify({"error": "prompt required"}), 400
    title = (body.get("title") or "").strip()
    auto = body.get("auto_approve")
    if auto is None:
        auto = True
    prompt = bb.format_grok_build_prompt(raw, source=body.get("source") or "Admin Architect")
    try:
        uid = current_user.id if current_user.is_authenticated else None
        task = bb.create_task(prompt, title=title, created_by=uid, auto_approve=bool(auto))
    except ValueError as e:
        return jsonify({"error": str(e)}), 400
    except Exception as e:
        app.logger.exception("build task create failed: %s", e)
        return jsonify({"error": "Could not queue task."}), 500
    return jsonify({"ok": True, "task": task})


@app.route("/studios/admin/build-tasks/claim", methods=["POST"])
@app.route("/percfectstudios/admin/build-tasks/claim", methods=["POST"])
def admin_build_tasks_claim():
    """Worker claims next approved/pending task."""
    if not _require_admin_or_bridge():
        return jsonify({"error": "Admin or bridge token required."}), 403
    import build_bridge as bb
    task = bb.claim_next()
    if not task:
        return jsonify({"ok": True, "task": None, "message": "No pending tasks."})
    return jsonify({"ok": True, "task": task})


@app.route("/studios/admin/build-tasks/<task_id>/complete", methods=["POST"])
@app.route("/percfectstudios/admin/build-tasks/<task_id>/complete", methods=["POST"])
def admin_build_tasks_complete(task_id):
    if not _require_admin_or_bridge():
        return jsonify({"error": "Admin or bridge token required."}), 403
    import build_bridge as bb
    body = request.get_json(silent=True) or {}
    status = (body.get("status") or "done").strip().lower()
    result = (body.get("result") or body.get("summary") or "").strip()
    task = bb.complete_task(task_id, status=status, result=result)
    if not task:
        return jsonify({"error": "Task not found."}), 404
    return jsonify({"ok": True, "task": task})


@app.route("/percfectprotect")
def percfect_protect():
    return render_template("percfectprotect.html")


@app.route("/dashboard")
@login_required
def dashboard():
    """Homebase is the hub. Old /dashboard was a second copy — send people home."""
    return redirect("/")


# ── Kodi page ─────────────────────────────────────────────
@app.route("/kodi-setup")
@app.route("/kodi-page")
def kodi():
    """Kodi install guide — /kodi-setup; /kodi serves repo zip."""
    api_key = None
    if current_user.is_authenticated:
        res = supabase.table("users").select("api_key1").eq("id", current_user.id).single().execute()
        api_key = res.data.get("api_key1") if res.data else None
    return render_template("kodi.html", api_key=api_key)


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


# ── Kodi / external API ───────────────────────────────────
@app.route("/api/generate/image", methods=["POST"])
@require_api_key
def api_generate_image():
    body = request.get_json(silent=True) or {}
    prompt = body.get("prompt", "").strip()
    num_images = int(body.get("num_images", 10))
    if not prompt:
        return jsonify({"error": "prompt is required"}), 400
    user = g.api_user
    payload = {"prompt": prompt, "num_images": num_images}
    return jsonify(async_payload(enqueue(studio_jobs, user["id"], "api_image", payload)))


@app.route("/api/generate/video", methods=["POST"])
@require_api_key
def api_generate_video():
    user = g.api_user
    bal = _user_credits(user)
    body = request.get_json(silent=True) or {}
    prompt = body.get("prompt", "").strip()
    image_url = body.get("image_url", "").strip() or None
    duration = int(body.get("duration", 6))
    duration = max(5, min(15, duration))
    cost = video_cost(duration)
    if not prompt:
        return jsonify({"error": "prompt is required"}), 400
    if bal < cost:
        return jsonify({"error": f"Not enough credits. Need {cost}, have {bal}."}), 402

    payload = {"prompt": prompt, "image_url": image_url, "duration": duration, "cost": cost}
    return jsonify(async_payload(enqueue(studio_jobs, user["id"], "api_video", payload)))


@app.route("/api/generation-job/<job_id>", methods=["GET"])
def api_generation_job(job_id: str):
    """Poll async job: logged-in browser session OR external X-API-Key (Kodi / API clients).

    Previously this route was API-key-only. The studio JS fell back here after a 404 on
    the session poll path and users saw \"API key required\" on normal character generate.
    """
    user_id = None
    if current_user.is_authenticated:
        user_id = current_user.id
    else:
        key = request.headers.get("X-API-Key") or (request.get_json(silent=True) or {}).get("api_key")
        if not key:
            # Also accept ?api_key= for simple clients
            key = (request.args.get("api_key") or "").strip() or None
        if key:
            res = (
                supabase.table("users")
                .select("*")
                .or_(f"api_key1.eq.{key},api_key2.eq.{key}")
                .limit(1)
                .execute()
            )
            row = (res.data or [None])[0]
            if not row:
                return jsonify({"error": "Invalid API key"}), 401
            user_id = row["id"]
    if user_id is None:
        # Prefer login wording for browsers; API clients still understand this
        if request.headers.get("X-API-Key"):
            return jsonify({"error": "Invalid API key"}), 401
        return jsonify({"error": "Log in to continue."}), 401

    data = studio_jobs.status(job_id, user_id)
    # Same as session poll: failed jobs have error text but are not "not found"
    if data.get("error") and str(data.get("status") or "").lower() not in (
        "failed",
        "error",
        "done",
        "completed",
        "success",
        "processing",
        "pending",
        "queued",
        "running",
    ):
        return jsonify(data), 404
    return jsonify(data)


@app.route("/api/gallery", methods=["GET"])
@require_api_key
def api_gallery():
    user = g.api_user
    res = supabase.table("generations")\
        .select("*").eq("user_id", user["id"])\
        .order("created_at", desc=True).limit(50).execute()
    return jsonify(res.data)


# ── Kodi activation flow ─────────────────────────────────

@app.route("/kodi-activate")
def kodi_activate_page():
    device_code = request.args.get("device", "")
    return render_template("kodi_activate.html", device_code=device_code)


@app.route("/api/kodi/activate", methods=["POST"])
def kodi_activate_api():
    import random, string
    data = request.get_json() or {}
    action = data.get("action")
    device_code = data.get("device_code", "")

    if action == "signup":
        user, err = _do_register(
            data.get("username", "").strip(),
            data.get("password", ""),
            data.get("birthday", ""),
            ip=_get_client_ip(),
            email=data.get("email", "").strip().lower(),
        )
        if err:
            return jsonify({"error": err}), 400
    elif action == "login":
        user, err = _do_login(
            data.get("username", "").strip(),
            data.get("password", ""),
        )
        if err:
            return jsonify({"error": err}), 401
    else:
        return jsonify({"error": "Invalid action"}), 400

    try:
        # Generate 6-digit PIN
        pin = ''.join(random.choices(string.digits, k=6))
        expires = (datetime.datetime.now(datetime.timezone.utc)
                   + datetime.timedelta(minutes=10)).isoformat()

        # Store or update kodi session
        dc = device_code or str(uuid.uuid4())
        existing = supabase.table("kodi_sessions").select("id").eq("device_code", dc).execute()
        if existing.data:
            supabase.table("kodi_sessions").update({
                "user_id": user.id, "pin": pin, "activated": True,
                "expires_at": expires,
            }).eq("device_code", dc).execute()
        else:
            supabase.table("kodi_sessions").insert({
                "device_code": dc,
                "user_id": user.id, "pin": pin, "activated": True,
                "expires_at": expires,
            }).execute()

        # Get current credits
        res = supabase.table("users").select("picture_credits,video_credits,api_key1") \
            .eq("id", user.id).single().execute()
        credits = res.data or {}

        return jsonify({
            "pin": pin,
            "username": user.username,
            "image_credits": credits.get("picture_credits", 0),
            "video_credits": credits.get("video_credits", 0),
        })
    except Exception as e:
        return jsonify({"error": f"Server error: {str(e)}"}), 500


@app.route("/api/kodi/verify", methods=["POST"])
def kodi_verify():
    """Fire Stick calls this with device_code + PIN to get api_key."""
    data = request.get_json() or {}
    device_code = data.get("device_code", "")
    pin = data.get("pin", "")

    session = supabase.table("kodi_sessions").select("*") \
        .eq("device_code", device_code).eq("pin", pin).execute()
    if not session.data:
        return jsonify({"error": "Invalid code. Try again."}), 401

    row = session.data[0]
    # Check expiry
    expires_str = str(row["expires_at"]).replace('Z', '+00:00')
    expires = datetime.datetime.fromisoformat(expires_str)
    if expires.tzinfo is None:
        expires = expires.replace(tzinfo=datetime.timezone.utc)
    if datetime.datetime.now(datetime.timezone.utc) > expires:
        return jsonify({"error": "Code expired. Please re-scan the QR code."}), 401

    # Mark activated
    supabase.table("kodi_sessions").update({"activated": True}) \
        .eq("id", row["id"]).execute()

    # Return api_key + credits
    user_res = supabase.table("users") \
        .select("api_key1,picture_credits,video_credits,username") \
        .eq("id", row["user_id"]).single().execute()
    u = user_res.data or {}

    return jsonify({
        "api_key": u.get("api_key1"),
        "username": u.get("username"),
        "image_credits": u.get("picture_credits", 0),
        "video_credits": u.get("video_credits", 0),
    })


@app.route("/api/kodi/poll/<device_code>")
def kodi_poll(device_code):
    """Fire Stick polls this while waiting for phone activation."""
    session = supabase.table("kodi_sessions").select("*") \
        .eq("device_code", device_code).execute()
    if not session.data:
        return jsonify({"status": "waiting"})

    row = session.data[0]
    expires_str = str(row["expires_at"]).replace('Z', '+00:00')
    expires = datetime.datetime.fromisoformat(expires_str)
    if expires.tzinfo is None:
        expires = expires.replace(tzinfo=datetime.timezone.utc)
    if datetime.datetime.now(datetime.timezone.utc) > expires:
        return jsonify({"status": "expired"})

    if not row.get("activated"):
        return jsonify({"status": "waiting"})

    user_res = supabase.table("users") \
        .select("api_key1,picture_credits,video_credits,username") \
        .eq("id", row["user_id"]).single().execute()
    u = user_res.data or {}

    return jsonify({
        "status": "activated",
        "api_key": u.get("api_key1"),
        "username": u.get("username"),
        "image_credits": u.get("picture_credits", 0),
        "video_credits": u.get("video_credits", 0),
    })


# In-memory TV prompt relay (device_code -> prompt text)
_tv_prompts = {}


@app.route("/api/tv/prompt", methods=["POST"])
def tv_send_prompt():
    data = request.get_json(silent=True) or {}
    device_code = (data.get("device_code") or "").strip()
    prompt = (data.get("prompt") or "").strip()
    if not device_code or not prompt:
        return jsonify({"error": "device_code and prompt required"}), 400
    _tv_prompts[device_code] = prompt
    return jsonify({"ok": True})


@app.route("/api/tv/prompt/<device_code>")
def tv_get_prompt(device_code):
    prompt = _tv_prompts.pop(device_code, None)
    if prompt:
        return jsonify({"prompt": prompt})
    return jsonify({"prompt": None})


@app.route("/api/kodi/credits")
@require_api_key
def kodi_credits():
    """Fire Stick polls this for live credit balance."""
    u = g.api_user
    return jsonify({
        "image_credits": u.get("picture_credits", 0),
        "video_credits": u.get("video_credits", 0),
        "username": u.get("username"),
    })


def _build_princess_prompt(character, scene, style, extra=""):
    parts = [
        PRINCESS_STYLES.get(style, PRINCESS_STYLES["3d"]),
        PRINCESS_CHARACTERS.get(character, ""),
        PRINCESS_SCENES.get(scene, ""),
        extra.strip(),
        "masterpiece, best quality, sharp focus, beautiful composition",
    ]
    return ", ".join(p for p in parts if p)


def _princess_guest_remaining():
    today = datetime.date.today().isoformat()
    key = f"princess_uses_{today}"
    used = int(session.get(key, 0))
    return max(0, GUEST_PRINCESS_DAILY_LIMIT - used), used


def _increment_princess_guest_usage():
    today = datetime.date.today().isoformat()
    key = f"princess_uses_{today}"
    session[key] = int(session.get(key, 0)) + 1
    session.modified = True


@app.route("/percfectpictures")
def percfect_pictures():
    if not _princess_page_enabled():
        return redirect("/")
    return render_template("percfect_pictures.html")


def _render_princess_generator_page():
    if not _princess_page_enabled():
        return redirect("/")
    user_data = None
    if current_user.is_authenticated:
        reset_daily_if_needed(current_user.id)
        res = supabase.table("users").select("picture_credits,video_credits").eq(
            "id", current_user.id
        ).single().execute()
        user_data = res.data
    return render_template(
        "percfect_pictures2.html",
        user=user_data,
        princess_keys=PRINCESS_KEYS,
        page_path=request.path,
    )


@app.route("/percfectprincess")
@app.route("/percfectpictures2.0")
@app.route("/percfectpictures2")
@app.route("/percfectprincesses")
@app.route("/percper")
@app.route("/percfectper")
def princess_generator_page():
    # Princess + Pictures 2.0 taken down → coming soon (files kept in repo).
    return render_template("coming_soon.html")


# Unlisted subpage only — not linked from nav/homepage (iwat Perchance UI + paywall).
PP_PRIVATE_SLUG = "percfectslutstudios"


@app.route("/percfectstudios/session-info")
@app.route("/api/session-info")
def session_info():
    """Lightweight JSON: login, credits, admin (for static homepage Vanessa)."""
    if not current_user.is_authenticated:
        return jsonify({"logged_in": False, "is_admin": False})
    reset_daily_if_needed(current_user.id)
    is_admin = bool(getattr(current_user, "is_admin", False))
    credits = 0
    try:
        res = supabase.table("users").select("picture_credits,is_admin").eq(
            "id", current_user.id
        ).single().execute()
        row = res.data or {}
        credits = row.get("picture_credits", 0)
        if "is_admin" in row:
            is_admin = bool(row.get("is_admin"))
    except Exception:
        credits = int(getattr(current_user, "picture_credits", 0) or 0)
    return jsonify({
        "logged_in": True,
        "is_admin": is_admin,
        "picture_credits": credits,
    })


@app.route(f"/{PP_PRIVATE_SLUG}", strict_slashes=False)
def perfect_princess_private():
    """Unlisted private page — Perchance engine in iframe + paywall on parent."""
    if not _princess_page_enabled():
        return redirect("/")
    return render_template("percfectslutstudios_host.html")


@app.route("/percfectprincesses/generate", methods=["POST"])
def princess_generate():
    if not _princess_page_enabled():
        return jsonify({"error": "The princess generator has been taken down."}), 503
    if not current_user.is_authenticated:
        remaining, used = _princess_guest_remaining()
        if remaining <= 0:
            return jsonify({
                "error": f"Daily free limit reached ({GUEST_PRINCESS_DAILY_LIMIT}/day). Sign up free for unlimited princesses + studio access.",
                "limit_reached": True,
            }), 429

    character = request.form.get("character", "ariel")
    scene = request.form.get("scene", "castle")
    style = request.form.get("style", "3d")
    extra = request.form.get("prompt", "").strip()
    if character not in PRINCESS_CHARACTERS:
        character = "ariel"
    if scene not in PRINCESS_SCENES:
        scene = "castle"
    if style not in PRINCESS_STYLES:
        style = "3d"

    full_prompt = _build_princess_prompt(character, scene, style, extra)
    user_id = current_user.id if current_user.is_authenticated else 0
    payload = {
        "full_prompt": full_prompt,
        "guest": not current_user.is_authenticated,
    }
    if user_id:
        return jsonify(async_payload(enqueue(studio_jobs, user_id, "princess_image", payload)))
    # Guests: run inline (no user row) — still one handler path
    from studio_task_handlers import dispatch
    try:
        data = dispatch("princess_image", 0, payload)
        return jsonify(data)
    except Exception as e:
        return jsonify({"error": str(e)}), 500


# ── Percfect Characters ───────────────────────────────────
def _load_bytes(url: str) -> bytes:
    if url.startswith("data:"):
        return base64.b64decode(url.split(",", 1)[1])
    r = requests.get(url, timeout=60)
    r.raise_for_status()
    return r.content


def _user_has_purchased(user_id) -> bool:
    """Admins always pass. has_purchased is optional on V2 schemas."""
    try:
        res = supabase.table("users").select("is_admin").eq("id", user_id).single().execute()
        d = res.data or {}
        if bool(d.get("is_admin")):
            return True
    except Exception:
        return False
    try:
        res = supabase.table("users").select("has_purchased").eq("id", user_id).single().execute()
        return bool((res.data or {}).get("has_purchased"))
    except Exception:
        return False


# Embedded in characters.images JSON when DB columns versions/active_version_id
# are missing (migration 20260710_character_versions.sql not applied yet).
VERSIONS_META_FLAG = "__percfect_versions__"


def _parse_versions_field(raw) -> list:
    if raw is None:
        return []
    if isinstance(raw, str):
        try:
            raw = json.loads(raw)
        except Exception:
            return []
    return raw if isinstance(raw, list) else []


def _split_images_field(raw):
    """Unpack shots + optional embedded version pack from characters.images.

    Returns (shot_urls: list[str], versions: list|None, active_version_id: str|None).
    Supports:
      - plain list of URL strings (legacy)
      - list of URLs + trailing meta dict {__percfect_versions__: true, versions, active_version_id}
      - dict {shots|images, versions, active_version_id}
    """
    if raw is None:
        return [], None, None
    if isinstance(raw, dict):
        shots = raw.get("shots") or raw.get("images") or []
        urls = [x for x in shots if isinstance(x, str) and x]
        vers = raw.get("versions")
        active = raw.get("active_version_id") or raw.get("active")
        return urls, (vers if isinstance(vers, list) else None), (str(active) if active else None)
    if not isinstance(raw, list):
        return [], None, None
    if raw and isinstance(raw[-1], dict) and raw[-1].get(VERSIONS_META_FLAG):
        meta = raw[-1]
        urls = [x for x in raw[:-1] if isinstance(x, str) and x]
        vers = meta.get("versions")
        active = meta.get("active_version_id") or meta.get("active")
        return urls, (vers if isinstance(vers, list) else None), (str(active) if active else None)
    return [x for x in raw if isinstance(x, str) and x], None, None


def _pack_images_field(shots, versions=None, active_version_id=None):
    """Store active look shots; when versions provided, append embed meta (no extra columns)."""
    urls = [x for x in (shots or []) if isinstance(x, str) and x]
    if not versions:
        return urls
    # Sanitize version image lists so we never nest meta objects
    clean_vers = []
    for v in versions:
        if not isinstance(v, dict):
            continue
        vimgs = [x for x in (v.get("images") or []) if isinstance(x, str) and x]
        primary = v.get("primary_image_url") or (vimgs[0] if vimgs else "")
        if not primary:
            continue
        clean_vers.append({
            "id": str(v.get("id") or f"v{len(clean_vers)+1}"),
            "label": (v.get("label") or v.get("id") or "Look")[:80],
            "images": vimgs if vimgs else [primary],
            "primary_image_url": primary,
            "spin_video_url": v.get("spin_video_url"),
            "created_at": v.get("created_at"),
        })
    meta = {
        VERSIONS_META_FLAG: True,
        "versions": clean_vers,
        "active_version_id": str(active_version_id or "v1"),
    }
    return urls + [meta]


def _hydrate_character_row(c: dict) -> dict:
    """Normalize a DB character row: plain shot list + versions/active from columns or embed."""
    if not c:
        return {}
    out = dict(c)
    shots, emb_vers, emb_active = _split_images_field(out.get("images"))
    out["images"] = shots
    col_vers = _parse_versions_field(out.get("versions"))
    if not col_vers and emb_vers:
        out["versions"] = emb_vers
    if not out.get("active_version_id") and emb_active:
        out["active_version_id"] = emb_active
    return out


def _character_versions(c: dict) -> list:
    """List of looks: v1 original + outfit versions. Always at least one entry."""
    if not c:
        return []
    c = _hydrate_character_row(c)
    vers = _parse_versions_field(c.get("versions"))
    cleaned = []
    for v in vers:
        if not isinstance(v, dict):
            continue
        vid = str(v.get("id") or "").strip() or f"v{len(cleaned)+1}"
        imgs = [x for x in (v.get("images") or []) if isinstance(x, str) and x]
        primary = v.get("primary_image_url") or (imgs[0] if imgs else "")
        if not primary and imgs:
            primary = imgs[0]
        if not primary:
            continue
        cleaned.append({
            "id": vid,
            "label": (v.get("label") or vid)[:80],
            "images": imgs if imgs else [primary],
            "primary_image_url": primary,
            "spin_video_url": v.get("spin_video_url"),
            "created_at": v.get("created_at"),
        })
    # Seed Original from top-level fields if missing
    if not any(v["id"] == "v1" for v in cleaned):
        primary = c.get("primary_image_url")
        imgs = [x for x in (c.get("images") or []) if isinstance(x, str) and x]
        if primary or imgs:
            cleaned.insert(0, {
                "id": "v1",
                "label": "Original",
                "images": imgs if imgs else ([primary] if primary else []),
                "primary_image_url": primary or (imgs[0] if imgs else None),
                "spin_video_url": c.get("spin_video_url"),
                "created_at": c.get("created_at"),
            })
    if not cleaned and c.get("primary_image_url"):
        cleaned = [{
            "id": "v1",
            "label": "Original",
            "images": [x for x in (c.get("images") or []) if isinstance(x, str) and x] or [c.get("primary_image_url")],
            "primary_image_url": c.get("primary_image_url"),
            "spin_video_url": c.get("spin_video_url"),
        }]
    return cleaned


def _resolve_character_version(c: dict, version_id: str = None) -> dict:
    """Active look for a character (images + primary + spin)."""
    c = _hydrate_character_row(c)
    vers = _character_versions(c)
    if not vers:
        shots = [x for x in (c.get("images") or []) if isinstance(x, str) and x]
        return {
            "id": "v1",
            "label": "Original",
            "images": shots,
            "primary_image_url": c.get("primary_image_url"),
            "spin_video_url": c.get("spin_video_url"),
        }
    want = (version_id or c.get("active_version_id") or "v1")
    want = str(want).strip()
    for v in vers:
        if str(v.get("id")) == want:
            return v
    return vers[0]


def _character_save_payload(shots, versions, active_version_id, primary=None, extra=None):
    """Build character update dicts: prefer real columns, always embed pack in images."""
    vers = list(versions or [])
    active_id = str(active_version_id or "v1")
    active = None
    for v in vers:
        if str(v.get("id")) == active_id:
            active = v
            break
    if active is None and vers:
        active = vers[0]
        active_id = str(active.get("id") or "v1")
    active = active or {}
    shot_list = [x for x in (shots or active.get("images") or []) if isinstance(x, str) and x]
    primary_url = primary or active.get("primary_image_url") or (shot_list[0] if shot_list else None)
    packed = _pack_images_field(shot_list, vers, active_id)
    base = {
        "images": packed,
        "primary_image_url": primary_url,
        "updated_at": datetime.datetime.now(datetime.timezone.utc).isoformat(),
    }
    if extra:
        base.update(extra)
    # Full payload includes columns (may fail if migration not applied)
    with_cols = {
        **base,
        "versions": vers,
        "active_version_id": active_id,
    }
    return with_cols, base


def _update_character_row(char_id, user_id, with_cols: dict, fallback: dict):
    """Update character; fall back when versions columns are missing.

    supabase-py 2.5.x: update().eq() returns SyncFilterRequestBuilder without .select().
    Always update then re-read the row.
    """
    def _do_update(payload: dict):
        supabase.table("characters").update(payload).eq("id", char_id).eq(
            "user_id", user_id
        ).execute()

    try:
        _do_update(with_cols)
    except Exception as e:
        app.logger.warning("character update with versions columns failed: %s", e)
        try:
            _do_update(fallback)
        except Exception as e2:
            app.logger.exception("character update fallback failed: %s", e2)
            return None
    try:
        row = (
            supabase.table("characters")
            .select("*")
            .eq("id", char_id)
            .eq("user_id", user_id)
            .maybe_single()
            .execute()
        )
        saved = row.data if row else None
    except Exception:
        saved = None
    if saved is not None:
        saved = dict(saved)
        if "versions" in with_cols:
            saved["versions"] = with_cols["versions"]
        if "active_version_id" in with_cols:
            saved["active_version_id"] = with_cols["active_version_id"]
    return saved


def _primaries_for_ids(rows: dict, ids: list, version_ids: list = None) -> list:
    """Resolve primary stills for character id list + optional parallel version ids."""
    vids = list(version_ids or [])
    while len(vids) < len(ids):
        vids.append("")
    out = []
    for idx, i in enumerate(ids):
        key = str(i)
        if key not in rows:
            continue
        look = _resolve_character_version(rows[key], vids[idx] or None)
        url = look.get("primary_image_url")
        if url:
            out.append(url)
    return out


def _serialize_character(c: dict) -> dict:
    c = _hydrate_character_row(c)
    mp = c.get("motion_profile") or {}
    if not isinstance(mp, dict) or not mp.get("anchor"):
        mp = _default_motion_profile()
    vers = _character_versions(c)
    active = _resolve_character_version(c, c.get("active_version_id"))
    active_imgs = [x for x in (active.get("images") or []) if isinstance(x, str) and x]
    if not active_imgs:
        active_imgs = [x for x in (c.get("images") or []) if isinstance(x, str) and x]
    raw_prompt = c.get("prompt") or ""
    display_prompt = user_facing_character_prompt(raw_prompt)
    progress = character_card_progress(
        c, gender=c.get("gender") or "", name=c.get("name") or "", char_id=c.get("id"),
    )
    return {
        "id": c.get("id"),
        "name": c.get("name"),
        "gender": c.get("gender"),
        # Active look (backward compatible fields) — always plain URL lists
        "images": active_imgs,
        "primary_image_url": active.get("primary_image_url") or c.get("primary_image_url"),
        "spin_video_url": active.get("spin_video_url") if active.get("spin_video_url") is not None else c.get("spin_video_url"),
        "versions": vers,
        "active_version_id": active.get("id") or "v1",
        "motion_profile": mp,
        # Never leak full engine / xAI templates to roster · profile · library
        "prompt": display_prompt,
        # Card progression (levels 1–4 · abilities unlock)
        "card_level": progress.get("level") or 1,
        "card_xp": progress.get("xp") or 0,
        "card_xp_to_next": progress.get("xp_to_next"),
        "card_abilities": progress.get("abilities") or [],
    }


@app.route("/studios/percfectcharacter")
def percfect_character():
    """Character builder — full studio (base + library 📚 bottom-right). Mock shell at /characters-mock."""
    return percfect_character_legacy()


@app.route("/studios/percfectcharacter-mock")
def percfect_character_mock():
    return render_template(
        "characters_live.html",
        user=_studio_user_credits(),
    )


@app.route("/studios/percfectcharacter-legacy")
def percfect_character_legacy():
    user_data = None
    initial_characters = []
    if current_user.is_authenticated:
        reset_daily_if_needed(current_user.id)
        res = supabase.table("users").select(
            "picture_credits,video_credits,images_today,videos_today,is_admin"
        ).eq("id", current_user.id).single().execute()
        user_data = dict(res.data or {})
        user_data["has_purchased"] = bool(user_data.get("is_admin"))
        # Template badges: show unified wallet (one number for all studio spends)
        bal = _user_credits(user_data)
        user_data["picture_credits"] = bal
        user_data["video_credits"] = bal
        try:
            cres = supabase.table("characters").select("*").eq(
                "user_id", current_user.id
            ).order("created_at", desc=True).execute()
            initial_characters = []
            for c in (cres.data or []):
                try:
                    initial_characters.append(_serialize_character(c))
                except Exception as e:
                    app.logger.warning("serialize character %s failed: %s", c.get("id"), e)
        except Exception:
            app.logger.exception("character page initial roster load failed")
            initial_characters = []
    return render_template(
        "percfect_character.html",
        user=user_data,
        initial_characters=initial_characters,
        is_admin=bool(current_user.is_authenticated and current_user.is_admin),
        pack_cost=character_pack_credit_cost(),
        packages=CREDIT_PACKAGES,
        stripe_pk=os.getenv("STRIPE_PUBLISHABLE_KEY"),
    )


@app.route("/studios/percfectcharacter/generate-one", methods=["POST"])
@login_required
def character_generate_one():
    """Step 1: generate a SINGLE shot for the user to approve.

    Percfect Precision (super_accuracy=1): **5 credits flat** — web-search portrait.
    Regular Generate: **1 credit flat** (one reference photo free).
    Characters allow **one** reference photo only (not multi-ref like Photos).
    """
    reset_daily_if_needed(current_user.id)
    res = supabase.table("users").select(
        "picture_credits,video_credits,images_today"
    ).eq("id", current_user.id).single().execute()
    u = res.data or {}
    bal = _user_credits(u)

    super_accuracy = str(request.form.get("super_accuracy") or "").strip().lower() in (
        "1", "true", "yes", "on",
    )
    description = request.form.get("description", "").strip()
    gender = request.form.get("gender", "").strip()
    provider = "xai"  # Characters always use the one built-in engine; no choice is offered

    # Characters product: max 1 reference photo
    ref_images = [] if super_accuracy else _get_form_reference_images(1)
    # Legacy single-field fallback
    if not ref_images and not super_accuracy:
        one = _get_form_image_url()
        if one:
            ref_images = [one]
    ref_images = [u for u in (ref_images or []) if u][:1]
    source_image = ref_images[0] if ref_images else None
    n_refs = len(ref_images)
    cost = character_generate_cost(n_refs, super_accuracy=super_accuracy)

    if not current_user.is_admin and bal < cost:
        return jsonify({
            "error": (
                f"{'Percfect Precision needs' if super_accuracy else 'You need'} {cost} "
                f"credit{'s' if cost != 1 else ''} — you have {bal}. "
                "Buy credits or redeem a coupon code."
            ),
            "needed": cost,
            "ref_count": n_refs,
            "percfect_precision": super_accuracy,
        }), 402

    # Precision may pass a seed already fetched (client inserted into ref slot)
    seed_image_url = (request.form.get("seed_image_url") or "").strip()
    search_query = (request.form.get("search_query") or "").strip()
    source_page_image = (request.form.get("source_page_image") or "").strip()

    if super_accuracy:
        # Prompt box text is Google-only (used on precision-seed). Generate needs seed photo
        # + gender; do not require description and do not pass it for xAI.
        if not seed_image_url and not description:
            return jsonify({
                "error": "Percfect Precision needs a name to search, or a seed photo already found.",
            }), 400
    elif not ref_images and not description:
        return jsonify({"error": "Upload photo(s) or describe your character."}), 400

    payload = {
        "source_image": source_image,
        "source_images": ref_images,
        # Precision gen: ignore frontend prompt text (empty). Seed step already searched.
        "description": "" if (super_accuracy and seed_image_url) else description,
        "gender": gender,
        "is_admin": current_user.is_admin,
        "super_accuracy": super_accuracy,
        "cost": cost,
        "ref_count": n_refs,
        "provider": provider,
        "seed_image_url": seed_image_url if super_accuracy else "",
        "search_query": search_query if super_accuracy else "",
        "source_page_image": source_page_image if super_accuracy else "",
    }
    return jsonify(async_payload(enqueue(studio_jobs, current_user.id, "character_one", payload)))


@app.route("/studios/percfectcharacter/precision-seed", methods=["POST"])
@login_required
def character_precision_seed():
    """Percfect Precision step 1: search \"portrait of {name}\" → first usable seed URL.

    No charge. Client keeps seed in memory (magic), then auto-calls generate-one
    with super_accuracy=1 (5 credits).
    """
    description = request.form.get("description", "").strip()
    if not description:
        return jsonify({
            "error": "Percfect Precision needs the character name so we can search "
                     'for a picture of it. Type the name, then try again.',
        }), 400
    payload = {
        "description": description,
        "is_admin": current_user.is_admin,
    }
    return jsonify(
        async_payload(enqueue(studio_jobs, current_user.id, "character_precision_seed", payload))
    )


@app.route("/studios/percfectcharacter/pack", methods=["POST"])
@login_required
def character_pack():
    """After preview approve: 360 video FIRST (6s 480p), then 4 stills from that video.

    Cost: 1 image credit + 1× video_cost(6). Preview (1st shot) already charged few credits.
    """
    reset_daily_if_needed(current_user.id)
    res = supabase.table("users").select(
        "picture_credits,video_credits,images_today,videos_today"
    ).eq("id", current_user.id).single().execute()
    u = res.data or {}

    primary = request.form.get("primary_image_url", "").strip()
    prompt = request.form.get("prompt", "").strip()
    gender = request.form.get("gender", "").strip()
    name = (request.form.get("name", "").strip() or "Unnamed Character")[:80]
    source_mode = request.form.get("source_mode", "describe").strip()
    if not primary:
        return jsonify({"error": "Generate a first shot first."}), 400

    pack_cost = character_pack_credit_cost()
    bal = _user_credits(u)
    if not current_user.is_admin and bal < pack_cost:
        return jsonify({
            "error": (
                f"Character pack needs {pack_cost} credits "
                f"(1 image + 6s video) — you have {bal}."
            ),
            "needed": pack_cost,
        }), 402

    payload = {
        "primary_image_url": primary,
        "prompt": prompt,
        "gender": gender,
        "name": name,
        "source_mode": source_mode,
        "is_admin": current_user.is_admin,
        "pack_cost": pack_cost,
    }
    return jsonify(async_payload(enqueue(studio_jobs, current_user.id, "character_pack", payload)))


@app.route("/studios/percfectcharacter/finalize", methods=["POST"])
@login_required
def character_finalize():
    """Legacy: image-edit L/R/back. Prefer /pack (360 first → snapshot 4 from video)."""
    reset_daily_if_needed(current_user.id)
    res = supabase.table("users").select(
        "picture_credits,video_credits,images_today"
    ).eq("id", current_user.id).single().execute()
    u = res.data or {}

    primary = request.form.get("primary_image_url", "").strip()
    prompt = request.form.get("prompt", "").strip()
    gender = request.form.get("gender", "").strip()
    name = (request.form.get("name", "").strip() or "Unnamed Character")[:80]
    source_mode = request.form.get("source_mode", "describe").strip()
    if not primary:
        return jsonify({"error": "Approve a shot first."}), 400

    pack_cost = character_pack_credit_cost()
    bal = _user_credits(u)
    if not current_user.is_admin and bal < pack_cost:
        return jsonify({
            "error": f"You need {pack_cost} credits for the full character — you have {bal}.",
            "needed": pack_cost,
        }), 402

    # Prefer new pack path (360 first, then stills from video)
    payload = {
        "primary_image_url": primary,
        "prompt": prompt,
        "gender": gender,
        "name": name,
        "source_mode": source_mode,
        "is_admin": current_user.is_admin,
        "pack_cost": pack_cost,
    }
    return jsonify(async_payload(enqueue(studio_jobs, current_user.id, "character_pack", payload)))


@app.route("/studios/percfectcharacter/refine", methods=["POST"])
@login_required
def character_refine():
    """Fix one of the 4 profile shots from a text note (e.g. 'ponytail not hair down').
    Edits just that pose; the frontend re-runs generate-spin afterward. Costs 1 image credit."""
    reset_daily_if_needed(current_user.id)
    res = supabase.table("users").select(
        "picture_credits,video_credits,images_today"
    ).eq("id", current_user.id).single().execute()
    u = res.data or {}

    char_id = request.form.get("character_id", "").strip()
    correction = request.form.get("correction", "").strip()
    try:
        slot = int(request.form.get("slot", "-1"))
    except ValueError:
        slot = -1
    if not correction:
        return jsonify({"error": "Describe what to change."}), 400

    cres = supabase.table("characters").select("*").eq("id", char_id).eq("user_id", current_user.id).maybe_single().execute()
    char = cres.data if cres else None
    if not char:
        return jsonify({"error": "Character not found."}), 404
    images = char.get("images") or []
    if slot < 0 or slot >= len(images):
        return jsonify({"error": "Pick which photo to fix."}), 400

    bal = _user_credits(u)
    if not current_user.is_admin and bal < 1:
        return jsonify({"error": f"You need 1 credit — you have {bal}. Buy credits or redeem a coupon code.", "needed": 1}), 402

    payload = {
        "char_id": char_id,
        "correction": correction,
        "slot": slot,
        "is_admin": current_user.is_admin,
    }
    return jsonify(async_payload(enqueue(studio_jobs, current_user.id, "character_refine", payload)))


@app.route("/studios/percfectcharacter/restyle", methods=["POST"])
@login_required
def character_restyle():
    """Version 2+ on the same player card (outfit / look · 10 credits).

    Always full look — no separate prop tier (users just build another Version).
    Use /split-version for a separate card + 360 (30).
    """
    reset_daily_if_needed(current_user.id)
    res = supabase.table("users").select(
        "picture_credits,video_credits,images_today"
    ).eq("id", current_user.id).single().execute()
    u = res.data or {}

    char_id = request.form.get("character_id", "").strip()
    change = (
        request.form.get("change")
        or request.form.get("outfit")
        or request.form.get("adjust")
        or ""
    ).strip()
    if not change:
        return jsonify({
            "error": "Describe the new outfit (e.g. red leather jacket and boots).",
        }), 400

    cres = (
        supabase.table("characters")
        .select("id,primary_image_url")
        .eq("id", char_id if not str(char_id).isdigit() else int(char_id))
        .eq("user_id", current_user.id)
        .limit(1)
        .execute()
    )
    char = (cres.data or [None])[0]
    if not char or not char.get("primary_image_url"):
        # retry raw id if coerce path missed
        try:
            cres2 = (
                supabase.table("characters")
                .select("id,primary_image_url")
                .eq("id", int(char_id) if str(char_id).isdigit() else char_id)
                .eq("user_id", current_user.id)
                .limit(1)
                .execute()
            )
            char = (cres2.data or [None])[0]
        except Exception:
            char = None
    if not char or not char.get("primary_image_url"):
        return jsonify({"error": "Character not found."}), 404

    # Always full Version look (10) — prop/light tier removed
    cost = VERSION_FULL_COST
    bal = _user_credits(u)
    if not current_user.is_admin and bal < cost:
        return jsonify({
            "error": f"New outfit needs {cost} credits — you have {bal}. Buy credits or redeem a coupon code.",
            "needed": cost,
        }), 402

    try:
        cid = int(char_id)
    except (TypeError, ValueError):
        cid = char_id
    payload = {
        "char_id": cid,
        "change": change,
        "outfit": change,
        "tier": "full",
        "cost": cost,
        "is_admin": current_user.is_admin,
    }
    return jsonify(async_payload(enqueue(studio_jobs, current_user.id, "character_restyle", payload)))


@app.route("/studios/percfectcharacter/split-version", methods=["POST"])
@login_required
def character_split_version():
    """Promote active (or chosen) Version look → NEW separate player card + 360 spin.

    Costs VERSION_SPLIT_COST (30). Original character and its Version list stay untouched.
    """
    reset_daily_if_needed(current_user.id)
    res = supabase.table("users").select(
        "picture_credits,video_credits,images_today,videos_today"
    ).eq("id", current_user.id).single().execute()
    u = res.data or {}
    bal = _user_credits(u)
    cost = VERSION_SPLIT_COST
    if not current_user.is_admin and bal < cost:
        return jsonify({
            "error": (
                f"Separate player card needs {cost} credits — you have {bal}. "
                "This clones the active outfit and builds its own 360° spin."
            ),
            "needed": cost,
        }), 402

    char_id = request.form.get("character_id", "").strip()
    version_id = (request.form.get("version_id") or "").strip() or None
    try:
        cid = int(char_id) if str(char_id).isdigit() else char_id
    except (TypeError, ValueError):
        cid = char_id

    payload = {
        "char_id": cid,
        "version_id": version_id,
        "cost": cost,
        "is_admin": current_user.is_admin,
        "name": (request.form.get("name") or "").strip()[:80],
    }
    return jsonify(async_payload(enqueue(studio_jobs, current_user.id, "character_split_version", payload)))


@app.route("/studios/percfectcharacter/generate-spin", methods=["POST"])
@login_required
def character_generate_spin():
    reset_daily_if_needed(current_user.id)
    res = supabase.table("users").select(
        "picture_credits,video_credits,videos_today"
    ).eq("id", current_user.id).single().execute()
    user_data = res.data or {}

    char_id = request.form.get("character_id", "").strip()
    try:
        cid = int(char_id)
    except (TypeError, ValueError):
        cid = char_id
    cres = (
        supabase.table("characters")
        .select("*")
        .eq("id", cid)
        .eq("user_id", current_user.id)
        .limit(1)
        .execute()
    )
    char = (cres.data or [None])[0]
    if not char:
        return jsonify({"error": "Character not found."}), 404
    if not char.get("primary_image_url"):
        return jsonify({"error": "This character has no image."}), 400

    # Pack path (4 angles + 360): frontend sends pack_included=1 after approve —
    # spin is part of the pack gate; do not charge a second full video fee or 402
    # right after finalize spent angle credits.
    pack_raw = (request.form.get("pack_included") or request.form.get("pack") or "").strip().lower()
    pack_included = pack_raw in ("1", "true", "yes", "on")

    # Spin is 6s video → unified rate (credits per second)
    duration = CHARACTER_SPIN_DURATION_SEC
    cost = 0 if (pack_included or current_user.is_admin) else video_cost(duration)
    bal = _user_credits(user_data)
    if not current_user.is_admin and not pack_included and bal < cost:
        return jsonify({
            "error": f"360° spin needs {cost} credits ({VIDEO_CREDITS_PER_SECOND}/sec × {duration}s) — you have {bal}.",
            "needed": cost,
        }), 402

    # Ensure primary is publicly fetchable before queueing (fixes pack 360 after angles)
    try:
        fixed = _public_image_url_for_xai(char.get("primary_image_url") or "")
        if fixed and fixed != char.get("primary_image_url"):
            supabase.table("characters").update({"primary_image_url": fixed}).eq("id", cid).execute()
    except Exception as e:
        app.logger.warning("spin primary rehost skip: %s", e)

    payload = {
        "char_id": cid,
        # pack_included → skip wallet debit inside handle_spin (same as admin)
        "is_admin": bool(current_user.is_admin or pack_included),
        "cost": cost,
        "duration": duration,
        "pack_included": pack_included,
    }
    return jsonify(async_payload(enqueue(studio_jobs, current_user.id, "spin", payload)))


@app.route("/studios/percfectcharacter/edit", methods=["POST"])
@login_required
def character_edit():
    """Rename / gender / prompt — free. Version 2 appearance goes through /restyle."""
    raw_id = request.form.get("character_id", "").strip()
    if not raw_id:
        return jsonify({"error": "Missing character id."}), 400
    try:
        char_id = int(raw_id)
    except (TypeError, ValueError):
        char_id = raw_id

    try:
        cres = (
            supabase.table("characters")
            .select("*")
            .eq("id", char_id)
            .eq("user_id", current_user.id)
            .limit(1)
            .execute()
        )
        char = (cres.data or [None])[0]
    except Exception as e:
        app.logger.exception("character edit load failed")
        return jsonify({"error": f"Could not load character: {e}"}), 500
    if not char:
        return jsonify({"error": "Character not found."}), 404

    updates = {}
    name = request.form.get("name", "").strip()
    gender = request.form.get("gender", "").strip()
    adjust = (
        request.form.get("adjust", "").strip()
        or request.form.get("change", "").strip()
        or request.form.get("outfit", "").strip()
    )
    if "prompt" in request.form:
        updates["prompt"] = (request.form.get("prompt") or "").strip()[:2000]
    if name:
        updates["name"] = name[:80]
    if gender:
        updates["gender"] = gender

    if adjust:
        # Version 2+ on same character — always full look (10 credits)
        reset_daily_if_needed(current_user.id)
        ures = supabase.table("users").select(
            "picture_credits,video_credits,images_today"
        ).eq("id", current_user.id).single().execute()
        u = ures.data or {}
        cost = VERSION_FULL_COST
        bal = _user_credits(u)
        if not current_user.is_admin and bal < cost:
            return jsonify({
                "error": f"New outfit needs {cost} credits — you have {bal}.",
                "needed": cost,
            }), 402
        payload = {
            "char_id": char_id,
            "change": adjust,
            "outfit": adjust,
            "adjust": adjust,
            "tier": "full",
            "cost": cost,
            "name": name,
            "gender": gender,
            "is_admin": current_user.is_admin,
        }
        return jsonify(async_payload(enqueue(studio_jobs, current_user.id, "character_restyle", payload)))

    if not updates:
        return jsonify({"error": "Nothing to update. Type a name, then Save name."}), 400

    bare = dict(updates)
    try:
        supabase.table("characters").update(bare).eq("id", char_id).eq(
            "user_id", current_user.id
        ).execute()
    except Exception as e:
        app.logger.warning("character edit failed, retry without updated_at: %s", e)
        bare2 = {k: v for k, v in bare.items() if k != "updated_at"}
        try:
            supabase.table("characters").update(bare2).eq("id", char_id).eq(
                "user_id", current_user.id
            ).execute()
        except Exception as e2:
            app.logger.exception("character name/edit update failed")
            err = str(e2)
            if "select" in err.lower():
                err = "Could not save name (database update). Try again or hard-refresh."
            return jsonify({"error": err}), 500

    try:
        reread = (
            supabase.table("characters")
            .select("*")
            .eq("id", char_id)
            .eq("user_id", current_user.id)
            .limit(1)
            .execute()
        )
        saved = (reread.data or [None])[0]
    except Exception:
        saved = None
    if not saved:
        saved = dict(char)
        saved.update(updates)

    if updates.get("name"):
        saved = dict(saved)
        saved["name"] = updates["name"]

    try:
        character = _serialize_character(saved)
    except Exception:
        character = {
            "id": saved.get("id") or char_id,
            "name": saved.get("name") or updates.get("name") or "Unnamed",
            "gender": saved.get("gender"),
            "images": [x for x in (saved.get("images") or []) if isinstance(x, str)],
            "primary_image_url": saved.get("primary_image_url"),
            "spin_video_url": saved.get("spin_video_url"),
            "versions": [],
            "active_version_id": "v1",
            "prompt": saved.get("prompt"),
        }
    if updates.get("name"):
        character["name"] = updates["name"]
    return jsonify({"ok": True, "character": character})


@app.route("/studios/percfectcharacter/characters")
@login_required
def character_list():
    """Same roster as library — never 500 the whole list if one row is messy."""
    try:
        res = (
            supabase.table("characters")
            .select("*")
            .eq("user_id", current_user.id)
            .order("created_at", desc=True)
            .execute()
        )
    except Exception as e:
        app.logger.exception("character_list select failed")
        return jsonify({"characters": [], "error": str(e)[:200]}), 500
    chars = []
    for c in (res.data or []):
        try:
            chars.append(_serialize_character(c))
        except Exception as e:
            app.logger.warning("serialize character %s failed: %s", c.get("id"), e)
            # Minimal safe row so Arena/Motion still see the character
            chars.append({
                "id": c.get("id"),
                "name": c.get("name") or "Unnamed",
                "gender": c.get("gender"),
                "images": c.get("images") or [],
                "primary_image_url": c.get("primary_image_url"),
                "spin_video_url": c.get("spin_video_url"),
                "versions": [{
                    "id": "v1",
                    "label": "Original",
                    "images": c.get("images") or [],
                    "primary_image_url": c.get("primary_image_url"),
                    "spin_video_url": c.get("spin_video_url"),
                }] if c.get("primary_image_url") else [],
                "active_version_id": "v1",
                "motion_profile": _default_motion_profile(),
            })
    return jsonify({"characters": chars, "can_download": _user_has_purchased(current_user.id)})


@app.route("/studios/percfectcharacter/delete", methods=["POST"])
@login_required
def character_delete():
    body = request.get_json(silent=True) or {}
    char_id = (
        request.form.get("character_id")
        or body.get("character_id")
        or body.get("id")
        or ""
    )
    char_id = str(char_id).strip()
    if not char_id:
        return jsonify({"error": "character_id required"}), 400
    try:
        supabase.table("characters").delete().eq("id", char_id).eq("user_id", current_user.id).execute()
    except Exception as e:
        app.logger.exception("character_delete failed")
        return jsonify({"error": str(e)[:200]}), 500
    return jsonify({"ok": True})


@app.route("/studios/percfectcharacter/set-version", methods=["POST"])
@login_required
def character_set_version():
    """Switch active outfit version on a character (v1 original / v2+ looks)."""
    body = request.get_json(silent=True) or {}
    char_id = str(body.get("character_id") or request.form.get("character_id") or "").strip()
    version_id = str(body.get("version_id") or request.form.get("version_id") or "").strip()
    if not char_id or not version_id:
        return jsonify({"error": "character_id and version_id required."}), 400
    try:
        cid = int(char_id)
    except (TypeError, ValueError):
        cid = char_id
    cres = (
        supabase.table("characters")
        .select("*")
        .eq("id", cid)
        .eq("user_id", current_user.id)
        .maybe_single()
        .execute()
    )
    char = cres.data if cres else None
    if not char:
        return jsonify({"error": "Character not found."}), 404
    char = _hydrate_character_row(char)
    vers = _character_versions(char)
    look = next((v for v in vers if str(v.get("id")) == str(version_id)), None)
    if not look:
        return jsonify({"error": f"Version {version_id} not found on this character."}), 404
    shots = [x for x in (look.get("images") or []) if isinstance(x, str) and x]
    with_cols, fallback = _character_save_payload(
        shots,
        vers,
        look.get("id") or version_id,
        primary=look.get("primary_image_url"),
    )
    saved = _update_character_row(cid, current_user.id, with_cols, fallback)
    if not saved:
        return jsonify({"error": "Could not switch version."}), 500
    return jsonify({"ok": True, "character": _serialize_character(saved), "version_id": look.get("id")})


@app.route("/studios/percfectcharacter/download/<int:char_id>")
@login_required
def character_download(char_id):
    import zipfile, re
    cres = supabase.table("characters").select("*").eq("id", char_id).eq("user_id", current_user.id).maybe_single().execute()
    char = cres.data if cres else None
    if not char:
        return jsonify({"error": "Character not found."}), 404
    if not _user_has_purchased(current_user.id):
        return jsonify({"error": "Buy credits to unlock downloading your character pack."}), 402

    name = (char.get("name") or "character").strip() or "character"
    safe = re.sub(r"[^A-Za-z0-9 _-]", "", name).strip().replace(" ", "_") or "character"
    images = char.get("images") or []

    buf = BytesIO()
    with zipfile.ZipFile(buf, "w", zipfile.ZIP_DEFLATED) as z:
        z.writestr(f"{safe}/info.txt",
                   f"Name: {name}\nGender: {char.get('gender','')}\nPrompt: {char.get('prompt','')}\n")
        for i, url in enumerate(images, 1):
            try:
                z.writestr(f"{safe}/shot{i}.jpg", _load_bytes(url))
            except Exception:
                pass
        spin = char.get("spin_video_url")
        if spin:
            try:
                z.writestr(f"{safe}/{safe}_360.mp4", _load_bytes(spin))
            except Exception:
                pass
    buf.seek(0)
    return Response(buf.getvalue(), mimetype="application/zip",
                    headers={"Content-Disposition": f'attachment; filename="{safe}.zip"'})


# ── Premade character shop (buy finished characters with credits) ──

def _shop_catalog():
    catalog = char_shop.load_catalog(supabase, app.logger, fallback_path=_SHOP_FALLBACK)

    # Backfill PERCFECT watermarks for older listings that only stored clean masters
    try:
        changed = False
        for item in catalog.get("listings") or []:
            if item.get("active") is False:
                continue
            if item.get("preview_image_url"):
                continue
            try:
                char_shop.apply_shop_watermarks(item, supabase)
                changed = True
            except Exception as e:
                app.logger.warning("shop watermark backfill failed for %s: %s", item.get("id"), e)
        if changed:
            char_shop.save_catalog(
                supabase, catalog, app.logger, fallback_path=_SHOP_FALLBACK
            )
    except Exception:
        app.logger.exception("shop watermark backfill error")
    return catalog


@app.route("/studios/character-shop")
@app.route("/studios/premade-characters")
def character_shop_page():
    """Browse and buy premade characters (up to ~25 listings)."""
    user_data = None
    bal = 0
    if current_user.is_authenticated:
        reset_daily_if_needed(current_user.id)
        res = supabase.table("users").select(
            "picture_credits,video_credits,is_admin"
        ).eq("id", current_user.id).single().execute()
        user_data = dict(res.data or {})
        user_data["has_purchased"] = bool(user_data.get("is_admin"))
        bal = _user_credits(user_data)
    catalog = _shop_catalog()
    listings = [char_shop.public_listing_view(x) for x in char_shop.active_listings(catalog)]
    return render_template(
        "character_shop.html",
        user=user_data,
        listings=listings,
        balance=bal,
        max_listings=int(catalog.get("max_listings") or char_shop.SHOP_MAX_DEFAULT),
        default_price=int(catalog.get("default_price_credits") or char_shop.SHOP_PRICE_DEFAULT),
        is_admin=bool(current_user.is_authenticated and current_user.is_admin),
    )


@app.route("/api/character-shop")
@app.route("/studios/character-shop/list")
def character_shop_api():
    catalog = _shop_catalog()
    listings = [char_shop.public_listing_view(x) for x in char_shop.active_listings(catalog)]
    return jsonify({
        "listings": listings,
        "count": len(listings),
        "max_listings": int(catalog.get("max_listings") or char_shop.SHOP_MAX_DEFAULT),
        "default_price_credits": int(catalog.get("default_price_credits") or char_shop.SHOP_PRICE_DEFAULT),
    })


@app.route("/api/character-shop/buy", methods=["POST"])
@app.route("/studios/character-shop/buy", methods=["POST"])
@login_required
def character_shop_buy():
    """Spend credits → clone premade snapshot onto buyer's roster."""
    reset_daily_if_needed(current_user.id)
    body = request.get_json(silent=True) or {}
    listing_id = str(body.get("listing_id") or request.form.get("listing_id") or "").strip()
    if not listing_id:
        return jsonify({"error": "Pick a character to buy."}), 400

    catalog = _shop_catalog()
    listing = char_shop.find_listing(catalog, listing_id)
    if not listing:
        return jsonify({"error": "That premade character is no longer available."}), 404

    # Product floor: 30 credits for now (Trading Cards / shop buy)
    price = max(
        int(TRADING_CARD_BUY_CREDITS),
        int(listing.get("price_credits") or char_shop.SHOP_PRICE_DEFAULT or TRADING_CARD_BUY_CREDITS),
    )
    res = supabase.table("users").select("picture_credits,video_credits").eq(
        "id", current_user.id
    ).single().execute()
    user_row = res.data or {}
    bal = _user_credits(user_row)
    if not current_user.is_admin and bal < price:
        return jsonify({
            "error": f"This card costs {price} credits — you have {bal}. Buy credits first.",
            "needed": price,
            "balance": bal,
        }), 402

    try:
        insert_row = char_shop.clone_insert_row(listing, current_user.id)
    except Exception as e:
        return jsonify({"error": str(e) or "Could not prepare character."}), 400

    # Charge first, then insert (refund on insert failure)
    if not current_user.is_admin:
        if not _spend_credits(current_user.id, price, user_row):
            return jsonify({"error": "Could not charge credits — try again."}), 402

    try:
        row = supabase.table("characters").insert(insert_row).execute()
        saved = (row.data or [None])[0]
        if not saved:
            raise Exception("Insert returned empty.")
    except Exception as e:
        app.logger.exception("shop buy insert failed")
        if not current_user.is_admin:
            try:
                _grant_credits(current_user.id, price)
            except Exception:
                pass
        return jsonify({"error": "Purchase failed — you were not charged. Try again."}), 500

    # Refresh balance
    res2 = supabase.table("users").select("picture_credits,video_credits").eq(
        "id", current_user.id
    ).single().execute()
    new_bal = _user_credits(res2.data)

    return jsonify({
        "ok": True,
        "character": _serialize_character(saved),
        "charged": 0 if current_user.is_admin else price,
        "balance": new_bal,
        "message": f"Added “{saved.get('name') or listing.get('name')}” to your roster.",
    })


@app.route("/api/character-shop/admin/publish", methods=["POST"])
@app.route("/studios/character-shop/admin/publish", methods=["POST"])
@login_required
def character_shop_publish():
    """Admin: list one of your characters for sale in the premade shop."""
    if not current_user.is_admin:
        return jsonify({"error": "Admin only."}), 403

    body = request.get_json(silent=True) or {}
    char_id = body.get("character_id") or request.form.get("character_id")
    blurb = (body.get("blurb") or request.form.get("blurb") or "").strip()
    try:
        price = int(body.get("price_credits") or request.form.get("price_credits")
                    or char_shop.SHOP_PRICE_DEFAULT)
    except (TypeError, ValueError):
        price = char_shop.SHOP_PRICE_DEFAULT
    featured = str(body.get("featured") or request.form.get("featured") or "").lower() in (
        "1", "true", "yes", "on",
    )
    if not char_id:
        return jsonify({"error": "character_id required."}), 400
    try:
        cid = int(char_id)
    except (TypeError, ValueError):
        cid = char_id

    cres = (
        supabase.table("characters")
        .select("*")
        .eq("id", cid)
        .eq("user_id", current_user.id)
        .maybe_single()
        .execute()
    )
    char = cres.data if cres else None
    if not char:
        # Admin may list any character they own; if not found under their id, try global by id for founders
        cres2 = supabase.table("characters").select("*").eq("id", cid).maybe_single().execute()
        char = cres2.data if cres2 else None
        if not char:
            return jsonify({"error": "Character not found."}), 404

    ser = _serialize_character(char)
    try:
        listing = char_shop.snapshot_from_serialized(
            ser,
            source_character_id=char.get("id"),
            price_credits=price,
            blurb=blurb,
            featured=featured,
            listed_by=current_user.id,
        )
        # Watermark previews for public shop; clean masters only on purchase
        listing = char_shop.apply_shop_watermarks(listing, supabase)
    except Exception as e:
        return jsonify({"error": str(e)}), 400

    catalog = _shop_catalog()
    try:
        catalog = char_shop.publish_listing(catalog, listing)
        char_shop.save_catalog(
            supabase, catalog, app.logger, fallback_path=_SHOP_FALLBACK
        )
    except Exception as e:
        return jsonify({"error": str(e)}), 400

    return jsonify({
        "ok": True,
        "listing": char_shop.public_listing_view(listing),
        "count": len(char_shop.active_listings(catalog)),
        "max_listings": int(catalog.get("max_listings") or char_shop.SHOP_MAX_DEFAULT),
        "message": (
            f"Listed “{listing.get('name')}” for {listing.get('price_credits')} credits "
            f"(PERCFECT watermark on previews until purchased)."
        ),
    })


@app.route("/api/character-shop/admin/unlist", methods=["POST"])
@app.route("/studios/character-shop/admin/unlist", methods=["POST"])
@login_required
def character_shop_unlist():
    if not current_user.is_admin:
        return jsonify({"error": "Admin only."}), 403
    body = request.get_json(silent=True) or {}
    listing_id = str(body.get("listing_id") or request.form.get("listing_id") or "").strip()
    # Empty listing_id or "all" → unlist every active premade
    catalog = _shop_catalog()
    try:
        if not listing_id or listing_id.lower() in ("all", "*"):
            for item in catalog.get("listings") or []:
                if item.get("active") is not False:
                    item["active"] = False
                    item["unlisted_at"] = char_shop._now_iso()
        else:
            catalog = char_shop.unlist_listing(catalog, listing_id)
        char_shop.save_catalog(
            supabase, catalog, app.logger, fallback_path=_SHOP_FALLBACK
        )
    except Exception as e:
        return jsonify({"error": str(e)}), 400
    return jsonify({"ok": True, "count": len(char_shop.active_listings(catalog))})


def _arena_page_context():
    """Shared context for live Arena + proto (full-page stage)."""
    user_data = None
    if current_user.is_authenticated:
        reset_daily_if_needed(current_user.id)
        try:
            res = supabase.table("users").select(
                "picture_credits,video_credits,is_admin"
            ).eq("id", current_user.id).single().execute()
            user_data = dict(res.data or {})
            user_data["has_purchased"] = bool(user_data.get("is_admin"))
        except Exception:
            user_data = None
    backgrounds = []
    for b in ARENA_BACKGROUNDS:
        row = dict(b)
        for ext in (".jpg", ".jpeg", ".png", ".webp"):
            img_path = os.path.join(app.static_folder or "static", "backgrounds", f"{b['key']}{ext}")
            if os.path.exists(img_path):
                row["image_url"] = f"/static/backgrounds/{b['key']}{ext}"
                break
        backgrounds.append(row)
    return dict(
        user=user_data,
        actions=ARENA_ACTIONS_MAIN,
        other_actions=ARENA_ACTIONS_OTHER,
        x18_action_keys=list(ARENA_ACTIONS_OTHER.keys()),
        x18_extra=ARENA_EXTRA_SCENE_CREDITS,
        scenarios=MOTION_SCENARIOS,
        backgrounds=backgrounds,
        video_rate=VIDEO_CREDITS_PER_SECOND,
    )


@app.route("/studios/percfectcharacter/arena")
def percfect_arena():
    # Full-page stage layout (was 500 on broken percfect_arena.html thrash).
    # Template: proto_arena_stage.html — one big Colosseum stage.
    return render_template("proto_arena_stage.html", **_arena_page_context())


MOTION_ANALYZER_URL = os.getenv(
    "MOTION_ANALYZER_URL", "https://percfect-motion-analyzer.onrender.com"
).rstrip("/")

# Motion 4.5 — async track jobs (disk-backed so multi-thread/worker polls find them).
# In-memory-only caused "started" + "Unknown job_id" at the same time when poll
# hit a different worker or process recycle.
_MOTION_JOB_TTL_SEC = 3600
_MOTION_ANALYZE_TIMEOUT = 600  # analyzer CPU can take several minutes
_MOTION_JOB_DIR = Path(os.environ.get("TMPDIR") or "/tmp") / "percfect_motion_jobs"


def _motion_job_path(job_id: str) -> Path:
    safe = re.sub(r"[^a-zA-Z0-9_-]", "", job_id or "")[:32]
    return _MOTION_JOB_DIR / f"{safe}.json"


def _motion_job_save(job_id: str, job: dict):
    _MOTION_JOB_DIR.mkdir(parents=True, exist_ok=True)
    path = _motion_job_path(job_id)
    tmp = path.with_suffix(".tmp")
    payload = dict(job)
    payload["job_id"] = job_id
    tmp.write_text(json.dumps(payload), encoding="utf-8")
    tmp.replace(path)


def _motion_job_load(job_id: str):
    path = _motion_job_path(job_id)
    if not path.is_file():
        return None
    try:
        return json.loads(path.read_text(encoding="utf-8"))
    except Exception:
        return None


def _motion_jobs_cleanup():
    try:
        _MOTION_JOB_DIR.mkdir(parents=True, exist_ok=True)
        now = datetime.datetime.utcnow().timestamp()
        for path in _MOTION_JOB_DIR.glob("*.json"):
            try:
                age = now - path.stat().st_mtime
                if age > _MOTION_JOB_TTL_SEC:
                    path.unlink(missing_ok=True)
            except Exception:
                pass
    except Exception:
        pass


def _wake_motion_analyzer():
    """Ping analyzer health (cold start on Render can take 30–90s)."""
    try:
        requests.get(f"{MOTION_ANALYZER_URL}/health", timeout=90)
    except Exception:
        pass


def _post_motion_analyze(video_bytes: bytes, filename: str, content_type: str,
                         character_count: int, sample_every_n: int):
    """POST to analyzer with retries on 502/503/504 (Render wake / overload)."""
    form = {
        "character_count": str(character_count),
        "sample_every_n": str(sample_every_n),
    }
    last_err = "Motion analyzer unavailable."
    for attempt in range(4):
        if attempt:
            time.sleep(8 + attempt * 6)
            _wake_motion_analyzer()
        files = {
            "video": (
                filename or "upload.mp4",
                BytesIO(video_bytes),
                content_type or "video/mp4",
            ),
        }
        try:
            resp = requests.post(
                f"{MOTION_ANALYZER_URL}/analyze-motion",
                files=files,
                data=form,
                timeout=_MOTION_ANALYZE_TIMEOUT,
            )
        except requests.exceptions.Timeout:
            last_err = (
                "Motion analysis timed out after 10 minutes — try a shorter clip "
                "(6–15s is ideal)."
            )
            continue
        except requests.exceptions.RequestException as e:
            last_err = f"Could not reach the motion analyzer: {e}"
            continue
        body = None
        try:
            body = resp.json()
        except ValueError:
            snippet = (resp.text or "").strip()[:160]
            last_err = (
                f"Motion analyzer returned an invalid response (HTTP {resp.status_code})."
                + (f" {snippet}" if snippet else "")
            )
            if resp.status_code in (502, 503, 504):
                continue
            return None, last_err
        if resp.status_code in (502, 503, 504):
            detail = ""
            if isinstance(body, dict):
                detail = body.get("detail") or body.get("error") or ""
            last_err = (
                detail
                or f"Motion analyzer waking up or busy (HTTP {resp.status_code}). "
                "Wait ~1 min and retry."
            )
            continue
        if resp.status_code >= 400:
            detail = body.get("detail") if isinstance(body, dict) else None
            if isinstance(detail, list):
                detail = "; ".join(str(d.get("msg") or d) for d in detail)
            return None, detail or f"Analyzer error ({resp.status_code})."
        if not isinstance(body, dict):
            return None, "Analyzer returned unexpected payload."
        return body, None
    return None, last_err


def _run_motion_analyze_job(job_id: str, video_bytes: bytes, filename: str,
                            content_type: str, character_count: str, sample_every_n: str):
    """Background: char extract + BG extract + motion track via analyzer service."""
    job = _motion_job_load(job_id) or {
        "status": "processing",
        "created_ts": datetime.datetime.utcnow().timestamp(),
        "result": None,
        "error": None,
    }
    job["status"] = "processing"
    job["error"] = None
    _motion_job_save(job_id, job)
    try:
        try:
            cc = 2 if int(character_count) == 2 else 1
        except (TypeError, ValueError):
            cc = 1
        try:
            sn = max(1, min(5, int(sample_every_n or 4)))
        except (TypeError, ValueError):
            sn = 4
        body, err = _post_motion_analyze(
            video_bytes, filename, content_type, cc, sn,
        )
        if err:
            job["status"] = "failed"
            job["error"] = err
            _motion_job_save(job_id, job)
            return
        # Force success flag for client poller (some bodies omit it)
        body = dict(body)
        body["status"] = "success"
        body["proxy_job_id"] = job_id
        # Rehost plates + motion JSON to Supabase (analyzer /tmp is ephemeral —
        # without this, skeletal overlay 404s and fails immediately).
        try:
            body = _rehost_motion_result(body, job_id=job_id)
            body["assets_durable"] = True
        except Exception as e:
            app.logger.exception("motion asset rehost failed")
            body["assets_durable"] = False
            body["rehost_warning"] = str(e)[:200]
        # PoYo video BG removal ($0.0035/s) primary; MediaPipe plates as fallback.
        try:
            from motion_analyze_poyo import enrich_analysis_with_poyo_bg
            src_path = f"motion_src/{uuid.uuid4().hex}.mp4"
            supabase.storage.from_("previews").upload(
                src_path, video_bytes,
                file_options={"content-type": content_type or "video/mp4", "upsert": "true"},
            )
            public_source_url = f"{SUPABASE_URL}/storage/v1/object/public/previews/{src_path}"
            body = enrich_analysis_with_poyo_bg(
                body, public_source_url,
                rehost_video=lambda url, kind="video": _rehost_motion_asset(url, kind=kind),
            )
        except Exception as e:
            app.logger.warning("poyo bg enrich skipped: %s", e)
            body.setdefault("bg_removal_engine", "mediapipe")
        job["status"] = "success"
        job["result"] = body
        job["error"] = None
        _motion_job_save(job_id, job)
    except requests.exceptions.Timeout:
        job["status"] = "failed"
        job["error"] = (
            "Motion analysis timed out after 10 minutes — try a shorter clip "
            "(6–15s is ideal; full length is still preserved)."
        )
        _motion_job_save(job_id, job)
    except requests.exceptions.RequestException as e:
        job["status"] = "failed"
        job["error"] = f"Could not reach the motion analyzer: {e}"
        _motion_job_save(job_id, job)
    except Exception as e:
        job["status"] = "failed"
        job["error"] = f"Motion analysis failed: {e}"
        _motion_job_save(job_id, job)


@app.route("/api/motion-health")
def motion_health():
    """Fast health for Motion page — never block the browser for 90s.

    Cold-start: return 200 {status:waking} quickly and ping the analyzer in a
    background thread so the client can start the upload without waiting.
    """
    import threading

    def _ping():
        try:
            requests.get(f"{MOTION_ANALYZER_URL}/health", timeout=120)
        except Exception:
            pass

    try:
        # Short timeout so the UI never freezes on cold start
        resp = requests.get(f"{MOTION_ANALYZER_URL}/health", timeout=4)
        try:
            body = resp.json()
        except ValueError:
            body = {"status": "ok" if resp.ok else "error"}
        if not isinstance(body, dict):
            body = {"raw": body}
        body["motion_product"] = "4.5"
        body["async_track"] = True
        body["proxy"] = "percfectstudios"
        return jsonify(body), (200 if resp.ok else resp.status_code)
    except requests.exceptions.Timeout:
        threading.Thread(target=_ping, daemon=True).start()
        return jsonify({
            "status": "waking",
            "motion_product": "4.5",
            "async_track": True,
            "message": "Analyzer cold-starting — upload can proceed.",
        }), 200
    except requests.exceptions.RequestException:
        threading.Thread(target=_ping, daemon=True).start()
        return jsonify({
            "status": "waking",
            "motion_product": "4.5",
            "async_track": True,
            "message": "Analyzer unreachable right now — retrying wake in background.",
        }), 200


@app.route("/api/analyze-motion", methods=["POST"])
def analyze_motion_proxy():
    """Motion 4.5 async track: return job_id immediately; client polls status.

    Runs character extract + background extract + motion skeleton on the analyzer
    microservice (CPU). Fixes v2 failure mode where the browser hung until proxy 504.
    """
    video = request.files.get("video")
    if not video:
        return jsonify({"detail": "No video file uploaded."}), 400
    try:
        video_bytes = video.read()
    except Exception:
        return jsonify({"detail": "Could not read uploaded video."}), 400
    if not video_bytes:
        return jsonify({"detail": "Empty video file."}), 400
    if len(video_bytes) > 55 * 1024 * 1024:
        return jsonify({"detail": "Video too large (max ~50MB)."}), 413

    _motion_jobs_cleanup()
    job_id = uuid.uuid4().hex[:12]
    character_count = request.form.get("character_count", "1")
    sample_every_n = request.form.get("sample_every_n", "1")
    _motion_job_save(job_id, {
        "status": "queued",
        "created_ts": datetime.datetime.utcnow().timestamp(),
        "result": None,
        "error": None,
    })
    import threading
    t = threading.Thread(
        target=_run_motion_analyze_job,
        args=(
            job_id,
            video_bytes,
            video.filename or "upload.mp4",
            video.content_type or "video/mp4",
            character_count,
            sample_every_n,
        ),
        daemon=True,
    )
    t.start()
    # Use 200 not 202 — some proxies/clients treat 202 oddly; body has status.
    return jsonify({
        "job_id": job_id,
        "status": "processing",
        "async": True,
        "motion_product": "4.5",
        "message": "Tracking started — poll /api/analyze-motion/status/<job_id>",
    }), 200


def _default_stage_json():
    """World-space 3D stage (green grid floor) — not a flat background composite."""
    return {
        "version": 1,
        "type": "3d_stage",
        "world": {
            "up": [0, 1, 0],
            "floor_y": 0,
            "grid": {"spacing": 1.0, "extent_x": 10, "extent_z": 10, "show_axes": True},
        },
        "camera": {
            "fov_deg": 50,
            "position": [0, 1.6, 5],
            "target": [0, 0, 0],
            "near": 0.1,
            "far": 100,
        },
        "floor_plane": {"normal": [0, 1, 0], "point": [0, 0, 0]},
        "calibration_source": "green_grid",
    }


@app.route("/api/calibrate-stage", methods=["POST", "GET"])
def calibrate_stage():
    """Return stage.json for Three.js world-space grid. Optional job_id loads analyzer stage."""
    job_id = (request.args.get("job_id") or "").strip()
    if request.is_json:
        body = request.get_json(silent=True) or {}
        job_id = job_id or (body.get("job_id") or "").strip()
    if job_id:
        safe = re.sub(r"[^a-zA-Z0-9_-]", "", job_id)[:32]
        job = _motion_job_load(job_id)
        stage_url = None
        if job and job.get("status") == "success":
            stage_url = (job.get("result") or {}).get("stage")
        if stage_url:
            if not str(stage_url).startswith("http"):
                stage_url = _motion_output_url(stage_url)
            try:
                r = requests.get(stage_url, timeout=60)
                r.raise_for_status()
                return jsonify(r.json())
            except Exception:
                pass
    return jsonify(_default_stage_json())


@app.route("/api/motion-data/<job_id>")
def motion_data_proxy(job_id):
    """Same-origin motion JSON for stage skeleton (avoids CORS + ephemeral analyzer URLs)."""
    _motion_jobs_cleanup()
    safe = re.sub(r"[^a-zA-Z0-9_-]", "", job_id or "")[:32]
    track = (request.args.get("track") or "1").strip()
    cache_path = _MOTION_JOB_DIR / f"{safe}_motion_{track}.json"
    if cache_path.is_file():
        try:
            return jsonify(json.loads(cache_path.read_text(encoding="utf-8")))
        except Exception:
            pass
    job = _motion_job_load(job_id)
    if not job or job.get("status") != "success":
        return jsonify({"error": "Motion job not ready."}), 404
    result = job.get("result") or {}
    key = "motion_data"
    if track == "2" and result.get("motion_data_2"):
        key = "motion_data_2"
    elif result.get("motion_data_1"):
        key = "motion_data_1" if track != "2" else "motion_data_2"
    url = result.get(key) or result.get("motion_data")
    if not url:
        return jsonify({"error": "No motion data for this job."}), 404
    if not str(url).startswith("http"):
        url = _motion_output_url(url)
    try:
        r = requests.get(url, timeout=120)
        r.raise_for_status()
        payload = r.json()
        try:
            cache_path.write_text(json.dumps(payload), encoding="utf-8")
        except Exception:
            pass
        return jsonify(payload)
    except Exception as e:
        return jsonify({"error": f"Could not load motion JSON: {e}"}), 502


@app.route("/api/analyze-motion/status/<job_id>")
def analyze_motion_status(job_id):
    """Poll async track job (Motion 4.5). Always HTTP 200 with status field."""
    _motion_jobs_cleanup()
    job = _motion_job_load(job_id)
    if not job:
        return jsonify({
            "job_id": job_id,
            "status": "processing",  # brief race after start — client should keep polling
            "motion_product": "4.5",
            "detail": "Job not visible yet — retrying…",
        }), 200
    st = job.get("status") or "processing"
    if st in ("queued", "processing"):
        return jsonify({
            "job_id": job_id,
            "status": "processing",
            "motion_product": "4.5",
        }), 200
    if st == "failed":
        return jsonify({
            "job_id": job_id,
            "status": "failed",
            "detail": job.get("error") or "Motion analysis failed.",
            "motion_product": "4.5",
        }), 200
    # success
    result = dict(job.get("result") or {})
    result["status"] = "success"
    result["motion_product"] = "4.5"
    result["job_id"] = result.get("job_id") or job_id
    result["proxy_job_id"] = job_id
    if result.get("motion_data") or result.get("motion_data_1"):
        result["motion_data_proxy"] = f"/api/motion-data/{job_id}?track=1"
    if result.get("motion_data_2"):
        result["motion_data_2_proxy"] = f"/api/motion-data/{job_id}?track=2"
    return jsonify(result), 200


@app.route("/studios/percfectmotion")
def percfect_motion():
    """Percfect Motion 4.5 — extract · stage map · skeletal layover (no scene presets)."""
    user_data = None
    if current_user.is_authenticated:
        reset_daily_if_needed(current_user.id)
        res = supabase.table("users").select(
            "picture_credits,video_credits,is_admin"
        ).eq("id", current_user.id).single().execute()
        user_data = dict(res.data or {})
        user_data["has_purchased"] = bool(user_data.get("is_admin"))
    return render_template(
        "percfectmotion.html",
        user=user_data,
        video_credits_per_second=VIDEO_CREDITS_PER_SECOND,
        motion_version="4.5",
    )


@app.route("/studios/percfectmotion/generate", methods=["POST"])
@login_required
def motion_generate():
    """Motion studio generate: 1–2 roster characters + preset (or capture-informed) motion.

    Reuses Arena composite + async video job. Better than freeform tools: multi-angle
    roster lock, curated scenarios, green coordinate stage, dual capture assign.
    """
    reset_daily_if_needed(current_user.id)
    res = supabase.table("users").select(
        "picture_credits,video_credits,videos_today"
    ).eq("id", current_user.id).single().execute()
    user_data = res.data

    ids = [i.strip() for i in request.form.get("character_ids", "").split(",") if i.strip()]
    action = request.form.get("action", "").strip()
    if len(ids) < 1:
        return jsonify({"error": "Pick at least 1 character from your roster."}), 400
    if len(ids) > 2:
        return jsonify({"error": "Motion supports 1–2 characters (use The Arena for 3)."}), 400

    bg_mode = request.form.get("bg_mode", "preset")
    scene = None
    bg_image = None
    if bg_mode == "preset":
        key = request.form.get("bg_preset", "green_stage") or "green_stage"
        preset = ARENA_BG_BY_KEY.get(key)
        if preset:
            scene = preset.get("scene")
            bg_image = _load_background_image(preset["key"])
        if bg_image is None and key == "green_stage":
            scene = ARENA_BG_BY_KEY.get("green_stage", {}).get("scene") or scene
            bg_image = _load_background_image("green_stage")
    elif bg_mode == "text":
        scene = request.form.get("bg_text", "").strip() or None
    elif bg_mode == "upload":
        f = request.files.get("bg_file")
        if f and f.filename:
            try:
                bg_image = _load_image_any(_file_to_data_uri(f))
            except Exception:
                return jsonify({"error": "Couldn't read that background image."}), 400
    elif bg_mode == "none":
        scene = None
        bg_image = None

    # Capture path: optional freeform motion description (from BYO performance analysis).
    capture_note = (request.form.get("capture_motion_note") or "").strip()
    if action:
        prompt = character_action_prompt(action, scene, char_count=len(ids))
    elif capture_note:
        bg = scene.strip() if scene and scene.strip() else "on a clean background"
        if len(ids) == 1:
            prompt = _ACTION_BASE_SOLO.format(
                action=(
                    f"The character reenacts this performance motion with matching body "
                    f"language and timing: {capture_note[:500]}"
                ),
                bg=bg,
            )
        else:
            prompt = _ACTION_BASE.format(
                action=(
                    f"The characters reenact this dual performance with matching body "
                    f"language and timing: {capture_note[:500]}"
                ),
                bg=bg,
            )
    else:
        return jsonify({"error": "Pick a motion preset or finish custom capture."}), 400

    if not prompt:
        return jsonify({"error": "Could not build motion prompt."}), 400

    # Optional skeletal / mapping metadata for generation log (not charged extra).
    motion_meta = {
        "source": request.form.get("motion_source", "preset"),  # preset | capture
        "job_id": (request.form.get("analysis_job_id") or "").strip() or None,
        "character_count": len(ids),
        "sample_every_n": request.form.get("sample_every_n"),
    }

    try:
        duration = int(request.form.get("duration", 6))
    except (TypeError, ValueError):
        duration = 6
    duration = max(5, min(15, duration))
    cost = video_cost(duration)
    bal = _user_credits(user_data)
    if not current_user.is_admin and bal < cost:
        return jsonify({
            "error": (
                f"This needs {cost} credits ({duration}s @ {VIDEO_CREDITS_PER_SECOND}/sec) "
                f"— you have {bal}. Buy credits or redeem a coupon code."
            )
        }), 402

    cres = supabase.table("characters").select("*").in_("id", ids).eq(
        "user_id", current_user.id
    ).execute()
    rows = {str(c["id"]): c for c in (cres.data or [])}
    raw_vids = [v.strip() for v in (request.form.get("character_version_ids") or "").split(",")]
    primaries = _primaries_for_ids(rows, ids, raw_vids)
    if len(primaries) != len(ids):
        return jsonify({"error": "One or more characters could not be loaded."}), 400

    # Prefer green coordinate stage for motion when no BG chosen (mapping skill default).
    if bg_image is None and bg_mode == "preset":
        bg_image = _load_background_image("green_stage")

    try:
        composite = (
            composite_on_background(primaries, bg_image)
            if bg_image is not None
            else composite_characters(primaries)
        )
    except Exception as e:
        return jsonify({"error": str(e)}), 500

    # Enrich prompt with mapping anchors when profiles exist (skeletal-align hints for model).
    try:
        profiles = []
        for i in ids:
            if i not in rows:
                continue
            mp = rows[i].get("motion_profile") or _default_motion_profile()
            if isinstance(mp, dict) and mp.get("anchor"):
                a = mp["anchor"]
                profiles.append(
                    f"char feet_y={a.get('feet_y')}, body_h={a.get('body_height_norm')}"
                )
        if profiles:
            prompt = (
                prompt
                + " Ground feet on the floor plane; keep body proportions stable. "
                + " ".join(profiles[:2])
            )
    except Exception:
        pass

    if motion_meta.get("job_id"):
        prompt += (
            f" Match the extracted performance timing from motion capture job "
            f"{motion_meta['job_id']}."
        )

    payload = {
        "prompt": prompt,
        "composite": _persist_data_uri(composite),
        "duration": duration,
        "cost": cost,
        "is_admin": current_user.is_admin,
        "motion_meta": motion_meta,
    }
    return jsonify(async_payload(enqueue(studio_jobs, current_user.id, "arena", payload)))


@app.route("/studios/percfectmotion/my-motions")
@login_required
def motion_my_motions():
    """Recent video generations for the Motion gallery."""
    try:
        res = (
            supabase.table("generations")
            .select("id,type,prompt,output_url,created_at")
            .eq("user_id", current_user.id)
            .eq("type", "video")
            .order("created_at", desc=True)
            .limit(24)
            .execute()
        )
        return jsonify({"motions": res.data or []})
    except Exception as e:
        return jsonify({"motions": [], "error": str(e)}), 200


def _motion_output_url(path_or_url: str) -> str:
    """Resolve analyzer /outputs/... path to absolute URL."""
    p = (path_or_url or "").strip()
    if not p:
        return ""
    if p.startswith("http://") or p.startswith("https://"):
        return p
    if not p.startswith("/"):
        p = "/" + p
    return f"{MOTION_ANALYZER_URL}{p}"


def _rehost_motion_asset(path_or_url: str, *, kind: str = "bin",
                         cache_path: Path = None) -> str:
    """Download analyzer /outputs asset and rehost on Supabase so overlay survives.

    Analyzer stores files under ephemeral /tmp — Render restarts wipe them, so
    retarget would 404 immediately. Permanent public URL after rehost.
    """
    src = _motion_output_url(path_or_url)
    if not src:
        return ""
    if SUPABASE_URL and src.startswith(f"{SUPABASE_URL}/storage/"):
        return src
    try:
        r = requests.get(src, timeout=180)
        r.raise_for_status()
        data = r.content
        if cache_path is not None:
            try:
                cache_path.parent.mkdir(parents=True, exist_ok=True)
                cache_path.write_bytes(data)
            except Exception:
                pass
        min_bytes = 1 if (kind == "json" or str(src).endswith(".json")) else 32
        if not data or len(data) < min_bytes:
            return src
        if kind == "json" or src.endswith(".json"):
            ext, ctype, folder = "json", "application/json", "motion_json"
        elif kind == "video" or src.endswith((".mp4", ".webm", ".mov")):
            ext, ctype, folder = "mp4", "video/mp4", "motion_vid"
        else:
            ext, ctype, folder = "bin", "application/octet-stream", "motion_bin"
        path = f"{folder}/{uuid.uuid4().hex}.{ext}"
        supabase.storage.from_("previews").upload(
            path, data,
            file_options={"content-type": ctype, "upsert": "true"},
        )
        return f"{SUPABASE_URL}/storage/v1/object/public/previews/{path}"
    except Exception as e:
        app.logger.warning("motion rehost failed %s: %s", src[:120], e)
        return src


def _rehost_motion_result(body: dict, *, job_id: str = "") -> dict:
    """Rewrite analyzer result paths to durable Supabase URLs."""
    if not isinstance(body, dict):
        return body
    out = dict(body)
    video_keys = (
        "background_video", "character_video",
        "character_1_video", "character_2_video",
        "skeleton_overlay",
    )
    json_keys = (
        "motion_data", "motion_data_1", "motion_data_2", "metadata",
        "stage", "perimeter_track",
    )
    for k in video_keys:
        if out.get(k):
            out[k] = _rehost_motion_asset(out[k], kind="video")
    track_cache = {"motion_data": "1", "motion_data_1": "1", "motion_data_2": "2"}
    for k in json_keys:
        if out.get(k):
            cache = None
            if job_id and k in track_cache:
                safe = re.sub(r"[^a-zA-Z0-9_-]", "", job_id)[:32]
                cache = _MOTION_JOB_DIR / f"{safe}_motion_{track_cache[k]}.json"
            out[k] = _rehost_motion_asset(out[k], kind="json", cache_path=cache)
    # Absolute URLs so the browser / retarget never depend on analyzer host
    for k in list(out.keys()):
        if (
            k.endswith("_video")
            or k.startswith("motion_data")
            or k in ("metadata", "skeleton_overlay", "stage", "perimeter_track")
        ):
            if out.get(k) and not str(out[k]).startswith("http"):
                out[k] = _motion_output_url(out[k])
    return out


@app.route("/studios/percfectmotion/retarget", methods=["POST"])
@login_required
def motion_retarget():
    """Plug roster character(s) into an analyzed performance — they mimic the upload.

    CPU retarget: background plate + motion_data landmarks + keyed roster cutouts.
    No cloud video model, no GPU. Async job.
    """
    reset_daily_if_needed(current_user.id)
    res = supabase.table("users").select(
        "picture_credits,video_credits,videos_today"
    ).eq("id", current_user.id).single().execute()
    user_data = res.data

    raw_ids = [i.strip() for i in request.form.get("character_ids", "").split(",") if i.strip()]
    if len(raw_ids) < 1:
        return jsonify({"error": "Pick at least 1 roster character to plug into the video."}), 400
    if len(raw_ids) > 2:
        return jsonify({"error": "Retarget supports 1–2 characters."}), 400

    # Coerce numeric ids (Postgres int) while keeping UUID strings intact
    ids = []
    for i in raw_ids:
        try:
            ids.append(int(i))
        except (TypeError, ValueError):
            ids.append(i)

    bg_path = (request.form.get("background_video") or "").strip()
    md1 = (request.form.get("motion_data") or request.form.get("motion_data_1") or "").strip()
    md2 = (request.form.get("motion_data_2") or "").strip()
    if not bg_path or not md1:
        return jsonify({
            "error": "Missing analysis outputs. Upload a video and wait for capture to finish first.",
        }), 400

    dual = len(ids) == 2
    if dual and not md2:
        # Soft: allow single-track overlay with first character only
        dual = False
        ids = ids[:1]

    try:
        duration_sec = float(request.form.get("duration_sec") or 6)
    except (TypeError, ValueError):
        duration_sec = 6.0
    duration_sec = max(1.0, min(45.0, duration_sec))

    from motion_retarget import estimate_retarget_credits
    cost = estimate_retarget_credits(duration_sec, VIDEO_CREDITS_PER_SECOND)
    bal = _user_credits(user_data)
    if not current_user.is_admin and bal < cost:
        return jsonify({
            "error": (
                f"Retarget needs {cost} credits for this clip — you have {bal}. "
                "Buy credits or redeem a coupon."
            ),
            "needed": cost,
            "have": bal,
        }), 402

    if dual and len({str(x) for x in ids}) < 2:
        return jsonify({"error": "Pick two different roster characters for dual overlay."}), 400

    cres = supabase.table("characters").select("*").in_("id", ids).eq(
        "user_id", current_user.id
    ).execute()
    rows = {str(c["id"]): c for c in (cres.data or [])}
    raw_vids = [v.strip() for v in (request.form.get("character_version_ids") or "").split(",")]
    while len(raw_vids) < len(ids):
        raw_vids.append("")
    char_payload = []
    for idx, i in enumerate(ids):
        c = rows.get(str(i))
        if not c:
            return jsonify({
                "error": f"Could not load character id={i} from your roster. Re-pick from Library.",
            }), 400
        look = _resolve_character_version(c, raw_vids[idx] or None)
        primary = look.get("primary_image_url")
        if not primary:
            return jsonify({
                "error": f"Could not load character id={i} from your roster. Re-pick from Library.",
            }), 400
        char_payload.append({
            "id": c["id"],
            "name": c.get("name"),
            "primary_image_url": primary,
            "images": look.get("images") or [primary],
            "version_id": look.get("id") or "v1",
            "motion_profile": c.get("motion_profile") or _default_motion_profile(),
        })

    # Prefer absolute durable URLs (already rehosted after extract when possible)
    bg_url = bg_path if bg_path.startswith("http") else _motion_output_url(bg_path)
    md1_url = md1 if md1.startswith("http") else _motion_output_url(md1)
    md2_url = None
    if dual and md2:
        md2_url = md2 if md2.startswith("http") else _motion_output_url(md2)

    payload = {
        "characters": char_payload,
        "background_video": bg_url,
        "motion_data": md1_url,
        "motion_data_2": md2_url,
        "duration_sec": duration_sec,
        "fps": request.form.get("fps") or None,
        "analysis_job_id": (request.form.get("analysis_job_id") or "").strip() or None,
        "cost": cost,
        "is_admin": current_user.is_admin,
    }
    return jsonify(async_payload(enqueue(studio_jobs, current_user.id, "motion_retarget", payload)))


@app.route("/studios/percfectmotion/build-character-preview", methods=["POST"])
@login_required
def motion_build_character_preview():
    """Step 1: first front photo only · 1 credit. User reviews before the 50-credit pack."""
    reset_daily_if_needed(current_user.id)
    res = supabase.table("users").select(
        "picture_credits,video_credits,images_today"
    ).eq("id", current_user.id).single().execute()
    u = res.data or {}
    bal = credit_balance(u)
    if not current_user.is_admin and bal < 1:
        return jsonify({
            "error": f"First photo needs 1 credit — you have {bal}.",
            "needed": 1,
            "have": bal,
        }), 402

    char_video = (request.form.get("character_video") or "").strip()
    if not char_video:
        return jsonify({"error": "Missing character extract video."}), 400
    name = (request.form.get("name") or "Motion Character").strip()[:80]
    gender = (request.form.get("gender") or "").strip()

    # Prefer durable URL if already absolute (rehosted extract)
    cv = char_video if char_video.startswith("http") else _motion_output_url(char_video)
    payload = {
        "character_video": cv,
        "name": name,
        "gender": gender,
        "is_admin": current_user.is_admin,
    }
    return jsonify(async_payload(
        enqueue(studio_jobs, current_user.id, "motion_build_character_preview", payload)
    ))


@app.route("/studios/percfectmotion/build-character", methods=["POST"])
@login_required
def motion_build_character():
    """Step 2: approved front → sides + back + 360 · CHARACTER_PACK_CREDIT_COST credits.

    Only call after user liked the preview photo — avoids wasting 50 credits on bad fronts.
    """
    reset_daily_if_needed(current_user.id)
    res = supabase.table("users").select(
        "picture_credits,video_credits,images_today"
    ).eq("id", current_user.id).single().execute()
    u = res.data or {}
    pack_cost = CHARACTER_PACK_CREDIT_COST
    bal = credit_balance(u)
    if not current_user.is_admin and bal < pack_cost:
        return jsonify({
            "error": (
                f"Full pack (sides + back + 360) needs {pack_cost} credits — you have {bal}. "
                "Buy credits or redeem a coupon code."
            ),
            "needed": pack_cost,
            "have": bal,
        }), 402

    primary = (request.form.get("primary_image_url") or request.form.get("url") or "").strip()
    if not primary:
        return jsonify({
            "error": "Approve a first photo first (generate preview, then Approve pack).",
        }), 400
    name = (request.form.get("name") or "Motion Character").strip()[:80]
    gender = (request.form.get("gender") or "").strip()
    prompt = (request.form.get("prompt") or "").strip()
    seed_url = (request.form.get("seed_url") or "").strip()
    seed_urls_raw = (request.form.get("seed_urls") or "").strip()
    seed_urls = [s for s in seed_urls_raw.split(",") if s.strip()] if seed_urls_raw else []

    payload = {
        "primary_image_url": primary,
        "prompt": prompt,
        "name": name,
        "gender": gender,
        "seed_url": seed_url,
        "seed_urls": seed_urls,
        "is_admin": current_user.is_admin,
    }
    return jsonify(async_payload(enqueue(studio_jobs, current_user.id, "motion_build_character", payload)))


@app.route("/studios/percfectmotion/save-background", methods=["POST"])
@login_required
def motion_save_background():
    """Background plate → Studio photo fill-in-the-blanks → library Backgrounds + Arena.

    1 credit. Result is tagged for /api/my-library Backgrounds and Arena drag-drop.
    """
    reset_daily_if_needed(current_user.id)
    res = supabase.table("users").select(
        "picture_credits,video_credits,images_today"
    ).eq("id", current_user.id).single().execute()
    u = res.data or {}
    if not current_user.is_admin and credit_balance(u) < 1:
        return jsonify({
            "error": "Filling a background needs 1 credit.",
            "needed": 1,
            "have": credit_balance(u),
        }), 402

    bg_video = (request.form.get("background_video") or "").strip()
    if not bg_video:
        return jsonify({"error": "Missing background extract video."}), 400

    payload = {
        "background_video": _motion_output_url(bg_video),
        "is_admin": current_user.is_admin,
        "label": (request.form.get("label") or "Motion scene").strip()[:80],
    }
    return jsonify(async_payload(enqueue(studio_jobs, current_user.id, "motion_save_background", payload)))


STREETS_USER_AGENT = (
    "PercfectAI-GlobeSelect/1.0 (https://percfectai.com; support@percfectproposal.com)"
)
STREETS_BROWSER_UA = (
    "Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) AppleWebKit/537.36 "
    "(KHTML, like Gecko) Chrome/120.0.0.0 Safari/537.36"
)
STREETS_CAPTURE_WIDTH = 1280
STREETS_CAPTURE_HEIGHT = 720
STREETS_MIN_IMAGE_BYTES = 8000
STREETS_PREVIEW_WIDTH = 960
STREETS_PREVIEW_HEIGHT = 540
STREETS_PREVIEW_MIN_BYTES = 2500
_streets_chromium_ready = False


def _ensure_streets_chromium():
    """Install/locate Chromium on Render if the Docker layer was missed."""
    global _streets_chromium_ready
    if _streets_chromium_ready:
        return

    browsers_path = os.environ.get("PLAYWRIGHT_BROWSERS_PATH", "").strip()
    if browsers_path and browsers_path != "0":
        root = Path(browsers_path)
        if root.exists() and any(root.glob("chromium-*/chrome-linux/chrome")):
            _streets_chromium_ready = True
            return

    import subprocess
    import sys

    if not browsers_path:
        os.environ["PLAYWRIGHT_BROWSERS_PATH"] = "0"
    try:
        from playwright._impl._driver import compute_driver_executable

        driver = compute_driver_executable()
        subprocess.run(
            [sys.executable, driver, "install", "chromium"],
            check=False,
            capture_output=True,
            timeout=180,
        )
    except Exception:
        subprocess.run(
            [sys.executable, "-m", "playwright", "install", "chromium"],
            check=False,
            capture_output=True,
            timeout=180,
        )
    _streets_chromium_ready = True


def _streets_parse_view(data: dict):
    mode = (data.get("mode") or "streetview").strip().lower()
    if mode not in ("streetview", "street", "pano", ""):
        return None, ("Only Street View is allowed — no map or satellite.", 400)
    try:
        lat = float(data.get("lat"))
        lng = float(data.get("lng"))
    except (TypeError, ValueError):
        return None, ("Invalid map coordinates.", 400)
    heading = max(0, min(360, float(data.get("heading", 34))))
    pitch = max(-90, min(90, float(data.get("pitch", 10))))
    fov = max(10, min(120, float(data.get("fov", 90))))
    pano = (data.get("pano") or "").strip() or None
    return {
        "lat": lat,
        "lng": lng,
        "heading": heading,
        "pitch": pitch,
        "fov": fov,
        "pano": pano,
    }, None


def _streets_static_capture(data: dict, *, preview: bool = False):
    """Street View Static API — same pose as Maps JS iframe (second API key)."""
    if not GOOGLE_MAPS_SNAP_KEY:
        return None, None

    view, err = _streets_parse_view(data)
    if err:
        return None, err

    w = STREETS_PREVIEW_WIDTH if preview else STREETS_CAPTURE_WIDTH
    h = STREETS_PREVIEW_HEIGHT if preview else STREETS_CAPTURE_HEIGHT
    min_bytes = STREETS_PREVIEW_MIN_BYTES if preview else STREETS_MIN_IMAGE_BYTES
    params = {
        "size": f"{w}x{h}",
        "heading": view["heading"],
        "pitch": view["pitch"],
        "fov": view["fov"],
        "source": "outdoor",
        "key": GOOGLE_MAPS_SNAP_KEY,
    }
    if view["pano"]:
        params["pano"] = view["pano"]
    else:
        params["location"] = f"{view['lat']},{view['lng']}"

    try:
        resp = requests.get(
            "https://maps.googleapis.com/maps/api/streetview",
            params=params,
            timeout=45,
        )
    except requests.exceptions.RequestException:
        return None, ("Could not reach Google Street View Static API.", 502)

    if resp.status_code != 200 or not resp.content:
        return None, (
            "Snap demo key failed — enable Street View Static API on GOOGLE_MAPS_SNAP_DEMO_KEY.",
            400,
        )
    if len(resp.content) < min_bytes:
        return None, (
            "No Street View here — drag pegman to a blue street or try another spot.",
            400,
        )
    return resp.content, None


def _streets_capture(data: dict, *, preview: bool = False):
    """Demo key 2 — Street View Static API, same pose as iframe panorama."""
    image_bytes, err = _streets_static_capture(data, preview=preview)
    if image_bytes:
        return image_bytes, None
    if err:
        return None, err
    return None, (
        "Add GOOGLE_MAPS_SNAP_DEMO_KEY on Render (Street View Static API demo key).",
        503,
    )


def _streets_streetview_url(lat: float, lng: float, heading: float, pitch: float, fov: float) -> str:
    params = urllib.parse.urlencode({
        "api": "1",
        "map_action": "pano",
        "viewpoint": f"{lat},{lng}",
        "heading": heading,
        "pitch": pitch,
        "fov": fov,
    })
    return f"https://www.google.com/maps/@?{params}"


def _page_is_streetview(page) -> bool:
    """True only when Playwright landed on a panorama, not map/satellite."""
    url = (page.url or "").lower()
    if "map_action=pano" in url:
        return True
    if re.search(r"3a,\d+y", url) or "1e3" in url or "!1e1" in url or "!2e10" in url:
        return True
    try:
        if page.locator("canvas.widget-scene-canvas, #scene canvas, .widget-scene, canvas").count() > 0:
            return True
    except Exception:
        pass
    return False


def _streets_playwright_capture(data: dict, *, preview: bool = False):
    """Playwright fallback when GOOGLE_MAPS_SNAP_KEY is not configured."""
    view, err = _streets_parse_view(data)
    if err:
        return None, err
    lat, lng = view["lat"], view["lng"]
    heading, pitch, fov = view["heading"], view["pitch"], view["fov"]
    url = _streets_streetview_url(lat, lng, heading, pitch, fov)

    try:
        from playwright.sync_api import sync_playwright
    except ImportError:
        return None, ("Playwright is not available on the server.", 503)

    _ensure_streets_chromium()
    cap_w = STREETS_PREVIEW_WIDTH if preview else STREETS_CAPTURE_WIDTH
    cap_h = STREETS_PREVIEW_HEIGHT if preview else STREETS_CAPTURE_HEIGHT
    min_bytes = STREETS_PREVIEW_MIN_BYTES if preview else STREETS_MIN_IMAGE_BYTES
    jpeg_q = 78 if preview else 88
    wait_ms = 5500 if preview else 7000

    last_err = ("Could not capture Street View — try again.", 500)
    for attempt in range(2):
        browser = None
        try:
            with sync_playwright() as pw:
                browser = pw.chromium.launch(
                    headless=True,
                    args=[
                        "--disable-blink-features=AutomationControlled",
                        "--no-sandbox",
                        "--disable-dev-shm-usage",
                    ],
                )
                context = browser.new_context(
                    viewport={"width": cap_w, "height": cap_h},
                    user_agent=STREETS_BROWSER_UA,
                    locale="en-US",
                )
                page = context.new_page()
                page.goto(url, wait_until="domcontentloaded", timeout=60_000)
                page.wait_for_timeout(wait_ms if attempt == 0 else wait_ms + 4000)
                if not _page_is_streetview(page):
                    last_err = (
                        "Street View only — no coverage at this spot. "
                        "Search a city street or famous landmark.",
                        400,
                    )
                    browser.close()
                    continue
                page.evaluate("""() => {
                    document.querySelectorAll(
                        'header, [role="banner"], .scene-footer, #minimap, .app-viewcard-strip'
                    ).forEach(el => { el.style.visibility = 'hidden'; });
                }""")
                page.wait_for_timeout(400)
                image_bytes = page.screenshot(type="jpeg", quality=jpeg_q)
                browser.close()
                browser = None
                if image_bytes and len(image_bytes) >= min_bytes:
                    return image_bytes, None
                last_err = (
                    "No Street View here — search a city street or famous landmark.",
                    400,
                )
        except Exception as exc:
            app.logger.exception("Street View capture failed: %s", exc)
            if browser:
                try:
                    browser.close()
                except Exception:
                    pass
            last_err = ("Could not capture Street View — try again.", 500)
    return None, last_err


def _streets_capture_via_worker(data: dict, *, preview: bool = False):
    """Run Playwright in a child process so gunicorn does not fight the browser."""
    import subprocess
    import sys
    import tempfile

    with tempfile.NamedTemporaryFile("w", suffix=".json", delete=False) as tmp:
        json.dump(data, tmp)
        payload_path = tmp.name
    cmd = [sys.executable, str(Path(__file__).resolve().parent / "scripts" / "street_capture_worker.py")]
    if preview:
        cmd.append("--preview")
    cmd.append(payload_path)
    try:
        proc = subprocess.run(cmd, capture_output=True, text=True, timeout=150)
        raw = (proc.stdout or "").strip()
        if not raw:
            app.logger.error("Street worker empty output stderr=%s", proc.stderr[:500])
            return None, ("Could not capture Street View — try again.", 500)
        result = json.loads(raw)
        if result.get("error"):
            return None, (result["error"], int(result.get("status", 500)))
        image_b64 = result.get("image_b64")
        if not image_b64:
            return None, ("Could not capture Street View — try again.", 500)
        return base64.b64decode(image_b64), None
    except subprocess.TimeoutExpired:
        return None, ("Street View capture timed out — try again.", 504)
    except Exception as exc:
        app.logger.exception("Street worker failed: %s", exc)
        return None, ("Could not capture Street View — try again.", 500)
    finally:
        try:
            os.unlink(payload_path)
        except OSError:
            pass


@app.route("/studios/percfect-globe-snap")
@app.route("/studios/percfect-globe-snap/<path:_unused>")
def percfect_globe_snap_hidden(_unused=None):
    """Globe Snap hidden — kept in repo only; not linked anywhere."""
    abort(404)


@app.route("/studios/take-it-to-the-streets")
@app.route("/studios/take-it-to-the-streets/<path:_unused>")
def take_it_to_the_streets_redirect(_unused=None):
    """Retired — Globe Select lives on The Arena."""
    return redirect(url_for("percfect_arena"))


@app.route("/studios/percfectcharacter/arena/street-picker")
def arena_street_picker():
    """Google Maps JS iframe picker; snap uses GOOGLE_MAPS_SNAP_KEY (Static API)."""
    return render_template(
        "arena_street_picker.html",
        maps_iframe_key=GOOGLE_MAPS_IFRAME_KEY,
        maps_configured=bool(GOOGLE_MAPS_IFRAME_KEY),
        snap_configured=bool(GOOGLE_MAPS_SNAP_KEY),
    )


@app.route("/studios/percfectcharacter/arena/street-search")
def arena_street_search():
    q = (request.args.get("q") or "").strip()
    if len(q) < 2:
        return jsonify([])
    try:
        resp = requests.get(
            "https://nominatim.openstreetmap.org/search",
            params={"q": q, "format": "json", "limit": 6},
            headers={"User-Agent": STREETS_USER_AGENT},
            timeout=12,
        )
        return jsonify(resp.json()), resp.status_code
    except requests.exceptions.RequestException:
        return jsonify({"error": "Place search unavailable — try again."}), 502


@app.route("/studios/percfectcharacter/arena/street-preview")
def arena_street_preview():
    """Server-rendered Street View preview (Google blocks iframe embed)."""
    data = {
        "lat": request.args.get("lat"),
        "lng": request.args.get("lng"),
        "heading": request.args.get("heading", 34),
        "pitch": request.args.get("pitch", 10),
        "fov": request.args.get("fov", 90),
        "mode": "streetview",
    }
    image_bytes, err = _streets_capture(data, preview=True)
    if err:
        return jsonify({"error": err[0]}), err[1]
    return Response(image_bytes, mimetype="image/jpeg")


@app.route("/studios/percfectcharacter/arena/street-capture", methods=["POST"])
def arena_street_capture():
    data = request.get_json(silent=True) or {}
    image_bytes, err = _streets_capture(data, preview=False)
    if err:
        return jsonify({"error": err[0]}), err[1]
    b64 = base64.b64encode(image_bytes).decode("ascii")
    return jsonify({
        "image": f"data:image/jpeg;base64,{b64}",
        "filename": "globe-select.jpg",
    })


@app.route("/studios/percfectcharacter/arena/generate", methods=["POST"])
@login_required
def arena_generate():
    reset_daily_if_needed(current_user.id)
    res = supabase.table("users").select("picture_credits,video_credits,videos_today").eq("id", current_user.id).single().execute()
    user_data = res.data

    ids = [i.strip() for i in request.form.get("character_ids", "").split(",") if i.strip()]
    action = request.form.get("action", "")
    if len(ids) < 2:
        return jsonify({"error": "Pick at least 2 characters."}), 400
    if len(ids) > 3:
        return jsonify({"error": "The Arena supports up to 3 characters."}), 400

    bg_mode = request.form.get("bg_mode", "none")
    scene = None
    bg_image = None
    if bg_mode == "preset":
        preset = ARENA_BG_BY_KEY.get(request.form.get("bg_preset", ""))
        if preset:
            scene = preset.get("scene")
            bg_image = _load_background_image(preset["key"])
    elif bg_mode == "text":
        scene = request.form.get("bg_text", "").strip() or None
    elif bg_mode == "upload":
        f = request.files.get("bg_file")
        if f and f.filename:
            try:
                bg_image = _load_image_any(_file_to_data_uri(f))
            except Exception:
                return jsonify({"error": "Couldn't read that background image."}), 400

    custom_action = (request.form.get("custom_action") or request.form.get("custom_prompt") or "").strip()
    if not action and custom_action:
        action = "custom"
    if not action:
        return jsonify({"error": "Pick an interaction or write a custom one."}), 400
    if (action or "").strip().lower() == "custom":
        if len(custom_action) < 8:
            return jsonify({"error": "Describe your custom interaction (a short sentence is enough)."}), 400
        if len(custom_action) > 500:
            custom_action = custom_action[:500]

    try:
        duration = int(request.form.get("duration", 6))
    except (TypeError, ValueError):
        duration = 6
    duration = max(5, min(15, duration))
    adult_surcharge = arena_adult_surcharge(action)
    cost = video_cost(duration) + adult_surcharge
    bal = _user_credits(user_data)
    if not current_user.is_admin and bal < cost:
        err_extra = f" (+{adult_surcharge})" if adult_surcharge else ""
        return jsonify({
            "error": f"This needs {cost} credits ({duration}s @ {VIDEO_CREDITS_PER_SECOND}/sec{err_extra}) — "
                     f"you have {bal}. Buy credits or redeem a coupon code.",
        }), 402

    cres = supabase.table("characters").select("*").in_("id", ids).eq("user_id", current_user.id).execute()
    rows = {str(c["id"]): c for c in (cres.data or [])}
    prompt, picked_action = arena_action_prompt(
        action, scene, rows=rows, ids=ids, custom_action=custom_action,
    )
    if not prompt:
        return jsonify({"error": "Pick an interaction or write a custom one."}), 400
    # Optional extra direction on top of a preset (not used for full custom)
    if (action or "").strip().lower() != "custom":
        extra = (request.form.get("custom_prompt") or "").strip()
        if extra and extra != custom_action:
            prompt = f"{prompt} Additional direction: {extra[:300]}"

    raw_vids = [v.strip() for v in (request.form.get("character_version_ids") or "").split(",")]
    primaries = _primaries_for_ids(rows, ids, raw_vids)
    if len(primaries) != len(ids):
        return jsonify({"error": "One or more characters could not be loaded."}), 400

    try:
        composite = composite_on_background(primaries, bg_image) if bg_image is not None \
            else composite_characters(primaries)
    except Exception as e:
        return jsonify({"error": str(e)}), 500

    payload = {
        "prompt": prompt,
        "composite": _persist_data_uri(composite),
        "duration": duration,
        "cost": cost,
        "is_admin": current_user.is_admin,
    }
    if is_lewd_random_action(action):
        payload["lewd_pick"] = picked_action
    job_id = enqueue(studio_jobs, current_user.id, "arena", payload)
    resp = async_payload(job_id)
    if is_lewd_random_action(action):
        resp["lewd_pick"] = picked_action
    return jsonify(resp)




@app.route("/percfectstudios/princess-batch", methods=["POST"])
@login_required
def princess_batch():
    """Legacy alias — same as perchance-generate (Playwright removed)."""
    return perchance_generate()


# ── Princess studio APIs ──────────────────────────────────

@app.route("/percfectstudios/princess-queue", methods=["POST"])
@login_required
def princess_queue():
    """Queue a Mac bot job: select princess → 18+ → Generate → blurred upload."""
    blocked = _princess_disabled_response()
    if blocked:
        return blocked
    princess_raw = (request.form.get("princess") or "").strip()
    princess_key = normalize_princess_key(princess_raw) if princess_raw else "Jasmine"
    count = min(10, max(1, int(request.form.get("count") or PRINCESS_DEFAULT_COUNT)))
    job_id = str(uuid.uuid4())
    job = {
        "id": job_id,
        "user_id": current_user.id,
        "princess": princess_key,
        "count": count,
        "status": "pending",
        "results": [],
        "error": None,
        "created_at": datetime.datetime.utcnow().isoformat(),
    }
    try:
        _save_princess_job(job)
    except Exception as e:
        return jsonify({"error": f"Could not queue job: {e}"}), 500
    return jsonify({"job_id": job_id, "status": "pending", "count": count, "princess": princess_key})


@app.route("/percfectstudios/princess-queue/<job_id>", methods=["GET"])
@login_required
def princess_queue_status(job_id: str):
    job = _load_princess_job(job_id)
    if not job or job.get("user_id") != current_user.id:
        return jsonify({"error": "Job not found."}), 404
    results = _job_results_for_user(int(job["user_id"]), job.get("created_at", ""))
    status = "pending"
    if _job_marker_exists(job_id, "done"):
        status = "done"
    elif _job_marker_exists(job_id, "failed"):
        status = "failed"
    elif _job_marker_exists(job_id, "claimed"):
        status = "processing"
    job = {**job, "status": status, "results": results}
    if status == "done" or len(results) >= int(job.get("count") or 1):
        job["status"] = "done"
    return jsonify(job)


@app.route("/percfectstudios/bot/job-next", methods=["GET"])
def bot_job_next():
    if not _bot_secret_ok():
        return jsonify({"error": "Forbidden."}), 403
    try:
        for job in _list_princess_jobs():
            job_id = job.get("id")
            if not job_id or job.get("status") != "pending":
                continue
            results = _job_results_for_user(int(job["user_id"]), job.get("created_at", ""))
            if len(results) >= int(job.get("count") or 1):
                continue
            job["status"] = "processing"
            return jsonify({"job": job})
        return jsonify({"job": None})
    except Exception as e:
        app.logger.exception("bot_job_next failed")
        return jsonify({"job": None})


@app.route("/percfectstudios/bot/job-upload", methods=["POST"])
def bot_job_upload():
    if not _bot_secret_ok():
        return jsonify({"error": "Forbidden."}), 403
    job_id = (request.form.get("job_id") or "").strip()
    job = _load_princess_job(job_id) if job_id else None
    if not job:
        return jsonify({"error": "Job not found."}), 404
    image_data = (request.form.get("image_data") or "").strip()
    if not image_data.startswith("data:"):
        return jsonify({"error": "image_data required."}), 400
    _header, _comma, b64 = image_data.partition(",")
    image_bytes = base64.b64decode(b64)
    princess = job.get("princess") or "Princess"
    stored = _perchance_store_generation_for_user(
        int(job["user_id"]),
        f"Percfect Princess — {princess}",
        image_bytes,
    )
    return jsonify(stored)


@app.route("/percfectstudios/bot/job-done", methods=["POST"])
def bot_job_done():
    if not _bot_secret_ok():
        return jsonify({"error": "Forbidden."}), 403
    data = request.get_json(silent=True) or {}
    job_id = (data.get("job_id") or request.form.get("job_id") or "").strip()
    job = _load_princess_job(job_id) if job_id else None
    if not job:
        return jsonify({"error": "Job not found."}), 404
    status = data.get("status") or request.form.get("status") or "done"
    try:
        marker = "done" if status == "done" else "failed"
        _write_job_marker(job_id, marker, {
            "id": job_id,
            "status": status,
            "error": data.get("error"),
            "finished_at": datetime.datetime.utcnow().isoformat(),
        })
    except Exception:
        pass
    return jsonify({"ok": True, "job_id": job_id, "status": status})


@app.route("/percfectstudios/percper-generate", methods=["POST"])
@login_required
def percper_generate():
    return perchance_generate()


@app.route("/percfectstudios/perchance-generate", methods=["POST"])
@login_required
def perchance_generate():
    """Princess image batch — blurred previews hosted on site; unlock costs credits."""
    blocked = _princess_disabled_response()
    if blocked:
        return blocked
    princess_raw = (request.form.get("princess") or "").strip()
    princess_key = normalize_princess_key(princess_raw) if princess_raw else ""
    prompt = (request.form.get("prompt") or "").strip()

    try:
        if princess_raw:
            count = min(10, max(1, int(request.form.get("count") or PRINCESS_DEFAULT_COUNT)))
            prompts = build_princess_prompts(princess_key, count)
        else:
            if not prompt:
                return jsonify({"error": "Prompt is required."}), 400
            ratio = (request.form.get("ratio") or "1024x1024").lower().replace(" ", "")
            if "x" in ratio:
                w_s, h_s = ratio.split("x", 1)
                width, height = int(w_s), int(h_s)
            else:
                width, height = 1024, 1024
            count = min(4, max(1, int(request.form.get("count") or 1)))
            prompts = [prompt] * count
            neg = ""

        results = []
        errors = []
        downloaded: list[tuple[str, bytes]] = []

        for idx, item_prompt in enumerate(prompts):
            try:
                if princess_raw:
                    image_bytes = _generate_princess_backend(item_prompt)
                else:
                    image_bytes = _generate_perchance(item_prompt, width, height, neg)
                downloaded.append((item_prompt, image_bytes))
            except Exception as item_err:
                errors.append(_user_facing_gen_error(str(item_err)))

        for item_prompt, image_bytes in downloaded:
            try:
                results.append(_perchance_store_generation(item_prompt, image_bytes))
            except Exception as item_err:
                errors.append(_user_facing_gen_error(str(item_err)))

        if not results:
            msg = errors[0] if errors else "Generation failed."
            return jsonify({"error": _user_facing_gen_error(msg)}), 500

        payload = {
            "results": results,
            "source": "princess" if princess_raw else "custom",
        }
        if princess_raw:
            payload["princess"] = princess_key
            if len(results) < count:
                payload["partial"] = True
        if len(results) == 1:
            payload["preview_url"] = results[0]["preview_url"]
            payload["generation_id"] = results[0]["generation_id"]
        if errors:
            payload["partial_errors"] = errors
        return jsonify(payload)

    except Exception as e:
        return jsonify({"error": _user_facing_gen_error(str(e))}), 500


@app.route("/percfectstudios/preview-capture", methods=["POST"])
@login_required
def preview_capture():
    """Download a studio image and store blurred preview for paywall."""
    blocked = _princess_disabled_response()
    if blocked:
        return blocked
    image_url = (request.form.get("image_url") or "").strip()
    image_data = (request.form.get("image_data") or "").strip()

    try:
        if image_data.startswith("data:"):
            _header, _comma, b64 = image_data.partition(",")
            image_bytes = base64.b64decode(b64)
        elif image_url:
            if not _is_allowed_perchance_image_url(image_url):
                return jsonify({"error": "Invalid image source."}), 400
            resp = requests.get(image_url, timeout=120, headers={"User-Agent": "PercfectStudios/1.0"})
            if not resp.ok:
                return jsonify({"error": f"Could not fetch image ({resp.status_code})."}), 502
            content_type = (resp.headers.get("content-type") or "").lower()
            if "image" not in content_type and not image_url.lower().split("?")[0].endswith(
                (".jpg", ".jpeg", ".png", ".webp")
            ):
                return jsonify({"error": "URL did not return an image."}), 400
            image_bytes = resp.content
        else:
            return jsonify({"error": "image_url required."}), 400

        prompt = "Percfect Princess Studio"
        result = _perchance_store_generation(prompt, image_bytes, source_url=image_url)
        return jsonify(result)
    except Exception as e:
        return jsonify({"error": str(e)}), 500


@app.route("/percfectstudios/perchance-capture", methods=["POST"])
@login_required
def perchance_capture_alias():
    """Legacy alias — same as preview-capture."""
    return preview_capture()


@app.route("/percfectstudios/my-previews")
@login_required
def my_previews():
    """Recent hosted perchance previews for the logged-in user."""
    blocked = _princess_disabled_response()
    if blocked:
        return blocked
    try:
        res = supabase.table("generations").select("id, preview_url, unlocked, created_at")\
            .eq("user_id", current_user.id)\
            .eq("source", "perchance")\
            .order("created_at", desc=True)\
            .limit(50)\
            .execute()
        return jsonify({"previews": res.data or []})
    except Exception as e:
        return jsonify({"error": str(e)}), 500


@app.route("/percfectstudios/preview-unlock", methods=["POST"])
@login_required
def preview_unlock():
    """Charge 1 picture credit and return a signed download URL for the original."""
    blocked = _princess_disabled_response()
    if blocked:
        return blocked
    gen_id = (request.form.get("generation_id") or "").strip()
    if not gen_id:
        return jsonify({"error": "generation_id required."}), 400

    res = supabase.table("generations").select("*")\
        .eq("id", gen_id).eq("user_id", current_user.id)\
        .eq("source", "perchance").maybe_single().execute()
    gen = res.data
    if not gen:
        return jsonify({"error": "Generation not found."}), 404

    if gen.get("unlocked"):
        return jsonify({"url": _rehost_download_url(int(gen_id))})

    credits_res = supabase.table("users").select("picture_credits")\
        .eq("id", current_user.id).single().execute()
    credits = (credits_res.data or {}).get("picture_credits", 0)
    if not current_user.is_admin and credits < 1:
        return jsonify({"error": "You need 1 image credit to unlock this."}), 402

    if not current_user.is_admin:
        supabase.table("users").update({"picture_credits": credits - 1})\
            .eq("id", current_user.id).execute()

    supabase.table("generations").update({"unlocked": True})\
        .eq("id", gen_id).execute()

    return jsonify({"url": _rehost_download_url(int(gen_id))})


@app.route("/percfectstudios/perchance-unlock", methods=["POST"])
@login_required
def perchance_unlock_alias():
    """Legacy alias — same as preview-unlock."""
    return preview_unlock()


@app.route("/percfectstudios/preview-download-zip", methods=["POST"])
@login_required
def preview_download_zip():
    """Zip unlocked originals for private-page batch download."""
    import zipfile

    blocked = _princess_disabled_response()
    if blocked:
        return blocked

    raw_ids = (request.form.get("generation_ids") or "").strip()
    if not raw_ids:
        return jsonify({"error": "No images selected."}), 400

    id_list = [int(p) for p in raw_ids.replace(" ", "").split(",") if p.isdigit()]
    if not id_list:
        return jsonify({"error": "No valid image IDs."}), 400

    rows = []
    locked = []
    for gen_id in id_list:
        res = supabase.table("generations").select("*")\
            .eq("id", gen_id).eq("user_id", current_user.id)\
            .eq("source", "perchance").maybe_single().execute()
        gen = res.data
        if not gen:
            continue
        if not gen.get("unlocked") and not current_user.is_admin:
            locked.append(gen_id)
            continue
        rows.append(gen)

    if locked:
        return jsonify({"error": f"Unlock {len(locked)} selected image(s) first (1 credit each)."}), 402
    if not rows:
        return jsonify({"error": "No unlocked images to download."}), 404

    buf = BytesIO()
    with zipfile.ZipFile(buf, "w", zipfile.ZIP_DEFLATED) as zf:
        for i, gen in enumerate(rows, 1):
            path = gen.get("output_url") or ""
            if not path:
                continue
            try:
                data = supabase.storage.from_("originals").download(path)
                zf.writestr(f"princess_{i}.jpg", data)
            except Exception:
                pass
    if not buf.tell():
        return jsonify({"error": "Could not build zip."}), 500

    buf.seek(0)
    return Response(
        buf.getvalue(),
        mimetype="application/zip",
        headers={"Content-Disposition": 'attachment; filename="percfect-princess.zip"'},
    )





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
        res = supabase.table("users").select("picture_credits,video_credits").eq("id", current_user.id).single().execute()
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
        "picture_credits,video_credits,videos_today"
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
            "error": f"A fight needs {cost} credits — you have {bal}. Buy credits or redeem a coupon code.",
            "needed": cost,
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
        "picture_credits,video_credits,images_today"
    ).eq("id", current_user.id).single().execute()
    user_data = res.data or {}
    bal = _user_credits(user_data)
    if not current_user.is_admin and bal < 1:
        return jsonify({"error": f"No credits remaining (you have {bal}). Buy credits or redeem a coupon code."}), 402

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
            return jsonify({"error": "No credits remaining."}), 402

    images = ["data:image/jpeg;base64," + base64.b64encode(b).decode() for b in results]
    return jsonify({"ok": True, "count": len(images), "images": images,
                    "split_detected": len(images) > 1})


@app.route("/studios/picturepercfect/generate-logo", methods=["POST"])
@login_required
def picture_percfect_generate_logo():
    """Generate a watermark logo with AI (1 credit) — same engine as image gen."""
    reset_daily_if_needed(current_user.id)
    res = supabase.table("users").select(
        "picture_credits,video_credits,images_today"
    ).eq("id", current_user.id).single().execute()
    user_data = res.data or {}
    bal = _user_credits(user_data)
    if not current_user.is_admin and bal < 1:
        return jsonify({"error": f"No credits remaining (you have {bal})."}), 402

    brand = request.form.get("brand", "").strip()
    style = request.form.get("logo_style", "clean minimal").strip()
    if not brand:
        return jsonify({"error": "Tell us the brand/name for the logo."}), 400

    prompt = (f"professional watermark logo for '{brand}', {style} style, "
              f"high contrast, legible text, simple shapes, "
              f"designed to overlay on photos, plain solid background")
    payload = {"prompt": prompt, "is_admin": current_user.is_admin}
    return jsonify(async_payload(enqueue(studio_jobs, current_user.id, "picture_logo", payload)))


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


if __name__ == "__main__":
    app.run(host="0.0.0.0", port=int(os.environ.get("PORT", 5000)), debug=True)
