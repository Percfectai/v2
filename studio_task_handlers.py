"""Central registry of all studio generation task handlers."""

from __future__ import annotations

import datetime
from concurrent.futures import ThreadPoolExecutor
from typing import Any, Callable, Dict

TASK_HANDLERS: Dict[str, Callable[[int, dict], dict]] = {}


def register(kind: str):
    def deco(fn: Callable[[int, dict], dict]):
        TASK_HANDLERS[kind] = fn
        return fn
    return deco


def dispatch(kind: str, user_id: int, payload: dict) -> dict:
    fn = TASK_HANDLERS.get(kind)
    if not fn:
        raise RuntimeError(f"No task handler registered for kind={kind!r}")
    return fn(user_id, payload)


def kinds() -> list[str]:
    return sorted(TASK_HANDLERS.keys())


def _app():
    import app as app_module
    return app_module


def _job_media_key() -> str:
    """Media key for this job thread (studio_jobs binds one via use_key).

    Prefer this for single-shot gens so we never double next_key().
    """
    from xai_keys import get_api_key
    return get_api_key()


def _fresh_media_key() -> str:
    """New media key for parallel workers (ThreadPool has no ContextVar)."""
    from xai_keys import next_key
    return next_key()


def _generate_character_xai(a, prompt: str, image_url=None, image_urls=None, api_key=None, provider=None):
    refs = []
    if image_urls:
        refs = [u for u in image_urls if u]
    elif image_url:
        refs = [image_url]
    p = (prompt or "").rstrip()
    kw = {"aspect_ratio": "1:1", "force_aspect": True, "exact_prompt": True, "api_key": api_key, "provider": provider}
    if len(refs) > 1:
        return a.generate_image_xai(p, image_urls=refs, **kw)
    if refs:
        return a.generate_image_xai(p, refs[0], **kw)
    return a.generate_image_xai(p, None, **kw)


# ── Studio ────────────────────────────────────────────────────

def _photo_source_images(payload: dict) -> list:
    """Normalize 0–N reference images for Percfect Pictures generate/batch."""
    source_image = payload.get("source_image")
    source_images = payload.get("source_images") or []
    if isinstance(source_images, str):
        source_images = [source_images]
    source_images = [u for u in source_images if u]
    if not source_images and source_image:
        source_images = [source_image]
    try:
        from credit_wallet import MAX_REFERENCE_PHOTOS
        max_n = int(MAX_REFERENCE_PHOTOS)
    except Exception:
        max_n = 3
    return source_images[:max_n]


def _generate_photo_xai(a, full_prompt: str, refs: list, aspect_ratio: str = "auto", api_key: str = None, exact: bool = False):
    # Photos size chip → Imagine aspect_ratio field (not prompt text)
    ar = (aspect_ratio or "auto").strip() or "auto"
    kw = {"aspect_ratio": ar, "api_key": api_key}
    if exact:
        kw["exact_prompt"] = True  # Card Studio: Nick's prompt goes out word for word
    if not refs:
        return a.generate_image_xai(full_prompt, None, **kw)
    if len(refs) == 1:
        return a.generate_image_xai(full_prompt, refs[0], **kw)
    return a.generate_image_xai(full_prompt, image_urls=refs, **kw)


@register("image")
def handle_image(user_id: int, payload: dict) -> dict:
    a = _app()
    full_prompt = payload["full_prompt"]
    refs = _photo_source_images(payload)
    is_admin = bool(payload.get("is_admin"))
    aspect_ratio = payload.get("aspect_ratio") or "auto"

    res = a.supabase.table("users").select("picture_credits,video_credits,images_today").eq("id", user_id).single().execute()
    user_data = res.data or {}

    # Explicit key for the HTTP call. Prefer get_api_key() so we reuse the key
    # already bound by studio_jobs (use_key(next_key())) — do NOT call next_key()
    # again here or we double-advance the round-robin and skip a media key.
    import time as _time
    t0 = _time.time()
    result = _generate_photo_xai(
        a, full_prompt, refs, aspect_ratio=aspect_ratio, api_key=_job_media_key(),
        exact=bool(payload.get("exact_prompt")),
    )
    t_xai = _time.time() - t0
    data = (result or {}).get("data") or []
    image_url = data[0].get("url") if data else None
    if not image_url:
        raise Exception(
            "No image was returned — this usually means the prompt was filtered. "
            "You were NOT charged a credit. Try rephrasing your prompt."
        )

    t1 = _time.time()
    image_url = a._persist_image(image_url)
    t_persist = _time.time() - t1
    try:
        log = getattr(a, "app", None)
        log = getattr(log, "logger", None) or getattr(a, "logger", None)
        if log:
            log.info(
                "handle_image timing user=%s refs=%s xai=%.1fs persist=%.1fs total=%.1fs",
                user_id, len(refs or []), t_xai, t_persist, _time.time() - t0,
            )
    except Exception:
        pass

    try:
        from credit_wallet import photo_generate_cost
        cost = int(payload.get("cost") or photo_generate_cost(len(refs)))
    except Exception:
        cost = 1
    if not is_admin:
        if not a._apply_spend(user_id, user_data, cost, {"images_today": int(user_data.get("images_today") or 0) + 1}):
            raise Exception("No credits remaining. Buy credits or redeem a coupon.")

    a.supabase.table("generations").insert({
        "user_id": user_id,
        "type": "image",
        "prompt": full_prompt,
        "output_url": image_url,
        "created_at": datetime.datetime.utcnow().isoformat(),
    }).execute()

    return {"url": image_url, "type": "image", "charged": cost}


@register("batch")
def handle_batch(user_id: int, payload: dict) -> dict:
    """Batch of N images — true multi-key parallel (one key per in-flight image).

    ThreadPoolExecutor workers do NOT inherit the job's ContextVar key, so each
    wave image must call next_key() itself. That is intentional (not double-burn
    of the same request) — only the single unused job-bound key is skipped.
    """
    a = _app()
    model = (payload.get("model") or "").strip().lower()
    if "spicy" in model:
        raise Exception("For batch images, use the standard generate.")
    batch_n = max(1, min(10, int(payload.get("batch_n") or 10)))
    full_prompt = payload["full_prompt"]
    refs = _photo_source_images(payload)
    is_admin = bool(payload.get("is_admin"))
    aspect_ratio = payload.get("aspect_ratio") or "auto"

    res = a.supabase.table("users").select("picture_credits,video_credits,images_today").eq("id", user_id).single().execute()
    user_data = res.data or {})

    from xai_keys import load_xai_keys, next_key

    pool = load_xai_keys()
    # Full parallel: one worker per image, up to key pool size (15 keys → batch 10 in 1 wave)
    workers = max(1, min(batch_n, len(pool) if pool else 1))

    urls = []

    def _one(_i):
        try:
            key = next_key()
            r = _generate_photo_xai(
                a, full_prompt, refs, aspect_ratio=aspect_ratio, api_key=key
            )
            data = (r or {}).get("data") or []
            u = data[0].get("url") if data else None
            return a._persist_image(u) if u else None
        except Exception as exc:
            try:
                log = getattr(getattr(a, "app", None), "logger", None) or getattr(a, "logger", None)
                if log:
                    log.warning("batch image %s failed: %s", _i, exc)
            except Exception:
                pass
            return None

    # Wave-based fill. Allow a couple empty waves — transient key/filter flops
    # should not kill ×5 after one bad concurrent wave.
    remaining = batch_n
    attempts = 0
    max_attempts = batch_n * 4
    empty_waves = 0
    while remaining > 0 and attempts < max_attempts:
        wave = min(workers, remaining, max_attempts - attempts)
        if wave <= 0:
            break
        attempts += wave
        got = 0
        with ThreadPoolExecutor(max_workers=wave) as ex:
            for u in ex.map(_one, range(wave)):
                if u:
                    urls.append(u)
                    got += 1
                    remaining = batch_n - len(urls)
                    if remaining <= 0:
                        break
        if len(urls) >= batch_n:
            break
        if got == 0:
            empty_waves += 1
            if empty_waves >= 2 and not urls:
                break
            if empty_waves >= 3:
                break
        else:
            empty_waves = 0

    urls = urls[:batch_n]
    made = len(urls)
    if made and not is_admin:
        a._apply_spend(user_id, user_data, made, {"images_today": int(user_data.get("images_today") or 0) + made})

    now = datetime.datetime.utcnow().isoformat()
    for u in urls:
        try:
            a.supabase.table("generations").insert({
                "user_id": user_id, "type": "image",
                "prompt": full_prompt, "output_url": u, "created_at": now,
            }).execute()
        except Exception:
            pass

    if not made:
        raise Exception("None of the batch images generated — the prompt may be filtered. You were NOT charged.")
    return {"urls": urls, "made": made, "failed": batch_n - made, "charged": made, "type": "batch"}


@register("video")
def handle_video(user_id: int, payload: dict) -> dict:
    a = _app()
    prompt = payload["prompt"]
    image_url = payload.get("image_url")
    reference_images = payload.get("reference_images") or None
    if isinstance(reference_images, list):
        reference_images = [u for u in reference_images if u]
        if len(reference_images) < 2:
            # 0–1 dense list → single image path
            if reference_images and not image_url:
                image_url = reference_images[0]
            reference_images = None
    else:
        reference_images = None
    duration = int(payload.get("duration") or 6)
    cost = int(payload.get("cost") or a.video_cost(duration))
    is_admin = bool(payload.get("is_admin"))
    model = (payload.get("model") or "grok").strip().lower()

    res = a.supabase.table("users").select("picture_credits,video_credits,videos_today").eq("id", user_id).single().execute()
    user_data = res.data or {})

    used_model = "grok-imagine-video"
    if model in ("wan-2.2", "wan", "wan2.2", "12.2"):
        # Replicate WAN 2.2 (NOT fal) — Videos page under Extend only
        # Duration forced to 200s — no other choice (Nick)
        import replicate_wan
        if not replicate_wan.is_configured():
            raise Exception(
                "REPLICATE_API_TOKEN not configured — set the Replicate key for WAN 2.2."
            )
        duration = int(getattr(replicate_wan, "WAN_DURATION_SEC", 200) or 200)
        cost = int(payload.get("cost") or a.video_cost(duration))
        # WAN path: first ref only (no multi-ref API)
        wan_img = image_url or ((reference_images or [None])[0])
        result = replicate_wan.generate_video_wan_replicate(
            prompt, image_url=wan_img, duration=duration
        )
        video_url = (result.get("video") or {}).get("url") or result.get("url")
        used_model = "wan-2.2"
    else:
        # 2+ refs → xAI reference-to-video; 0–1 → text / image-to-video
        result = a.generate_video_xai(
            prompt,
            image_url=image_url,
            duration=duration,
            api_key=_job_media_key(),
            reference_images=reference_images,
        )
        video_url = (result.get("video") or {}).get("url") \
            or result.get("url") \
            or (result.get("data") or [{}])[0].get("url")
        if reference_images:
            used_model = "grok-imagine-video-ref"
    if not video_url:
        raise Exception("Video generator returned no URL.")
    video_url = a._persist_video(video_url)

    if not is_admin:
        if not a._apply_spend(user_id, user_data, cost, {"videos_today": int(user_data.get("videos_today") or 0) + 1}):
            raise Exception("Not enough credits for this video length.")

    import video_chains as vc

    # Fresh generate = new chain. Re-roll / last-frame pass chain_id or continue_chain.
    if payload.get("chain_id") or payload.get("source_id") or payload.get("continue_chain"):
        chain_id = vc.resolve_video_chain_id(
            a.supabase,
            user_id,
            chain_id=payload.get("chain_id"),
            source_id=payload.get("source_id"),
            video_url=payload.get("source_video_url"),
        )
    else:
        chain_id = vc.new_video_chain_id()
    saved = vc.insert_video_generation(
        a.supabase, user_id, prompt, video_url, chain_id=chain_id,
    )

    out = {
        "url": video_url,
        "type": "video",
        "charged": cost,
        "model": used_model,
        "chain_id": saved.get("chain_id") or chain_id,
        "generation_id": saved.get("id"),
    }
    return out


@register("extend")
def handle_extend(user_id: int, payload: dict) -> dict:
    a = _app()
    prompt = payload["prompt"]
    video_url = payload["video_url"]
    secs = int(payload.get("secs") or a.EXTEND_SECONDS)
    # Extend rate is separate from base gen (Nick: 6 cr/s → +6s = 36)
    try:
        from credit_wallet import extend_video_cost
        cost = int(payload.get("cost") or extend_video_cost(secs))
    except Exception:
        cost = int(payload.get("cost") or a.video_cost(secs))
    is_admin = bool(payload.get("is_admin"))

    res = a.supabase.table("users").select("picture_credits,video_credits,videos_today").eq("id", user_id).single().execute()
    user_data = res.data or {})

    result = a.extend_video_xai(prompt, video_url, secs, api_key=_job_media_key())
    new_url = (result.get("video") or {}).get("url") \
        or result.get("url") \
        or (result.get("data") or [{}])[0].get("url")
    if not new_url:
        raise Exception("no video url returned")
    new_url = a._persist_video(new_url)

    if not is_admin:
        if not a._apply_spend(user_id, user_data, cost, {"videos_today": int(user_data.get("videos_today") or 0) + 1}):
            raise Exception("Not enough credits to extend this video.")

    import video_chains as vc

    chain_id = vc.resolve_video_chain_id(
        a.supabase,
        user_id,
        chain_id=payload.get("chain_id"),
        source_id=payload.get("source_id"),
        video_url=video_url,
    )
    saved = vc.insert_video_generation(
        a.supabase, user_id, prompt, new_url, chain_id=chain_id,
    )
    return {
        "url": new_url,
        "type": "video",
        "charged": cost,
        "chain_id": saved.get("chain_id") or chain_id,
        "generation_id": saved.get("id"),
    }
