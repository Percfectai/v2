"""Trading-card constants/helpers recovered from app.py @ 665ab5e^ (deleted in 665ab5e)."""
import os, re, json, time, uuid, base64, hashlib, random, datetime
from io import BytesIO
from pathlib import Path
import requests
from app_shared import app, supabase
try:
    from PIL import Image, ImageDraw
except Exception:  # Pillow optional at import time
    Image = ImageDraw = None


TRADING_CARD_LOGO_PATH = "static/assets/brand/percfect_logo_crowned_p.png"


TRADING_CARD_BUY_CREDITS = 300


CARD_STATIC_CREDITS = 20   # save static card image


CARD_SPIN_CREDITS = 50     # save spinning card (uses character 360)


CARD_THEMES = (
    {"key": "princess", "label": "Princess", "layout": "tcg", "series": "PRINCESS SERIES",
     "outer": "#f0c14a", "mid": "#b8860b", "inner": "#ffe566",
     "bg1": "#831843", "bg2": "#1a0510", "accent": "#f9a8d4",
     "name_color": "#1a1a1a", "stat_border": "#c9a227",
     "scene": "/static/assets/cards/themes/princess/scene.jpg"},
    {"key": "dc", "label": "DC", "layout": "vintage", "series": "DC SERIES",
     "outer": "#0a0a0a", "mid": "#1e3a5f", "inner": "#f5f0e6",
     "bg1": "#0c1445", "bg2": "#050810", "accent": "#3b82f6",
     "name_color": "#ffffff", "stat_border": "#1e3a5f",
     "scene": "/static/assets/cards/themes/dc/scene.jpg"},
    {"key": "marvel", "label": "Marvel", "layout": "vintage", "series": "MARVEL SERIES",
     "outer": "#0a0a0a", "mid": "#7f1d1d", "inner": "#f5f0e6",
     "bg1": "#450a0a", "bg2": "#1a0505", "accent": "#ef4444",
     "name_color": "#ffffff", "stat_border": "#7f1d1d",
     "scene": "/static/assets/cards/themes/marvel/scene.jpg"},
    {"key": "villain", "label": "Villain", "layout": "vintage", "series": "VILLAIN SERIES",
     "outer": "#0a0a0a", "mid": "#4c1d95", "inner": "#86efac",
     "bg1": "#2e1065", "bg2": "#0a0514", "accent": "#a3e635",
     "name_color": "#f5f0e6", "stat_border": "#4c1d95",
     "scene": "/static/assets/cards/themes/villain/scene.jpg"},
    {"key": "nintendo", "label": "Nintendo", "layout": "vintage", "series": "NINTENDO SERIES",
     "outer": "#0a0a0a", "mid": "#dc2626", "inner": "#fef08a",
     "bg1": "#14532d", "bg2": "#0a1f14", "accent": "#facc15",
     "name_color": "#ffffff", "stat_border": "#dc2626",
     "scene": "/static/assets/cards/themes/nintendo/scene.jpg"},
    {"key": "got", "label": "Game of Thrones", "layout": "legend", "series": "WESTEROS SERIES",
     "outer": "#c9a227", "mid": "#1a1a1a", "inner": "#e8c547",
     "bg1": "#6a6a70", "bg2": "#3a3a42", "accent": "#c9a227",
     "name_color": "#ffffff", "stat_border": "#c9a227",
     "scene": "/static/assets/cards/themes/got/scene.jpg"},
    {"key": "vintage", "label": "Vintage Series", "layout": "vintage", "series": "VINTAGE SERIES",
     "outer": "#0a0a0a", "mid": "#2a2a2a", "inner": "#f5f0e6",
     "bg1": "#e76f51", "bg2": "#1a1a1e", "accent": "#f0c14a",
     "name_color": "#ffffff", "stat_border": "#1a1a1a",
     "scene": "/static/assets/cards/themes/vintage/scene.jpg"},
    {"key": "throne", "label": "Throne", "layout": "legend", "series": "THRONE SERIES",
     "outer": "#c9a227", "mid": "#1a1a1a", "inner": "#e8c547",
     "bg1": "#3a3a42", "bg2": "#121218", "accent": "#c9a227",
     "name_color": "#ffffff", "stat_border": "#c9a227",
     "scene": "/static/assets/cards/themes/throne/scene.jpg"},
    {"key": "colosseum", "label": "Colosseum", "layout": "legend", "series": "ARENA SERIES",
     "outer": "#c9a227", "mid": "#3d2e22", "inner": "#f5e0b8",
     "bg1": "#5c4330", "bg2": "#1a120c", "accent": "#e8a54b",
     "name_color": "#fff6ea", "stat_border": "#c9a227",
     "scene": "/static/assets/cards/themes/colosseum/scene.jpg"},
    {"key": "castle", "label": "Castle", "layout": "tcg", "series": "CASTLE SERIES",
     "outer": "#f0c14a", "mid": "#6b5b3a", "inner": "#ffe566",
     "bg1": "#3a2a18", "bg2": "#120e08", "accent": "#f0c14a",
     "name_color": "#ffffff", "stat_border": "#c9a227",
     "scene": "/static/assets/cards/themes/castle/scene.jpg"},
    {"key": "forest", "label": "Forest", "layout": "tcg", "series": "FOREST SERIES",
     "outer": "#86efac", "mid": "#14532d", "inner": "#bbf7d0",
     "bg1": "#14532d", "bg2": "#052e16", "accent": "#4ade80",
     "name_color": "#ffffff", "stat_border": "#22c55e",
     "scene": "/static/assets/cards/themes/forest/scene.jpg"},
    {"key": "beach", "label": "Beach", "layout": "vintage", "series": "BEACH SERIES",
     "outer": "#38bdf8", "mid": "#0c4a6e", "inner": "#e0f2fe",
     "bg1": "#0369a1", "bg2": "#0c1929", "accent": "#7dd3fc",
     "name_color": "#ffffff", "stat_border": "#0ea5e9",
     "scene": "/static/assets/cards/themes/beach/scene.jpg"},
    {"key": "neon_city", "label": "Neon City", "layout": "vintage", "series": "NEON SERIES",
     "outer": "#e879f9", "mid": "#4a044e", "inner": "#f5d0fe",
     "bg1": "#701a75", "bg2": "#1a0a1e", "accent": "#f0abfc",
     "name_color": "#ffffff", "stat_border": "#d946ef",
     "scene": "/static/assets/cards/themes/neon_city/scene.jpg"},
    {"key": "space", "label": "Space", "layout": "vintage", "series": "COSMOS SERIES",
     "outer": "#a78bfa", "mid": "#1e1b4b", "inner": "#ddd6fe",
     "bg1": "#312e81", "bg2": "#0c0a1a", "accent": "#c4b5fd",
     "name_color": "#ffffff", "stat_border": "#8b5cf6",
     "scene": "/static/assets/cards/themes/space/scene.jpg"},
    {"key": "urban", "label": "Urban", "layout": "vintage", "series": "STREET SERIES",
     "outer": "#94a3b8", "mid": "#1e293b", "inner": "#e2e8f0",
     "bg1": "#334155", "bg2": "#0f172a", "accent": "#cbd5e1",
     "name_color": "#ffffff", "stat_border": "#64748b",
     "scene": "/static/assets/cards/themes/urban/scene.jpg"},
    {"key": "snow_white", "label": "Snow Forest", "layout": "tcg", "series": "PRINCESS SERIES",
     "outer": "#f0c14a", "mid": "#b8860b", "inner": "#ffe566",
     "bg1": "#14532d", "bg2": "#052e16", "accent": "#f9a8d4",
     "name_color": "#1a1a1a", "stat_border": "#c9a227",
     "scene": "/static/assets/cards/themes/snow_white/scene.jpg"},
)


CARD_THEMES_BY_KEY = {t["key"]: t for t in CARD_THEMES}


CARD_FRAMES = tuple({"key": t["key"], "label": t["label"]} for t in CARD_THEMES)


CARD_RARITIES = (
    {"key": "common", "label": "Matte"},
    {"key": "rare", "label": "Holo"},
    {"key": "ultimate", "label": "Very Rare · Fire"},
    {"key": "mythic", "label": "Mythic · Inferno"},
)


def _card_theme(key: str) -> dict:
    k = (key or "princess").strip().lower()
    # legacy color-only keys → nearest franchise pack
    legacy = {
        "pokemon": "nintendo", "custom": "vintage", "baseball": "vintage",
        "hero": "vintage", "collector": "marvel", "classic": "vintage",
        "royal": "got", "enchantress": "princess", "temptress": "villain",
        "mythic": "marvel", "neon": "neon_city", "dark": "villain", "arena": "colosseum",
        "legend": "got", "loading": "vintage", "westeros": "got",
    }
    k = legacy.get(k, k)
    return CARD_THEMES_BY_KEY.get(k) or CARD_THEMES_BY_KEY.get("princess") or CARD_THEMES[0]


def _hex_rgba(hex_color: str, alpha: int = 255):
    h = (hex_color or "#ffffff").lstrip("#")
    if len(h) == 3:
        h = "".join(c * 2 for c in h)
    try:
        r, g, b = int(h[0:2], 16), int(h[2:4], 16), int(h[4:6], 16)
    except Exception:
        r, g, b = 255, 193, 7
    return (r, g, b, max(0, min(255, int(alpha))))


def _trading_card_stats_for_gender(gender: str, seed: str, theme_key: str = "") -> dict:
    """Deterministic card stats 0–50 (handoff lock). Level is separate combat tier.

    Men: Attack · Defence · Speed · Swag
    Women: Attack · Defence · Beauty · Seduction
    Villains: Attack · Defence · Deviousness · Swag (Swag last)
    """
    import hashlib

    g = (gender or "").strip().lower()
    t = (theme_key or "").strip().lower()
    is_f = g in ("female", "f", "woman", "girl", "she")
    is_villain = t in ("villain", "dark", "temptress")
    if is_villain:
        keys = ["Attack", "Defence", "Deviousness", "Swag"]
    elif is_f:
        keys = ["Attack", "Defence", "Beauty", "Seduction"]
    else:
        keys = ["Attack", "Defence", "Speed", "Swag"]
    out = {}
    for i, k in enumerate(keys):
        h = hashlib.sha256(f"{seed}|{k}|{i}".encode()).hexdigest()
        out[k] = int(h[:8], 16) % 51  # 0–50
    return out


def character_card_stats(char_id, name: str, gender: str, theme_key: str = "") -> dict:
    """Card stats for Trading Cards + Battle Cards (same seed)."""
    return _trading_card_stats_for_gender(
        gender, f"{char_id}|{name or ''}", theme_key=theme_key
    )


CARD_BATTLE_XP = {
    (1, 1): (200, 50), (1, 2): (400, 25), (1, 3): (800, 25), (1, 4): (1600, 25),
    (2, 1): (150, 75), (2, 2): (200, 50), (2, 3): (400, 25), (2, 4): (800, 25),
    (3, 1): (100, 100), (3, 2): (150, 75), (3, 3): (200, 50), (3, 4): (400, 25),
    (4, 1): (75, 125), (4, 2): (100, 100), (4, 3): (150, 75), (4, 4): (200, 50),
}


def character_card_serial(char_id, name: str = "", edition: int = 99) -> tuple:
    """Card corner number 1–99, deterministic per character.

    Returns (number, edition). Display is just the number (e.g. "03"), not "out of 500".
    """
    import hashlib

    edition = max(1, min(99, int(edition or 99)))
    h = hashlib.sha256(f"percfect-card|{char_id}|{name or ''}".encode()).hexdigest()
    n = 1 + (int(h[:8], 16) % edition)
    return n, edition


def _format_card_serial(number: int, edition: int = 99) -> str:
    """Corner mark only — e.g. '03' (never 'Nº 003 / 500')."""
    n = max(1, min(99, int(number or 1)))
    return f"{n:02d}"
