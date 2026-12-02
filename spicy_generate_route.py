"""Spicy generate route — photos, videos, and extend buttons only.

Regular generate stays on xAI. This route only handles spicy kinds
and rotates SpicyAPI keys via spicy_keys.
"""
from __future__ import annotations

from flask import Blueprint, request
from flask_login import current_user, login_required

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
