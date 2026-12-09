"""PercfectStudios hub — photos, videos, extend, character pages."""
from flask import Blueprint, request, jsonify, redirect, url_for, flash, render_template, current_app, session, Response, send_file, abort
from flask_login import login_required, current_user
import os
import re
import datetime
import json
import base64
import requests
from urllib.parse import urlparse
from credit_wallet import (_user_credits, MAX_REFERENCE_PHOTOS, extend_video_cost, photo_generate_cost, snap_extend_duration, snap_video_duration, video_cost, video_rate_for_refs, STANDARD_VIDEO_CREDITS_PER_SEC as VIDEO_CREDITS_PER_SECOND, STANDARD_VIDEO_CREDITS_PER_SEC as VIDEO_EXTEND_CREDITS_PER_SECOND, STANDARD_VIDEO_CREDITS_PER_SEC as VIDEO_REF_CREDITS_PER_SECOND)
from arena import EXTEND_SECONDS, _apply_split_screen_prompt, _apply_style, _parse_split_n, _photo_style_is_set, _reclaim_pending_videos
from card_progress import _card_level_from_xp
from media_store import _persist_image_bytes
from character_helpers import _serialize_character, _split_images_field
from studio_enqueue import enqueue, async_payload
from app_shared import (supabase, studio_jobs, reset_daily_if_needed, _align_photo_prompt_and_refs, _ensure_mp4_bytes, _ffmpeg_concat_mp4, _ffmpeg_still_jpg, _ffmpeg_trim_mp4, _get_form_image_url, _get_form_reference_slots, _layout_page_html, _persist_video_bytes, _rehost_ref_slots)
from image_ref_tags import _normalize_image_ref_tags
bp = Blueprint("studios_hub", __name__)

def init_app(app):
    if bp.name not in getattr(app, "blueprints", {}):
        app.register_blueprint(bp)

# ── PercfectStudios hub + dedicated pages ─────────────────
def _studio_user_credits():
    """Studio credit badge row. V2 may lack optional columns like has_purchased."""
    user_data = None
    if current_user.is_authenticated:
        reset_daily_if_needed(current_user.id)
        try:
            res = (
                supabase.table("users")
                .select("credits,picture_credits,video_credits,images_today,videos_today,is_admin")
                .eq("id", current_user.id)
                .single()
                .execute()
            )
            user_data = dict(res.data or {})
            purchased = bool(user_data.get("is_admin"))
            try:
                r2 = (
                    supabase.table("users")
                    .select("has_purchased")
                    .eq("id", current_user.id)
                    .single()
                    .execute()
                )
                purchased = purchased or bool((r2.data or {}).get("has_purchased"))
            except Exception:
                pass
            user_data["has_purchased"] = purchased
        except Exception:
            current_app.logger.exception("studio user credits load failed")
            user_data = None
    return user_data


@bp.route("/percfectstudios")
def percfectstudios():
    """Studio Homebase — same as / (new diner hub)."""
    return Response(_layout_page_html("home"), mimetype="text/html")


@bp.route("/studios")
@bp.route("/studios/")
@bp.route("/home")
@bp.route("/homebase")
def studios_hub_alias():
    """Aliases for homepage (new diner hub)."""
    return Response(_layout_page_html("home"), mimetype="text/html")


@bp.route("/percfectstudios/hub-legacy")
def percfectstudios_hub_legacy():
    return render_template("percfect_studio_hub.html", user=_studio_user_credits())


@bp.route("/studios/percfectphotos")
@bp.route("/studios/photos")  # natural alias — was 404; product path is /percfectstudios/photos
@bp.route("/percfectphotos")
@bp.route("/percfectstudios/photos")
@bp.route("/studio/photos")
def percfect_photos():
    """PERCFECT PHOTOS — full studio (refs, library pick, batch of 10, real credits)."""
    return render_template(
        "percfectstudios.html",
        user=_studio_user_credits(),
        studio_mode="photos",
        video_rate=VIDEO_CREDITS_PER_SECOND,
    )


@bp.route("/percfectstudios/photos-mock")
def percfect_photos_mock():
    """Broken mock shell kept only for design reference — not the product path."""
    return render_template(
        "photos_live.html",
        user=_studio_user_credits(),
    )


def _render_videos_product():
    """Product Videos board only (percfectstudios.html). Does not touch videos_live or other pages."""
    return render_template(
        "percfectstudios.html",
        user=_studio_user_credits(),
        studio_mode="videos",
        video_rate=VIDEO_CREDITS_PER_SECOND,
        video_ref_rate=VIDEO_REF_CREDITS_PER_SECOND,
        video_extend_rate=VIDEO_EXTEND_CREDITS_PER_SECOND,
    )


@bp.route("/studios/percfectvideos")
@bp.route("/studios/videos")
@bp.route("/percfectvideos")
@bp.route("/percfectstudios/videos")
@bp.route("/studio/videos")
def percfect_videos():
    """PERCFECT VIDEOS — full studio (animate, extend, library). Hardwired board.

    Product path = percfectstudios.html videos mode (July 16 Claude test state).
    Not the thin videos_live mock.
    """
    return render_template(
        "percfectstudios.html",
        user=_studio_user_credits(),
        studio_mode="videos",
    )

@bp.route("/percfectstudios/videos-legacy")
def percfect_videos_legacy():
    """Bookmark alias — same product board."""
    return _render_videos_product()


@bp.route("/percfectstudios/videos-mock")
def percfect_videos_mock():
    """Leave videos_live alone — separate mock page, not product."""
    return render_template(
        "videos_live.html",
        user=_studio_user_credits(),
    )



@bp.route("/studios/characters")
def studios_characters_alias():
    return redirect("/studios/percfectcharacter")


@bp.route("/studios/the-arena")
@bp.route("/studios/arena")
def studios_arena_alias():
    return redirect("/studios/percfectcharacter/arena")


def _the_dome_embed_url() -> str:
    """Published THE DOME booth URL (Grok App Builder). HTTPS + host allowlist only."""
    raw = (os.getenv("THE_DOME_URL") or os.getenv("DOME_APP_URL") or "").strip()
    if not raw:
        return ""
    try:
        parsed = urlparse(raw)
    except Exception:
        return ""
    if parsed.scheme != "https" or not parsed.hostname:
        return ""
    host = parsed.hostname.lower()
    allowed = host in {
        "grok.com",
        "percfectai.com",
        "www.percfectai.com",
        "percfectstudios.onrender.com",
    } or host.endswith((".grok.com", ".grok-sandbox.com"))
    if not allowed:
        return ""
    return raw.split("#", 1)[0]


@bp.route("/studios/the-dome")
@bp.route("/studios/dome")
@bp.route("/the-dome")
@login_required
def the_dome_page():
    """THE DOME — living 3D stage + silent director booth. Login required (3D private)."""
    from jinja2 import TemplateNotFound
    try:
        current_app.jinja_env.get_template("the_dome.html")
    except TemplateNotFound:
        # the_dome.html is not in this repo (was a 500); same as the 3D page.
        return percfect_3d_page()
    return render_template(
        "the_dome.html",
        user=_studio_user_credits(),
        dome_url=_the_dome_embed_url(),
    )


@bp.route("/studios/motion")
def studios_motion_alias():
    return redirect("/studios/percfectmotion")


@bp.route("/percfectstudios/recent")
def recent_generations():
    try:
        res = supabase.table("generations")\
            .select("output_url,prompt,type")\
            .eq("type", "image")\
            .order("created_at", desc=True)\
            .limit(9)\
            .execute()
        return jsonify(res.data or [])
    except Exception:
        return jsonify([])


@bp.route("/api/my-library")
def my_library():
    """Logged-in user's own media only: characters, photos, videos, motion backgrounds.

    Session cookie OR X-API-Key (Chrome extension / Kodi). Never wipe the whole
    characters list if one row fails serialize.
    """
    uid = None
    if current_user.is_authenticated:
        uid = current_user.id
    else:
        key = request.headers.get("X-API-Key")
        if key:
            try:
                res = (
                    supabase.table("users")
                    .select("id")
                    .or_(f"api_key1.eq.{key},api_key2.eq.{key}")
                    .limit(1)
                    .execute()
                )
                if res.data:
                    uid = res.data[0]["id"]
            except Exception:
                current_app.logger.exception("my-library API key lookup failed")
    if not uid:
        return jsonify({"error": "Not authenticated"}), 401
    characters = []
    photos = []
    videos = []
    backgrounds = []

    # ── Characters (same resilience as character_list) ──
    try:
        try:
            cres = (
                supabase.table("characters")
                .select("id,name,gender,images,primary_image_url,spin_video_url,prompt,created_at,versions,active_version_id")
                .eq("user_id", uid)
                .order("created_at", desc=True)
                .limit(400)
                .execute()
            )
        except Exception:
            cres = (
                supabase.table("characters")
                .select("id,name,gender,images,primary_image_url,spin_video_url,prompt,created_at")
                .eq("user_id", uid)
                .order("created_at", desc=True)
                .limit(400)
                .execute()
            )
        for c in (cres.data or []):
            try:
                ser = _serialize_character(c)
                imgs = [u for u in (ser.get("images") or []) if isinstance(u, str) and u]
                primary = ser.get("primary_image_url") or (imgs[0] if imgs else "") or c.get("primary_image_url") or ""
                if not primary:
                    # last resort: unwrap packed images field
                    shots, _v, _a = _split_images_field(c.get("images"))
                    primary = (shots[0] if shots else "") or ""
                    if shots and not imgs:
                        imgs = shots
                characters.append({
                    "kind": "character",
                    "id": ser.get("id") or c.get("id"),
                    "name": ser.get("name") or c.get("name") or "Unnamed",
                    "url": primary,
                    "primary_image_url": primary,
                    "images": imgs,
                    "spin_video_url": ser.get("spin_video_url") or c.get("spin_video_url"),
                    "gender": ser.get("gender") or c.get("gender"),
                    "prompt": ser.get("prompt") or c.get("prompt"),
                    "thumb": primary,
                    "versions": ser.get("versions") or [],
                    "active_version_id": ser.get("active_version_id") or "v1",
                })
            except Exception as e:
                current_app.logger.warning("my-library serialize character %s failed: %s", c.get("id"), e)
                primary = c.get("primary_image_url") or ""
                if not primary:
                    shots, _v, _a = _split_images_field(c.get("images"))
                    primary = shots[0] if shots else ""
                if not primary and not c.get("id"):
                    continue
                characters.append({
                    "kind": "character",
                    "id": c.get("id"),
                    "name": c.get("name") or "Unnamed",
                    "url": primary,
                    "primary_image_url": primary,
                    "images": [primary] if primary else [],
                    "spin_video_url": c.get("spin_video_url"),
                    "gender": c.get("gender"),
                    "prompt": c.get("prompt"),
                    "thumb": primary,
                    "versions": [],
                    "active_version_id": "v1",
                })
    except Exception:
        current_app.logger.exception("my-library characters query failed for user %s", uid)

    # ── Generations → photos / videos / backgrounds ──
    try:
        # Finish any videos that timed out here but completed on xAI's side
        _reclaim_pending_videos(uid)
    except Exception:
        current_app.logger.exception("my-library pending-video reclaim failed for user %s", uid)
    try:
        # source_page / chain_id may be missing until migrations run — fall back.
        try:
            gres = (
                supabase.table("generations")
                .select("id,type,prompt,output_url,preview_url,source_page,chain_id,created_at")
                .eq("user_id", uid)
                .order("created_at", desc=True)
                .limit(400)
                .execute()
            )
        except Exception:
            gres = (
                supabase.table("generations")
                .select("id,type,prompt,output_url,preview_url,created_at")
                .eq("user_id", uid)
                .order("created_at", desc=True)
                .limit(400)
                .execute()
            )
        for g in (gres.data or []):
            try:
                gtype = (g.get("type") or "").lower()
                url = g.get("output_url") or g.get("preview_url") or ""
                if not url:
                    continue
                # Still rendering on xAI / dead jobs — not showable media
                if gtype in ("video_pending", "video_failed") or url.startswith("xai-job://"):
                    continue
                prompt = g.get("prompt") or ""
                prev = (g.get("preview_url") or "").strip()
                # Video posters must be a real still — never the mp4 URL itself
                if gtype == "video":
                    thumb = prev if (prev and prev != url and not any(
                        ext in prev.lower() for ext in (".mp4", ".webm", ".mov")
                    )) else ""
                else:
                    thumb = prev or url
                from video_chains import parse_video_chain_id
                chain_id = parse_video_chain_id(g) or (str(g.get("id")) if gtype == "video" else "")
                item = {
                    "id": g.get("id"),
                    "url": url,
                    "thumb": thumb,
                    "preview_url": thumb if gtype == "video" else (prev or url),
                    "name": (prompt[:60] if prompt else gtype) or "media",
                    "prompt": prompt,
                    "type": gtype,
                    "created_at": g.get("created_at"),
                    "chain_id": chain_id or None,
                }
                if gtype == "image" and "motion filled background" in prompt.lower():
                    backgrounds.append({
                        **item,
                        "kind": "background",
                        "label": prompt.replace("Motion filled background:", "").strip() or "Motion scene",
                        "name": prompt.replace("Motion filled background:", "").strip() or "Motion scene",
                    })
                elif gtype == "video":
                    videos.append({**item, "kind": "video"})
                elif gtype == "image":
                    photos.append({**item, "kind": "photo"})
                else:
                    if any(ext in url.lower() for ext in (".mp4", ".webm", ".mov")):
                        videos.append({**item, "kind": "video"})
                    else:
                        photos.append({**item, "kind": "photo"})
            except Exception as e:
                current_app.logger.warning("my-library generation row %s failed: %s", g.get("id"), e)
    except Exception:
        current_app.logger.exception("my-library generations query failed for user %s", uid)

    cards = []
    try:
        cres = (
            supabase.table("characters")
            .select("id,name,gender,card_art_url,card_serial,primary_image_url,card_level,card_xp")
            .eq("user_id", uid)
            .order("created_at", desc=True)
            .limit(400)
            .execute()
        )
        for c in cres.data or []:
            url = (c.get("card_art_url") or "").strip()
            if not url:
                continue
            cards.append({
                "kind": "card",
                "id": c.get("id"),
                "name": c.get("name") or "Card",
                "url": url,
                "thumb": url,
                "serial": c.get("card_serial") or "",
                "gender": c.get("gender"),
                "xp": int(c.get("card_xp") or 0),
                "level": _card_level_from_xp(c.get("card_xp") or 0),
            })
    except Exception:
        current_app.logger.exception("my-library cards query failed for user %s", uid)

    # Full lists — client paginates (library page + sidebar). Counts match lengths.
    return jsonify({
        "characters": characters,
        "photos": photos,
        "videos": videos,
        "cards": cards,
        "backgrounds": backgrounds,
        "counts": {
            "characters": len(characters),
            "photos": len(photos),
            "videos": len(videos),
            "cards": len(cards),
            "backgrounds": len(backgrounds),
        },
    })



def _friendly_image_error(e) -> str:
    """Turn a raw xAI exception into a clear, user-facing reason. Credits are only
    charged on success, so a failure here never costs the user a credit — say so."""
    raw = str(e).lower()
    if any(k in raw for k in ("moderat", "policy", "safety", "flagged", "nsfw", "rejected",
                              "violat", "explicit", "blocked", "content filter", "not allowed")):
        return ("That prompt was rejected by the image provider's content filter, so no image "
                "was created. You were NOT charged a credit. Try rephrasing your prompt.")
    if "timeout" in raw or "timed out" in raw:
        return "The image provider timed out, so nothing was created. You were NOT charged — please try again."
    return "The image couldn't be generated. You were NOT charged a credit. Please try again."


# Photos size chip → xAI Imagine JSON `aspect_ratio`. Default auto. Never prompt text.
PHOTO_ASPECT_RATIOS = {
    "auto": "auto",
    "1:1": "1:1",
    "square": "1:1",
    "9:16": "9:16",
    "portrait": "9:16",
    "16:9": "16:9",
    "landscape": "16:9",
    "3:4": "3:4",
    "4:3": "4:3",
}


def _photo_aspect_ratio_from_request() -> str:
    raw = (request.form.get("aspect_ratio") or request.form.get("size") or "auto").strip()
    return PHOTO_ASPECT_RATIOS.get(raw) or PHOTO_ASPECT_RATIOS.get(raw.lower()) or "auto"


def _photo_remake_prompt_for_aspect(aspect: str) -> str:
    """Empty prompt + refs. Frame comes from xAI aspect_ratio, not this text."""
    return (
        "Resize this photo and upscale to 8k without stretching or squashing the subject. "
        "Preserve natural proportions and identity from the reference; "
        "pad the background if needed instead of distorting the body or face."
    )


def _photo_seed_prompt_for_aspect(aspect: str) -> str:
    """Empty prompt, no refs. Frame comes from xAI aspect_ratio, not this text."""
    return "Create a striking, highly detailed 8k image"


@bp.route("/studios/library")
@bp.route("/library")
@login_required
def library_page():
    """Full-page library — photos, characters, cards, videos. Quick Look + download."""
    return render_template("library_page.html")


# Library → References tab. Read-only. Reference photos are not saved anywhere
# on their own; the only history is the job payload each Pictures / Videos /
# Characters generate wrote to generation_jobs (refs already rehosted to https).
# Spicy jobs (payload "_spicy") are skipped: nothing spicy is shown on this site.
_REF_KIND_LABEL = {
    "image": "photos", "batch": "photos", "video": "videos", "extend": "videos",
    "character_one": "characters", "character_pack": "characters",
    "character_precision_seed": "characters",
}


def _refs_from_job_rows(rows) -> list:
    """Unique https reference URLs from job payloads, newest first."""
    out, seen = [], set()
    for row in rows or []:
        payload = row.get("payload") or {}
        if isinstance(payload, str):
            try:
                payload = json.loads(payload)
            except Exception:
                payload = {}
        if not isinstance(payload, dict) or payload.get("_spicy"):
            continue
        kind = str(row.get("kind") or "")
        if "spicy" in kind.lower():
            continue
        urls = []
        for key in ("source_images", "reference_images"):
            v = payload.get(key)
            if isinstance(v, list):
                urls.extend(v)
        for key in ("source_image", "image_url"):
            urls.append(payload.get(key))
        for u in urls:
            if not isinstance(u, str) or not u.startswith(("http://", "https://")) or u in seen:
                continue
            seen.add(u)
            out.append({
                "url": u,
                "used_in": _REF_KIND_LABEL.get(kind, "photos"),
                "used_at": row.get("created_at"),
            })
    return out


@bp.route("/api/my-library/references", methods=["GET"])
@login_required
def library_references():
    """Reference photos this user uploaded, from their generation_jobs history."""
    try:
        res = (
            supabase.table("generation_jobs")
            .select("kind,payload,created_at")
            .eq("user_id", current_user.id)
            .order("created_at", desc=True)
            .limit(300)
            .execute()
        )
    except Exception:
        current_app.logger.exception("library references query failed")
        return jsonify({"references": [], "note": "unavailable"})
    refs = _refs_from_job_rows(res.data or [])[:120]
    return jsonify({"references": refs, "count": len(refs)})


@bp.route("/api/my-library/download", methods=["POST"])
@login_required
def library_download_selected():
    """Zip selected library URLs (user's own media)."""
    import io as _io
    import zipfile

    body = request.get_json(silent=True) or {}
    urls = body.get("urls") or []
    if not isinstance(urls, list) or not urls:
        return jsonify({"error": "Select at least one item."}), 400
    buf = _io.BytesIO()
    n = 0
    with zipfile.ZipFile(buf, "w", zipfile.ZIP_DEFLATED) as zf:
        for i, u in enumerate(urls[:80]):
            if not isinstance(u, str) or not u.startswith(("http://", "https://")):
                continue
            try:
                r = requests.get(u, timeout=60)
                r.raise_for_status()
                ext = "jpg"
                lu = u.lower().split("?")[0]
                ctype = (r.headers.get("Content-Type") or "").lower()
                if lu.endswith(".png") or "image/png" in ctype:
                    ext = "png"
                elif lu.endswith(".webp") or "image/webp" in ctype:
                    ext = "webp"
                elif lu.endswith(".gif") or "image/gif" in ctype:
                    ext = "gif"
                elif lu.endswith(".mp4") or "video/mp4" in ctype:
                    ext = "mp4"
                elif lu.endswith(".webm") or "video/webm" in ctype:
                    ext = "webm"
                elif lu.endswith(".mov") or "video/quicktime" in ctype:
                    ext = "mov"
                elif "video/" in ctype:
                    ext = "mp4"
                zf.writestr(f"percfect-{i + 1:02d}.{ext}", r.content)
                n += 1
            except Exception:
                current_app.logger.warning("library zip skip %s", u[:80])
    if n < 1:
        return jsonify({"error": "Could not download those files."}), 400
    buf.seek(0)
    return send_file(
        buf,
        mimetype="application/zip",
        as_attachment=True,
        download_name="percfect-library.zip",
    )


@bp.route("/percfectstudios/library", methods=["GET"])
@login_required
def studio_library():
    """Photos/Videos page gallery — list of generation rows for the logged-in user.

    Frontend expects a JSON array: [{id, type, output_url, prompt, created_at}, …]
    (not the /api/my-library bag). Missing this route left the page gallery empty
    even when images finished and appeared in the 📚 sidebar.
    """
    try:
        _reclaim_pending_videos(current_user.id)
    except Exception:
        current_app.logger.exception("studio_library pending-video reclaim failed")
    try:
        try:
            res = (
                supabase.table("generations")
                .select("id,type,prompt,output_url,preview_url,source_page,chain_id,created_at")
                .eq("user_id", current_user.id)
                .order("created_at", desc=True)
                .limit(120)
                .execute()
            )
        except Exception:
            # Live DB may lack source_page / chain_id until migration runs.
            res = (
                supabase.table("generations")
                .select("id,type,prompt,output_url,preview_url,created_at")
                .eq("user_id", current_user.id)
                .order("created_at", desc=True)
                .limit(120)
                .execute()
            )
    except Exception as e:
        current_app.logger.exception("studio_library query failed")
        return jsonify({"error": str(e)[:200]}), 500

    out = []
    from video_chains import parse_video_chain_id
    for g in res.data or []:
        url = g.get("output_url") or g.get("preview_url") or ""
        if not url:
            continue
        gtype = (g.get("type") or "image").lower()
        if gtype in ("video_pending", "video_failed") or url.startswith("xai-job://"):
            continue
        # Normalize exotic types to image/video for the studio grids
        if gtype not in ("image", "video"):
            if any(ext in url.lower() for ext in (".mp4", ".webm", ".mov")):
                gtype = "video"
            else:
                gtype = "image"
        prev = (g.get("preview_url") or "").strip()
        if gtype == "video":
            # Only expose a still poster — not the mp4 itself
            if prev == url or any(ext in prev.lower() for ext in (".mp4", ".webm", ".mov")):
                prev = ""
        else:
            prev = prev or url
        chain_id = parse_video_chain_id(g) or (str(g.get("id")) if gtype == "video" else None)
        out.append({
            "id": g.get("id"),
            "type": gtype,
            "output_url": url,
            "preview_url": prev,
            "thumb": prev,
            "prompt": g.get("prompt") or "",
            "created_at": g.get("created_at"),
            "chain_id": chain_id,
        })
    return jsonify(out)


@bp.route("/api/vault-library", methods=["GET"])
@login_required
def vault_library():
    """Vault library — merges generations + private_library_items for pornvault.si."""
    out = []

    # 1) generations (the "regular private library")
    try:
        res = (
            supabase.table("generations")
            .select("id,type,prompt,output_url,preview_url,created_at")
            .eq("user_id", current_user.id)
            .order("created_at", desc=True)
            .limit(200)
            .execute()
        )
        for g in res.data or []:
            url = g.get("output_url") or g.get("preview_url") or ""
            if not url:
                continue
            gtype = (g.get("type") or "image").lower()
            if gtype in ("video_pending", "video_failed") or url.startswith("xai-job://"):
                continue
            if gtype not in ("image", "video"):
                gtype = "video" if any(ext in url.lower() for ext in (".mp4", ".webm", ".mov")) else "image"
            out.append({
                "id": f"gen_{g.get('id')}",
                "type": gtype,
                "output_url": url,
                "preview_url": g.get("preview_url") or url,
                "prompt": g.get("prompt") or "",
                "created_at": g.get("created_at"),
                "source": "generations",
            })
    except Exception:
        current_app.logger.exception("vault_library generations query failed")

    # 2) private_library_items (the vault-only table)
    try:
        res = (
            supabase.table("private_library_items")
            .select("id,media_type,prompt,storage_path,thumbnail_url,created_at,title,metadata")
            .eq("user_id", current_user.id)
            .order("created_at", desc=True)
            .limit(200)
            .execute()
        )
        for item in res.data or []:
            sp = item.get("storage_path") or ""
            if not sp:
                continue
            try:
                signed = supabase.storage.from_("private-library-media").create_signed_url(sp, 6 * 3600)
                url = (signed.get("signedURL") or signed.get("signedUrl") or "") if isinstance(signed, dict) else ""
                if url and not url.startswith("http"):
                    from app_shared import SUPABASE_URL
                    base = (SUPABASE_URL or "").rstrip("/")
                    url = base + (url if url.startswith("/storage") else "/storage/v1" + url)
            except Exception:
                current_app.logger.exception("vault sign failed for %s", sp)
                continue
            if not url:
                continue
            mtype = (item.get("media_type") or "image").lower()
            out.append({
                "id": f"vault_{item.get('id')}",
                "type": mtype,
                "output_url": url,
                "preview_url": item.get("thumbnail_url") or url,
                "prompt": item.get("prompt") or item.get("title") or "",
                "created_at": item.get("created_at"),
                "source": "private_library_items",
            })
    except Exception:
        current_app.logger.exception("vault_library private_library_items query failed")

    out.sort(key=lambda x: x.get("created_at") or "", reverse=True)
    return jsonify(out)


@bp.route("/percfectstudios/save-image", methods=["POST"])
@bp.route("/studios/save-image", methods=["POST"])
@login_required
def studio_save_image():
    """Persist an uploaded still (e.g. Photos crop) into the user library."""
    f = request.files.get("image") or request.files.get("file")
    if not f:
        return jsonify({"error": "image required"}), 400
    raw = f.read() or b""
    if not raw:
        return jsonify({"error": "empty image"}), 400
    if len(raw) > 12 * 1024 * 1024:
        return jsonify({"error": "image too large (12MB max)"}), 400
    filename = (getattr(f, "filename", None) or "crop.jpg").lower()
    if filename.endswith(".png"):
        ext, ctype = "png", "image/png"
    elif filename.endswith(".webp"):
        ext, ctype = "webp", "image/webp"
    else:
        ext, ctype = "jpg", "image/jpeg"
    try:
        url = _persist_image_bytes(raw, ext=ext, content_type=ctype)
    except Exception as e:
        current_app.logger.exception("save-image persist failed")
        return jsonify({"error": str(e)[:200]}), 500
    prompt = (request.form.get("prompt") or "Cropped image").strip()[:500]
    try:
        row = supabase.table("generations").insert({
            "user_id": current_user.id,
            "type": "image",
            "prompt": prompt,
            "output_url": url,
            "created_at": datetime.datetime.utcnow().isoformat(),
        }).execute()
        gen_id = (row.data or [{}])[0].get("id") if isinstance(row.data, list) else None
    except Exception as e:
        current_app.logger.exception("save-image insert failed")
        return jsonify({"ok": True, "url": url, "warn": str(e)[:120]})
    return jsonify({"ok": True, "url": url, "id": gen_id})


@bp.route("/percfectstudios/delete-generation", methods=["POST"])
@login_required
def studio_delete_generation():
    """Delete one of the user's saved generations from the studio library grid."""
    raw = (
        request.form.get("id")
        or (request.get_json(silent=True) or {}).get("id")
        or ""
    )
    gen_id = str(raw).strip()
    if not gen_id:
        return jsonify({"error": "id required"}), 400
    try:
        supabase.table("generations").delete().eq("id", gen_id).eq(
            "user_id", current_user.id
        ).execute()
    except Exception as e:
        current_app.logger.exception("delete-generation failed")
        return jsonify({"error": str(e)[:200]}), 500
    return jsonify({"ok": True})


@bp.route("/percfectstudios/generate-image", methods=["POST"])
@login_required
def generate_image():
    reset_daily_if_needed(current_user.id)
    res = supabase.table("users").select("credits,picture_credits,video_credits,images_today").eq("id", current_user.id).single().execute()
    user_data = res.data

    prompt = request.form.get("prompt", "").strip()
    style = request.form.get("style", "")
    split_n = _parse_split_n(request.form.get("split_n") or request.form.get("split"))
    aspect = _photo_aspect_ratio_from_request()
    # Slot-stable refs first (need them to allow empty prompt remake)
    slots = _rehost_ref_slots(_get_form_reference_slots(MAX_REFERENCE_PHOTOS))
    has_refs = any(slots)
    has_style = _photo_style_is_set(style)

    # Empty prompt is OK when a size/ratio is selected (always), style, or refs:
    #  - refs → "Resize this photo and upscale to 8k…" (ratio-aware, no stretch)
    #  - no refs → seed image line for that ratio (style can still wrap on top)
    if not prompt:
        if has_refs:
            prompt = _photo_remake_prompt_for_aspect(aspect)
        elif has_style:
            prompt = ""  # _apply_style seeds subject + preset
        else:
            # Size chip alone (Auto / 1:1 / 9:16 / …) — still generate
            prompt = _photo_seed_prompt_for_aspect(aspect)

    # Split-screen (×4 / ×6 / ×8) even if the box was empty — phrase is the prompt.
    # Style is applied here server-side — does NOT rewrite the user's textarea.
    if split_n:
        prompt = _apply_split_screen_prompt(prompt, split_n)
    split_prompt = prompt
    # 📸1️⃣ → <IMAGE_1> for multi-ref edits (user never types engine tags)
    tagged = _normalize_image_ref_tags(_apply_style(split_prompt, style))
    if not (tagged or "").strip():
        tagged = _apply_style(_photo_seed_prompt_for_aspect(aspect), style)
    ref_images, full_prompt = _align_photo_prompt_and_refs(tagged, slots)
    source_image = ref_images[0] if ref_images else None
    cost = photo_generate_cost(len(ref_images))
    bal = _user_credits(user_data)
    if not current_user.is_admin and bal < cost:
        return jsonify({
            "error": f"Not enough credits. This generate needs {cost} "
                     f"(1 base + 1 per reference) — you have {bal}.",
            "redirect": "/buy-credits",
        }), 402

    payload = {
        "full_prompt": full_prompt,
        "source_image": source_image,
        "source_images": ref_images,
        "cost": cost,
        "is_admin": current_user.is_admin,
        "aspect_ratio": aspect,
        "split_n": split_n,
    }
    return jsonify(async_payload(enqueue(studio_jobs, current_user.id, "image", payload)))


@bp.route("/percfectstudios/generation-job/<job_id>", methods=["GET"])
@bp.route("/studios/generation-job/<job_id>", methods=["GET"])
@login_required
def studio_generation_job(job_id: str):
    """Browser session poll for async studio jobs (character / image / video / arena).

    Failed jobs include an ``error`` message but must return HTTP 200 + status=failed.
    Returning 404 for any payload with ``error`` made the browser treat content-filter
    / xAI failures as "still starting" and poll for minutes (looked like a hung gen).
    """
    data = studio_jobs.status(job_id, current_user.id)
    # Only true "missing job" is 404 — terminal failed still has status=failed + error text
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


@bp.route("/percfectstudios/task-handlers", methods=["GET"])
def studio_task_handlers_list():
    """Registered backend generation task kinds (for ops/debug).

    key_count / slots refer to the IMAGE/VIDEO pool only (XAI_API_KEYS).
    Chat agents (Vanessa/Mira/Sal/Ashley) and TTS use separate envs and are
    not task-handler kinds — they never share this pool.
    """
    from studio_task_handlers import kinds
    from xai_keys import load_xai_keys
    registered = kinds()
    keys = load_xai_keys()
    # Capacity (not "currently busy") — min of configured concurrency and media keys
    capacity = min(studio_jobs.max_slots, len(keys) if keys else studio_jobs.max_slots)
    try:
        live = studio_jobs._stats() if hasattr(studio_jobs, "_stats") else {}
    except Exception:
        live = {}
    return jsonify({
        "handlers": registered,
        "handler_count": len(registered),
        "max_slots": studio_jobs.max_slots,
        # Legacy field name: means concurrent capacity, not in-flight count
        "active_slots": capacity,
        "slot_capacity": capacity,
        "key_count": len(keys),
        "key_pool": "image_video",
        "key_env": "XAI_API_KEYS",
        "silos": {
            "image_video": "XAI_API_KEYS (this key_count)",
            "chat_agents": "XAI_VANESSA / XAI_MIRA / XAI_SAL|DEBUG / XAI_ASHLEY|USER_SUPPORT",
            "tts": "XAI_TTS_API_KEY",
        },
        "jobs_live": live or None,
        "note": (
            "handler_count is how many job kinds exist; key_count is how many "
            "media keys can run image/video gens in parallel. Chat keys are separate."
        ),
    })


@bp.route("/percfectstudios/generate-batch", methods=["POST"])
@login_required
def generate_batch():
    """Queue a batch of separate images (5 or 10). Poll generation-job for results."""
    try:
        raw_n = int(float(str(request.form.get("batch_n") or request.form.get("count") or "10").strip()))
    except (TypeError, ValueError):
        raw_n = 10
    # Only ×5 or ×10 from Photos UI
    batch_n = 5 if raw_n == 5 else 10
    reset_daily_if_needed(current_user.id)
    res = supabase.table("users").select("credits,picture_credits,video_credits,images_today").eq("id", current_user.id).single().execute()
    user_data = res.data

    prompt = request.form.get("prompt", "").strip()
    style = request.form.get("style", "")
    aspect = _photo_aspect_ratio_from_request()
    slots = _get_form_reference_slots(MAX_REFERENCE_PHOTOS)
    # Legacy single image_url form field → fill first empty slot
    if not any(slots):
        raw = (_get_form_image_url() or "").strip()
        if raw:
            slots[0] = raw
    slots = _rehost_ref_slots(slots)
    has_refs = any(slots)
    has_style = _photo_style_is_set(style)

    if not prompt:
        if has_refs:
            prompt = _photo_remake_prompt_for_aspect(aspect)
        elif has_style:
            prompt = ""  # style-only seed in _apply_style
        else:
            prompt = _photo_seed_prompt_for_aspect(aspect)

    # Same ref alignment as single generate (slot-stable + IMAGE_N remap)
    tagged = _normalize_image_ref_tags(_apply_style(prompt, style))
    if not (tagged or "").strip():
        tagged = _apply_style(_photo_seed_prompt_for_aspect(aspect), style)
    ref_images, full_prompt = _align_photo_prompt_and_refs(tagged, slots)
    source_image = ref_images[0] if ref_images else None

    # 1 credit per batch image (refs free in batch — matches handle_batch spend)
    bal = _user_credits(user_data)
    if not current_user.is_admin and bal < batch_n:
        return jsonify({"error": f"A batch of {batch_n} needs {batch_n} credits — you have "
                                 f"{bal}. Buy credits or redeem a coupon code.",
                                 "redirect": "/buy-credits"}), 402

    payload = {
        "full_prompt": full_prompt,
        "source_images": ref_images,
        "source_image": source_image,
        "batch_n": batch_n,
        "is_admin": current_user.is_admin,
        "aspect_ratio": aspect,
    }
    return jsonify(async_payload(enqueue(studio_jobs, current_user.id, "batch", payload)))


@bp.route("/percfectstudios/generate-video", methods=["POST"])
@login_required
def generate_video():
    reset_daily_if_needed(current_user.id)
    res = supabase.table("users").select("credits,picture_credits,video_credits,videos_today").eq("id", current_user.id).single().execute()
    user_data = res.data

    prompt = request.form.get("prompt", "").strip()
    # Slot-stable refs 0–3 (📸1️⃣–📸4️⃣). Rehost so xAI can fetch public URLs.
    try:
        slots = _rehost_ref_slots(_get_form_reference_slots(4))
    except Exception:
        slots = [None, None, None, None]
    # Legacy single image_file / image_url → slot 0 if empty
    legacy = _get_form_image_url()
    if legacy and not slots[0]:
        slots[0] = legacy

    # model: default grok (top). wan-2.2 = Replicate WAN under Extend only.
    model = (request.form.get("model") or "grok").strip().lower()

    if model in ("wan-2.2", "wan", "wan2.2", "12.2"):
        # Nick: WAN is fixed 200 seconds — no other choice
        duration = 200
    else:
        try:
            duration = int(request.form.get("duration", 6))
        except (TypeError, ValueError):
            duration = 6
        if duration > 15:
            return jsonify({"error": "Regular Generate goes up to 15 seconds. "
                                     "Use Spicy Generate for longer videos."}), 400
        if (request.form.get("resolution") or "").strip() == "1080p":
            return jsonify({"error": "Regular Generate goes up to 720p. "
                                     "Use Spicy Generate for 1080p."}), 400
        duration = snap_video_duration(duration, 6)

    # Normalize 📸1️⃣… → <IMAGE_N>, densify slots for xAI reference-to-video
    try:
        prompt = _normalize_image_ref_tags(prompt or "")
    except Exception:
        pass
    try:
        ref_images, prompt = _align_photo_prompt_and_refs(prompt or "", slots)
    except Exception:
        ref_images = [u for u in slots if u]
    image_url = ref_images[0] if len(ref_images) == 1 else (ref_images[0] if ref_images else None)
    # 2+ refs → real multi-ref (reference_images). 1 ref → start-frame image-to-video.
    reference_images = ref_images if len(ref_images) >= 2 else None
    n_refs = len(ref_images) if ref_images else 0

    cost = video_cost(duration, num_reference_images=n_refs)
    rate = video_rate_for_refs(n_refs)
    bal = _user_credits(user_data)
    if not current_user.is_admin and bal < cost:
        return jsonify({
            "error": f"Not enough credits. This {duration}s video needs {cost} credits "
                     f"({rate}/sec) — you have {bal}.",
            "redirect": "/buy-credits",
        }), 402

    if not prompt and (image_url or reference_images):
        prompt = "animate this"
    if not prompt:
        return jsonify({"error": "Prompt is required."}), 400

    chain_id = (request.form.get("chain_id") or "").strip()
    source_id = (request.form.get("source_id") or "").strip()
    continue_chain = (request.form.get("continue_chain") or "").strip().lower() in (
        "1", "true", "yes", "on",
    )
    payload = {
        "prompt": prompt,
        "image_url": image_url if not reference_images else None,
        "reference_images": reference_images,
        "duration": duration,
        "resolution": "720p" if (request.form.get("resolution") or "").strip() == "720p" else "480p",
        "aspect_ratio": (request.form.get("aspect_ratio") or "").strip(),
        "cost": cost,
        "is_admin": current_user.is_admin,
        "model": model,
        "chain_id": chain_id or None,
        "source_id": source_id or None,
        "continue_chain": continue_chain,
        "source_video_url": (request.form.get("source_video_url") or "").strip() or None,
    }
    return jsonify(async_payload(enqueue(studio_jobs, current_user.id, "video", payload)))


@bp.route("/percfectstudios/trim-video", methods=["POST"])
@login_required
def trim_video():
    """Free ffmpeg cut of the yellow keep-range. Replaces browser MediaRecorder trim."""
    reset_daily_if_needed(current_user.id)
    try:
        start = float(request.form.get("start") or 0)
        end = float(request.form.get("end") or 0)
    except (TypeError, ValueError):
        return jsonify({"error": "Need start and end times."}), 400
    video_url = (request.form.get("video_url") or request.form.get("url") or "").strip()
    video_file = request.files.get("video_file") or request.files.get("file")
    content = b""
    if video_file and getattr(video_file, "filename", None):
        content = video_file.read()
        content = _ensure_mp4_bytes(content, filename=video_file.filename or "")
    elif video_url.startswith(("http://", "https://")):
        try:
            r = requests.get(video_url, timeout=90)
            r.raise_for_status()
            content = r.content
        except Exception:
            current_app.logger.exception("trim download failed")
            return jsonify({"error": "Could not load that video to trim."}), 400
    else:
        return jsonify({"error": "Drop or generate a source video first."}), 400
    if not content or len(content) < 100:
        return jsonify({"error": "Video file is empty."}), 400
    try:
        cut = _ffmpeg_trim_mp4(content, start, end)
        url = _persist_video_bytes(cut, content_type="video/mp4")
    except Exception as e:
        current_app.logger.exception("ffmpeg trim failed")
        return jsonify({"error": str(e) or "Trim failed."}), 500
    # Save trimmed clip into library under the same chain (trim cut logic unchanged).
    from video_chains import resolve_video_chain_id, insert_video_generation
    chain_id = resolve_video_chain_id(
        supabase,
        current_user.id,
        chain_id=(request.form.get("chain_id") or "").strip() or None,
        source_id=(request.form.get("source_id") or "").strip() or None,
        video_url=video_url if video_url.startswith(("http://", "https://")) else None,
    )
    prompt = (request.form.get("prompt") or "").strip() or (
        f"[trim {start:.1f}s–{end:.1f}s]"
    )
    if not prompt.startswith("[trim"):
        prompt = f"[trim {start:.1f}s–{end:.1f}s] {prompt}"
    saved = {}
    try:
        saved = insert_video_generation(
            supabase, current_user.id, prompt, url, chain_id=chain_id,
        )
    except Exception:
        current_app.logger.exception("trim library save failed")
    return jsonify({
        "ok": True,
        "url": url,
        "chain_id": saved.get("chain_id") or chain_id,
        "generation_id": saved.get("id"),
    })


def _read_posted_video_bytes():
    video_url = (request.form.get("video_url") or request.form.get("url") or "").strip()
    video_file = request.files.get("video_file") or request.files.get("file")
    if video_file and getattr(video_file, "filename", None):
        content = video_file.read()
        return _ensure_mp4_bytes(content, filename=video_file.filename or "")
    if video_url.startswith(("http://", "https://")):
        r = requests.get(video_url, timeout=90)
        r.raise_for_status()
        return r.content
    return b""


@bp.route("/percfectstudios/merge-videos", methods=["POST"])
@login_required
def merge_videos():
    """Stitch clips in order into one MP4 (free ffmpeg)."""
    reset_daily_if_needed(current_user.id)
    urls = request.form.getlist("urls") or request.form.getlist("url")
    if not urls:
        body = request.get_json(silent=True) or {}
        raw = body.get("urls") or body.get("clips") or []
        if isinstance(raw, list):
            urls = [str(u).strip() for u in raw if u]
    urls = [u for u in urls if isinstance(u, str) and u.startswith(("http://", "https://"))]
    if len(urls) < 2:
        return jsonify({"error": "Add at least two clips, then Merge."}), 400
    parts = []
    try:
        for u in urls[:16]:
            r = requests.get(u, timeout=90)
            r.raise_for_status()
            parts.append(_ensure_mp4_bytes(r.content, filename=u))
        out = _ffmpeg_concat_mp4(parts)
        url = _persist_video_bytes(out, content_type="video/mp4")
    except Exception as e:
        current_app.logger.exception("merge videos failed")
        return jsonify({"error": str(e) or "Merge failed."}), 500
    return jsonify({"ok": True, "url": url})


@bp.route("/percfectstudios/video-frame", methods=["POST"])
@login_required
def video_frame():
    """Screenshot one frame (free ffmpeg)."""
    reset_daily_if_needed(current_user.id)
    try:
        at_sec = float(request.form.get("time") or request.form.get("at") or 0)
    except (TypeError, ValueError):
        at_sec = 0.0
    try:
        content = _read_posted_video_bytes()
        if not content:
            return jsonify({"error": "Need a video."}), 400
        jpg = _ffmpeg_still_jpg(content, at_sec)
        url = _persist_image_bytes(jpg, ext="jpg", content_type="image/jpeg")
    except Exception as e:
        current_app.logger.exception("video frame grab failed")
        return jsonify({"error": str(e) or "Could not grab that frame."}), 500
    return jsonify({"ok": True, "url": url})


@bp.route("/percfectstudios/extend-video", methods=["POST"])
@login_required
def extend_video():
    """Add a fixed 6-second continuation to an existing video via xAI's native
    extend. Costs video_cost(secs) credits. Used by both the studio and the
    character page (same cost, same behaviour)."""
    reset_daily_if_needed(current_user.id)
    res = supabase.table("users").select("credits,picture_credits,video_credits,videos_today").eq("id", current_user.id).single().execute()
    user_data = res.data

    video_url = (request.form.get("video_url") or "").strip()
    video_file = request.files.get("video_file")
    if not video_url and video_file and video_file.filename:
        try:
            raw = video_file.read()
            fn = (video_file.filename or "").lower()
            # Free local remux: browser trim is often webm; xAI extend needs real mp4
            raw = _ensure_mp4_bytes(raw, filename=fn)
            video_url = _persist_video_bytes(raw, content_type="video/mp4")
        except Exception:
            current_app.logger.exception("extend BYO upload failed")
            return jsonify({"error": "Could not upload your video — try a shorter MP4 or paste a URL."}), 500

    prompt = (request.form.get("prompt") or "").strip() \
        or "Continue the video naturally, keeping the same subject, motion, style and lighting."

    # User picks how many seconds to add (defaults to 6); clamp to a safe range.
    try:
        secs = int(request.form.get("duration", EXTEND_SECONDS))
    except (TypeError, ValueError):
        secs = EXTEND_SECONDS
    if secs > 10:
        return jsonify({"error": "Regular Extend goes up to 10 seconds. "
                                 "Use Spicy Extend for longer extends."}), 400
    secs = snap_extend_duration(secs, EXTEND_SECONDS)

    if not video_url:
        return jsonify({"error": "No video to extend."}), 400

    cost = extend_video_cost(secs)
    bal = _user_credits(user_data)
    if not current_user.is_admin and bal < cost:
        return jsonify({"error": f"Extending by {secs}s costs {cost} credits "
                                 f"({VIDEO_EXTEND_CREDITS_PER_SECOND}/sec) — you have {bal}. "
                                 f"Grab more credits or pick a shorter extend.",
                                 "redirect": "/buy-credits"}), 402

    chain_id = (request.form.get("chain_id") or "").strip()
    source_id = (request.form.get("source_id") or "").strip()
    payload = {
        "prompt": prompt,
        "video_url": video_url,
        "secs": secs,
        "cost": cost,
        "is_admin": current_user.is_admin,
        "chain_id": chain_id or None,
        "source_id": source_id or None,
    }
    return jsonify(async_payload(enqueue(studio_jobs, current_user.id, "extend", payload)))





# ── Character studio (/studios/percfectcharacter/*) ─────────────────────────
# Restored from percfect_characters.py (deleted in cf513cb, which left the
# Character page and the Arena roster 404). Row helpers live in
# character_helpers / studio_legacy_helpers; generation runs in
# studio_task_handlers via enqueue().
from io import BytesIO
from credit_wallet import CREDIT_PACKAGES, character_generate_cost
from character_helpers import (
    CHARACTER_SPIN_DURATION_SEC, VERSION_FULL_COST, VERSION_SPLIT_COST,
    _character_versions, _default_motion_profile, _hydrate_character_row,
    character_pack_credit_cost,
)
from studio_legacy_helpers import _character_save_payload, _update_character_row
from app_shared import _get_form_reference_images, _public_image_url_for_xai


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




@bp.route("/studios/percfectcharacter")
def percfect_character():
    """Character builder — full studio (base + library 📚 bottom-right). Mock shell at /characters-mock."""
    return percfect_character_legacy()


@bp.route("/studios/percfectcharacter-legacy")
def percfect_character_legacy():
    user_data = None
    initial_characters = []
    if current_user.is_authenticated:
        reset_daily_if_needed(current_user.id)
        res = supabase.table("users").select("*").eq("id", current_user.id).single().execute()
        user_data = dict(res.data or {})
        user_data["has_purchased"] = bool(user_data.get("is_admin"))
        # Template badges: show unified wallet (one number for all studio spends)
        bal = _user_credits(user_data)
        user_data["picture_credits"] = bal
        user_data["video_credits"] = bal
        try:
            cres = _chars_table().select("*").eq(
                "user_id", current_user.id
            ).order("created_at", desc=True).execute()
            initial_characters = []
            for c in (cres.data or []):
                try:
                    initial_characters.append(_serialize_character(c))
                except Exception as e:
                    current_app.logger.warning("serialize character %s failed: %s", c.get("id"), e)
        except Exception:
            current_app.logger.exception("character page initial roster load failed")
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


def _spicy_char():
    """Set only by the vault's Spicy Characters entry point (spicy_character_engine.vault_character)."""
    from flask import g
    return getattr(g, "spicy_char", None)


def _chars_table():
    """The roster: public.characters normally; spicy_characters for the vault (never mixed)."""
    return supabase.table("spicy_characters" if _spicy_char() else "characters")


@bp.route("/studios/percfectcharacter/generate-one", methods=["POST"])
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


@bp.route("/studios/percfectcharacter/precision-seed", methods=["POST"])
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


@bp.route("/studios/percfectcharacter/pack", methods=["POST"])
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


@bp.route("/studios/percfectcharacter/finalize", methods=["POST"])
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


@bp.route("/studios/percfectcharacter/refine", methods=["POST"])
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

    cres = _chars_table().select("*").eq("id", char_id).eq("user_id", current_user.id).maybe_single().execute()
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


@bp.route("/studios/percfectcharacter/restyle", methods=["POST"])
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
        _chars_table()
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
                _chars_table()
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


@bp.route("/studios/percfectcharacter/split-version", methods=["POST"])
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


@bp.route("/studios/percfectcharacter/generate-spin", methods=["POST"])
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
        _chars_table()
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
    # The browser can send pack_included=1 for any character, so it is only believed for the bundled first
    # spin: the character has its four angle shots and no 360 video yet. Anything else pays the video price.
    if pack_included and (char.get("spin_video_url") or len([u for u in (char.get("images") or []) if u]) < 4):
        pack_included = False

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
        # Spicy: the primary is a private vault link — never re-host it to public storage.
        fixed = None if _spicy_char() else _public_image_url_for_xai(char.get("primary_image_url") or "")
        if fixed and fixed != char.get("primary_image_url"):
            _chars_table().update({"primary_image_url": fixed}).eq("id", cid).execute()
    except Exception as e:
        current_app.logger.warning("spin primary rehost skip: %s", e)

    payload = {
        "char_id": cid,
        # pack_included → skip wallet debit inside handle_spin (same as admin)
        "is_admin": bool(current_user.is_admin or pack_included),
        "cost": cost,
        "duration": duration,
        "pack_included": pack_included,
    }
    return jsonify(async_payload(enqueue(studio_jobs, current_user.id, "spin", payload)))


@bp.route("/studios/percfectcharacter/edit", methods=["POST"])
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
            _chars_table()
            .select("*")
            .eq("id", char_id)
            .eq("user_id", current_user.id)
            .limit(1)
            .execute()
        )
        char = (cres.data or [None])[0]
    except Exception as e:
        current_app.logger.exception("character edit load failed")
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
        _chars_table().update(bare).eq("id", char_id).eq(
            "user_id", current_user.id
        ).execute()
    except Exception as e:
        current_app.logger.warning("character edit failed, retry without updated_at: %s", e)
        bare2 = {k: v for k, v in bare.items() if k != "updated_at"}
        try:
            _chars_table().update(bare2).eq("id", char_id).eq(
                "user_id", current_user.id
            ).execute()
        except Exception as e2:
            current_app.logger.exception("character name/edit update failed")
            err = str(e2)
            if "select" in err.lower():
                err = "Could not save name (database update). Try again or hard-refresh."
            return jsonify({"error": err}), 500

    try:
        reread = (
            _chars_table()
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


@bp.route("/studios/percfectcharacter/characters")
@login_required
def character_list():
    """Same roster as library — never 500 the whole list if one row is messy."""
    try:
        res = (
            _chars_table()
            .select("*")
            .eq("user_id", current_user.id)
            .order("created_at", desc=True)
            .execute()
        )
    except Exception as e:
        current_app.logger.exception("character_list select failed")
        return jsonify({"characters": [], "error": str(e)[:200]}), 500
    chars = []
    for c in (res.data or []):
        try:
            chars.append(_serialize_character(c))
        except Exception as e:
            current_app.logger.warning("serialize character %s failed: %s", c.get("id"), e)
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


@bp.route("/studios/percfectcharacter/delete", methods=["POST"])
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
        _chars_table().delete().eq("id", char_id).eq("user_id", current_user.id).execute()
    except Exception as e:
        current_app.logger.exception("character_delete failed")
        return jsonify({"error": str(e)[:200]}), 500
    return jsonify({"ok": True})


@bp.route("/studios/percfectcharacter/set-version", methods=["POST"])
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
        _chars_table()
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


@bp.route("/studios/percfectcharacter/download/<int:char_id>")
@login_required
def character_download(char_id):
    import zipfile, re
    cres = _chars_table().select("*").eq("id", char_id).eq("user_id", current_user.id).maybe_single().execute()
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



# ── 3D stage page (/3d, /play/3d, ...) ──────────────────────────────────────
# Restored from app.py (removed in baf2462 without being moved); Play -> 3D 404'd.
@bp.route("/3d")
@bp.route("/studios/3d")
@bp.route("/studios/3d-games")
@bp.route("/studios/play/3d")
@bp.route("/play/3d")
def percfect_3d_page():
    """Dedicated 3D stage page (Three.js). The Play hub lists 3D as under construction,
    and its animation files (/static/Idle.fbx etc.) are not in the repo yet, so
    users get the under-construction page; admins can preview with ?preview=1."""
    if request.args.get("preview") == "1" and current_user.is_authenticated and current_user.is_admin:
        return render_template("percfect_3d.html")
    return render_template("under_construction.html", product="3D")
