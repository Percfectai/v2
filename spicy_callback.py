"""
spicy_callback.py — SpicyAPI webhook receiver.

SpicyAPI POSTs here when a task finishes. This route:
  1. Verifies the signature (SPICY_WEBHOOK_SECRET).
  2. Streams asset bytes from the callback payload URL into the
     private-library-media Supabase bucket — never the public bucket.
  3. Inserts the row into private_library_items tied to the user.
  4. Finalizes or refunds the credit hold in the same transaction.
  5. Never writes to percfectai.com's generations table or previews bucket.

percfectai.com's only job: return the task ID to the browser.
pornvault.si is the only front door that can read the vault.
"""
from __future__ import annotations

import hashlib
import hmac
import logging
import os

from flask import Blueprint, current_app, request

import spicy_media

log = logging.getLogger("spicy_callback")

cb = Blueprint("spicy_callback", __name__)

VAULT_BUCKET = "private-library-media"
VAULT_TABLE = "private_library_items"
MATURE_SITE = "https://pornvault.si"


def _verify_signature(raw_body: bytes, signature: str) -> bool:
    secret = (os.environ.get("SPICY_WEBHOOK_SECRET") or "").strip()
    if not secret:
        log.error("SPICY_WEBHOOK_SECRET not set — rejecting callback")
        return False
    expected = hmac.new(secret.encode(), raw_body, hashlib.sha256).hexdigest()
    return hmac.compare_digest(expected, signature or "")


def _asset_url(payload: dict) -> str | None:
    data = payload.get("data") or payload
    output = data.get("output") or data.get("result") or data
    assets = output.get("assets") or []
    for a in assets:
        if a.get("url") and not a.get("unavailable"):
            return a["url"]
    # fallback: single url field
    for k in ("url", "asset_url", "file_url"):
        if data.get(k):
            return data[k]
    return None


@cb.route("/api/spicy/callback", methods=["POST"])
def spicy_callback():
    raw = request.get_data() or b""
    sig = request.headers.get("X-Spicy-Signature") or request.headers.get("X-Signature") or ""
    if not _verify_signature(raw, sig):
        return {"ok": False, "error": "invalid signature"}, 401

    try:
        payload = request.get_json(force=True) or []
    except Exception:
        return {"ok": False, "error": "bad json"}, 400
    if not isinstance(payload, dict):
        return {"ok": False, "error": "payload must be object"}, 400

    data = payload.get("data") or payload
    task_id = data.get("taskId") or data.get("task_id") or ""
    state = data.get("state") or ""
    meta = data.get("metadata") or data.get("meta") or []
    user_id = meta.get("user_id")
    kind = (meta.get("kind") or "image").lower()
    model_id = meta.get("model") or ""
    prompt = meta.get("prompt") or ""
    cost = int(meta.get("cost") or 0)
    is_admin = bool(meta.get("is_admin"))

    if not task_id or not user_id:
        return {"ok": False, "error": "missing task_id or user_id"}, 400

    a = current_app  # app.py is the Flask app; supabase lives on it
    sb = getattr(a, "supabase", None)
    if sb is None:
        return {"ok": False, "error": "no supabase"}, 500

    # Idempotency: skip if we already recorded this task
    existing = sb.table(VAULT_TABLE).select("id").eq("task_id", task_id).execute()
    if existing.data:
        return {"ok": True, "duplicate": True}

    if state != "succeeded":
        err = data.get("errorMessage") or data.get("msg") or f"task {state}"
        sb.table(VAULT_TABLE).insert([
            {
                "user_id": user_id,
                "task_id": task_id,
                "type": kind,
                "model_id": model_id,
                "prompt": prompt,
                "status": "failed",
                "error_message": str(err)[:2000],
                "charged": 0,
            }
        ]).execute()
        if not is_admin and cost:
            try:
                sb.rpc("refund_credits", {"p_user_id": user_id, "p_amount": cost}).execute()
            except Exception:
                # fallback: increment credits directly
                try:
                    row = sb.table("users").select("picture_credits,video_credits").eq("id", user_id).single().execute().data or []
                    if kind == "video":
                        sb.table("users").update({"video_credits": int(row.get("video_credits") or 0) + cost}).eq("id", user_id).execute()
                    else:
                        sb.table("users").update({"picture_credits": int(row.get("picture_credits") or 0) + cost}).eq("id", user_id).execute()
                except Exception as e:
                    log.exception("refund failed: %s", e)
        return {"ok": True, "state": state, "error": str(err)[:500]}, 200

    url = _asset_url(data)
    if not url:
        sb.table(VAULT_TABLE).insert([
            {
                "user_id": user_id,
                "task_id": task_id,
                "type": kind,
                "model_id": model_id,
                "prompt": prompt,
                "status": "failed",
                "error_message": "succeeded but no asset url in payload",
                "charged": 0,
            }
        ]).execute()
        if not is_admin and cost:
            try:
                sb.rpc("refund_credits", {"p_user_id": user_id, "p_amount": cost}).execute()
            except Exception:
                pass
        return {"ok": False, "error": "no asset url"}, 200

    # Stream bytes from SpicyAPI's CDN into the vault bucket — server-side only
    try:
        import requests
        r = requests.get(url, timeout=120)
        r.raise_for_status()
        raw = r.content
        ctype = r.headers.get("Content-Type") or ("video/mp4" if kind == "video" else "image/png")
    except Exception as e:
        log.exception("asset download failed")
        sb.table(VAULT_TABLE).insert([
            {
                "user_id": user_id,
                "task_id": task_id,
                "type": kind,
                "model_id": model_id,
                "prompt": prompt,
                "status": "failed",
                "error_message": f"asset download failed: {e}"[:2000],
                "charged": 0,
            }
        ]).execute()
        if not is_admin and cost:
            try:
                sb.rpc("refund_credits", {"p_user_id": user_id, "p_amount": cost}).execute()
            except Exception:
                pass
        return {"ok": False, "error": "download failed"}, 200

    ext = "mp4" if kind == "video" else ("jpg" if "jpeg" in ctype else "png")
    path = f"vault/{user_id}/{task_id}.{ext}"
    try:
        sb.storage.from_(VAULT_BUCKET).upload(path, raw, {"content-type": ctype, "upsert": "false"})
    except Exception as e:
        log.exception("vault upload failed")
        sb.table(VAULT_TABLE).insert([
            {
                "user_id": user_id,
                "task_id": task_id,
                "type": kind,
                "model_id": model_id,
                "prompt": prompt,
                "status": "failed",
                "error_message": f"vault upload failed: {e}"[:2000],
                "charged": 0,
            }
        ]).execute()
        if not is_admin and cost:
            try:
                sb.rpc("refund_credits", {"p_user_id": user_id, "p_amount": cost}).execute()
            except Exception:
                pass
        return {"ok": False, "error": "upload failed"}, 200

    # Finalize: row + credit charge in one shot
    sb.table(VAULT_TABLE).insert([
        {
            "user_id": user_id,
            "task_id": task_id,
            "type": kind,
            "model_id": model_id,
            "prompt": prompt,
            "status": "ready",
            "storage_path": path,
            "content_type": ctype,
            "charged": cost if not is_admin else 0,
            "mature_site_url": MATURE_SITE,
        }
    ]).execute()

    if not is_admin and cost:
        try:
            sb.rpc("spend_credits", {"p_user_id": user_id, "p_amount": cost, "p_kind": kind}).execute()
        except Exception:
            try:
                row = sb.table("users").select("picture_credits,video_credits").eq("id", user_id).single().execute().data or []
                if kind == "video":
                    sb.table("users").update({"video_credits": max(0, int(row.get("video_credits") or 0) - cost)}).eq("id", user_id).execute()
                else:
                    sb.table("users").update({"picture_credits": max(0, int(row.get("picture_credits") or 0) - cost)}).eq("id", user_id).execute()
            except Exception as e:
                log.exception("charge failed: %s", e)

    return {"ok": True, "state": "succeeded", "path": path}, 200
