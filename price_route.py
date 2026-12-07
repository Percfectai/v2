"""Live price endpoint for the Generate buttons.

Returns the credits the server will actually charge for the current settings,
so the button label matches the deduction. 10x admin cost in cents.
"""
from __future__ import annotations

from flask import Blueprint, request

price_bp = Blueprint("price", __name__)


def init_app(flask_app) -> None:
    if price_bp.name not in getattr(flask_app, "blueprints", {}):
        flask_app.register_blueprint(price_bp)


@price_bp.route("/api/price", methods=["GET"])
def api_price():
    import spicy_photo_models
    import spicy_video_models
    from studio_jobs_spicy import image_quote, video_quote
    from credit_wallet import (
        STANDARD_IMAGE_CREDITS,
        video_cost,
        extend_video_cost,
    )

    img_refs = int(request.args.get("img_refs") or 0)
    vid_refs = int(request.args.get("vid_refs") or 0)
    duration = int(request.args.get("duration") or 6)
    ext_duration = int(request.args.get("ext_duration") or 6)
    resolution = (request.args.get("resolution") or "480p").strip()

    photo_model = (request.args.get("photo_model") or "").strip().lower() or None
    img_q = image_quote(img_refs, photo_model)
    tier_id = (request.args.get("tier_id") or request.args.get("model_tier") or "").strip() or None
    vid_q = video_quote(vid_refs, duration, resolution, tier_id=tier_id)
    ext_q = video_quote(vid_refs, ext_duration, resolution, extend=True)

    return {
        "ok": True,
        "image": STANDARD_IMAGE_CREDITS,
        "video": video_cost(duration, vid_refs),
        "extend": extend_video_cost(ext_duration),
        "image_spicy": img_q["credits"],
        "video_spicy": vid_q["credits"],
        "extend_spicy": ext_q["credits"],
        "image_spicy_notes": img_q.get("notes") or [],
        "photo_models": spicy_photo_models.catalog(img_refs),
        "video_models": spicy_video_models.catalog(vid_refs, duration, resolution),
        "photo_model": spicy_photo_models.get(photo_model)["id"] if spicy_photo_models.get(photo_model) else "sd45",
        "video_spicy_notes": vid_q.get("notes") or [],
        "extend_spicy_notes": ext_q.get("notes") or [],
        "resolution": resolution,
    }
