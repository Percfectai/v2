"""Percfect Vids — video studio blueprint.

Functions:
  percfect_vids()          /studios/videos — video generation board
  vids_generate()          /api/vids/generate — start a video job
  vids_extend()            /api/vids/extend — extend an existing video
  vids_cost()              /api/vids/cost — credits for a video request
  vids_status()            /api/vids/status/<job_id> — poll a job
"""
from __future__ import annotations

from flask import Blueprint, jsonify, render_template, request
from flask_login import current_user, login_required

percfect_vids_bp = Blueprint("percfect_vids", __name__)


def init_app(app):
    if percfect_vids_bp.name not in getattr(app, "blueprints", {}):
        app.register_blueprint(percfect_vids_bp)


def _studio_user():
    try:
        from app import _studio_user_credits
        return _studio_user_credits()
    except Exception:
        return None


@percfect_vids_bp.route("/studios/videos")
@percfect_vids_bp.route("/percfectvideos")
@percfect_vids_bp.route("/percfectstudios/videos")
def percfect_vids():
    """Video generation board."""
    from app import (
        VIDEO_CREDITS_PER_SECOND,
        VIDEO_REF_CREDITS_PER_SECOND,
        VIDEO_EXTEND_CREDITS_PER_SECOND,
    )
    return render_template(
        "percfectstudios.html",
        user=_studio_user(),
        studio_mode="videos",
        video_rate=VIDEO_CREDITS_PER_SECOND,
        video_ref_rate=VIDEO_REF_CREDITS_PER_SECOND,
        video_extend_rate=VIDEO_EXTEND_CREDITS_PER_SECOND,
    )


@percfect_vids_bp.route("/api/vids/cost", methods=["POST"])
def vids_cost():
    """Return credit cost for a video request."""
    from credit_wallet import video_cost, extend_video_cost
    body = request.get_json(silent=True) or {}
    seconds = int(body.get("seconds") or 6)
    refs = int(body.get("references") or 0)
    kind = (body.get("kind") or "generate").lower()
    if kind == "extend":
        credits = extend_video_cost(seconds)
    else:
        credits = video_cost(seconds, refs)
    return jsonify({"credits": credits, "seconds": seconds})


@percfect_vids_bp.route("/api/vids/generate", methods=["POST"])
@login_required
def vids_generate():
    """Queue a video generation job."""
    from app import studio_jobs, enqueue, async_payload
    from credit_wallet import video_cost
    body = request.get_json(silent=True) or {}
    refs = [u for u in (body.get("references") or []) if isinstance(u, str) and u.strip()]
    seconds = int(body.get("seconds") or 6)
    payload = {
        "prompt": (body.get("prompt") or "").strip(),
        "duration": seconds,
        "cost": video_cost(seconds, len(refs)),
        # 2+ photos go to the multi-reference model; one photo is a start frame (what handle_video reads)
        "reference_images": refs if len(refs) >= 2 else None,
        "image_url": refs[0] if len(refs) == 1 else None,
        "is_admin": bool(getattr(current_user, "is_admin", False)),
    }
    if not payload["prompt"] and not refs:
        return jsonify({"error": "Add a prompt or a reference."}), 400
    # Refuse up front when the (fresh) balance can't cover it. The job itself also takes its price first.
    # Owner rule 2026-12-08: everyone pays, admins included — so the guard runs for admins too.
    from credit_wallet import credit_balance
    from flask import current_app
    cost = video_cost(seconds, len(refs))
    row = current_app.supabase.table("users").select("credits,picture_credits,video_credits").eq(
        "id", current_user.id).single().execute().data or {}
    bal = credit_balance(row)
    if bal < cost:
        return jsonify({"error": f"Not enough credits. This video needs {cost} credits and you have {bal}.",
                        "redirect": "/buy-credits"}), 402
    return jsonify(async_payload(enqueue(studio_jobs, current_user.id, "video", payload)))


@percfect_vids_bp.route("/api/vids/extend", methods=["POST"])
@login_required
def vids_extend():
    """Queue a video extend job."""
    from app import studio_jobs, enqueue, async_payload
    body = request.get_json(silent=True) or {}
    source = (body.get("source_url") or "").strip()
    if not source:
        return jsonify({"error": "Missing source video."}), 400
    payload = {
        "source_url": source,
        "seconds": int(body.get("seconds") or 6),
        "prompt": (body.get("prompt") or "").strip(),
        "is_admin": bool(getattr(current_user, "is_admin", False)),
    }
    return jsonify(async_payload(enqueue(studio_jobs, current_user.id, "video_extend", payload)))


@percfect_vids_bp.route("/api/vids/status/<job_id>")
@login_required
def vids_status(job_id):
    """Poll a video job."""
    from app import studio_jobs
    job = studio_jobs.get(job_id) if hasattr(studio_jobs, "get") else None
    if not job:
        return jsonify({"error": "Job not found."}), 404
    return jsonify(job)
