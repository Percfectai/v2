"""
studio_jobs_spicy.py — Spicy generate, extend and their prices.

Routing (picked automatically from how many reference images the user loaded):
  Image  · no reference   → alibaba/z-image-spicy/text-to-image      (mature, uncensored)
  Image  · 1 reference    → alibaba/qwen-image-spicy-edit/edit       (mature, uncensored)
  Image  · 2+ references  → bytedance/seedream-4.5/edit              (policy "unrestricted", up to 14 refs)
  Video  · 1 reference    → H3 Spicy (≤15s) · LTX 2.3 Spicy (≤20s) · Seedance 2.5 Spicy (≤30s)   (mature)
  Video  · 2+ references  → H3 Lite reference (≤15s) · H3 reference (≤30s)   (policy "unrestricted")
  Extend                  → H3 Spicy (≤15s) · LTX 2.3 Spicy (≤20s) · Seedance 2.5 Spicy (≤30s)   (mature)
  Site resolutions 480p/720p/1080p map onto each model's own tiers (VIDEO_MODELS["res"]).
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
IMAGE_MULTI_REF_MAX = 14
VIDEO_MULTI_REF_MAX = 9

IMAGE_RATES = {
    IMAGE_TEXT_MODEL: 0.01235,
    IMAGE_ONE_REF_MODEL: 0.038,
    IMAGE_MULTI_REF_MODEL: 0.04,
}

# Video/extend models: seconds allowed, USD per second by the provider's resolution
# tier, how the site's 480p/720p/1080p map onto those tiers, and input style.
# Prices from the live catalog, 2026-12-02.
VIDEO_MODELS = {
    "minimax/h3-spicy/image-to-video": {
        "secs": (3, 15), "kind": "i2v",
        "usd": {"480p": 0.038, "540p": 0.057, "768p": 0.084, "1080p": 0.152},
        "res": {"480p": "480p", "720p": "768p", "1080p": "1080p"},
    },
    "lightricks/ltx-2.3-spicy/image-to-video": {
        "secs": (3, 20), "kind": "i2v",
        "usd": {"480p": 0.019, "720p": 0.038, "1080p": 0.057},
        "res": {"480p": "480p", "720p": "720p", "1080p": "1080p"},
    },
    "bytedance/seedance-2.5-spicy/image-to-video": {
        "secs": (4, 30), "kind": "i2v",
        "usd": {"480p": 0.216, "720p": 0.432, "1080p": 1.08},
        "res": {"480p": "480p", "720p": "720p", "1080p": "1080p"},
    },
    "minimax/h3-lite/reference-to-video": {
        "secs": (4, 15), "kind": "r2v",
        "usd": {"480p": 0.025, "768p": 0.04},
        "res": {"480p": "480p", "720p": "768p", "1080p": "768p"},
    },
    "minimax/h3/reference-to-video": {
        "secs": (4, 30), "kind": "r2v",
        "usd": {"480p": 0.025, "768p": 0.037, "2k": 0.058},
        "res": {"480p": "480p", "720p": "768p", "1080p": "2k"},
    },
    "minimax/h3-spicy/video-extend": {
        "secs": (3, 15), "kind": "extend",
        "usd": {"480p": 0.038, "540p": 0.057, "768p": 0.084, "1080p": 0.152},
        "res": {"480p": "480p", "720p": "768p", "1080p": "1080p"},
    },
    "lightricks/ltx-2.3-spicy/video-extend": {
        "secs": (3, 20), "kind": "extend",
        "usd": {"480p": 0.019, "720p": 0.038, "1080p": 0.057},
        "res": {"480p": "480p", "720p": "720p", "1080p": "1080p"},
    },
    "bytedance/seedance-2.5-spicy/video-extend": {
        "secs": (4, 30), "kind": "extend",
        "usd": {"480p": 0.216, "720p": 0.432, "1080p": 1.08},
        "res": {"480p": "480p", "720p": "720p", "1080p": "1080p"},
    },
}
SITE_RESOLUTIONS = ("480p", "720p", "1080p")
ASPECT_RATIOS = ("16:9", "9:16", "1:1", "4:3", "3:4", "21:9")
MAX_SECONDS = 30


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


def _secs(asked) -> int:
    try:
        d = int(asked)
    except (TypeError, ValueError):
        d = 6
    return max(1, min(MAX_SECONDS, d))


def video_model_for(n_refs: int, secs: int = 6) -> str:
    if n_refs >= 2:
        return "minimax/h3-lite/reference-to-video" if secs <= 15 else "minimax/h3/reference-to-video"
    if secs <= 15:
        return "minimax/h3-spicy/image-to-video"
    if secs <= 20:
        return "lightricks/ltx-2.3-spicy/image-to-video"
    return "bytedance/seedance-2.5-spicy/image-to-video"


def extend_model_for(secs: int) -> str:
    if secs <= 15:
        return "minimax/h3-spicy/video-extend"
    if secs <= 20:
        return "lightricks/ltx-2.3-spicy/video-extend"
    return "bytedance/seedance-2.5-spicy/video-extend"


def image_quote(n_refs: int) -> dict:
    model = image_model_for(n_refs)
    return {"model": model, "credits": usd_to_credits(IMAGE_RATES[model]), "usd": IMAGE_RATES[model]}


def video_quote(n_refs: int, duration=6, resolution=None, extend: bool = False) -> dict:
    secs = _secs(duration)
    model = extend_model_for(secs) if extend else video_model_for(n_refs, secs)
    spec = VIDEO_MODELS[model]
    lo, hi = spec["secs"]
    secs = max(lo, min(hi, secs))
    site_res = (resolution or "480p").strip().lower()
    if site_res not in SITE_RESOLUTIONS:
        site_res = "480p"
    tier = spec["res"][site_res]
    asked_secs = _secs(duration)
    what = "Spicy Extend" if extend else ("Spicy video with 2+ references" if n_refs >= 2 else "Spicy video")
    notes = []
    if tier != site_res:
        notes.append(f"{what} at this length can't do {site_res}, so it renders at {tier}.")
    if asked_secs > hi:
        notes.append(f"{what} goes up to {hi} seconds, so it will make {hi}s.")
    elif asked_secs < lo:
        notes.append(f"{what} needs at least {lo} seconds, so it will make {lo}s.")
    if not extend and spec["kind"] == "i2v":
        notes.append("With one reference, the video keeps your image's shape.")
    return {
        "model": model,
        "kind": spec["kind"],
        "resolution": tier,
        "site_resolution": site_res,
        "duration": secs,
        "credits": usd_to_credits(spec["usd"][tier] * secs),
        "usd": round(spec["usd"][tier] * secs, 6),
        "notes": notes,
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


MAX_CONCURRENT = 10  # creations one person may have running at the same time


def _check_capacity(user_id) -> None:
    """At most MAX_CONCURRENT unfinished creations per user (ignoring ones stuck for 3+ hours)."""
    import datetime

    import app as a

    cutoff = (datetime.datetime.now(datetime.timezone.utc) - datetime.timedelta(hours=3)).isoformat()
    try:
        res = (
            a.supabase.table("spicy_tasks").select("task_id", count="exact")
            .eq("user_id", user_id).eq("status", "pending").gte("created_at", cutoff).execute()
        )
        running = res.count if getattr(res, "count", None) is not None else len(res.data or [])
    except Exception:
        log.exception("spicy capacity check failed; allowing")
        return
    if running >= MAX_CONCURRENT:
        raise SpicyUserError(f"You have {MAX_CONCURRENT} creations in progress. Wait for one to finish, then start another.")


def settle_user_tasks(user_id) -> None:
    """Give back held credits for this person's creations that failed or got stuck.

    When SPICY_CALLBACK_BASE is set, results go straight to the vault backend, which only
    marks a creation ready or failed. The wallet stays on this site, so the refund happens
    here, the next time that person starts or checks a creation. Each refund is claimed
    with a conditional update so it can only be paid once."""
    import datetime

    import app as a

    sb = a.supabase
    try:
        stale = (datetime.datetime.now(datetime.timezone.utc) - datetime.timedelta(hours=3)).isoformat()
        sb.table("spicy_tasks").update({
            "status": "failed", "error_message": "timed out waiting for a result",
        }).eq("user_id", user_id).eq("status", "pending").lt("created_at", stale).execute()
        rows = (sb.table("spicy_tasks").select("task_id,charged").eq("user_id", user_id)
                .eq("status", "failed").gt("charged", 0).execute().data or [])
    except Exception:
        log.exception("spicy settle lookup failed user=%s", user_id)
        return
    for r in rows:
        amt = int(r.get("charged") or 0)
        if amt <= 0:
            continue
        try:
            claimed = (sb.table("spicy_tasks").update({"charged": 0})
                       .eq("task_id", r["task_id"]).eq("charged", amt).execute().data or [])
            if claimed:
                _release(user_id, amt)
        except Exception:
            log.exception("spicy settle failed task=%s", r.get("task_id"))


def _callback_for_new_task():
    """(callback address, token) when results should go straight to the vault backend."""
    import os
    import secrets

    base = (os.environ.get("SPICY_CALLBACK_BASE") or "").strip()
    if not base:
        return None, None
    token = secrets.token_urlsafe(32)
    sep = "&" if "?" in base else "?"
    return f"{base}{sep}t={token}", token


def _create(user_id, payload: dict, kind: str, model: str, input_payload: dict, cost: int, extra_meta: dict, usd: float = 0.0):
    is_admin = bool(payload.get("is_admin"))
    if not is_admin:
        settle_user_tasks(user_id)
        _check_capacity(user_id)
    key_label, key = spicy_keys.use_key_labeled()
    held = _hold(user_id, cost, is_admin)
    meta = {
        "user_id": user_id,
        "kind": kind,
        "model": model,
        "cost": held,
        "held": True,
        "is_admin": is_admin,
    }
    meta.update(extra_meta or {})
    cb_url, cb_token = _callback_for_new_task()
    try:
        result = spicy_media.create_task_with_callback(
            model=model,
            input_payload=input_payload,
            kind=kind,
            user_id=user_id,
            cost=held,
            api_key=key,
            metadata=meta,
            callback_url=cb_url,
        )
    except Exception:
        _release(user_id, held)
        raise
    # SpicyAPI does not echo metadata back, so the callback finds the user and the
    # held credits through this row (spicy_callback looks it up by task_id).
    try:
        import app as a

        a.supabase.table("spicy_tasks").insert([{
            "task_id": result["task_id"],
            "user_id": user_id,
            "kind": kind,
            "model_id": model,
            "status": "pending",
            "usd_cost": usd,  # what this creation costs us; the prompt is never stored
            "charged": held,
            "key_label": key_label,  # SpicyAPI only lets the creating key look the task up again
            "cb_token": cb_token,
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
    aspect = (payload.get("aspect_ratio") or "").strip()
    if model == IMAGE_MULTI_REF_MODEL and aspect in ("1:1", "4:3", "3:4", "16:9", "9:16", "3:2", "2:3", "21:9"):
        inp["aspect_ratio"] = aspect
    cost = usd_to_credits(IMAGE_RATES[model])
    result, held = _create(user_id, payload, "image", model, inp, cost, {"refs": len(refs)}, IMAGE_RATES[model])
    return {"task_id": result["task_id"], "status": "rendering", "credits": held}


def run_spicy_video(user_id, payload: dict) -> dict:
    prompt = (payload.get("prompt") or "").strip()
    refs = _clean_refs(payload)[:VIDEO_MULTI_REF_MAX]
    if not refs:
        raise SpicyUserError("Add a reference image to make a spicy video.")
    q = video_quote(len(refs), payload.get("duration_seconds"), payload.get("resolution"))
    if q["model"] == "minimax/h3-lite/reference-to-video" and len(refs) > 5:
        refs = refs[:5]  # images past the fifth carry an extra charge the price table doesn't include
    if q["kind"] == "i2v":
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
        aspect = (payload.get("aspect_ratio") or "").strip()
        if aspect in ASPECT_RATIOS:
            inp["aspect_ratio"] = aspect
    result, held = _create(
        user_id, payload, "video", q["model"], inp, q["credits"],
        {"duration": q["duration"], "refs": len(refs)}, q["usd"],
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
    result, held = _create(user_id, payload, "video", q["model"], inp, q["credits"], {"duration": q["duration"]}, q["usd"])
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
