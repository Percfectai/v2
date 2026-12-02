"""
studio_jobs_spicy.py — Spicy twin of studio_jobs.py.

Same skeleton: image, video, extend job kinds with key rotation via spicy_keys,
credit checks against the single unified credits pool, but every spicy job
routes through spicy_media.create_task_with_callback instead of xAI/Replicate.
Returns the task ID immediately; the MEGA vault write happens in the callback.
Batch is rejected — spicy has no parallel multi-image path.
"""
from __future__ import annotations

import logging
import os

import spicy_keys
import spicy_media
from video_chains import insert_spicy_video_generation

log = logging.getLogger("studio_jobs_spicy")

SPICY_IMAGE_MODEL = "alibaba/z-image-spicy/text-to-image"
SPICY_VIDEO_MODEL = "bytedance/seedance-1.5-pro-spicy/image-to-video"
SPICY_EXTEND_MODEL = "bytedance/seedance-1.5-pro-spicy/video-extend"

SPICY_IMAGE_CREDITS = 10
SPICY_VIDEO_CREDITS_PER_SEC = 15


def _reject_batch(job):
    raise ValueError("For batch images, use the standard generate.")


def run_spicy_image(job: dict) -> dict:
    key = spicy_keys.use_key()
    cost = SPICY_IMAGE_CREDITS
    result = spicy_media.create_task_with_callback(
        model=SPICY_IMAGE_MODEL,
        input_payload={
            "prompt": job["prompt"],
            "image_url": job.get("image_url"),
        },
        kind="image",
        user_id=job["user_id"],
        cost=cost,
        api_key=key,
        metadata={
            "user_id": job["user_id"],
            "kind": "image",
            "model": SPICY_IMAGE_MODEL,
            "prompt": job["prompt"],
            "cost": cost,
            "is_admin": bool(job.get("is_admin")),
        },
    )
    return {"task_id": result["task_id"], "status": "rendering", "credits": cost}


def run_spicy_video(job: dict) -> dict:
    key = spicy_keys.use_key()
    duration = int(job.get("duration_seconds") or 6)
    cost = SPICY_VIDEO_CREDITS_PER_SEC * duration
    result = spicy_media.create_task_with_callback(
        model=SPICY_VIDEO_MODEL,
        input_payload={
            "prompt": job["prompt"],
            "image_url": job.get("image_url"),
            "duration_seconds": duration,
            "resolution": job.get("resolution") or "480p",
        },
        kind="video",
        user_id=job["user_id"],
        cost=cost,
        api_key=key,
        metadata={
            "user_id": job["user_id"],
            "kind": "video",
            "model": SPICY_VIDEO_MODEL,
            "prompt": job["prompt"],
            "cost": cost,
            "is_admin": bool(job.get("is_admin")),
            "duration": duration,
        },
    )
    return {"task_id": result["task_id"], "status": "rendering", "credits": cost, "duration": duration}


def run_spicy_extend(job: dict) -> dict:
    key = spicy_keys.use_key()
    duration = int(job.get("duration_seconds") or 6)
    cost = SPICY_VIDEO_CREDITS_PER_SEC * duration
    result = spicy_media.create_task_with_callback(
        model=SPICY_EXTEND_MODEL,
        input_payload={
            "prompt": job["prompt"],
            "video_url": job.get("video_url"),
            "duration_seconds": duration,
        },
        kind="video",
        user_id=job["user_id"],
        cost=cost,
        api_key=key,
        metadata={
            "user_id": job["user_id"],
            "kind": "video",
            "model": SPICY_EXTEND_MODEL,
            "prompt": job["prompt"],
            "cost": cost,
            "is_admin": bool(job.get("is_admin")),
            "duration": duration,
        },
    )
    return {"task_id": result["task_id"], "status": "rendering", "credits": cost, "duration": duration}


SPICY_HANDLERS = {
    "image_spicy": run_spicy_image,
    "video_spicy": run_spicy_video,
    "extend_spicy": run_spicy_extend,
    "batch_spicy": _reject_batch,
}


def _register_spicy_handlers():
    """Register spicy kinds into the central task registry."""
    try:
        from studio_task_handlers import TASK_HANDLERS
        for kind, fn in SPICY_HANDLERS.items():
            TASK_HANDLERS[kind] = fn
    except Exception as e:
        log.warning("spicy handler registration failed: %s", e)


_register_spicy_handlers()
