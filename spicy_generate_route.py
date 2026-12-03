"""Spicy generate route — photos, videos, and extend buttons only.

Regular generate stays on xAI. This route only handles spicy kinds
and rotates SpicyAPI keys via spicy_keys.
"""
from __future__ import annotations

import logging

from flask import Blueprint, current_app, request
from flask_login import current_user, login_required

log = logging.getLogger("spicy_generate_route")
spicy_gen = Blueprint("spicy_generate", __name__)


def init_app(flask_app) -> None:
    if spicy_gen.name not in getattr(flask_app, "blueprints", {}):
        flask_app.register_blueprint(spicy_gen)
    # Ensure spicy task handlers are registered on first import
    import studio_jobs_spicy  # noqa: F401


def _req_data() -> dict:
    data = dict(request.get_json(silent=True) or {})
    for k in request.form:
        vals = request.form.getlist(k)
        data[k] = vals if k == "image_urls" else vals[0]
    return data


CONSENT_VERSION = "2026-12-03"


def _has_consent(user_id) -> bool:
    sb = getattr(current_app, "supabase", None)
    if sb is None:
        return False
    try:
        r = (sb.table("spicy_consents").select("user_id").eq("user_id", user_id)
             .eq("version", CONSENT_VERSION).limit(1).execute())
        return bool(r.data)
    except Exception as e:
        log.warning("consent lookup failed: %s", e)
        return False


@spicy_gen.route("/api/spicy/alert", methods=["POST"])
def spicy_alert():
    """The vault backend's one-line message: this creation passed or failed.

    Passed: the file is in the vault, the held credits are spent for good.
    Failed: the held credits go straight back to the person's balance.
    It carries no file and no prompt. It is accepted only with the creation's own
    secret token, which only we and the vault backend know."""
    import hmac

    d = request.get_json(silent=True) or {}
    task_id = str(d.get("task_id") or "")
    state = str(d.get("state") or "").lower()
    token = request.args.get("t") or ""
    sb = getattr(current_app, "supabase", None)
    if sb is None or not task_id or state not in ("ready", "failed") or len(token) < 32:
        return {"ok": False}, 400
    try:
        row = (sb.table("spicy_tasks").select("task_id,user_id,status,charged,cb_token")
               .eq("task_id", task_id).limit(1).execute().data or [None])[0]
    except Exception:
        return {"ok": False}, 503
    if not row or not hmac.compare_digest(str(row.get("cb_token") or ""), token):
        return {"ok": False}, 403
    if state == "failed":
        from studio_jobs_spicy import settle_user_tasks
        settle_user_tasks(row["user_id"])
    return {"ok": True}


@spicy_gen.route("/api/spicy/consent", methods=["GET", "POST"])
@login_required
def spicy_consent():
    """GET: has this person accepted the current Spicy terms? POST: record that they did."""
    user_id = getattr(current_user, "id", None)
    if request.method == "GET":
        return {"ok": True, "accepted": _has_consent(user_id), "version": CONSENT_VERSION}
    sb = getattr(current_app, "supabase", None)
    if sb is None:
        return {"ok": False, "error": "Couldn't save that. Please try again."}, 500
    ip = (request.headers.get("X-Forwarded-For") or request.remote_addr or "").split(",")[0].strip()
    try:
        sb.table("spicy_consents").upsert({
            "user_id": user_id, "version": CONSENT_VERSION, "ip": ip,
            "user_agent": (request.headers.get("User-Agent") or "")[:300],
        }, on_conflict="user_id,version").execute()
    except Exception as e:
        log.warning("consent save failed: %s", e)
        return {"ok": False, "error": "Couldn't save that. Please try again."}, 500
    return {"ok": True, "accepted": True}


@spicy_gen.route("/percfectstudios/generate-spicy", methods=["POST"])
@login_required
def generate_spicy():
    from studio_task_handlers import dispatch
    from studio_jobs_spicy import SpicyUserError

    d = _req_data()
    kind = (d.get("kind") or "").strip()
    if kind not in ("image_spicy", "video_spicy", "extend_spicy"):
        return {"ok": False, "error": "Invalid spicy kind"}, 400

    user = current_user
    user_id = getattr(user, "id", None)
    if not user_id:
        return {"ok": False, "error": "Log in required"}, 401

    if not getattr(user, "is_admin", False) and not _has_consent(user_id):
        return {"ok": False, "error": "Please accept the Spicy terms first.", "consent_required": True}, 403

    payload = {
        "user_id": user_id,
        "prompt": d.get("prompt") or "",
        "image_url": d.get("image_url"),
        "image_urls": d.get("image_urls") or [],
        "video_url": d.get("video_url"),
        "duration_seconds": d.get("duration_seconds") or 6,
        "resolution": d.get("resolution") or "",
        "aspect_ratio": d.get("aspect_ratio") or "",
        "style": d.get("style") or "",
        "seed": d.get("seed"),
        "expand_prompt": d.get("expand_prompt"),
        "image_size": d.get("image_size") or "",
        "look": d.get("look") or "",
        "sound": d.get("sound"),
        "is_admin": bool(getattr(user, "is_admin", False)),
    }

    try:
        result = dispatch(kind, user_id, payload)
        return {"ok": True, **result}, 200
    except SpicyUserError as e:
        code = 402 if "credits" in str(e) else 400
        return {"ok": False, "error": str(e)}, code
    except Exception as e:
        log.exception("spicy generate failed kind=%s user=%s: %s", kind, user_id, e)
        return {"ok": False, "error": "Generation couldn't start. You were not charged. Please try again."}, 500


@spicy_gen.route("/api/price", methods=["GET"])
def price_all():
    """Every generate button's price for the current settings, from the same
    functions the charge uses. Query: img_refs, img_url_refs, vid_refs,
    vid_url_refs, duration, ext_duration, resolution."""
    from credit_wallet import extend_video_cost, photo_generate_cost, video_cost
    from studio_jobs_spicy import image_quote, video_quote

    def _int(name, default=0):
        try:
            return max(0, int(request.args.get(name) or default))
        except ValueError:
            return default

    res = (request.args.get("resolution") or "480p").strip().lower()
    dur = _int("duration", 6) or 6
    ext = _int("ext_duration", 6) or 6
    vid_url_refs = _int("vid_url_refs")
    spicy_vid = video_quote(max(1, vid_url_refs), dur, res)
    spicy_ext = video_quote(0, ext, res, extend=True)
    img_url_refs = _int("img_url_refs")
    img_notes = []
    if img_url_refs == 1:
        img_notes.append("With one reference, the picture keeps your image's shape.")
    return {
        "video_spicy_notes": spicy_vid["notes"],
        "extend_spicy_notes": spicy_ext["notes"],
        "image_spicy_notes": img_notes,
        "ok": True,
        "image": photo_generate_cost(_int("img_refs")),
        "image_spicy": image_quote(_int("img_url_refs"))["credits"],
        "video": video_cost(dur, num_reference_images=_int("vid_refs")),
        "video_spicy": spicy_vid["credits"],
        "extend": extend_video_cost(ext),
        "extend_spicy": spicy_ext["credits"],
        "resolution": res if res in ("480p", "720p", "1080p") else "480p",
    }


@spicy_gen.route("/api/spicy/quote", methods=["GET"])
def spicy_quote():
    """Credit price for the spicy buttons, so labels always match what is charged."""
    from studio_jobs_spicy import image_quote, video_quote

    kind = request.args.get("kind") or "image"
    try:
        refs = max(0, int(request.args.get("refs") or 0))
    except ValueError:
        refs = 0
    if kind == "image":
        q = image_quote(refs)
    else:
        q = video_quote(refs, request.args.get("duration") or 6, request.args.get("resolution"),
                        extend=(kind == "extend"))
    return {"ok": True, "credits": q["credits"], "duration": q.get("duration")}


@spicy_gen.route("/api/spicy/task-status/<task_id>", methods=["GET"])
@login_required
def spicy_task_status(task_id):
    """Poll spicy task status. Checks vault table first (callback may have landed),
    then falls back to SpicyAPI getTask if available."""
    user = current_user
    user_id = getattr(user, "id", None)
    if not user_id:
        return {"ok": False, "error": "Log in required"}, 401

    label = None
    sb = getattr(current_app, "supabase", None)
    if sb:
        try:
            from studio_jobs_spicy import settle_user_tasks
            settle_user_tasks(user_id)
        except Exception as e:
            log.debug("settle failed: %s", e)
        try:
            row = (
                sb.table("spicy_tasks")
                .select("status,error_message,key_label")
                .eq("task_id", task_id)
                .eq("user_id", user_id)
                .limit(1)
                .execute()
            )
            if row.data:
                r = row.data[0]
                label = r.get("key_label")
                vault_status = r.get("status", "")
                if vault_status == "ready":
                    return {"ok": True, "status": "done", "message": "Ready in your vault"}
                if vault_status == "failed":
                    return {"ok": True, "status": "failed", "error": "Generation failed. Your credits were refunded."}
        except Exception as e:
            log.debug("vault check failed: %s", e)

    # No result yet. Ask SpicyAPI with the SAME key that created the task
    # (other keys get "not found"); fall back to any key only for older tasks.
    import spicy_keys

    key = None
    try:
        key = spicy_keys.key_for_label(label) or spicy_keys.use_key()
    except Exception:
        pass
    if key:
        try:
            import requests as _req
            r = _req.get(
                f"https://api.spicyapi.ai/api/v1/jobs/getTask/{task_id}",
                headers={"Authorization": f"Bearer {key}"},
                timeout=10,
            )
            if r.ok:
                d = r.json()
                td = d.get("data") or d
                state = (td.get("state") or td.get("status") or "").lower()
                progress = td.get("progress")
                msg = td.get("message") or td.get("msg") or ""
                if state in ("succeeded", "completed"):
                    return {"ok": True, "status": "done", "message": "Callback processing…"}
                if state in ("failed", "error", "cancelled"):
                    return {"ok": True, "status": "failed", "error": "Generation failed. Your credits were refunded."}
                # Still running
                result = {"ok": True, "status": state or "processing"}
                if progress is not None:
                    result["progress"] = progress
                return result
        except Exception as e:
            log.debug("SpicyAPI task check failed: %s", e)

    # No info yet — still pending
    return {"ok": True, "status": "pending", "message": "Waiting in queue…"}


@spicy_gen.route("/admin/spicy-keys", methods=["GET"])
@login_required
def admin_spicy_keys():
    """Admin check: which Spicy keys this server loaded (labels and last 4 characters only)."""
    if not getattr(current_user, "is_admin", False):
        return {"error": "Not found."}, 404
    import os

    import spicy_callback
    import spicy_keys
    import studio_task_handlers

    secret_fn = getattr(spicy_callback, "_webhook_secret", None)
    secret_set = bool(secret_fn()) if secret_fn else bool((os.environ.get("SPICY_WEBHOOK_SECRET") or "").strip())
    keys = spicy_keys.describe()
    return {
        "keys_loaded": len(keys),
        "keys": keys,
        "webhook_secret_set": secret_set,
        "direct_callback": bool((os.environ.get("SPICY_CALLBACK_BASE") or "").strip()),
        "handlers": sorted(k for k in studio_task_handlers.TASK_HANDLERS if k.endswith("_spicy")),
    }
