"""
spicy_routes.py — Flask blueprint + studio hooks for the SpicyAPI media provider.

Vault-only spicy routing:
  - Spicy model IDs (mature=true OR forced via SPICY_VAULT_MODELS) never touch
    percfectai.com's generations table or public previews bucket.
  - createTask is called with callBackUrl pointing at /api/spicy/callback.
  - The generate route returns ONLY the task ID + a status message. No asset URL,
    no preview, no redirect.
  - is_admin is always a bool. Admin skips credit deduction but uses the identical path.
  - No moderation. No Gemini flag. No public bucket write for spicy assets.
"""
from __future__ import annotations

import os

from flask import Blueprint, current_app, request
from flask_login import current_user

import spicy_media

bp = Blueprint("spicy_media", __name__)

# Families forced through the vault path regardless of the mature flag
_VAULT_FAMILIES = {
    "alibaba/wan-2.6-flash",
    "alibaba/z-image-spicy",
    "bytedance/seedream-5.5",
}

_HOOKED = False


def _uid():
    if getattr(current_user, "is_authenticated", False):
        return current_user.id
    return None


def _is_vault_model(model_id: str) -> bool:
    mid = (model_id or "").strip().lower()
    if not mid:
        return False
    # explicit env override list
    extra = (os.environ.get("SPICY_VAULT_MODELS") or "").lower().split(",")
    if mid in extra:
        return True
    for fam in _VAULT_FAMILIES:
        if mid.startswith(fam):
            return True
    # catalog mature flag
    try:
        rec = spicy_media.catalog_record(model_id)
        if rec and rec.get("mature"):
            return True
    except Exception:
        pass
    return False


def _vault_redirect_payload(kind: str, model_id: str, task_id: str, cost: int) -> dict:
    return {
        "ok": True,
        "vault": True,
        "task_id": task_id,
        "type": kind,
        "model": model_id,
        "charged": cost,
        "status": "rendering",
        "message": (
            "Your generation is rendering. When it finishes it lands in your private "
            "vault on pornvault.si — sign in there with your exact same PercfectAI "
            "username and password to view and download it. Nothing is stored on "
            "percfectai.com."
        ),
    }


@bp.route("/api/spicy/status")
def spicy_status():
    return {"enabled": spicy_media.enabled(), "vault_families": sorted(_VAULT_FAMILIES)}


@bp.route("/api/spicy/models")
def spicy_models():
    modality = (request.args.get("modality") or "image").strip().lower()
    task = (request.args.get("task") or "").strip() or None
    try:
        models = spicy_media.dropdown_models(modality=modality, task=task, include_spicy=True)
        return {"enabled": True, "modality": modality, "count": len(models), "models": models}
    except spicy_media.SpicyError as e:
        return {"enabled": spicy_media.enabled(), "error": str(e), "models": []}, 502


@bp.route("/api/spicy/quote", methods=["POST"])
def spicy_quote():
    if not _uid():
        return {"error": "login required"}, 401
    if not spicy_media.enabled():
        return {"error": "SpicyAPI disabled — set SPICY_API_KEY"}, 503
    data = request.get_json(silent=True) or []
    model = (data.get("model") or "").strip()
    if not model:
        return {"error": "model required"}, 400
    try:
        return {"ok": True, "quote": spicy_media.quote(model, data.get("input") or [])}
    except spicy_media.SpicyError as e:
        return {"ok": False, "error": str(e)}, 502


@bp.route("/api/spicy/generate", methods=["POST"])
def spicy_generate():
    uid = _uid()
    if not uid:
        return {"error": "login required"}, 401
    if not request.is_json:
        return {"error": "JSON body required"}, 415
    if not spicy_media.enabled():
        return {"error": "SpicyAPI disabled — set SPICY_API_KEY"}, 503

    data = request.get_json(silent=True) or []
    kind = (data.get("kind") or "image").strip().lower()
    model = (data.get("model") or "").strip()
    if not model:
        return {"error": "model required (a catalog id)"}, 400
    if not _is_vault_model(model):
        return {"error": "this endpoint is vault-only; clean models use the normal studio path"}, 400

    params = dict(data.get("params") or [])
    inp = dict(params)
    if data.get("prompt"):
        inp["prompt"] = data["prompt"]
    if kind == "video" and data.get("image_url"):
        inp["image_url"] = data["image_url"]
    if kind == "image" and data.get("image_urls"):
        inp["image_urls"] = data["image_urls"]

    # credit check (admin skips deduction but same path)
    is_admin = bool(getattr(current_user, "is_admin", False))
    try:
        est = spicy_media.quote(model, inp)
        cost = spicy_media.credits_from_quote(est, modality=kind, fallback_credits=1)
    except Exception:
        cost = 1

    if not is_admin:
        res = current_app.supabase.table("users").select("picture_credits,video_credits").eq("id", uid).single().execute()
        bal = int((res.data or []).get("picture_credits" if kind == "image" else "video_credits") or 0)
        if bal < cost:
            return {"error": f"Not enough credits. Needs {cost}, you have {bal}."}, 402
        # hold credits now
        try:
            current_app.supabase.rpc("hold_credits", {"p_user_id": uid, "p_amount": cost, "p_kind": kind}).execute()
        except Exception:
            if kind == "video":
                current_app.supabase.table("users").update({"video_credits": bal - cost}).eq("id", uid).execute()
            else:
                current_app.supabase.table("users").update({"picture_credits": bal - cost}).eq("id", uid).execute()

    # build callback URL — public HTTPS endpoint on this same server
    base = (os.environ.get("PUBLIC_BASE_URL") or request.host_url).rstrip("/")
    callback_url = f"{base}/api/spicy/callback"

    meta = {
        "user_id": uid,
        "kind": kind,
        "model": model,
        "prompt": data.get("prompt") or "",
        "cost": cost,
        "is_admin": is_admin,
    }

    try:
        out = spicy_media.create_task_with_callback(
            model, inp, call_back_url=callback_url, metadata=meta
        )
        task_id = out.get("task_id") or out.get("taskId")
        if not task_id:
            raise spicy_media.SpicyError("no task_id returned")
    except spicy_media.SpicyError as e:
        # refund the hold on failure to even submit
        if not is_admin and cost:
            try:
                current_app.supabase.rpc("refund_credits", {"p_user_id": uid, "p_amount": cost}).execute()
            except Exception:
                pass
        return {"ok": False, "error": str(e)}, 502

    return _vault_redirect_payload(kind, model, task_id, cost)


# --- studio hooks (Photos / Videos / Batch / Extend) ----------------------

def _hook_studio():
    global _HOOKED
    if _HOOKED:
        return
    _HOOKED = True
    try:
        import app as a
    except Exception:
        return

    _orig_dispatch = getattr(a, "_dispatch_studio_job", None)
    if not _orig_dispatch:
        return

    def _wrapped(kind, user_id, payload):
        model = (payload or []).get("model") or ""
        if (payload or []).get("provider") == "spicy" and _is_vault_model(model):
            return _dispatch_vault(kind, user_id, payload)
        return _orig_dispatch(kind, user_id, payload)

    a._dispatch_studio_job = _wrapped


def _dispatch_vault(kind, user_id, payload):
    """Vault-only dispatch: createTask + callBackUrl, no polling, no moderation."""
    a = current_app
    sb = a.supabase
    model = payload["model"]
    is_admin = bool(payload.get("is_admin"))
    cost = int(payload.get("cost") or 1)

    # balance check for non-admin
    if not is_admin:
        col = "video_credits" if kind in ("video", "extend") else "picture_credits"
        res = sb.table("users").select(col).eq("id", user_id).single().execute()
        bal = int((res.data or []).get(col) or 0)
        if bal < cost:
            raise Exception(f"Not enough credits (needs {cost}).")

    # build input via spicy_media helpers
    if kind == "image":
        refs = [u for u in (payload.get("source_images") or []) if u]
        inp = spicy_media.build_image_input(
            model, payload.get("full_prompt") or "",
            image_urls=refs,
            aspect_ratio=payload.get("aspect_ratio"),
            resolution=payload.get("resolution"),
        )
    elif kind == "batch":
        refs = [u for u in (payload.get("source_images") or []) if u]
        inp = spicy_media.build_image_input(
            model, payload.get("full_prompt") or "",
            image_urls=refs,
            aspect_ratio=payload.get("aspect_ratio"),
            resolution=payload.get("resolution"),
        )
    else:
        refs = [u for u in (payload.get("reference_images") or []) if u]
        if not refs and payload.get("image_url"):
            refs = [payload["image_url"]]
        inp = spicy_media.build_video_input(
            model, payload.get("prompt") or "",
            image_url=refs[0] if refs else None,
            reference_images=refs if len(refs) >= 2 else None,
            video_url=payload.get("video_url"),
            duration=int(payload.get("duration") or payload.get("secs") or 6),
            resolution=payload.get("resolution"),
            aspect_ratio=payload.get("aspect_ratio"),
            generate_audio=payload.get("generate_audio"),
        )

    base = (os.environ.get("PUBLIC_BASE_URL") or "").rstrip("/")
    if not base:
        # derive from request context if available
        try:
            base = request.host_url.rstrip("/")
        except Exception:
            base = "https://percfectai.com"
    callback_url = f"{base}/api/spicy/callback"

    meta = {
        "user_id": user_id,
        "kind": "video" if kind in ("video", "extend") else "image",
        "model": model,
        "prompt": payload.get("full_prompt") or payload.get("prompt") or "",
        "cost": cost,
        "is_admin": is_admin,
    }

    # hold credits
    if not is_admin:
        try:
            sb.rpc("hold_credits", {"p_user_id": user_id, "p_amount": cost,
                                     "p_kind": meta["kind"]}).execute()
        except Exception:
            col = "video_credits" if meta["kind"] == "video" else "picture_credits"
            res = sb.table("users").select(col).eq("id", user_id).single().execute()
            bal = int((res.data or []).get(col) or 0)
            sb.table("users").update({col: max(0, bal - cost)}).eq("id", user_id).execute()

    try:
        out = spicy_media.create_task_with_callback(
            model, inp, call_back_url=callback_url, metadata=meta
        )
        task_id = out.get("task_id") or out.get("taskId")
        if not task_id:
            raise spicy_media.SpicyError("no task_id")
    except Exception as e:
        if not is_admin:
            try:
                sb.rpc("refund_credits", {"p_user_id": user_id, "p_amount": cost}).execute()
            except Exception:
                pass
        raise

    # record the pending task so the UI can poll status
    try:
        sb.table("studio_jobs").insert([
            {
                "user_id": user_id,
                "kind": kind,
                "provider": "spicy_vault",
                "task_id": task_id,
                "model": model,
                "status": "rendering",
                "cost": cost,
            }
        ]).execute()
    except Exception:
        pass

    return _vault_redirect_payload(meta["kind"], model, task_id, cost)


def init_app(app):
    app.register_blueprint(bp)
    # register the callback blueprint too
    try:
        from spicy_callback import cb as cb_bp
        app.register_blueprint(cb_bp)
    except Exception as e:
        import logging
        logging.getLogger("spicy_media").exception("callback blueprint failed: %s", e)
    _hook_studio()
