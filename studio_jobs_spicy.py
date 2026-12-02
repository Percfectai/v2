"""
studio_jobs_spicy.py — Spicy generate, extend and their prices.

Routing (picked automatically from how many reference images the user loaded):
  Image  · no reference   → alibaba/z-image-spicy/text-to-image      (mature, uncensored)
  Image  · 1 reference    → alibaba/qwen-image-spicy-edit/edit       (mature, uncensored)
  Image  · 2+ references  → bytedance/seedream-4.5/edit              (policy "unrestricted", up to 14 refs)
  Video  · 1 reference    → minimax/h3-spicy/image-to-video          (mature, uncensored)
  Video  · 2+ references  → minimax/h3-lite/reference-to-video       (policy "unrestricted", up to 9 refs)
  Extend                  → minimax/h3-spicy/video-extend            (mature, uncensored)
No provider offers a mature (adult-flagged) model that takes more than one reference,
so the multi-reference routes use the closest "unrestricted" models.

Price: SPICY_MARKUP x the provider's USD price, converted at credit_wallet.CREDIT_USD
(1 credit = 1 cent) and rounded up. Provider prices are copied from the live
catalog on 2026-12-02; update RATES if the provider changes them.

Credits are taken when the task is created (hold). spicy_callback refunds the
hold if the task fails and does not charge again on success.
"""
from __future__ import annotations

import logging
import math

import spicy_keys
import spicy_media
from credit_wallet import CREDIT_USD

log = logging.getLogger("studio_jobs_spicy")

SPICY_MARKUP = 4

IMAGE_TEXT_MODEL = "alibaba/z-image-spicy/text-to-image"
IMAGE_ONE_REF_MODEL = "alibaba/qwen-image-spicy-edit/edit"
IMAGE_MULTI_REF_MODEL = "bytedance/seedream-4.5/edit"
VIDEO_ONE_REF_MODEL = "minimax/h3-spicy/image-to-video"
VIDEO_MULTI_REF_MODEL = "minimax/h3-lite/reference-to-video"
EXTEND_MODEL = "minimax/h3-spicy/video-extend"

IMAGE_MULTI_REF_MAX = 14
VIDEO_MULTI_REF_MAX = 9

# Provider USD prices. Images: per image. Videos: per second, by resolution.
RATES = {
    IMAGE_TEXT_MODEL: 0.01235,
    IMAGE_ONE_REF_MODEL: 0.038,
    IMAGE_MULTI_REF_MODEL: 0.04,
    VIDEO_ONE_REF_MODEL: {"480p": 0.038, "540p": 0.057, "768p": 0.084, "1080p": 0.152},
    VIDEO_MULTI_REF_MODEL: {"480p": 0.025, "768p": 0.04},
    EXTEND_MODEL: {"480p": 0.038, "540p": 0.057, "768p": 0.084, "1080p": 0.152},
}
# Seconds each video model accepts.
DURATION_RANGE = {
    VIDEO_ONE_REF_MODEL: (3, 15),
    VIDEO_MULTI_REF_MODEL: (4, 15),
    EXTEND_MODEL: (3, 15),
}
DEFAULT_RESOLUTION = "480p"


class SpicyUserError(Exception):
    """A message that is safe to show the user as-is."""


def usd_to_credits(usd: float) -> int:
    """SPICY_MARKUP x cost, in credits, rounded up. Never less than 1."""
    raw = usd * SPICY_MARKUP / CREDIT_USD
    return max(1, int(math.ceil(round(raw, 6))))


def _clean_refs(payload: dict) -> list:
    refs = payload.get("image_urls") or []
    if isinstance(refs, str):
        refs = [refs]
    one = payload.get("image_url")
    if one and one not in refs:
        refs = [one] + list(refs)
    out = []
    for u in refs:
        u = (u or "").strip()
        if u and u not in out and not u.endswith("#"):
            out.append(u)
    return out


def image_model_for(n_refs: int) -> str:
    if n_refs <= 0:
        return IMAGE_TEXT_MODEL
    if n_refs == 1:
        return IMAGE_ONE_REF_MODEL
    return IMAGE_MULTI_REF_MODEL


def video_model_for(n_refs: int) -> str:
    return VIDEO_ONE_REF_MODEL if n_refs <= 1 else VIDEO_MULTI_REF_MODEL


# The site offers 480p and 720p; MiniMax has no 720p tier, so 720p runs at 768p.
RESOLUTION_ALIASES = {"720p": "768p"}


def _resolution(model: str, asked) -> str:
    table = RATES[model]
    asked = (asked or "").strip().lower()
    asked = asked if asked in table else RESOLUTION_ALIASES.get(asked, asked)
    return asked if asked in table else DEFAULT_RESOLUTION


def _duration(model: str, asked) -> int:
    lo, hi = DURATION_RANGE[model]
    try:
        d = int(asked)
    except (TypeError, ValueError):
        d = 6
    return max(lo, min(hi, d))


def image_quote(n_refs: int) -> dict:
    model = image_model_for(n_refs)
    return {"model": model, "credits": usd_to_credits(RATES[model])}


def video_quote(n_refs: int, duration=6, resolution=None, extend: bool = False) -> dict:
    model = EXTEND_MODEL if extend else video_model_for(n_refs)
    res = _resolution(model, resolution)
    secs = _duration(model, duration)
    return {
        "model": model,
        "resolution": res,
        "duration": secs,
        "credits": usd_to_credits(RATES[model][res] * secs),
    }


# —— credit hold ——————————————————————————————————————————————

def _hold(user_id, cost: int, is_admin: bool) -> int:
    """Take the credits now. Returns the amount held (0 for admins)."""
    if is_admin or cost <= 0:
        return 0
    import app as a

    row = a.supabase.table("users").select("picture_credits,video_credits").eq(
        "id", user_id
    ).single().execute().data or {}
    if not a._apply_spend(user_id, row, cost):
        bal = a.credit_balance(row)
        raise SpicyUserError(f"This needs {cost:,} credits and you have {bal:,}. Buy credits to continue.")
    return cost


def _release(user_id, held: int) -> None:
    if held <= 0:
        return
    import app as a

    try:
        a._grant_credits(user_id, held)
    except Exception:
        log.exception("spicy hold refund failed user=%s amount=%s", user_id, held)


def _create(user_id, payload: dict, kind: str, model: str, input_payload: dict, cost: int, extra_meta: dict):
    is_admin = bool(payload.get("is_admin"))
    key = spicy_keys.use_key()
    held = _hold(user_id, cost, is_admin)
    meta = {
        "user_id": user_id,
        "kind": kind,
        "model": model,
        "prompt": input_payload.get("prompt") or "",
        "cost": held,
        "held": True,
        "is_admin": is_admin,
    }
    meta.update(extra_meta or {})
    try:
        result = spicy_media.create_task_with_callback(
            model=model,
            input_payload=input_payload,
            kind=kind,
            user_id=user_id,
            cost=held,
            api_key=key,
            metadata=meta,
        )
    except Exception:
        _release(user_id, held)
        raise
    # SpicyAPI does not echo metadata back, so the callback finds the user and the
    # held credits through this row (spicy_callback looks it up by task_id).
    try:
        import app as a

        a.supabase.table("private_library_items").insert([{
            "user_id": user_id,
            "task_id": result["task_id"],
            "type": kind,
            "model_id": model,
            "prompt": meta["prompt"],
            "status": "pending",
            "charged": held,
        }]).execute()
    except Exception:
        log.exception("spicy pending row insert failed task=%s", result.get("task_id"))
        _release(user_id, held)
        raise SpicyUserError("Generation couldn't be tracked, so it was cancelled. You were not charged.")
    return result, held


# —— handlers (dispatch calls fn(user_id, payload)) ————————————————

def run_spicy_image(user_id, payload: dict) -> dict:
    prompt = (payload.get("prompt") or "").strip()
    if not prompt:
        raise SpicyUserError("Write a prompt first.")
    refs = _clean_refs(payload)[:IMAGE_MULTI_REF_MAX]
    model = image_model_for(len(refs))
    if model == IMAGE_TEXT_MODEL:
        inp = {"prompt": prompt}
    elif model == IMAGE_ONE_REF_MODEL:
        inp = {"prompt": prompt, "image_url": refs[0]}
    else:
        inp = {"prompt": prompt, "image_urls": refs, "resolution": "2k"}
    cost = usd_to_credits(RATES[model])
    result, held = _create(user_id, payload, "image", model, inp, cost, {"refs": len(refs)})
    return {"task_id": result["task_id"], "status": "rendering", "credits": held}


def run_spicy_video(user_id, payload: dict) -> dict:
    prompt = (payload.get("prompt") or "").strip()
    refs = _clean_refs(payload)[:VIDEO_MULTI_REF_MAX]
    if not refs:
        raise SpicyUserError("Add a reference image to make a spicy video.")
    q = video_quote(len(refs), payload.get("duration_seconds"), payload.get("resolution"))
    model = q["model"]
    if model == VIDEO_ONE_REF_MODEL:
        inp = {"image_url": refs[0], "duration_seconds": q["duration"], "resolution": q["resolution"]}
        if prompt:
            inp["prompt"] = prompt
    else:
        if not prompt:
            raise SpicyUserError("Write a prompt that says what each reference image is for.")
        inp = {
            "prompt": prompt,
            "reference_image_urls": refs,
            "duration_seconds": q["duration"],
            "resolution": q["resolution"],
        }
    result, held = _create(
        user_id, payload, "video", model, inp, q["credits"],
        {"duration": q["duration"], "refs": len(refs)},
    )
    return {"task_id": result["task_id"], "status": "rendering", "credits": held, "duration": q["duration"]}


def run_spicy_extend(user_id, payload: dict) -> dict:
    video_url = (payload.get("video_url") or "").strip()
    if not video_url:
        raise SpicyUserError("Load the video you want to extend first.")
    q = video_quote(0, payload.get("duration_seconds"), payload.get("resolution"), extend=True)
    inp = {"video_url": video_url, "duration_seconds": q["duration"], "resolution": q["resolution"]}
    prompt = (payload.get("prompt") or "").strip()
    if prompt:
        inp["prompt"] = prompt
    result, held = _create(user_id, payload, "video", q["model"], inp, q["credits"], {"duration": q["duration"]})
    return {"task_id": result["task_id"], "status": "rendering", "credits": held, "duration": q["duration"]}


def _reject_batch(user_id, payload: dict):
    raise SpicyUserError("For batch images, use the standard generate.")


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
