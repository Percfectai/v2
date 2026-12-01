"""
spicy_media.py — SpicyAPI provider for image + video (clean AND spicy, one module).

VAULT-ONLY SPICY PATH: create_task_with_callback submits with callBackUrl so
SpicyAPI POSTs the finished asset to /api/spicy/callback. No polling, no
download round-trip on the generate path, no moderation, no public bucket.
"""
from __future__ import annotations

import math
import os
import time
import uuid
import logging
from typing import Any, Callable, Dict, List, Optional, Tuple
from urllib.parse import unquote

import requests

log = logging.getLogger("spicy_media")

ROOT = (os.environ.get("SPICY_API_BASE") or "https://api.spicyapi.ai").rstrip("/")
API = f"{ROOT}/api/v1"
CATALOG_URL = f"{ROOT}/console/v1/catalog/models"

_CATALOG_CACHE: Dict[str, Any] = {"ts": 0, "items": None}
_CATALOG_TTL = 600


class SpicyError(RuntimeError):
    pass


_KEY_ENV_NAMES = (
    "SPICY_API_KEY", "SPICY", "spicy", "SPICY_KEY",
    "SPICYAPI_KEY", "SPICYAPI_API_KEY",
)


def _find_key() -> str:
    for name in _KEY_ENV_NAMES:
        val = (os.environ.get(name) or "").strip()
        if val:
            return val
    return ""


def _key() -> str:
    tok = _find_key()
    if not tok:
        raise SpicyError("SpicyAPI key env var is not set (expected SPICY or SPICY_API_KEY).")
    return tok


def enabled() -> bool:
    return bool(_find_key())


def _headers(extra: Optional[dict] = None) -> dict:
    h = {"Authorization": f"Bearer {_key()}", "Content-Type": "application/json"}
    if extra:
        h.update(extra)
    return h


def _call(method: str, path: str, *, idempotency_key: Optional[str] = None, **kw) -> Dict[str, Any]:
    hdr = _headers({"Idempotency-Key": idempotency_key} if idempotency_key else None)
    r = requests.request(method, f"{API}{path}", headers=hdr, timeout=kw.pop("timeout", 60), **kw)
    try:
        body = r.json()
    except Exception:
        raise SpicyError(f"{method} {path} -> {r.status_code}, non-JSON: {r.text[:200]}")
    if body.get("code") != 200:
        raise SpicyError(f'{body.get("code")} {body.get("msg")} (request_id={body.get("request_id")})')
    return body.get("data") or []


# --- catalog -------------------------------------------------------------

def fetch_catalog(force: bool = False) -> List[Dict[str, Any]]:
    now = time.time()
    if not force and _CATALOG_CACHE["items"] is not None and now - _CATALOG_CACHE["ts"] < _CATALOG_TTL:
        return _CATALOG_CACHE["items"]
    r = requests.get(CATALOG_URL, timeout=30)
    if not r.ok:
        raise SpicyError(f"catalog fetch failed ({r.status_code})")
    items = ((r.json() or []).get("data") or []).get("items") or []
    _CATALOG_CACHE.update(ts=now, items=items)
    return items


def _price_str(m: Dict[str, Any]) -> str:
    p = m.get("price") or []
    amt, unit = p.get("amount"), p.get("unit")
    return f"${amt}/{(unit or '').replace('per_', '')}" if amt else ""


def dropdown_models(modality: str = "image", task: Optional[str] = None,
                    include_spicy: bool = True) -> List[Dict[str, Any]]:
    out = []
    for m in fetch_catalog():
        if m.get("modality") != modality or m.get("status") != "live" or not m.get("callable", True):
            continue
        if task and task not in (m.get("tasks") or []):
            continue
        spicy = bool(m.get("mature"))
        if spicy and not include_spicy:
            continue
        out.append([
            "id": m.get("model"),
            "label": m.get("displayName") or m.get("model"),
            "family": m.get("familyDisplayName"),
            "tasks": m.get("tasks") or [],
            "spicy": spicy,
            "price": _price_str(m),
            "price_raw": m.get("price"),
            "input_fields": m.get("inputFields") or [],
        ])
    out.sort(key=lambda x: (x["spicy"], x["label"] or ""))
    return out


def list_price_for(model_id: str) -> Optional[Dict[str, Any]]:
    for m in fetch_catalog():
        if m.get("model") == model_id:
            return m.get("price")
    return None


def catalog_record(model_id: str) -> Optional[Dict[str, Any]]:
    mid = (model_id or "").strip()
    if not mid:
        return None
    for m in fetch_catalog():
        if m.get("model") == mid:
            return m
    return None


# --- pricing --------------------------------------------------------------

IMAGE_USD_PER_CREDIT = 0.015
VIDEO_USD_PER_CREDIT = 0.012

STUDIO_IMAGE_FAMILIES = ("bytedance/seedream-5.5",)
STUDIO_VIDEO_FAMILIES = ("minimax/h3-spicy", "minimax/h3", "alibaba/wan-2.6-flash")
FEATURED_IMAGE_FAMILIES = STUDIO_IMAGE_FAMILIES
FEATURED_VIDEO_FAMILIES = STUDIO_VIDEO_FAMILIES

_IMAGE_GEN_TASKS = {"text-to-image", "image-to-image", "image-edit"}
_VIDEO_GEN_TASKS = {"text-to-video", "image-to-video", "reference-to-video", "video-extend"}

_ASPECT_DIMS = {
    "1:1": (1024, 1024), "9:16": (768, 1344), "3:4": (896, 1152),
    "16:9": (1344, 768), "4:3": (1152, 896), "3:2": (1248, 832),
    "2:3": (832, 1248), "21:9": (1536, 640),
}


def usd_to_credits(amount_usd: float, *, modality: str = "image") -> int:
    try:
        amt = float(amount_usd or 0)
    except (TypeError, ValueError):
        amt = 0.0
    if modality == "video":
        return 3 if amt <= 0 else max(2, int(math.ceil(amt / VIDEO_USD_PER_CREDIT)))
    return 1 if amt <= 0 else max(1, int(math.ceil(amt / IMAGE_USD_PER_CREDIT)))


def _parse_variant_key(vk: str) -> Dict[str, str]:
    raw = (vk or "").strip()
    if not raw:
        return []
    if "=" in raw or ";" in raw:
        out: Dict[str, str] = []
        for part in raw.split(";"):
            if "=" in part:
                k, v = part.split("=", 1)
                out[k.strip()] = unquote(v.strip()).lower()
        return out
    return {"_bare": raw.lower()}


def variant_usd_price(rec, *, resolution=None, duration=None, generate_audio=None, aspect_ratio=None):
    price = (rec or []).get("price") or []
    base_unit = (price.get("unit") or "per_image").strip()
    try:
        base_amt = float(price.get("amount") or 0)
    except (TypeError, ValueError):
        base_amt = 0.0
    variants = price.get("variants") or []
    if not variants:
        return base_amt, base_unit
    res_l = (resolution or "").strip().lower() or None
    dur_s = str(int(duration)) if duration is not None else None
    aud_s = ("true" if generate_audio else "false") if generate_audio is not None else None
    ar_l = (aspect_ratio or "").strip().lower() or None
    if ar_l == "auto":
        ar_l = None
    best_score, best_amt, best_unit = -1, base_amt, base_unit
    for v in variants:
        parsed = _parse_variant_key(str(v.get("variant") or ""))
        score, conflict = 0, False
        if "_bare" in parsed:
            b = parsed["_bare"]
            if res_l and b == res_l: score += 4
            elif dur_s and b == dur_s: score += 4
            elif aud_s and b == aud_s: score += 2
        elif parsed:
            if "resolution" in parsed and res_l:
                score += 4 if parsed["resolution"] == res_l else 0
                if parsed["resolution"] != res_l: conflict = True
            if "duration_seconds" in parsed and dur_s:
                score += 4 if parsed["duration_seconds"] == dur_s else 0
                if parsed["duration_seconds"] != dur_s: conflict = True
            if "generate_audio" in parsed and aud_s:
                score += 2 if parsed["generate_audio"] == aud_s else 0
                if parsed["generate_audio"] != aud_s: conflict = True
            if "aspect_ratio" in parsed and ar_l:
                score += 1 if parsed["aspect_ratio"] == ar_l else 0
                if parsed["aspect_ratio"] != ar_l: conflict = True
        if conflict:
            continue
        if score > best_score:
            try:
                best_amt = float(v.get("amount") or base_amt)
            except (TypeError, ValueError):
                best_amt = base_amt
            best_score = score
            best_unit = (v.get("unit") or base_unit).strip()
    return best_amt, best_unit


def estimate_credits(model_id, *, modality=None, resolution=None, duration=None,
                     generate_audio=None, aspect_ratio=None, num_refs=0):
    rec = catalog_record(model_id)
    if not rec:
        try:
            _, rec = resolve_model_route(model_id, modality=modality or "image", num_refs=num_refs)
        except SpicyError:
            rec = None
    mod = modality or (rec or []).get("modality") or "image"
    if not rec:
        d = max(1, int(duration or 6))
        return {"credits_total": (3 * d) if mod == "video" else 1,
                "credits_per_unit": 3 if mod == "video" else 1,
                "unit": "second" if mod == "video" else "image", "usd_amount": 0.0}
    amt, unit = variant_usd_price(rec, resolution=resolution, duration=duration,
                                  generate_audio=generate_audio, aspect_ratio=aspect_ratio)
    if mod == "video":
        d = max(1, int(duration or 6))
        if unit == "per_second":
            per_sec = usd_to_credits(amt, modality="video")
            return {"credits_total": per_sec * d, "credits_per_unit": per_sec,
                    "unit": "second", "usd_amount": round(amt * d, 6)}
        total = max(3, int(math.ceil(amt / VIDEO_USD_PER_CREDIT))) if amt > 0 else (3 * d)
        return {"credits_total": total, "credits_per_unit": total, "unit": "request", "usd_amount": round(amt, 6)}
    total = usd_to_credits(amt, modality="image")
    return {"credits_total": total, "credits_per_unit": total, "unit": "image", "usd_amount": round(amt, 6)}


def credits_from_quote(quote_data, *, modality="image", fallback_credits=1):
    if not isinstance(quote_data, dict):
        return max(1, int(fallback_credits or 1))
    raw = None
    for k in ("estimatedCost", "amount", "cost", "total", "price"):
        v = quote_data.get(k)
        if v is not None and v != "":
            try:
                raw = float(v); break
            except (TypeError, ValueError):
                continue
    if raw is None or raw <= 0:
        return max(1, int(fallback_credits or 1))
    if modality == "video":
        return max(2, int(math.ceil(raw / VIDEO_USD_PER_CREDIT)))
    return max(1, int(math.ceil(raw / IMAGE_USD_PER_CREDIT)))


# --- specs helpers --------------------------------------------------------

def _extract_duration_spec(rec):
    ospec = rec.get("outputSpecs") or []
    dspec = ospec.get("duration_seconds") or []
    raw_enum = [int(x) for x in (dspec.get("enum") or []) if isinstance(x, (int, float)) and int(x) > 0]
    if raw_enum:
        raw_enum = sorted(set(raw_enum))
        opts = raw_enum if len(raw_enum) <= 8 else [c for c in [3,4,5,6,8,10,12,15,20,30] if c in raw_enum] or raw_enum[:6]
        return {"min": raw_enum[0], "max": raw_enum[-1], "enum": raw_enum, "options": opts}
    dmin, dmax = int(dspec.get("minimum") or 4), int(dspec.get("maximum") or 15)
    if dmax < dmin: dmax = dmin
    opts = [c for c in [3,4,5,6,8,10,12,15,20,30] if dmin <= c <= dmax] or ([dmin] if dmin == dmax else [dmin, dmax])
    return {"min": dmin, "max": dmax, "enum": None, "options": opts}


def _extract_resolutions(rec):
    ospec = rec.get("outputSpecs") or []
    res_enum = (ospec.get("resolution") or []).get("enum") or []
    if res_enum:
        return [str(r) for r in res_enum if r]
    found = []
    for v in ((rec.get("price") or []).get("variants") or []):
        parsed = _parse_variant_key(str(v.get("variant") or ""))
        r = parsed.get("resolution") or parsed.get("_bare")
        if r and (r.endswith("p") or r.endswith("k")) and r not in found:
            found.append(r)
    return found


# --- route resolution + input builders ------------------------------------

def resolve_model_route(model_or_family, *, modality="image", num_refs=0, is_extend=False):
    raw = (model_or_family or "").strip()
    if not raw:
        raise SpicyError("No model specified.")
    direct = catalog_record(raw)
    if direct:
        fid = raw.rsplit("/", 1)[0] if "/" in raw else raw
        tasks = set(direct.get("tasks") or [])
        if modality == "image":
            if num_refs > 0 and "text-to-image" in tasks:
                sib = catalog_record(f"{fid}/edit") or catalog_record(f"{fid}/image-to-image")
                if sib: return sib["model"], sib
                raise SpicyError(f"{direct.get('familyDisplayName') or raw} is text-to-image only.")
            if num_refs == 0 and tasks & {"image-to-image", "image-edit"}:
                sib = catalog_record(f"{fid}/text-to-image")
                if sib: return sib["model"], sib
                raise SpicyError(f"{direct.get('familyDisplayName') or raw} requires a reference photo.")
        elif modality == "video":
            if is_extend and "video-extend" not in tasks:
                sib = catalog_record(f"{fid}/video-extend")
                if sib: return sib["model"], sib
                raise SpicyError(f"{direct.get('familyDisplayName') or raw} has no video-extend.")
            if num_refs >= 2 and "reference-to-video" not in tasks:
                sib = catalog_record(f"{fid}/reference-to-video") or catalog_record(f"{fid}/image-to-video")
                if sib: return sib["model"], sib
            if num_refs == 1 and "image-to-video" not in tasks:
                sib = catalog_record(f"{fid}/image-to-video") or catalog_record(f"{fid}/reference-to-video")
                if sib: return sib["model"], sib
            if num_refs == 0 and "text-to-video" not in tasks and not is_extend:
                sib = catalog_record(f"{fid}/text-to-video")
                if sib: return sib["model"], sib
                raise SpicyError(f"{direct.get('familyDisplayName') or raw} requires a reference photo.")
        return direct["model"], direct
    for fam in studio_models(modality, include_spicy=True, only_allowed=False):
        if fam["id"] == raw:
            routes, recs = fam["routes"], fam["records"]
            if modality == "image":
                chosen = routes.get("edit") if num_refs > 0 else routes.get("text")
                if not chosen:
                    raise SpicyError(f"{fam['label']} has no matching route.")
            else:
                if is_extend: chosen = routes.get("extend")
                elif num_refs >= 2: chosen = routes.get("reference") or routes.get("image")
                elif num_refs == 1: chosen = routes.get("image") or routes.get("reference")
                else: chosen = routes.get("text")
                if not chosen and raw.endswith("-spicy"):
                    non = catalog_record(f"{raw[:-6]}/text-to-video")
                    if non: chosen = non["model"]
                if not chosen:
                    raise SpicyError(f"{fam['label']} has no matching route.")
            rec = catalog_record(chosen)
            if not rec: raise SpicyError(f"Model {chosen} not found.")
            return chosen, rec
    raise SpicyError(f"Unknown SpicyAPI model: {raw}")


def clamp_duration(model_id, duration):
    try: d = int(duration or 6)
    except (TypeError, ValueError): d = 6
    rec = catalog_record(model_id)
    if not rec: return max(1, min(30, d))
    spec = _extract_duration_spec(rec)
    if spec.get("enum"): return min(spec["enum"], key=lambda x: abs(x - d))
    return max(spec["min"], min(spec["max"], d))


def build_image_input(model_id, prompt, *, image_urls=None, aspect_ratio=None, resolution=None):
    rec = catalog_record(model_id) or []
    fields = set(rec.get("inputFields") or [])
    ospec = rec.get("outputSpecs") or []
    inp = []
    if not fields or "prompt" in fields:
        inp["prompt"] = (prompt or "").strip() or "high quality image"
    refs = [u for u in (image_urls or []) if u]
    if refs:
        if "image_urls" in fields: inp["image_urls"] = refs
        elif "reference_image_urls" in fields: inp["reference_image_urls"] = refs
        elif "image_url" in fields: inp["image_url"] = refs[0]
    res_enum = _extract_resolutions(rec)
    if resolution and ("resolution" in fields or not fields):
        if not res_enum or resolution in res_enum: inp["resolution"] = resolution
    ar = (aspect_ratio or "").strip()
    if ar and ar.lower() != "auto":
        if "aspect_ratio" in fields:
            ar_enum = (ospec.get("aspect_ratio") or []).get("enum") or []
            if not ar_enum or ar in ar_enum: inp["aspect_ratio"] = ar
        elif "width" in fields and "height" in fields and ar in _ASPECT_DIMS:
            w, h = _ASPECT_DIMS[ar]; inp["width"], inp["height"] = w, h
    return inp


def build_video_input(model_id, prompt, *, image_url=None, reference_images=None,
                      video_url=None, duration=6, resolution=None,
                      aspect_ratio=None, generate_audio=None):
    rec = catalog_record(model_id) or []
    fields = set(rec.get("inputFields") or [])
    ospec = rec.get("outputSpecs") or []
    inp = []
    if not fields or "prompt" in fields:
        inp["prompt"] = (prompt or "").strip() or "animate this"
    dur = clamp_duration(model_id, duration)
    if "duration_seconds" in fields or not fields:
        inp["duration_seconds"] = dur
    refs = [u for u in (reference_images or []) if u]
    if not refs and image_url: refs = [image_url]
    if video_url and "video_url" in fields: inp["video_url"] = video_url
    if refs:
        if "reference_image_urls" in fields: inp["reference_image_urls"] = refs
        elif "image_urls" in fields: inp["image_urls"] = refs
        elif "image_url" in fields: inp["image_url"] = refs[0]
    res_enum = _extract_resolutions(rec)
    if resolution and "resolution" in fields:
        if not res_enum or resolution in res_enum: inp["resolution"] = resolution
    ar = (aspect_ratio or "").strip()
    if ar and ar.lower() != "auto" and "aspect_ratio" in fields:
        ar_enum = (ospec.get("aspect_ratio") or []).get("enum") or []
        if not ar_enum or ar in ar_enum: inp["aspect_ratio"] = ar
    if generate_audio is not None and "generate_audio" in fields:
        inp["generate_audio"] = bool(generate_audio)
    return inp


# --- task submission ------------------------------------------------------

def quote(model_id, inp):
    return _call("POST", "/jobs/quote", json={"model": model_id, "input": inp})


def create_task_with_callback(model_id, inp, *, call_back_url: str, metadata: dict) -> Dict[str, Any]:
    """Submit with callBackUrl. Returns {task_id}. No polling."""
    body = {"model": model_id, "input": inp, "callBackUrl": call_back_url, "metadata": metadata}
    # expectedCost helps SpicyAPI hold the right amount
    try:
        q = quote(model_id, inp)
        if isinstance(q, dict) and q.get("estimatedCost") is not None:
            body["expectedCost"] = str(q["estimatedCost"])
    except Exception:
        pass
    data = _call("POST", "/jobs/createTask", idempotency_key=str(uuid.uuid4()), json=body)
    return {"task_id": data.get("taskId") or data.get("task_id")}


# --- legacy sync helpers (kept for clean-model paths) ---------------------

def generate(model_id, inp, *, timeout_s=300):
    out = create_task_with_callback(model_id, inp, call_back_url="", metadata=[])
    # poll fallback for non-callback use
    task_id = out["task_id"]
    deadline = time.time() + timeout_s
    delay = 2.0
    while time.time() < deadline:
        time.sleep(delay)
        rec = _call("GET", "/jobs/recordInfo", params={"taskId": task_id})
        state = rec.get("state")
        assets = ((rec.get("output") or []).get("assets") or [])
        if state == "succeeded" and not any(a.get("pending") and not a.get("unavailable") for a in assets):
            return {"urls": [a["url"] for a in assets if a.get("url")], "task_id": task_id}
        if state in ("failed", "canceled", "expired"):
            raise SpicyError(f"{state}: {rec.get('errorMessage', 'no detail')}")
        delay = min(delay * 1.5, 15.0)
    raise SpicyError(f"task {task_id} timed out")


def generate_image(model_id, prompt, *, image_urls=None, **kw):
    inp = build_image_input(model_id, prompt, image_urls=image_urls, **kw)
    return generate(model_id, inp)


def generate_video(model_id, prompt, *, image_url=None, **kw):
    inp = build_video_input(model_id, prompt, image_url=image_url, **kw)
    return generate(model_id, inp)
