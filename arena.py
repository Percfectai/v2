"""Arena blueprint — hidden prompt engine and secret sauce."""
from flask import Blueprint
import datetime
import json
import os
import requests
from app_shared import FAL_KEY, FAL_MODEL, XAI_BASE_URL, _align_photo_prompt_and_refs, _persist_video, _public_image_url_for_xai, app, supabase
from credit_wallet import MAX_REFERENCE_PHOTOS
from arena_helpers import _apply_spend
bp = Blueprint("arena", __name__)

def init_app(app):
    if bp.name not in getattr(app, "blueprints", {}):
        app.register_blueprint(bp)

# ── Hidden prompt engine ("secret sauce") ─────────────────
# Users only see the short style label; the site invisibly wraps their prompt
# with the rich descriptor below + the base boost. Tweak this wording anytime —
# it's server-side, so customers can never see or copy it.
# Base boost on EVERY image. "mature adult proportions" pushes hard away from the
# bubbly/childlike look — characters read as grown adults, never kids.
STUDIO_BASE_BOOST = "bold clean outlines, vibrant saturated colors, dramatic cinematic lighting, mature adult proportions, highly detailed, masterpiece, best quality, 8k"
STYLE_PRESETS = {
    "GTA 5": "Grand Theft Auto V (GTA 5 / GTA V) loading-screen art style, Stephen Bliss, Rockstar Games illustration, bold black outlines, gritty stylized realism, not generic GTA, specifically GTA 5",
    "GTA V": "Grand Theft Auto V (GTA 5 / GTA V) loading-screen art style, Stephen Bliss, Rockstar Games illustration, bold black outlines, gritty stylized realism, not generic GTA, specifically GTA 5",
    "GTA": "Grand Theft Auto V (GTA 5 / GTA V) loading-screen art style, Stephen Bliss, Rockstar Games illustration, bold black outlines, gritty stylized realism, not generic GTA, specifically GTA 5",
    "Concept Art": "professional concept art, painterly detailed rendering, ArtStation trending, cinematic composition, moody",
    "3D Animation": "high-end 3D CGI animation render, realistic mature adult proportions, cinematic volumetric lighting, detailed textures, not 2D, not Pixar cartoon",
    "3D Pixar": "Pixar 3D animation style, Disney Pixar feature-film render, subsurface scattering, stylized but mature adult proportions, cinematic lighting, not 2D, not photoreal",
    "2D Animation": "2D animation feature-film style, hand-drawn 2D animated movie look, clean 2D line and paint, mature adult character design, not 3D, not anime",
    "Realistic": "hyper-realistic cinematic photograph, natural lighting, lifelike detailed skin, shallow depth of field",
    "Anime": "mature anime illustration, clean crisp linework, cel shading, adult character design",
}


def _photo_style_is_set(style: str) -> bool:
    """True when a real style chip is selected (not None / blank)."""
    s = (style or "").strip()
    if not s or s.lower() == "none":
        return False
    return s in STYLE_PRESETS or bool(s)


def _apply_style(prompt: str, style: str) -> str:
    """Wrap the user's prompt with the hidden style descriptor + base boost.
    'None' (or blank) = leave the prompt exactly as typed — no style, no boost —
    so image-to-image edits respect the source instead of getting repainted.

    Empty prompt + a style chip is allowed: we seed a generic subject line then
    append the preset (so Generate works with only a style selected).
    """
    style = (style or "").strip()
    if not style or style.lower() == "none":
        return (prompt or "").strip()
    user = (prompt or "").strip()
    if not user:
        user = "Create a striking, highly detailed image"
    parts = [user]
    desc = STYLE_PRESETS.get(style)
    if desc:
        parts.append(desc)
    parts.append(STUDIO_BASE_BOOST)
    return ", ".join(p for p in parts if p)


def _parse_split_n(raw) -> int:
    """Allowed multi-panel splits: 4, 6, or 8. Else 0 (off)."""
    try:
        n = int(raw or 0)
    except (TypeError, ValueError):
        return 0
    return n if n in (4, 6, 8) else 0


def _apply_split_screen_prompt(prompt: str, split_n: int) -> str:
    """Photos four-way / six-way / eight-way: user words, then parenthesis.

    a woman fighting, (four-way multi panel split screen)
    """
    n = _parse_split_n(split_n)
    user = (prompt or "").strip()
    if not n:
        return user
    words = {4: "four-way", 6: "six-way", 8: "eight-way"}
    way = words[n]
    tag = f"({way} multi panel split screen)"
    low = user.lower()
    if "multi panel split screen" in low or f"{way} split screen" in low:
        return user
    if user:
        return f"{user}, {tag}"
    return tag


def generate_image_gemini(
    prompt: str,
    image_url: str = None,
    image_urls: list = None,
    aspect_ratio: str = None,
) -> dict:
    """Generate image via Google Gemini 2.5 Flash Image with the exact unedited prompt."""
    import base64
    import urllib.request
    key = os.getenv("GEMINI_API_KEY")
    if not key:
        raise Exception("GEMINI_API_KEY not configured on server")
    url = f"https://generativelanguage.googleapis.com/v1beta/models/gemini-2.5-flash-image:generateContent?key={key}"
    parts = []
    refs = [u for u in (image_urls or ([image_url] if image_url else [])) if u]
    for r in refs[:3]:
        try:
            if r.startswith("data:"):
                hdr, b64data = r.split(",", 1)
                mime = hdr.split(";")[0].replace("data:", "")
                parts.append({"inline_data": {"mime_type": mime, "data": b64data}})
            elif r.startswith("http"):
                req = urllib.request.Request(r, headers={"User-Agent": "Percfect/1.0"})
                with urllib.request.urlopen(req, timeout=10) as resp:
                    data = resp.read()
                    ctype = resp.headers.get("Content-Type", "image/jpeg").split(";")[0].strip()
                    parts.append({"inline_data": {"mime_type": ctype, "data": base64.b64encode(data).decode("utf-8")}})
        except Exception as e:
            try:
                app.logger.warning("Gemini ref load error: %s", e)
            except Exception:
                pass
    parts.append({"text": prompt})
    payload = {
        "contents": [{"parts": parts}],
        "generationConfig": {"responseModalities": ["IMAGE"]}
    }
    req = urllib.request.Request(url, data=json.dumps(payload).encode("utf-8"), headers={"Content-Type": "application/json"})
    with urllib.request.urlopen(req, timeout=35) as resp:
        res = json.loads(resp.read())
        cand = res.get("candidates", [{}])[0]
        for p in cand.get("content", {}).get("parts", []):
            if "inlineData" in p:
                mime = p["inlineData"].get("mimeType", "image/png")
                b64 = p["inlineData"]["data"]
                return {"data": [{"url": f"data:{mime};base64,{b64}", "b64_json": b64}], "provider": "gemini"}
    raise Exception("Gemini returned no image.")


def generate_image_xai(
    prompt: str,
    image_url: str = None,
    n: int = 1,
    aspect_ratio: str = None,
    image_urls: list = None,
    api_key: str = None,
    force_aspect: bool = False,
    exact_prompt: bool = False,
    provider: str = None,
    gemini_fallback: bool = True,
) -> dict:
    """Generate or edit via Grok Imagine (fast path first, fail fast), with Gemini fallback.

    gemini_fallback=False: raise on xAI failure instead of calling Gemini, so the caller
    (Pics handle_image) can try the SpicyAPI xAI model first. Default True = unchanged."""
    if provider == "gemini":
        return generate_image_gemini(prompt, image_url=image_url, image_urls=image_urls, aspect_ratio=aspect_ratio)
    if provider == "fal":
        fal_urls = generate_image_fal(prompt, num_images=1)
        if fal_urls:
            return {"data": [{"url": fal_urls[0]}], "provider": "fal"}

    from xai_keys import get_api_key, image_model_ids
    try:
        key = (api_key or get_api_key() or "").strip()
    except Exception:
        key = ""
    if not key:
        if not gemini_fallback:
            raise Exception("No xAI image key configured.")
        return generate_image_gemini(prompt, image_url=image_url, image_urls=image_urls, aspect_ratio=aspect_ratio)
    headers = {
        "Authorization": f"Bearer {key}",
        "Content-Type": "application/json",
    }
    # Size chip → xAI `aspect_ratio` JSON field (never stuffed into the prompt).
    # Characters: force_aspect=True + 1:1. Photos: send the chip, including with refs.
    ar_raw = (aspect_ratio if aspect_ratio is not None else "auto")
    ar_raw = str(ar_raw).strip().lower() or "auto"
    _ar_map = {
        "auto": "auto", "default": "auto", "none": "auto",
        "1:1": "1:1", "square": "1:1",
        "9:16": "9:16", "portrait": "9:16",
        "16:9": "16:9", "landscape": "16:9",
        "3:4": "3:4", "4:3": "4:3",
        "3:2": "3:2", "2:3": "2:3",
    }
    ar_norm = _ar_map.get(ar_raw) or (ar_raw if ":" in ar_raw else "auto")
    use_auto = ar_norm == "auto"
    if force_aspect and use_auto:
        ar_norm = "1:1"
        use_auto = False
    urls = []
    if image_urls:
        urls = [u for u in image_urls if u][:MAX_REFERENCE_PHOTOS]
    elif image_url:
        urls = [image_url]

    models = image_model_ids()
    last_err = None
    n = max(1, int(n or 1))

    def _with_aspect(payload: dict) -> dict:
        """xAI `aspect_ratio`: top-level JSON field, quoted string ("16:9", "auto").
        Per xAI's OpenAPI spec it applies to /images/generations and to MULTI-image
        edits (`images` array). A single-image edit (`image` / `image_url`) must NOT
        set it: the output shape is auto-detected from that photo (no warping).
        Never prompt text. Characters lock 1:1 via force_aspect."""
        payload.pop("aspect_ratio", None)
        if ("image" in payload or "image_url" in payload) and not force_aspect:
            return payload
        payload["aspect_ratio"] = "auto" if use_auto else ar_norm
        return payload

    def _is_model_unavailable(status: int, body: str) -> bool:
        b = (body or "").lower()
        if status == 404:
            return True
        if status not in (400, 403, 422):
            return False
        return any(
            k in b
            for k in (
                "model",
                "not found",
                "does not exist",
                "unknown model",
                "not available",
                "not supported",
                "access denied",
                "permission",
                "unauthorized",
            )
        )

    def _is_content_block(body: str) -> bool:
        b = (body or "").lower()
        return any(
            k in b
            for k in (
                "moderat",
                "safety",
                "policy",
                "nsfw",
                "rejected",
                "violat",
                "blocked",
                "content filter",
                "not allowed",
            )
        )

    for mi, model in enumerate(models):
        # Build one or more payload shapes. Image-edits: object form first, then
        # image_url field (some keys/models only accept one shape).
        attempts = []  # list of (shape_label, payload)
        if urls:
            endpoint = f"{XAI_BASE_URL}/images/edits"
            if len(urls) == 1:
                attempts.append(("single:image-obj", _with_aspect({
                    "model": model,
                    "prompt": prompt,
                    "image": {"url": urls[0], "type": "image_url"},
                })))
                attempts.append(("single:image_url", _with_aspect({
                    "model": model,
                    "prompt": prompt,
                    "image_url": urls[0],
                })))
            else:
                # Official REST API (docs.x.ai …/inference/images): multi-ref uses
                # field "images" (array, max 3), each item {url} or {file_id}.
                # Mutually exclusive with singular "image". Documented shape FIRST.
                attempts.append(("multi:images-url (documented)", _with_aspect({
                    "model": model,
                    "prompt": prompt,
                    "images": [{"url": u} for u in urls],
                })))
                # Same array field; each item also accepts image_url key (compat).
                attempts.append(("multi:images-image_url-key (compat)", _with_aspect({
                    "model": model,
                    "prompt": prompt,
                    "images": [{"image_url": u} for u in urls],
                })))
                # Pre-fix legacy: typed objects (single-edit curl style with type).
                attempts.append(("multi:images-url-typed (legacy)", _with_aspect({
                    "model": model,
                    "prompt": prompt,
                    "images": [{"url": u, "type": "image_url"} for u in urls],
                })))
                # Last resort: first ref only. Remap/strip <IMAGE_N> so no tag
                # references a missing image (same densify+remap as Photos).
                _, _p1 = _align_photo_prompt_and_refs(prompt or "", [urls[0]])
                attempts.append(("multi->single-ref fallback", _with_aspect({
                    "model": model,
                    "prompt": _p1,
                    "image": {"url": urls[0], "type": "image_url"},
                })))
        else:
            endpoint = f"{XAI_BASE_URL}/images/generations"
            attempts.append(("text-only", _with_aspect({
                "model": model,
                "prompt": prompt,
                "n": n,
            })))

        # GO-1 fail-fast: happy path ~5–15s. Never stack 70s+70s on shapes/models.
        # Text-only: 35s. Refs/edits: 45s. Multi-n: 55s. One timeout = fail (no 2nd wait).
        if n > 1 and not urls:
            timeout = 55
        elif urls:
            timeout = 45 if mi == 0 else 30
        else:
            timeout = 35 if mi == 0 else 25

        status_code = None
        body = ""
        timed_out = False
        for shape_label, payload in attempts:
            resp = None
            try:
                resp = requests.post(
                    endpoint, json=payload, headers=headers, timeout=timeout
                )
            except requests.Timeout:
                last_err = f"xAI image timeout model={model}"
                # FAIL FAST — do not try another payload shape for another full timeout
                # (that was stacking waits past 1 minute on a single photo).
                raise Exception(last_err)
            except requests.RequestException as e:
                last_err = f"xAI image network error model={model}: {e}"
                resp = None
                continue

            if resp is None:
                continue
            if resp.ok:
                try:
                    app.logger.info(
                        "xAI image payload shape succeeded: %s (model=%s, refs=%d, aspect_ratio_sent=%s)",
                        shape_label, model, len(urls), payload.get("aspect_ratio", "OMITTED"),
                    )
                except Exception:
                    pass
                return resp.json()

            status_code = resp.status_code
            body = resp.text or ""
            last_err = f"xAI image error {status_code} model={model}: {body}"

            # Content filter — fail immediately (retrying shape wastes a full gen)
            if _is_content_block(body):
                raise Exception(last_err)

            # Try next payload shape on 400/422 only (fast errors); otherwise stop
            if status_code not in (400, 422):
                break

        if timed_out and status_code is None:
            raise Exception(last_err or "xAI image timeout")

        if last_err and status_code is None:
            # network errors — only try next model if we still have one
            continue

        # multi-n not supported → stop model ladder, let batch handler parallel-fill
        if not urls and n > 1 and status_code in (400, 422):
            if _is_model_unavailable(status_code or 0, body):
                continue
            raise Exception(last_err)

        # Only fall through to next model when this key can't use *this* model id
        if _is_model_unavailable(status_code or 0, body):
            continue
        # Fallback to Gemini on 402 credits exhausted or moderation blocks
        if gemini_fallback and (status_code == 402 or "credit" in body.lower() or "limit" in body.lower() or _is_content_block(body)):
            try:
                app.logger.info("xAI error (%s); falling back to Gemini image generation", status_code or body[:60])
                return generate_image_gemini(prompt, image_url=image_url, image_urls=image_urls, aspect_ratio=aspect_ratio)
            except Exception as e:
                app.logger.warning("Gemini fallback failed: %s", e)
        # Real API error (bad request, rate limit after, etc.) — don't stack slow retries
        raise Exception(last_err)

    if not gemini_fallback:
        raise Exception(last_err or "Image generation failed.")
    try:
        return generate_image_gemini(prompt, image_url=image_url, image_urls=image_urls, aspect_ratio=aspect_ratio)
    except Exception:
        raise Exception(last_err or "Image generation failed.")


def generate_image_fal(prompt: str, num_images: int = 10) -> list:
    """Generate images via fal.ai FLUX Schnell. Returns list of image URLs."""
    if not FAL_KEY:
        raise Exception("FAL_KEY not configured on server")
    num_images = max(1, min(10, int(num_images)))
    headers = {"Authorization": f"Key {FAL_KEY}", "Content-Type": "application/json"}
    payload = {
        "prompt": prompt,
        "num_images": num_images,
        "image_size": "square",
        "num_inference_steps": 4,
        "enable_safety_checker": False,
        "output_format": "jpeg",
    }

    resp = requests.post(f"https://queue.fal.run/{FAL_MODEL}", json=payload, headers=headers, timeout=30)
    if not resp.ok:
        raise Exception(f"fal submit error {resp.status_code}: {resp.text}")

    job = resp.json()
    if job.get("status") == "COMPLETED" or job.get("images"):
        images = job.get("images") or (job.get("response") or {}).get("images") or []
        return [img["url"] for img in images if img.get("url")]

    status_url = job.get("status_url")
    result_url = job.get("response_url")
    if not status_url or not result_url:
        raise Exception("fal queue did not return status/response URLs")

    import time
    for _ in range(90):
        time.sleep(2)
        st = requests.get(status_url, headers=headers, timeout=30)
        if not st.ok:
            continue
        status = st.json().get("status")
        if status == "COMPLETED":
            result = requests.get(result_url, headers=headers, timeout=60)
            if not result.ok:
                raise Exception(f"fal result error {result.status_code}: {result.text}")
            data = result.json()
            images = data.get("images") or (data.get("response") or {}).get("images") or []
            return [img["url"] for img in images if img.get("url")]
        if status in ("FAILED", "CANCELLED"):
            raise Exception(f"fal generation {status.lower()}")
    raise Exception("fal generation timed out")


class XaiVideoPending(Exception):
    """A video job timed out on our side but is (probably) still rendering on xAI.

    Carries the xAI job id + API key so the job can be recorded as `video_pending`
    in `generations` and reclaimed later by `_reclaim_pending_videos` — instead of
    the finished video being lost on xAI's side forever."""

    def __init__(self, job_id: str, key: str, message: str):
        super().__init__(message)
        self.job_id = job_id
        self.key = key


# Inline studio workers set this so xAI poll can write live progress onto the job.
try:
    from contextvars import ContextVar
    _video_job_progress_cb: "ContextVar" = ContextVar("video_job_progress_cb", default=None)
except Exception:  # pragma: no cover
    _video_job_progress_cb = None  # type: ignore


def _extract_video_url(result: dict) -> str:
    """xAI video responses have shipped 3 shapes — check them all."""
    return (
        (result.get("video") or {}).get("url")
        or result.get("url")
        or (result.get("data") or [{}])[0].get("url")
        or ""
    )


def _record_pending_video(user_id: int, prompt: str, job_id: str, key: str, cost: int = 0) -> None:
    """Save a timed-out-but-still-rendering xAI video job so the Library reclaim
    sweep can finish it later. Row is type=video_pending; output_url packs the
    xAI job id, key tail (to re-poll with the same key), and unpaid cost."""
    tail = (key or "")[-8:]
    supabase.table("generations").insert({
        "user_id": user_id,
        "type": "video_pending",
        "prompt": prompt or "",
        "output_url": f"xai-job://{job_id}#tail={tail}&cost={int(cost or 0)}",
        "created_at": datetime.datetime.utcnow().isoformat(),
    }).execute()


def _reclaim_pending_videos(user_id: int) -> int:
    """One-shot reconcile of this user's `video_pending` rows against xAI.

    For each pending row: re-poll the xAI job once with the same key; if the video
    finished, persist it to Supabase storage and flip the row to a real `video`
    (best-effort charging the recorded cost); if xAI reports failure, mark the row
    failed. Still-rendering rows are left alone. Returns how many were recovered.
    Called from the Library endpoints — cheap (one GET per pending row) and safe
    (every failure path just leaves the row for the next sweep)."""
    from xai_keys import load_xai_keys

    recovered = 0
    try:
        res = (
            supabase.table("generations")
            .select("id,prompt,output_url")
            .eq("user_id", user_id)
            .eq("type", "video_pending")
            .limit(20)
            .execute()
        )
        rows = res.data or []
    except Exception:
        return 0
    if not rows:
        return 0

    keys = load_xai_keys()
    for row in rows:
        try:
            ref = row.get("output_url") or ""
            if not ref.startswith("xai-job://"):
                continue
            body, _, frag = ref[len("xai-job://"):].partition("#")
            job_id = body
            params = dict(p.split("=", 1) for p in frag.split("&") if "=" in p)
            tail = params.get("tail") or ""
            cost = int(params.get("cost") or 0)
            key = next((k for k in keys if k.endswith(tail)), None) if tail else None
            if not job_id or not key:
                continue
            poll = requests.get(
                f"{XAI_BASE_URL}/videos/{job_id}",
                headers={"Authorization": f"Bearer {key}"},
                timeout=12,
            )
            if not poll.ok:
                continue
            result = poll.json() if poll.content else {}
            status = (result.get("status") or result.get("state") or "").lower()
            if status in ("failed", "cancelled", "canceled", "error"):
                supabase.table("generations").update(
                    {"type": "video_failed"}
                ).eq("id", row["id"]).execute()
                continue
            url = _extract_video_url(result)
            if status in ("done", "succeeded", "completed", "complete") and url:
                url = _persist_video(url)
                if cost > 0:
                    # Charge first, from a fresh balance. A video is only handed over once it is paid for;
                    # if the wallet is short the row stays pending and the next sweep tries again.
                    from credit_wallet import reserve_credits
                    ok, _bal = reserve_credits(supabase, user_id, cost, {"videos_today": 1})
                    if not ok:
                        app.logger.info("reclaim: user %s can't pay %s yet; video stays pending", user_id, cost)
                        continue
                flipped = False
                try:
                    flipped = bool(supabase.table("generations").update(
                        {"type": "video", "output_url": url}
                    ).eq("id", row["id"]).eq("type", "video_pending").execute().data)
                finally:
                    if not flipped and cost > 0:  # failed, or another sweep already delivered it: give the charge back
                        from credit_wallet import add_credits
                        add_credits(supabase, user_id, cost, {"videos_today": -1})
                if flipped:
                    recovered += 1
            # any other status: still rendering — next sweep gets it
        except Exception as e:
            app.logger.warning("reclaim pending video row %s failed: %s", row.get("id"), e)
    return recovered


def _xai_poll_error_text(poll) -> str:
    """Best-effort extract of xAI poll error body for the user-facing message."""
    body = (getattr(poll, "text", None) or "").strip()
    try:
        data = poll.json() if getattr(poll, "content", None) else {}
    except Exception:
        data = {}
    if isinstance(data, dict):
        err_raw = (
            data.get("error")
            or data.get("message")
            or data.get("detail")
            or data.get("code")
        )
        if isinstance(err_raw, dict):
            err_txt = str(
                err_raw.get("message")
                or err_raw.get("error")
                or err_raw.get("code")
                or err_raw
            ).strip()
        else:
            err_txt = str(err_raw or "").strip()
        if err_txt:
            return err_txt
    return body[:400] if body else f"HTTP {getattr(poll, 'status_code', '?')}"


def _poll_xai_video_job(
    job_id: str,
    headers: dict,
    *,
    max_wait_sec: float = 480.0,
    label: str = "video",
    on_progress=None,
) -> dict:
    """Adaptive poll for xAI video jobs (GO-3).

    Fail FAST on terminal poll errors (HTTP 4xx/5xx with body, moderation,
    failed status) — never burn 8 minutes repeating a dead poll. That was
    Nick waiting ~2–8 min per try with no real reason on screen.

    Progress: when xAI returns progress 0–100, optional on_progress(pct, status)
    so the studio job can surface a live bar (not a fake timer).
    """
    import time

    t0 = time.time()
    last_err = ""
    first = True
    hard_fail_streak = 0
    last_progress = -1
    # Immediate first poll, then adaptive delay (never fixed 5s forever)
    while True:
        elapsed = time.time() - t0
        if elapsed >= max_wait_sec:
            break
        if not first:
            if elapsed < 20:
                delay = 1.0
            elif elapsed < 90:
                delay = 2.0
            else:
                delay = 3.0
            delay = min(delay, max(0.2, max_wait_sec - elapsed))
            time.sleep(delay)
        first = False
        try:
            # GET only needs auth — avoid Content-Type on poll (submit headers reused)
            poll_headers = {
                "Authorization": headers.get("Authorization") or headers.get("authorization") or "",
                "Accept": "application/json",
            }
            poll = requests.get(
                f"{XAI_BASE_URL}/videos/{job_id}",
                headers=poll_headers,
                timeout=12,
            )
        except requests.RequestException as e:
            last_err = f"poll network: {e}"
            hard_fail_streak = 0
            continue

        # 202 Accepted / 200 OK both carry status JSON — treat as success body
        if poll.status_code in (200, 202) or (poll.ok and poll.content):
            hard_fail_streak = 0
            result = poll.json() if poll.content else {}
            status = (result.get("status") or result.get("state") or "").lower()
            err_raw = result.get("error") or result.get("message") or result.get("detail")
            if isinstance(err_raw, dict):
                err_txt = str(err_raw.get("message") or err_raw.get("code") or err_raw)
            else:
                err_txt = str(err_raw or "").strip()

            # Live progress from xAI (0–100) — never invent from elapsed time
            try:
                prog = result.get("progress")
                if prog is not None:
                    p = float(prog)
                    if 0 < p <= 1:
                        p = p * 100.0
                    p = int(max(0, min(100, round(p))))
                    if p != last_progress and callable(on_progress):
                        last_progress = p
                        try:
                            on_progress(p, status or "pending")
                        except Exception:
                            pass
            except Exception:
                pass

            if status in ("done", "succeeded", "completed", "complete"):
                try:
                    app.logger.info(
                        "xAI %s done in %.1fs job=%s",
                        label, time.time() - t0, str(job_id)[:16],
                    )
                except Exception:
                    pass
                if callable(on_progress):
                    try:
                        on_progress(100, "done")
                    except Exception:
                        pass
                return result
            if status in ("failed", "cancelled", "canceled", "error"):
                raise Exception(f"{label} generation {status}: {err_txt or result}")
            if err_txt and status in ("", "none") and "pending" not in err_txt.lower():
                raise Exception(f"{label} generation failed: {err_txt}")
            if err_txt and any(
                k in err_txt.lower()
                for k in (
                    "moderation",
                    "moderated",
                    "rejected",
                    "safety",
                    "policy",
                    "blocked",
                    "disallowed",
                    "content",
                )
            ):
                # STOP immediately — show the reason; do not keep polling
                raise Exception(f"{label} generation failed: {err_txt}")
            # pending / processing / queued — keep waiting
            continue

        # Non-OK poll: extract body and fail fast (this was "poll HTTP 400" for 480s)
        err_body = _xai_poll_error_text(poll)
        last_err = f"poll HTTP {poll.status_code}: {err_body}"
        sc = int(poll.status_code or 0)
        low = (err_body or "").lower()
        terminal = sc in (400, 401, 403, 404, 422) or any(
            k in low
            for k in (
                "moderat",
                "rejected",
                "safety",
                "policy",
                "blocked",
                "disallowed",
                "not found",
                "invalid",
                "unauthorized",
                "forbidden",
                "content",
            )
        )
        if terminal:
            raise Exception(f"{label} generation failed: {err_body}")
        # Transient 5xx / odd codes — a few retries then fail with the body
        hard_fail_streak += 1
        if hard_fail_streak >= 3:
            raise Exception(f"{label} generation failed: {err_body}")
        continue

    # The xAI job is still rendering — it will very likely finish AFTER we stop
    # waiting. Raise a typed error carrying the job id + key so the worker can
    # record it and the Library reclaim sweep can pick the video up later,
    # instead of the finished video silently dying on xAI's side.
    key = (headers.get("Authorization") or "").replace("Bearer", "").strip()
    raise XaiVideoPending(
        job_id=str(job_id),
        key=key,
        message=(
            f"{label} generation timed out after {int(max_wait_sec)}s."
            + (f" ({last_err})" if last_err else "")
        ),
    )


XAI_REF_VIDEO_OLD_MODEL_MAX_SECONDS = 10


def zero_based_image_tags(prompt: str) -> str:
    """The site writes reference tags 1-based (<IMAGE_1> is the first photo). xAI's reference-to-video counts from
    0 (<IMAGE_0> is the first photo), so with 2 photos "<IMAGE_2>" pointed at nothing and the request was rejected.
    Shift every tag down by one just before it goes to xAI."""
    import re as _re
    return _re.sub(r"<IMAGE_(\d+)>", lambda m: "<IMAGE_%d>" % max(0, int(m.group(1)) - 1), prompt or "")


def generate_video_xai(
    prompt: str,
    image_url: str = None,
    duration: int = 6,
    api_key: str = None,
    reference_images: list = None,
    resolution: str = "480p",
    aspect_ratio: str = "",
) -> dict:
    """Text / image-to-video / reference-to-video. GO-3 adaptive poll. Media keys only.

    Modes (xAI — never fake multi-ref):
      • 0 images → text-to-video
      • 1 image  → image-to-video (start frame via ``image``)
      • 2–4 images → reference-to-video (``reference_images`` + <IMAGE_N> in prompt)
        Cannot combine ``image`` + ``reference_images`` (xAI 400).
    """
    from xai_keys import get_api_key, video_model_ids

    key = (api_key or get_api_key() or "").strip()
    if not key:
        raise Exception("No xAI API key available for video generation.")
    headers = {
        "Authorization": f"Bearer {key}",
        "Content-Type": "application/json",
    }

    # Dense list of public HTTPS URLs for refs
    ref_urls: list = []
    for u in (reference_images or []):
        if not u:
            continue
        try:
            pu = _public_image_url_for_xai(str(u).strip())
        except Exception:
            pu = str(u).strip()
        if pu and pu not in ref_urls:
            ref_urls.append(pu)
        if len(ref_urls) >= 4:
            break

    safe_image = None
    if image_url and len(ref_urls) < 2:
        # Single start-frame path only when NOT doing multi-ref
        try:
            safe_image = _public_image_url_for_xai(image_url)
        except Exception:
            safe_image = image_url
    elif len(ref_urls) == 1 and not image_url:
        # One ref, no explicit image_url → treat as start-frame animate
        safe_image = ref_urls[0]
        ref_urls = []

    use_reference_to_video = len(ref_urls) >= 2

    # Prefer 1.5 for multi-ref (docs); fall back to default pool
    models = list(video_model_ids())
    if use_reference_to_video:
        preferred = []
        for m in (
            (os.getenv("XAI_VIDEO_MODEL_REF") or "").strip(),
            "grok-imagine-video-1.5",
            "grok-imagine-video",
        ):
            if m and m not in preferred:
                preferred.append(m)
        for m in models:
            if m not in preferred:
                preferred.append(m)
        models = preferred

    if use_reference_to_video:
        prompt = zero_based_image_tags(prompt)

    last_submit_err = None
    job = None
    mode_label = "reference-to-video" if use_reference_to_video else (
        "image-to-video" if safe_image else "text-to-video"
    )
    for model in models:
        payload = {
            "model": model,
            "prompt": prompt,
            "duration": duration,
            "resolution": resolution if resolution in ("480p", "720p") else "480p",
        }
        if use_reference_to_video and model != "grok-imagine-video-1.5":
            payload["duration"] = min(int(duration or 6), XAI_REF_VIDEO_OLD_MODEL_MAX_SECONDS)  # older model: 10s with references
        if aspect_ratio in ("16:9", "9:16", "1:1") and not safe_image:
            payload["aspect_ratio"] = aspect_ratio
        if use_reference_to_video:
            # Real multi-ref — xAI reference-to-video (no ``image`` field)
            payload["reference_images"] = [{"url": u} for u in ref_urls]
        elif safe_image:
            payload["image"] = {"url": safe_image}
        resp = requests.post(
            f"{XAI_BASE_URL}/videos/generations",
            json=payload,
            headers=headers,
            timeout=25,
        )
        if resp.ok:
            job = resp.json()
            break
        last_submit_err = f"xAI video error {resp.status_code} model={model}: {resp.text}"
        body = (resp.text or "").lower()
        if resp.status_code in (404, 400, 403) and any(
            k in body for k in ("model", "not found", "does not exist", "not available")
        ):
            continue
        # Multi-ref 400 on one model — try next model before giving up
        if use_reference_to_video and resp.status_code in (400, 422) and len(models) > 1:
            continue
        break

    if job is None:
        try:
            app.logger.error(
                "xAI video submit failed mode=%s key_tail=%s refs=%d image=%s err=%s",
                mode_label,
                (key or "")[-8:],
                len(ref_urls),
                (safe_image or "")[:120],
                (last_submit_err or "")[:600],
            )
        except Exception:
            pass
        raise Exception(last_submit_err or "xAI video generation failed (no model worked).")

    job_id = job.get("request_id") or job.get("id")
    if not job_id:
        return job

    try:
        app.logger.info(
            "xAI video submitted mode=%s job=%s key_tail=%s duration=%s refs=%d image=%s",
            mode_label,
            str(job_id)[:24],
            (key or "")[-8:],
            duration,
            len(ref_urls) if use_reference_to_video else 0,
            (safe_image or "")[:100],
        )
    except Exception:
        pass
    progress_cb = None
    try:
        if _video_job_progress_cb is not None:
            progress_cb = _video_job_progress_cb.get()
    except Exception:
        progress_cb = None
    return _poll_xai_video_job(
        job_id,
        headers,
        max_wait_sec=480.0,
        label="video",
        on_progress=progress_cb,
    )


# Each extend pass adds a fixed 6-second block (xAI allows 2–10s per extension;
# input clip must be 2–15s). 1 video credit = 1 second, so a pass costs 6 credits.
EXTEND_SECONDS = 6


def extend_video_xai(
    prompt: str,
    video_url: str,
    duration: int = EXTEND_SECONDS,
    api_key: str = None,
) -> dict:
    """Continue an existing video from its last frame via xAI's native extend.

    Schema confirmed against POST /videos/extensions:
        {"model": "grok-imagine-video", "prompt": ..., "video": {"url": ...}, "duration": N}
    GO-3 adaptive poll. Media keys only.
    """
    from xai_keys import get_api_key, video_model_ids

    key = (api_key or get_api_key() or "").strip()
    if not key:
        raise Exception("No xAI API key available for video extend.")
    headers = {
        "Authorization": f"Bearer {key}",
        "Content-Type": "application/json",
    }
    last_err = None
    job = None
    for model in video_model_ids():
        payload = {
            "model": model,
            "prompt": prompt,
            "video": {"url": video_url},
            "duration": duration,
        }
        resp = requests.post(
            f"{XAI_BASE_URL}/videos/extensions",
            json=payload,
            headers=headers,
            timeout=25,
        )
        if resp.ok:
            job = resp.json()
            break
        last_err = f"xAI extend error {resp.status_code} model={model}: {resp.text}"
        body = (resp.text or "").lower()
        if resp.status_code in (404, 400, 403) and any(
            k in body for k in ("model", "not found", "does not exist", "not available")
        ):
            continue
        break
    if job is None:
        raise Exception(last_err or "xAI extend failed (no model worked).")

    job_id = job.get("request_id") or job.get("id")
    if not job_id:
        return job  # already-complete synchronous response

    progress_cb = None
    try:
        if _video_job_progress_cb is not None:
            progress_cb = _video_job_progress_cb.get()
    except Exception:
        progress_cb = None
    return _poll_xai_video_job(
        job_id,
        headers,
        max_wait_sec=300.0,
        label="extend",
        on_progress=progress_cb,
    )





# ── Arena pages + generate (/studios/percfectcharacter/arena/*) ─────────────
# Restored from character_shop.py (deleted in d22d399 together with these
# routes, which left the Arena 404). The video itself runs in the "arena" task
# handler (studio_task_handlers.handle_arena) and charges video_cost(duration).
import base64
import re
import urllib.parse
from pathlib import Path
from flask import Response, abort, current_app, jsonify, redirect, render_template, request, url_for
from flask_login import current_user, login_required
from app_shared import (
    GOOGLE_MAPS_IFRAME_KEY, GOOGLE_MAPS_SNAP_KEY, _file_to_data_uri, _persist_data_uri,
    reset_daily_if_needed, studio_jobs,
)
from arena_helpers import (
    ARENA_ACTIONS_MAIN, ARENA_ACTIONS_OTHER, ARENA_BACKGROUNDS, ARENA_BG_BY_KEY,
    ARENA_EXTRA_SCENE_CREDITS, MOTION_SCENARIOS, _load_background_image, _load_image_any,
    arena_action_prompt, arena_adult_surcharge, composite_characters, composite_on_background,
    is_lewd_random_action,
)
from credit_wallet import STANDARD_VIDEO_CREDITS_PER_SEC as VIDEO_CREDITS_PER_SECOND, _user_credits, video_cost
from character_helpers import _primaries_for_ids
from studio_enqueue import async_payload, enqueue


def _arena_page_context():
    """Shared context for live Arena + proto (full-page stage)."""
    user_data = None
    if current_user.is_authenticated:
        reset_daily_if_needed(current_user.id)
        try:
            res = supabase.table("users").select("*").eq("id", current_user.id).single().execute()
            user_data = dict(res.data or {})
            user_data["has_purchased"] = bool(user_data.get("is_admin"))
            user_data["credits"] = _user_credits(user_data)
        except Exception:
            user_data = None
    backgrounds = []
    for b in ARENA_BACKGROUNDS:
        row = dict(b)
        for ext in (".jpg", ".jpeg", ".png", ".webp"):
            img_path = os.path.join(app.static_folder or "static", "backgrounds", f"{b['key']}{ext}")
            if os.path.exists(img_path):
                row["image_url"] = f"/static/backgrounds/{b['key']}{ext}"
                break
        backgrounds.append(row)
    return dict(
        user=user_data,
        actions=ARENA_ACTIONS_MAIN,
        other_actions=ARENA_ACTIONS_OTHER,
        x18_action_keys=list(ARENA_ACTIONS_OTHER.keys()),
        x18_extra=ARENA_EXTRA_SCENE_CREDITS,
        scenarios=MOTION_SCENARIOS,
        backgrounds=backgrounds,
        video_rate=VIDEO_CREDITS_PER_SECOND,
    )


@bp.route("/studios/percfectcharacter/arena")
def percfect_arena():
    # Full-page stage layout (was 500 on broken percfect_arena.html thrash).
    # Template: proto_arena_stage.html — one big Colosseum stage.
    return render_template("proto_arena_stage.html", **_arena_page_context())


MOTION_ANALYZER_URL = os.getenv(
    "MOTION_ANALYZER_URL", "https://percfect-motion-analyzer.onrender.com"
).rstrip("/")

# Motion 4.5 — async track jobs (disk-backed so multi-thread/worker polls find them).
# In-memory-only caused "started" + "Unknown job_id" at the same time when poll
# hit a different worker or process recycle.
_MOTION_JOB_TTL_SEC = 3600
_MOTION_ANALYZE_TIMEOUT = 600  # analyzer CPU can take several minutes
_MOTION_JOB_DIR = Path(os.environ.get("TMPDIR") or "/tmp") / "percfect_motion_jobs"



STREETS_USER_AGENT = (
    "PercfectAI-GlobeSelect/1.0 (https://percfectai.com; support@percfectproposal.com)"
)
STREETS_BROWSER_UA = (
    "Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) AppleWebKit/537.36 "
    "(KHTML, like Gecko) Chrome/120.0.0.0 Safari/537.36"
)
STREETS_CAPTURE_WIDTH = 1280
STREETS_CAPTURE_HEIGHT = 720
STREETS_MIN_IMAGE_BYTES = 8000
STREETS_PREVIEW_WIDTH = 960
STREETS_PREVIEW_HEIGHT = 540
STREETS_PREVIEW_MIN_BYTES = 2500
_streets_chromium_ready = False


def _ensure_streets_chromium():
    """Install/locate Chromium on Render if the Docker layer was missed."""
    global _streets_chromium_ready
    if _streets_chromium_ready:
        return

    browsers_path = os.environ.get("PLAYWRIGHT_BROWSERS_PATH", "").strip()
    if browsers_path and browsers_path != "0":
        root = Path(browsers_path)
        if root.exists() and any(root.glob("chromium-*/chrome-linux/chrome")):
            _streets_chromium_ready = True
            return

    import subprocess
    import sys

    if not browsers_path:
        os.environ["PLAYWRIGHT_BROWSERS_PATH"] = "0"
    try:
        from playwright._impl._driver import compute_driver_executable

        driver = compute_driver_executable()
        subprocess.run(
            [sys.executable, driver, "install", "chromium"],
            check=False,
            capture_output=True,
            timeout=180,
        )
    except Exception:
        subprocess.run(
            [sys.executable, "-m", "playwright", "install", "chromium"],
            check=False,
            capture_output=True,
            timeout=180,
        )
    _streets_chromium_ready = True


def _streets_parse_view(data: dict):
    mode = (data.get("mode") or "streetview").strip().lower()
    if mode not in ("streetview", "street", "pano", ""):
        return None, ("Only Street View is allowed — no map or satellite.", 400)
    try:
        lat = float(data.get("lat"))
        lng = float(data.get("lng"))
    except (TypeError, ValueError):
        return None, ("Invalid map coordinates.", 400)
    heading = max(0, min(360, float(data.get("heading", 34))))
    pitch = max(-90, min(90, float(data.get("pitch", 10))))
    fov = max(10, min(120, float(data.get("fov", 90))))
    pano = (data.get("pano") or "").strip() or None
    return {
        "lat": lat,
        "lng": lng,
        "heading": heading,
        "pitch": pitch,
        "fov": fov,
        "pano": pano,
    }, None


def _streets_static_capture(data: dict, *, preview: bool = False):
    """Street View Static API — same pose as Maps JS iframe (second API key)."""
    if not GOOGLE_MAPS_SNAP_KEY:
        return None, None

    view, err = _streets_parse_view(data)
    if err:
        return None, err

    w = STREETS_PREVIEW_WIDTH if preview else STREETS_CAPTURE_WIDTH
    h = STREETS_PREVIEW_HEIGHT if preview else STREETS_CAPTURE_HEIGHT
    min_bytes = STREETS_PREVIEW_MIN_BYTES if preview else STREETS_MIN_IMAGE_BYTES
    params = {
        "size": f"{w}x{h}",
        "heading": view["heading"],
        "pitch": view["pitch"],
        "fov": view["fov"],
        "source": "outdoor",
        "key": GOOGLE_MAPS_SNAP_KEY,
    }
    if view["pano"]:
        params["pano"] = view["pano"]
    else:
        params["location"] = f"{view['lat']},{view['lng']}"

    try:
        resp = requests.get(
            "https://maps.googleapis.com/maps/api/streetview",
            params=params,
            timeout=45,
        )
    except requests.exceptions.RequestException:
        return None, ("Could not reach Google Street View Static API.", 502)

    if resp.status_code != 200 or not resp.content:
        return None, (
            "Snap demo key failed — enable Street View Static API on GOOGLE_MAPS_SNAP_DEMO_KEY.",
            400,
        )
    if len(resp.content) < min_bytes:
        return None, (
            "No Street View here — drag pegman to a blue street or try another spot.",
            400,
        )
    return resp.content, None


def _streets_capture(data: dict, *, preview: bool = False):
    """Demo key 2 — Street View Static API, same pose as iframe panorama."""
    image_bytes, err = _streets_static_capture(data, preview=preview)
    if image_bytes:
        return image_bytes, None
    if err:
        return None, err
    return None, (
        "Add GOOGLE_MAPS_SNAP_DEMO_KEY on Render (Street View Static API demo key).",
        503,
    )


def _streets_streetview_url(lat: float, lng: float, heading: float, pitch: float, fov: float) -> str:
    params = urllib.parse.urlencode({
        "api": "1",
        "map_action": "pano",
        "viewpoint": f"{lat},{lng}",
        "heading": heading,
        "pitch": pitch,
        "fov": fov,
    })
    return f"https://www.google.com/maps/@?{params}"


def _page_is_streetview(page) -> bool:
    """True only when Playwright landed on a panorama, not map/satellite."""
    url = (page.url or "").lower()
    if "map_action=pano" in url:
        return True
    if re.search(r"3a,\d+y", url) or "1e3" in url or "!1e1" in url or "!2e10" in url:
        return True
    try:
        if page.locator("canvas.widget-scene-canvas, #scene canvas, .widget-scene, canvas").count() > 0:
            return True
    except Exception:
        pass
    return False


def _streets_playwright_capture(data: dict, *, preview: bool = False):
    """Playwright fallback when GOOGLE_MAPS_SNAP_KEY is not configured."""
    view, err = _streets_parse_view(data)
    if err:
        return None, err
    lat, lng = view["lat"], view["lng"]
    heading, pitch, fov = view["heading"], view["pitch"], view["fov"]
    url = _streets_streetview_url(lat, lng, heading, pitch, fov)

    try:
        from playwright.sync_api import sync_playwright
    except ImportError:
        return None, ("Playwright is not available on the server.", 503)

    _ensure_streets_chromium()
    cap_w = STREETS_PREVIEW_WIDTH if preview else STREETS_CAPTURE_WIDTH
    cap_h = STREETS_PREVIEW_HEIGHT if preview else STREETS_CAPTURE_HEIGHT
    min_bytes = STREETS_PREVIEW_MIN_BYTES if preview else STREETS_MIN_IMAGE_BYTES
    jpeg_q = 78 if preview else 88
    wait_ms = 5500 if preview else 7000

    last_err = ("Could not capture Street View — try again.", 500)
    for attempt in range(2):
        browser = None
        try:
            with sync_playwright() as pw:
                browser = pw.chromium.launch(
                    headless=True,
                    args=[
                        "--disable-blink-features=AutomationControlled",
                        "--no-sandbox",
                        "--disable-dev-shm-usage",
                    ],
                )
                context = browser.new_context(
                    viewport={"width": cap_w, "height": cap_h},
                    user_agent=STREETS_BROWSER_UA,
                    locale="en-US",
                )
                page = context.new_page()
                page.goto(url, wait_until="domcontentloaded", timeout=60_000)
                page.wait_for_timeout(wait_ms if attempt == 0 else wait_ms + 4000)
                if not _page_is_streetview(page):
                    last_err = (
                        "Street View only — no coverage at this spot. "
                        "Search a city street or famous landmark.",
                        400,
                    )
                    browser.close()
                    continue
                page.evaluate("""() => {
                    document.querySelectorAll(
                        'header, [role="banner"], .scene-footer, #minimap, .app-viewcard-strip'
                    ).forEach(el => { el.style.visibility = 'hidden'; });
                }""")
                page.wait_for_timeout(400)
                image_bytes = page.screenshot(type="jpeg", quality=jpeg_q)
                browser.close()
                browser = None
                if image_bytes and len(image_bytes) >= min_bytes:
                    return image_bytes, None
                last_err = (
                    "No Street View here — search a city street or famous landmark.",
                    400,
                )
        except Exception as exc:
            current_app.logger.exception("Street View capture failed: %s", exc)
            if browser:
                try:
                    browser.close()
                except Exception:
                    pass
            last_err = ("Could not capture Street View — try again.", 500)
    return None, last_err


def _streets_capture_via_worker(data: dict, *, preview: bool = False):
    """Run Playwright in a child process so gunicorn does not fight the browser."""
    import subprocess
    import sys
    import tempfile

    with tempfile.NamedTemporaryFile("w", suffix=".json", delete=False) as tmp:
        json.dump(data, tmp)
        payload_path = tmp.name
    cmd = [sys.executable, str(Path(__file__).resolve().parent / "scripts" / "street_capture_worker.py")]
    if preview:
        cmd.append("--preview")
    cmd.append(payload_path)
    try:
        proc = subprocess.run(cmd, capture_output=True, text=True, timeout=150)
        raw = (proc.stdout or "").strip()
        if not raw:
            current_app.logger.error("Street worker empty output stderr=%s", proc.stderr[:500])
            return None, ("Could not capture Street View — try again.", 500)
        result = json.loads(raw)
        if result.get("error"):
            return None, (result["error"], int(result.get("status", 500)))
        image_b64 = result.get("image_b64")
        if not image_b64:
            return None, ("Could not capture Street View — try again.", 500)
        return base64.b64decode(image_b64), None
    except subprocess.TimeoutExpired:
        return None, ("Street View capture timed out — try again.", 504)
    except Exception as exc:
        current_app.logger.exception("Street worker failed: %s", exc)
        return None, ("Could not capture Street View — try again.", 500)
    finally:
        try:
            os.unlink(payload_path)
        except OSError:
            pass




@bp.route("/studios/take-it-to-the-streets")
@bp.route("/studios/take-it-to-the-streets/<path:_unused>")
def take_it_to_the_streets_redirect(_unused=None):
    """Retired — Globe Select lives on The Arena."""
    return redirect(url_for("arena.percfect_arena"))


@bp.route("/studios/percfectcharacter/arena/street-picker")
def arena_street_picker():
    """Google Maps JS iframe picker; snap uses GOOGLE_MAPS_SNAP_KEY (Static API)."""
    return render_template(
        "arena_street_picker.html",
        maps_iframe_key=GOOGLE_MAPS_IFRAME_KEY,
        maps_configured=bool(GOOGLE_MAPS_IFRAME_KEY),
        snap_configured=bool(GOOGLE_MAPS_SNAP_KEY),
    )


@bp.route("/studios/percfectcharacter/arena/street-search")
def arena_street_search():
    q = (request.args.get("q") or "").strip()
    if len(q) < 2:
        return jsonify([])
    try:
        resp = requests.get(
            "https://nominatim.openstreetmap.org/search",
            params={"q": q, "format": "json", "limit": 6},
            headers={"User-Agent": STREETS_USER_AGENT},
            timeout=12,
        )
        return jsonify(resp.json()), resp.status_code
    except requests.exceptions.RequestException:
        return jsonify({"error": "Place search unavailable — try again."}), 502


@bp.route("/studios/percfectcharacter/arena/street-preview")
def arena_street_preview():
    """Server-rendered Street View preview (Google blocks iframe embed)."""
    data = {
        "lat": request.args.get("lat"),
        "lng": request.args.get("lng"),
        "heading": request.args.get("heading", 34),
        "pitch": request.args.get("pitch", 10),
        "fov": request.args.get("fov", 90),
        "mode": "streetview",
    }
    image_bytes, err = _streets_capture(data, preview=True)
    if err:
        return jsonify({"error": err[0]}), err[1]
    return Response(image_bytes, mimetype="image/jpeg")


@bp.route("/studios/percfectcharacter/arena/street-capture", methods=["POST"])
def arena_street_capture():
    data = request.get_json(silent=True) or {}
    image_bytes, err = _streets_capture(data, preview=False)
    if err:
        return jsonify({"error": err[0]}), err[1]
    b64 = base64.b64encode(image_bytes).decode("ascii")
    return jsonify({
        "image": f"data:image/jpeg;base64,{b64}",
        "filename": "globe-select.jpg",
    })


@bp.route("/studios/percfectcharacter/arena/generate", methods=["POST"])
@login_required
def arena_generate():
    reset_daily_if_needed(current_user.id)
    res = supabase.table("users").select("*").eq("id", current_user.id).single().execute()
    user_data = res.data

    ids = [i.strip() for i in request.form.get("character_ids", "").split(",") if i.strip()]
    action = request.form.get("action", "")
    if len(ids) < 2:
        return jsonify({"error": "Pick at least 2 characters."}), 400
    if len(ids) > 3:
        return jsonify({"error": "The Arena supports up to 3 characters."}), 400

    bg_mode = request.form.get("bg_mode", "none")
    scene = None
    bg_image = None
    if bg_mode == "preset":
        preset = ARENA_BG_BY_KEY.get(request.form.get("bg_preset", ""))
        if preset:
            scene = preset.get("scene")
            bg_image = _load_background_image(preset["key"])
    elif bg_mode == "text":
        scene = request.form.get("bg_text", "").strip() or None
    elif bg_mode == "upload":
        f = request.files.get("bg_file")
        if f and f.filename:
            try:
                bg_image = _load_image_any(_file_to_data_uri(f))
            except Exception:
                return jsonify({"error": "Couldn't read that background image."}), 400

    custom_action = (request.form.get("custom_action") or request.form.get("custom_prompt") or "").strip()
    if not action and custom_action:
        action = "custom"
    if not action:
        return jsonify({"error": "Pick an interaction or write a custom one."}), 400
    if (action or "").strip().lower() == "custom":
        if len(custom_action) < 8:
            return jsonify({"error": "Describe your custom interaction (a short sentence is enough)."}), 400
        if len(custom_action) > 500:
            custom_action = custom_action[:500]

    try:
        duration = int(request.form.get("duration", 6))
    except (TypeError, ValueError):
        duration = 6
    duration = max(5, min(15, duration))
    adult_surcharge = arena_adult_surcharge(action)
    cost = video_cost(duration) + adult_surcharge
    bal = _user_credits(user_data)
    if not current_user.is_admin and bal < cost:
        err_extra = f" (+{adult_surcharge})" if adult_surcharge else ""
        return jsonify({
            "error": f"This needs {cost} credits ({duration}s @ {VIDEO_CREDITS_PER_SECOND}/sec{err_extra}) — "
                     f"you have {bal}. Buy credits or redeem a coupon code.",
        }), 402

    try:
        cres = supabase.table("characters").select("*").in_("id", ids).eq("user_id", current_user.id).execute()
    except Exception:
        # malformed / unknown ids (wrong id type) are a bad request, not a server error
        return jsonify({"error": "One or more characters could not be loaded."}), 400
    rows = {str(c["id"]): c for c in (cres.data or [])}
    if len(rows) != len(set(ids)):
        return jsonify({"error": "One or more characters could not be loaded."}), 400
    prompt, picked_action = arena_action_prompt(
        action, scene, rows=rows, ids=ids, custom_action=custom_action,
    )
    if not prompt:
        return jsonify({"error": "Pick an interaction or write a custom one."}), 400
    # Optional extra direction on top of a preset (not used for full custom)
    if (action or "").strip().lower() != "custom":
        extra = (request.form.get("custom_prompt") or "").strip()
        if extra and extra != custom_action:
            prompt = f"{prompt} Additional direction: {extra[:300]}"

    raw_vids = [v.strip() for v in (request.form.get("character_version_ids") or "").split(",")]
    primaries = _primaries_for_ids(rows, ids, raw_vids)
    if len(primaries) != len(ids):
        return jsonify({"error": "One or more characters could not be loaded."}), 400

    try:
        composite = composite_on_background(primaries, bg_image) if bg_image is not None \
            else composite_characters(primaries)
    except Exception as e:
        return jsonify({"error": str(e)}), 500

    payload = {
        "prompt": prompt,
        "composite": _persist_data_uri(composite),
        "duration": duration,
        "cost": cost,
        "is_admin": current_user.is_admin,
    }
    if is_lewd_random_action(action):
        payload["lewd_pick"] = picked_action
    job_id = enqueue(studio_jobs, current_user.id, "arena", payload)
    resp = async_payload(job_id)
    if is_lewd_random_action(action):
        resp["lewd_pick"] = picked_action
    return jsonify(resp)
