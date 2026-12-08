"""Helpers the studio job handlers need that used to live in app.py.

They were dropped from app.py during the blueprint split (last present in commit
1442af0) while studio_task_handlers.py still calls them through the `app` module,
so character / motion / princess-guest jobs failed with AttributeError. They are
restored here function by function (no whole-file restore) and resolved by
`studio_task_handlers._app()`. app.py stays thin.
"""
from __future__ import annotations

import datetime
import html
import logging
import os
import re
import uuid
from pathlib import Path

import requests
from flask import session

from app_shared import SUPABASE_URL, supabase
from card_progress import _card_level_from_xp, character_card_progress
from character_helpers import VERSIONS_META_FLAG, _default_motion_profile
from image_ref_tags import _normalize_image_ref_tags


class _Log:
    """Stand-in for the old `app.logger` calls: job threads have no Flask app context."""
    logger = logging.getLogger("percfect.studio")


app = _Log()


def _character_prompt() -> str:
    """CHARACTER_PROMPT is owned by app.py (Nick's prompt); read it lazily, never copy it."""
    import app as _app_module
    return _app_module.CHARACTER_PROMPT


GUEST_PRINCESS_DAILY_LIMIT = 5


CHARACTER_MULTI_REF_PROMPT = (
    "Using the reference images (addressed as <IMAGE_1>, <IMAGE_2>, …), redraw ONE "
    "consistent character as a clean high-quality 3D animated figure on a pure white "
    "background. Full body, casual standing pose. "
    "Combine identity from the references: prefer face/identity from <IMAGE_1>, "
    "and use later <IMAGE_N> tags for additional angles, outfit, or body detail when present. "
    "Do not invent a different person. High detail, sharp lines, consistent lighting, "
    "professional video-game character select render, no text, no watermark."
)


CHARACTER_SPIN_PROMPT = (
    "Product turntable video of a stylized 3D video-game character figure on a clean white "
    "studio background. Smooth slow 360-degree yaw rotation like a character select screen "
    "preview, one full revolution. Keep the same face, outfit, colors, and proportions from "
    "the reference image. No text, no watermark, no camera shake, family-friendly game art."
)


def build_motion_profile(image_url: str = None) -> dict:
    """Build roster motion_profile anchors for character mapping / skeletal align.

    Main Render app does not ship MediaPipe — returns geometric defaults suitable for
    full-body white-card ortho shots. Analyzer motion_data.json remains the dynamic track.
    """
    profile = _default_motion_profile()
    if image_url:
        profile["source_image"] = True
    return profile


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
            return _character_prompt()
        if user_desc:
            prompt += (
                f" Also apply these user details (keep identity/face consistent with "
                f"the reference photos): {user_desc}"
            )
        return prompt
    # No photo: their words, then Nick's prompt.
    base = (user_desc or "a character").rstrip(" .,;")
    return f"{base}. {_character_prompt()}"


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


def _award_card_xp(user_id, char_id, amount: int) -> dict:
    """Add XP to a character card; bump level. Returns progress dict."""
    amount = max(0, int(amount or 0))
    if not char_id or amount <= 0:
        return {}
    try:
        cres = (
            supabase.table("characters")
            .select("id,user_id,name,gender,card_level,card_xp")
            .eq("id", char_id)
            .eq("user_id", user_id)
            .limit(1)
            .execute()
        )
        row = (cres.data or [None])[0]
        if not row:
            return {}
        xp = max(0, int(row.get("card_xp") or 0)) + amount
        level = _card_level_from_xp(xp)
        try:
            supabase.table("characters").update({
                "card_xp": xp,
                "card_level": level,
            }).eq("id", char_id).eq("user_id", user_id).execute()
        except Exception:
            # Columns may be missing until schema applied
            pass
        return character_card_progress(
            {"card_xp": xp, "card_level": level, "gender": row.get("gender")},
            gender=row.get("gender") or "",
            name=row.get("name") or "",
            char_id=char_id,
        )
    except Exception:
        return {}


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


MOTION_ANALYZER_URL = os.getenv(
    "MOTION_ANALYZER_URL", "https://percfect-motion-analyzer.onrender.com"
).rstrip("/")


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
