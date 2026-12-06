"""Character pricing / version / prompt helpers. Recovered from app.py @ 39f2dd9^
(deleted in 39f2dd9 "Remove Princess generator section")."""
import json

from card_progress import character_card_progress
from credit_wallet import STANDARD_IMAGE_CREDITS as IMAGE_CREDIT_COST, video_cost
from app_shared import app_attr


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


CHARACTER_SPIN_DURATION_SEC = 6


def character_pack_credit_cost() -> int:
    """Pack buy = 1 img + 6s 480p video credits (snapshots free after spin)."""
    return int(IMAGE_CREDIT_COST) + int(video_cost(CHARACTER_SPIN_DURATION_SEC))


VERSION_FULL_COST = 100   # outfit / look → Version 2+ on SAME player card


VERSION_SPLIT_COST = 300


def user_facing_character_prompt(prompt: str) -> str:
    """Strip internal engine templates so roster/profile never show secret sauce text.

    Stored rows often have full xAI prompts ('Transform the character…'). Customers
    should only see their short description (or nothing).
    """
    import re

    p = (prompt or "").strip()
    if not p:
        return ""
    CHARACTER_PROMPT = app_attr("CHARACTER_PROMPT")  # defined in app.py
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


# ── Character row helpers (moved from percfect_characters.py before it was deleted) ──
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
