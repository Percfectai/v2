"""
studio_jobs_spicy.py — Spicy generate, extend and their prices.

Routing (picked automatically from how many reference images the user loaded):
  Image  · no reference   → alibaba/z-image-spicy-pro/text-to-image
  Image  · 1–14 refs      → bytedance/seedream-4.5/edit              (image-to-image, policy "unrestricted")
  Video  · 1 reference    → the model picked on the Videos page (default LTX 2.3 Spicy LoRA, ≤20s; see VIDEO_TIER_MODELS)
  Video  · 2+ references  → H3 Lite reference (≤15s) · H3 reference (≤30s)   (policy "unrestricted")
  Extend                  → H3 Spicy (≤15s) · LTX 2.3 Spicy (≤20s) · Seedance 2.5 Spicy (≤30s)
  Site resolutions 480p/720p/1080p map onto each model's own tiers (VIDEO_MODELS["res"]).
The multi-reference routes use the closest "unrestricted" models.

Price: SPICY_MARKUP x the provider's USD price, converted at credit_wallet.CREDIT_USD
(1 credit = 1 cent) and rounded up. Provider prices are copied from the live
catalog on 2026-12-02; update RATES if the provider changes them.

Credits are taken when the task is created (hold). spicy_callback refunds the
hold if the task fails and does not charge again on success.
"""
from __future__ import annotations

import logging
import math

from flask import current_app
import spicy_keys
import spicy_media
import spicy_photo_models
from credit_wallet import CREDIT_USD, credit_balance, deduct_update, add_credits_update

log = logging.getLogger("studio_jobs_spicy")

# Owner rule (2026-12-05): credits = provider USD/sec x this markup x duration,
# rounded up to the nearest cent (1 credit = 1 cent). Was 10x; lowered to 4x.
SPICY_MARKUP = 4

def _photo_ref_words(prompt):
    """Photos-page ref markers (📸1️⃣, <IMAGE_1>) -> "image 1", the wording Seedream / Qwen follow."""
    import re
    from image_ref_tags import _normalize_image_ref_tags
    return re.sub(r"<IMAGE_(\d+)>", lambda m: "image %d" % max(1, int(m.group(1))),
                  _normalize_image_ref_tags(prompt or ""))


IMAGE_TEXT_MODEL = "alibaba/z-image-spicy-pro/text-to-image"
IMAGE_ONE_REF_MODEL = "alibaba/qwen-image-spicy-edit/edit"
IMAGE_MULTI_REF_MODEL = "bytedance/seedream-4.5/edit"
IMAGE_MULTI_REF_MAX = 14
VIDEO_MULTI_REF_MAX = 9
# Reference-to-video (H3 / H3 Lite): the first 5 photos are in the price, each one after adds a charge the price
# table doesn't include, so more than this is refused with a message instead of being cut or charged wrong.
VIDEO_R2V_REF_LIMIT = 5
R2V_LONG_SECONDS = 15  # past this the provider doubles the price and 2k is not allowed

IMAGE_RATES = {
    IMAGE_TEXT_MODEL: 0.019,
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
    # LTX 2.3 Spicy LoRA (verified on SpicyAPI 2026-12-06, policyTier "unrestricted"). Same request fields as
    # LTX 2.3 Spicy plus an optional `loras` list we don't send (the "tuned" preset's built-in LoRA set applies).
    "lightricks/ltx-2.3-spicy-lora/image-to-video": {
        "secs": (3, 20), "kind": "i2v",
        "usd": {"480p": 0.0285, "720p": 0.0475, "1080p": 0.0665},
        "res": {"480p": "480p", "720p": "720p", "1080p": "1080p"},
    },
    "bytedance/seedance-2.5-spicy/image-to-video": {
        "secs": (4, 30), "kind": "i2v",
        "usd": {"480p": 0.216, "720p": 0.432, "1080p": 1.08},
        "res": {"480p": "480p", "720p": "720p", "1080p": "1080p"},
    },
    # Extra user-selectable spicy i2v models (verified on SpicyAPI 2026-12-05,
    # all policyTier "unrestricted"). Prices are per second, USD.
    "alibaba/wan-3.0-spicy/image-to-video": {
        "secs": (2, 30), "kind": "i2v",
        "usd": {"480p": 0.057, "720p": 0.114, "1080p": 0.228},
        "res": {"480p": "480p", "720p": "720p", "1080p": "1080p"},
    },
    "alibaba/wan-2.7-spicy/image-to-video": {
        "secs": (2, 15), "kind": "i2v", "requires_prompt": True,
        "usd": {"720p": 0.1235, "1080p": 0.19},
        # no 480p tier on this model → 480p requests render at 720p
        "res": {"480p": "720p", "720p": "720p", "1080p": "1080p"},
    },
    "bytedance/seedance-2.0-mini-spicy/image-to-video": {
        "secs": (4, 15), "kind": "i2v",
        "usd": {"480p": 0.0387, "720p": 0.0821},
        # no 1080p tier on this model → 1080p requests render at 720p
        "res": {"480p": "480p", "720p": "720p", "1080p": "720p"},
    },
    # P-Video 2 Pro (Pruna AI, verified on SpicyAPI 2026-12-08, policyTier "unrestricted"). Sent with the
    # default generation_mode "speed": $0.02/s at 480p, $0.035/s at 768p. Has sound. Needs a prompt.
    "pruna-ai/p-video-2-pro/image-to-video": {
        "secs": (5, 15), "kind": "i2v", "requires_prompt": True,
        "usd": {"480p": 0.02, "768p": 0.035},
        "res": {"480p": "480p", "720p": "768p", "1080p": "768p"},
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
# Reference-to-video models (minimax h3 / h3-lite) accept only these fixed ratios
# and have no "auto" (they default to 16:9). "auto" is resolved to the nearest of
# these from the reference image's own shape (see _nearest_aspect).
R2V_ASPECTS = ("16:9", "9:16", "1:1", "4:3", "3:4", "21:9")
MAX_SECONDS = 30


class SpicyUserError(Exception):
    """A message that is safe to show the user as-is."""


def usd_to_credits(usd: float) -> int:
    """SPICY_MARKUP x cost, in credits, rounded up. Never less than 1."""
    raw = usd * SPICY_MARKUP / CREDIT_USD
    return max(1, int(math.ceil(round(raw, 6))))


def _aspect_value(a: str) -> float:
    """Numeric width/height for a "w:h" ratio string."""
    w, h = a.split(":")
    return int(w) / int(h)


def _nearest_aspect(url: str, allowed):
    """The ratio in `allowed` closest to the reference image's own shape.

    The spicy edit and reference-to-video models have no "auto" aspect ratio — they
    default to a fixed shape (1:1 or 16:9) and reject unknown values. So when the user
    picks "auto" we read the uploaded reference image and return whichever supported
    ratio is nearest, keeping the picture's shape. Returns None if the image can't be
    measured, and the caller then sends no ratio (model default) rather than a wrong or
    rejected one. Compared in log space so 4:3 vs 3:2 is judged perceptually, not by
    raw difference."""
    try:
        import io
        import requests
        from PIL import Image
        r = requests.get(url, timeout=15, stream=True)
        r.raise_for_status()
        data = r.raw.read(5_000_000, decode_content=True)  # a resized ref is small
        w, h = Image.open(io.BytesIO(data)).size
        if not w or not h:
            return None
        target = math.log(w / h)
        return min(allowed, key=lambda a: abs(math.log(_aspect_value(a)) - target))
    except Exception:
        log.exception("auto aspect measure failed url=%s", (url or "")[:120])
        return None


def _model_https(urls) -> list:
    """The only thing a Spicy model input may contain for a reference photo: an https URL.

    Data URIs, blob links and raw uploads are converted earlier (_prepare_spicy_ref).
    If one still slips through, it is dropped here so it is never written into the
    model script.
    """
    out = []
    for u in urls or []:
        u = str(u or "").strip()
        if u.startswith("https://"):
            out.append(u)
    return out


def _clean_refs(payload: dict, user_id=None) -> list:
    """Normalise reference images into private, resized, signed HTTPS URLs SpicyAPI can
    fetch. A local file arrives as a data: URI, which SpicyAPI can't read for anything but a
    tiny image, so each ref is resized and stored privately and we send a short-lived signed
    link. A ref that can't be prepared is dropped, so the caller never charges for one the
    model would ignore."""
    refs = payload.get("image_urls") or []
    if isinstance(refs, str):
        refs = [refs]
    one = payload.get("image_url")
    if one and one not in refs:
        refs = [one] + list(refs)
    import app as _app
    out = []
    seen = set()
    for u in refs:
        u = (u or "").strip()
        if not u or u.endswith("#") or u in seen:
            continue
        seen.add(u)
        if u.startswith("/") and not u.startswith("//"):  # a library link from this site
            import os
            u = (os.environ.get("PUBLIC_BASE_URL") or "https://percfectai.com").rstrip("/") + u
        signed = _app._prepare_spicy_ref(u, user_id=user_id)
        if signed and signed not in out:
            out.append(signed)
    return out


def _distinct_refs(payload: dict) -> int:
    """How many different reference photos the person sent (the same link twice counts once)."""
    refs = payload.get("image_urls") or []
    if isinstance(refs, str):
        refs = [refs]
    refs = list(refs) + ([payload["image_url"]] if payload.get("image_url") else [])
    return len({(u or "").strip() for u in refs if (u or "").strip() and not (u or "").strip().endswith("#")})


def image_model_for(n_refs: int) -> str:
    if n_refs <= 0:
        return IMAGE_TEXT_MODEL
    # Any reference image (1–14) → Seedream 4.5 edit (image-to-image).
    return IMAGE_MULTI_REF_MODEL


def _secs(asked) -> int:
    try:
        d = int(asked)
    except (TypeError, ValueError):
        d = 6
    return max(1, min(MAX_SECONDS, d))


# Picture shapes for the text-only picture model, which takes a width and a height.
IMAGE_SIZES = {
    "1:1": (1024, 1024), "9:16": (864, 1536), "3:4": (1152, 1536),
    "16:9": (1536, 864), "4:3": (1536, 1152), "3:2": (1536, 1024),
    "2:3": (1024, 1536), "21:9": (1536, 656),
}
LTX_VIDEO_MODELS = ("lightricks/ltx-2.3-spicy/image-to-video", "lightricks/ltx-2.3-spicy/video-extend",
                    "lightricks/ltx-2.3-spicy-lora/image-to-video")
SEEDANCE_VIDEO_MODELS = ("bytedance/seedance-2.5-spicy/image-to-video", "bytedance/seedance-2.5-spicy/video-extend")
# Models that accept a generate_audio flag.
AUDIO_VIDEO_MODELS = (
    "bytedance/seedance-2.5-spicy/image-to-video", "bytedance/seedance-2.5-spicy/video-extend",
    "bytedance/seedance-2.0-mini-spicy/image-to-video",
    "alibaba/wan-3.0-spicy/image-to-video",
    "alibaba/wan-2.7-spicy/image-to-video",
)
# Models with NO closing-frame (last_image_url) field — sending one would be rejected.
NO_LAST_FRAME_MODELS = (
    "lightricks/ltx-2.3-spicy/image-to-video", "lightricks/ltx-2.3-spicy/video-extend",
    "lightricks/ltx-2.3-spicy-lora/image-to-video",
    "alibaba/wan-2.7-spicy/image-to-video",
)

# —— The six spicy video models the user can pick (single reference → video) ——
# The front end shows ONLY an anonymized label ("Tier 1 · $" … "Tier 3 · $$");
# the tier is cosmetic, this id just chooses the model. Within a tier, "_low" is the
# cheaper "$" and "_high" the pricier "$$". Ordered priciest→cheapest across tiers.
# If the user picks nothing, DEFAULT_VIDEO_TIER (LTX 2.3 Spicy LoRA, owner's choice 2026-12-06) is used.
# The Videos page buttons come from spicy_video_models.py, which reads this table. The ids are stable keys;
# the tier a button shows under is set in spicy_video_models.VIDEO_TIER_LAYOUT, not by the id's prefix.
VIDEO_TIER_MODELS = {
    "t1_high": "bytedance/seedance-2.5-spicy/image-to-video",       # Tier 1 · $$  (0.216/s)
    "t1_low":  "alibaba/wan-2.7-spicy/image-to-video",              # Tier 1 · $   (0.1235/s, 720p+)
    "t2_high": "alibaba/wan-3.0-spicy/image-to-video",              # Tier 2 · $$  (0.057/s)
    "t2_low":  "bytedance/seedance-2.0-mini-spicy/image-to-video",  # Tier 2 · $   (0.0387/s)
    "t3_high": "minimax/h3-spicy/image-to-video",                   # Tier 3 · $$  (0.038/s)
    "t3_low":  "lightricks/ltx-2.3-spicy/image-to-video",           # Tier 3 · $   (0.019/s)
    "t2_pv2":  "pruna-ai/p-video-2-pro/image-to-video",            # P-Video 2 Pro (0.02/s 480p, 0.035/s 768p)
    "t3_lora": "lightricks/ltx-2.3-spicy-lora/image-to-video",      # Tier 3 · LTX 2.3 Spicy LoRA (0.0285/s)  DEFAULT
}
DEFAULT_VIDEO_TIER = "t3_lora"

def tier_model(tier_id: str | None) -> str:
    """Resolve a front-end tier id to a real model; default to LTX 2.3 Spicy LoRA when unset/unknown."""
    return VIDEO_TIER_MODELS.get((tier_id or "").strip(), VIDEO_TIER_MODELS[DEFAULT_VIDEO_TIER])


def _seed(payload: dict):
    """A seed the person typed (1 to 2147483647), or None for a random one."""
    try:
        s = int(payload.get("seed"))
    except (TypeError, ValueError):
        return None
    return s if 0 < s <= 2147483647 else None


def _truthy(v) -> bool:
    return v is True or str(v).strip().lower() in ("1", "true", "yes", "on")


def _falsy(v) -> bool:
    return v is False or str(v).strip().lower() in ("0", "false", "no", "off")


def _https_url(v) -> str:
    v = str(v or "").strip()
    return v if v.startswith("https://") and len(v) < 4000 else ""


def _video_extras(model: str, payload: dict, inp: dict) -> None:
    """Settings that only some video models take: seed, look (preset), sound and a closing frame."""
    seed = _seed(payload)
    if seed:
        inp["seed"] = seed
    closing = _https_url(payload.get("last_image_url"))
    if closing and model not in NO_LAST_FRAME_MODELS:
        inp["last_image_url"] = closing
    if model in LTX_VIDEO_MODELS and str(payload.get("look") or "").lower() in ("tuned", "original"):
        inp["preset"] = str(payload["look"]).lower()
    if model in AUDIO_VIDEO_MODELS:
        if _falsy(payload.get("sound")):
            inp["generate_audio"] = False
        elif _truthy(payload.get("sound")):
            inp["generate_audio"] = True


def _styled(prompt: str, payload: dict) -> str:
    """Same style wording as the regular Photos page (STYLE_PRESETS / _apply_style)."""
    style = str(payload.get("style") or "").strip()
    if not style or style.lower() == "none":
        return prompt
    try:
        import arena
        return arena._apply_style(prompt, style)
    except Exception:
        log.exception("style wrap failed")
        return prompt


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


def image_quote(n_refs: int, photo_model: str | None = None) -> dict:
    """Price of a Spicy picture. `photo_model` is a tier pick from spicy_photo_models; unset or the
    default "sd45" is today's built-in routing (Seedream 4.5 with photos, Z-Image Spicy Pro without)."""
    spec = spicy_photo_models.get(photo_model)
    if spec is not None and not spec.get("legacy"):
        q = spicy_photo_models.quote(spec["id"], n_refs)
        return {"model": q["model"], "credits": q["credits"], "usd": q["usd"], "ok": q["ok"],
                "hint": q["hint"], "notes": q["notes"]}
    model = image_model_for(n_refs)
    return {"model": model, "credits": usd_to_credits(IMAGE_RATES[model]), "usd": IMAGE_RATES[model]}


def video_quote(n_refs: int, duration=6, resolution=None, extend: bool = False, tier_id=None) -> dict:
    secs = _secs(duration)
    if extend:
        model = extend_model_for(secs)
    elif n_refs >= 2:
        model = video_model_for(n_refs, secs)   # 2+ references → reference-to-video (auto)
    else:
        model = tier_model(tier_id)              # single image → user-picked model (default LTX 2.3 Spicy LoRA)
    spec = VIDEO_MODELS[model]
    lo, hi = spec["secs"]
    secs = max(lo, min(hi, secs))
    site_res = (resolution or "480p").strip().lower()
    if site_res not in SITE_RESOLUTIONS:
        site_res = "480p"
    tier = spec["res"][site_res]
    long_r2v = spec["kind"] == "r2v" and secs > R2V_LONG_SECONDS
    if long_r2v and tier == "2k":
        tier = "768p"  # 2k is limited to 15 seconds on the reference-to-video models
    asked_secs = _secs(duration)
    what = "Spicy Extend" if extend else ("Spicy video with 2+ references" if n_refs >= 2 else "Spicy video")
    notes = []
    if tier != site_res:
        notes.append(f"{what} at this length can't do {site_res}, so it renders at {tier}.")
    if asked_secs > hi:
        notes.append(f"{what} goes up to {hi} seconds, so it will make {hi}s.")
    elif asked_secs < lo:
        notes.append(f"{what} needs at least {lo} seconds, so it will make {lo}s.")
    if long_r2v:
        notes.append(f"Videos with several photos cost double past {R2V_LONG_SECONDS} seconds.")
    if not extend and spec["kind"] == "i2v":
        notes.append("With one reference, the video keeps your image's shape.")
    return {
        "model": model,
        "kind": spec["kind"],
        "resolution": tier,
        "site_resolution": site_res,
        "duration": secs,
        # past 15 seconds the provider bills the whole reference-to-video clip at twice the rate
        "credits": usd_to_credits(spec["usd"][tier] * secs * (2 if long_r2v else 1)),
        "usd": round(spec["usd"][tier] * secs * (2 if long_r2v else 1), 6),
        "notes": notes,
    }


# —— credit hold ——————————————————————————————————————————————

def _hold(user_id, cost: int, is_admin: bool) -> int:
    """Take the credits now. Returns the amount held (0 only when there is nothing to charge).

    Owner rule (2026-12-08): everyone pays P×4, admins included — no free generations. The is_admin
    argument is kept for call-site compatibility but no longer grants a free pass.
    The balance is read fresh from the database and the new balance is written only if nobody changed it in
    between (credit_wallet.reserve_credits), so two creations started together can't both spend the same credits."""
    if cost <= 0:
        return 0
    from credit_wallet import reserve_credits

    try:
        ok, bal = reserve_credits(current_app.supabase, user_id, cost)
    except RuntimeError:
        raise SpicyUserError("Your balance was being updated. Please try again in a moment. You were not charged.")
    if not ok:
        raise SpicyUserError(f"This needs {cost:,} credits and you have {bal:,}. Buy credits to continue.")
    return cost


def _release(user_id, held: int) -> None:
    if held <= 0:
        return
    
    try:
        # add_credits_update(row, n) only builds the new balance; _grant_credits reads the
        # current balance and writes it. (Calling add_credits_update(user_id, ...) refunded nothing.)
        from credit_wallet import _grant_credits
        _grant_credits(user_id, held)
    except Exception:
        log.exception("spicy hold refund failed user=%s amount=%s", user_id, held)


MAX_CONCURRENT = 10  # creations one person may have running at the same time


def _check_capacity(user_id) -> None:
    """At most MAX_CONCURRENT unfinished creations per user (ignoring ones stuck for 3+ hours)."""
    import datetime

    
    cutoff = (datetime.datetime.now(datetime.timezone.utc) - datetime.timedelta(hours=3)).isoformat()
    try:
        res = (
            current_app.supabase.table("spicy_tasks").select("task_id", count="exact")
            .eq("user_id", user_id).eq("status", "pending").gte("created_at", cutoff).execute()
        )
        running = res.count if getattr(res, "count", None) is not None else len(res.data or [])
    except Exception:
        log.exception("spicy capacity check failed; allowing")
        return
    if running >= MAX_CONCURRENT:
        raise SpicyUserError(f"You have {MAX_CONCURRENT} creations in progress. Wait for one to finish, then start another.")


def settle_user_tasks(user_id) -> None:
    """Give back the held credits of this person's failed creations.

    The vault backend marks a creation failed and sends a one-line alert to /api/spicy/alert,
    which calls this, so the refund is immediate. Passed creations are not touched: their
    credits were taken at the start and simply stay spent. Each refund is claimed with a
    conditional update so it can only be paid once. Also runs when someone starts or checks a
    creation, in case an alert was lost while the site was down."""
    
    sb = current_app.supabase
    try:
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
        
        current_app.supabase.table("spicy_tasks").insert([{
            "task_id": result["task_id"],
            "user_id": user_id,
            "kind": kind,
            "model_id": model,
            "prompt": (payload.get("prompt") or "")[:4000],
            "status": "pending",
            "usd_cost": usd,
            "charged": held,
            "key_label": key_label,
            "cb_token": cb_token,
            "storage_path": ",".join(payload.get("image_urls") or [])[:2000],
        }]).execute()
    except Exception:
        log.exception("spicy pending row insert failed task=%s", result.get("task_id"))
        _release(user_id, held)
        raise SpicyUserError("Generation couldn't be tracked, so it was cancelled. You were not charged.")
    return result, held


# —— handlers (dispatch calls fn(user_id, payload)) ————————————————

SEEDREAM_ASPECTS = ("1:1", "4:3", "3:4", "16:9", "9:16", "3:2", "2:3", "21:9")


def run_spicy_image(user_id, payload: dict) -> dict:
    """Spicy picture generation.

      references → bytedance/seedream-4.5/edit  (image-to-image, 1–14 refs)
      none       → alibaba/z-image-spicy-pro/text-to-image

    Every reference is stored as a signed HTTPS URL first (original pixels when the
    file is already a normal upright JPEG, PNG or WebP). Only that URL is placed in
    the model input. If a reference is supplied but can't be prepared, the job is
    refused before any credits are charged."""
    prompt = (payload.get("prompt") or "").strip()
    if not prompt:
        raise SpicyUserError("Write a prompt first.")

    had_refs = bool(payload.get("image_url") or payload.get("image_urls"))
    refs = _model_https(_clean_refs(payload, user_id))[:IMAGE_MULTI_REF_MAX]
    if had_refs and not refs:
        raise SpicyUserError(
            "Your reference image couldn't be read. Please re-add it and try again. "
            "You were not charged."
        )
    # Carry the prepared (signed) refs on the payload so tracking stores those, not base64.
    payload = {**payload, "image_urls": refs, "image_url": (refs[0] if refs else None)}

    prompt = _photo_ref_words(_styled(prompt, payload))
    aspect = (payload.get("aspect_ratio") or "").strip()

    # A tier pick from the Photos page (spicy_photo_models). Unset or "sd45" keeps the built-in path below.
    pick = spicy_photo_models.from_request(payload)
    spec = spicy_photo_models.get(pick) if pick else None
    if pick and spec is None:
        raise SpicyUserError("That photo model isn't available. You were not charged.")
    if spec is not None and not spec.get("legacy"):
        q = spicy_photo_models.quote(spec["id"], len(refs))
        if not q["ok"]:
            raise SpicyUserError(q["hint"] + " You were not charged.")
        inp = spicy_photo_models.input_for(spec, q["kind"], prompt, refs, aspect, _seed(payload), _nearest_aspect)
        result, held = _create(user_id, payload, "image", q["model"], inp, q["credits"],
                               {"refs": len(refs), "photo_model": spec["id"]}, q["usd"])
        return {"task_id": result["task_id"], "status": "rendering", "credits": held}

    if refs:
        model = IMAGE_MULTI_REF_MODEL
        size = str(payload.get("image_size") or "2k").lower()
        inp = {
            "prompt": prompt,
            "image_urls": refs,
            "resolution": size if size in ("2k", "4k") else "2k",
        }
        # Seedream edit has no "auto" (it defaults to 1:1). On "auto" we match the
        # uploaded image's shape by sending the nearest ratio it does support.
        if aspect == "auto":
            auto = _nearest_aspect(refs[0], SEEDREAM_ASPECTS)
            if auto:
                inp["aspect_ratio"] = auto
        elif aspect in SEEDREAM_ASPECTS:
            inp["aspect_ratio"] = aspect
    else:
        model = IMAGE_TEXT_MODEL
        inp = {"prompt": prompt}
        if aspect in IMAGE_SIZES:
            inp["width"], inp["height"] = IMAGE_SIZES[aspect]
        seed = _seed(payload)
        if seed:
            inp["seed"] = seed
        if _truthy(payload.get("expand_prompt")):
            inp["enable_prompt_expansion"] = True

    cost = usd_to_credits(IMAGE_RATES[model])
    result, held = _create(user_id, payload, "image", model, inp, cost, {"refs": len(refs)}, IMAGE_RATES[model])
    return {"task_id": result["task_id"], "status": "rendering", "credits": held}


def run_spicy_video(user_id, payload: dict) -> dict:
    prompt = (payload.get("prompt") or "").strip()
    _tid = str(payload.get("tier_id") or "").strip()
    if _tid and _tid not in VIDEO_TIER_MODELS:
        raise SpicyUserError("That video model isn't available. You were not charged.")
    given = _distinct_refs(payload)
    refs = _model_https(_clean_refs(payload, user_id))[:VIDEO_MULTI_REF_MAX]
    if not refs:
        raise SpicyUserError("Add a reference image to make a spicy video.")
    if len(refs) < min(given, VIDEO_MULTI_REF_MAX):
        # A photo that can't be read must not quietly turn a multi-photo video into a one-photo video.
        raise SpicyUserError("One of your reference photos couldn't be read. Please re-add it and try again. You were not charged.")
    if len(refs) > VIDEO_R2V_REF_LIMIT:
        raise SpicyUserError(f"Videos take up to {VIDEO_R2V_REF_LIMIT} reference photos. Remove {len(refs) - VIDEO_R2V_REF_LIMIT} and try again. You were not charged.")
    # Carry the prepared (signed) refs on the payload so the task row stores those links,
    # not base64. The callback uses the first one as the video's preview picture in the vault.
    payload = {**payload, "image_urls": refs, "image_url": refs[0]}
    q = video_quote(len(refs), payload.get("duration_seconds"), payload.get("resolution"),
                    tier_id=payload.get("tier_id"))
    if VIDEO_MODELS[q["model"]].get("requires_prompt") and not prompt:
        raise SpicyUserError("This video option needs a prompt — describe the motion you want, then try again.")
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
        # reference-to-video has no "auto" (it defaults to 16:9). On "auto" we match
        # the first reference image's shape with the nearest ratio it does support.
        aspect = (payload.get("aspect_ratio") or "").strip()
        if aspect == "auto":
            auto = _nearest_aspect(refs[0], R2V_ASPECTS)
            if auto:
                inp["aspect_ratio"] = auto
        elif aspect in R2V_ASPECTS:
            inp["aspect_ratio"] = aspect
        audio = payload.get("reference_audio_urls") or []
        if isinstance(audio, str):
            audio = [audio]
        audio = [u for u in (_https_url(a) for a in audio) if u][:3]
        if audio:
            inp["reference_audio_urls"] = audio
    if q["kind"] == "i2v":
        _video_extras(q["model"], payload, inp)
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
    _video_extras(q["model"], payload, inp)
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
