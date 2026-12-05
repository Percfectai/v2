"""Percfect Pics — photo studio blueprint.

Functions:
  percfect_pics()          /studios/photos  — photo generation board
  pics_generate()          /api/pics/generate — start a photo job
  pics_status()            /api/pics/status/<job_id> — poll a job
  pics_cost()              /api/pics/cost — credits for a photo request
"""
from __future__ import annotations

from flask import Blueprint, jsonify, render_template, request
from flask_login import current_user, login_required

percfect_pics_bp = Blueprint("percfect_pics", __name__)


def init_app(app):
    if percfect_pics_bp.name not in getattr(app, "blueprints", {}):
        app.register_blueprint(percfect_pics_bp)


def _studio_user():
    try:
        from app import _studio_user_credits
        return _studio_user_credits()
    except Exception:
        return None


@percfect_pics_bp.route("/studios/photos")
@percfect_pics_bp.route("/percfectphotos")
@percfect_pics_bp.route("/percfectstudios/photos")
def percfect_pics():
    """Photo generation board."""
    from app import VIDEO_CREDITS_PER_SECOND
    return render_template(
        "percfectstudios.html",
        user=_studio_user(),
        studio_mode="photos",
        video_rate=VIDEO_CREDITS_PER_SECOND,
    )


@percfect_pics_bp.route("/api/pics/cost", methods=["POST"])
def pics_cost():
    """Return credit cost for a photo request."""
    from credit_wallet import photo_generate_cost
    body = request.get_json(silent=True) or {}
    refs = int(body.get("references") or 0)
    return jsonify({"credits": photo_generate_cost(refs)})


@percfect_pics_bp.route("/api/pics/generate", methods=["POST"])
@login_required
def pics_generate():
    """Queue a photo generation job."""
    from app import studio_jobs, enqueue, async_payload
    body = request.get_json(silent=True) or {}
    payload = {
        "prompt": (body.get("prompt") or "").strip(),
        "style": body.get("style"),
        "aspect": body.get("aspect") or "auto",
        "references": body.get("references") or [],
        "is_admin": bool(getattr(current_user, "is_admin", False)),
    }
    if not payload["prompt"] and not payload["references"]:
        return jsonify({"error": "Add a prompt or a reference photo."}), 400
    return jsonify(async_payload(enqueue(studio_jobs, current_user.id, "picture", payload)))


@percfect_pics_bp.route("/api/pics/status/<job_id>")
@login_required
def pics_status(job_id):
    """Poll a photo job."""
    from app import studio_jobs
    job = studio_jobs.get(job_id) if hasattr(studio_jobs, "get") else None
    if not job:
        return jsonify({"error": "Job not found."}), 404
    return jsonify(job)
