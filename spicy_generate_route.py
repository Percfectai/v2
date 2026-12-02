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


@spicy_gen.route("/percfectstudios/generate-spicy", methods=["POST"])
@login_required
def generate_spicy():
    from studio_task_handlers import dispatch

    kind = (request.form.get("kind") or (request.json.get("kind") if request.is_json else "") or "").strip()
    if kind not in ("image_spicy", "video_spicy", "extend_spicy"):
        return {"ok": False, "error": "Invalid spicy kind"}, 400

    user = current_user
    user_id = getattr(user, "id", None)
    if not user_id:
        return {"ok": False, "error": "Log in required"}, 401

    payload = {
        "user_id": user_id,
        "prompt": request.form.get("prompt") or (request.json or {}).get("prompt") or "",
        "image_url": request.form.get("image_url") or (request.json or {}).get("image_url"),
        "video_url": request.form.get("video_url") or (request.json or {}).get("video_url"),
        "duration_seconds": int(request.form.get("duration_seconds") or (request.json or {}).get("duration_seconds") or 6),
        "resolution": request.form.get("resolution") or (request.json or {}).get("resolution") or "720p",
        "is_admin": bool(getattr(user, "is_admin", False)),
    }

    try:
        result = dispatch(kind, user_id, payload)
        return {"ok": True, **result}, 200
    except Exception as e:
        return {"ok": False, "error": str(e)}, 500


@spicy_gen.route("/api/spicy/task-status/<task_id>", methods=["GET"])
@login_required
def spicy_task_status(task_id):
    """Poll spicy task status. Checks vault table first (callback may have landed),
    then falls back to SpicyAPI getTask if available."""
    user = current_user
    user_id = getattr(user, "id", None)
    if not user_id:
        return {"ok": False, "error": "Log in required"}, 401

    sb = getattr(current_app, "supabase", None)
    if sb:
        try:
            row = (
                sb.table("private_library_items")
                .select("status,error_message")
                .eq("task_id", task_id)
                .eq("user_id", user_id)
                .limit(1)
                .execute()
            )
            if row.data:
                r = row.data[0]
                vault_status = r.get("status", "")
                if vault_status == "ready":
                    return {"ok": True, "status": "done", "message": "Ready on pornvault.si"}
                if vault_status == "failed":
                    return {"ok": True, "status": "failed", "error": r.get("error_message", "Generation failed")}
        except Exception as e:
            log.debug("vault check failed: %s", e)

    # Vault has no record yet — try SpicyAPI directly
    import os
    import spicy_keys

    key = None
    try:
        key = spicy_keys.use_key()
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
                    return {"ok": True, "status": "failed", "error": msg or "Generation denied or failed"}
                # Still running
                result = {"ok": True, "status": state or "processing"}
                if progress is not None:
                    result["progress"] = progress
                if msg:
                    result["message"] = msg
                return result
        except Exception as e:
            log.debug("SpicyAPI task check failed: %s", e)

    # No info yet — still pending
    return {"ok": True, "status": "pending", "message": "Waiting for SpicyAPI…"}
