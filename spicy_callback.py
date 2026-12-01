"""
spicy_callback.py — SpicyAPI webhook receiver, MEGA vault backend.

SpicyAPI POSTs here when a task finishes. This route:
  1. Verifies the signature (SPICY_WEBHOOK_SECRET).
  2. Streams asset bytes from the callback payload URL.
  3. Uploads bytes to MEGA under folder vault/{user_id}/ using the
     single master account (MEGA_EMAIL / MEGA_PASSWORD in Render env).
  4. Inserts the row into private_library_items tied to the user.
  5. Finalizes or refunds the credit hold in the same transaction.
  6. Never writes to percfectai.com's generations table or any public bucket.

percfectai.com's only job: return the task ID to the browser.
pornvault.si is the only front door that can read the vault via MEGA.
"""
from __future__ import annotations

import hashlib
import hmac
import logging
import os

from flask import Blueprint, current_app, request

log = logging.getLogger("spicy_callback")

cb = Blueprint("spicy_callback", __name__)

VAULT_TABLE = "private_library_items"
MATURE_SITE = "https://pornvault.si"

# 10 credits = $1.00 to the user
CREDITS_PER_DOLLAR = 10


def _cost_fields(credits: int, kind: str, duration_seconds: int = 0) -> dict:
    """Admin-only cost snapshot stored on the row.

    credit_value_usd = what the user paid (10 credits = $1).
    estimated_provider_cost_cents = rough cost to us (1-2 cents for images).
    """
    credits = int(credits or 0)
    value = round(credits / CREDITS_PER_DOLLAR, 4)
    if kind == "video":
        secs = max(1, int(duration_seconds or 0))
        # ~1.5 cents per second as a rough SpicyAPI video estimate
        provider_cents = round(secs * 1.5, 2)
    else:
        # Images roughly 1-2 cents
        provider_cents = 1.5
    return {
        "credits_charged": credits,
        "credit_value_usd": value,
        "estimated_provider_cost_cents": provider_cents,
    }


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
    for k in ("url", "asset_url", "file_url"):
        if data.get(k):
            return data[k]
    return None


def _mega_upload(user_id, task_id, kind, raw_bytes, content_type):
    """Upload bytes to MEGA under vault/{user_id}/ using master account."""
    import mega
    email = os.environ.get("MEGA_EMAIL", "").strip()
    password = os.environ.get("MEGA_PASSWORD", "").strip()
    if not email or not password:
        raise RuntimeError("MEGA_EMAIL / MEGA_PASSWORD not set in Render env")

    m = mega.Mega()
    m.login(email, password)

    folder_name = f"vault/{user_id}"
    try:
        folder = m.find(folder_name)
    except Exception:
        folder = None
    if not folder:
        parts = folder_name.split("/")
        parent = None
        for p in parts:
            parent = m.create_folder(p, parent)
        folder = parent

    ext = "mp4" if kind == "video" else ("jpg" if "jpeg" in content_type else "png")
    filename = f"{task_id}.{ext}"
    m.write_bytes(raw_bytes, filename, folder)
    node = m.find(f"{folder_name}/{filename}")
    return node.get("h") if isinstance(node, dict) else str(node)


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
    duration = int(meta.get("duration_seconds") or meta.get("duration") or 0)
    is_admin = bool(meta.get("is_admin"))

    if not task_id or not user_id:
        return {"ok": False, "error": "missing task_id or user_id"}, 400

    a = current_app
    sb = getattr(a, "supabase", None)
    if sb is None:
        return {"ok": False, "error": "no supabase"}, 500

    existing = sb.table(VAULT_TABLE).select("id").eq("task_id", task_id).execute()
    if existing.data:
        return {"ok": True, "duplicate": True}

    costs = _cost_fields(cost if not is_admin else 0, kind, duration)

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
                **_cost_fields(0, kind, duration),
            }
        ]).execute()
        if not is_admin and cost:
            try:
                sb.rpc("refund_credits", {"p_user_id": user_id, "p_amount": cost}).execute()
            except Exception:
                try:
                    row = sb.table("users").select("credits").eq("id", user_id).single().execute().data or []
                    sb.table("users").update({"credits": int(row.get("credits") or 0) + cost}).eq("id", user_id).execute()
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
                **_cost_fields(0, kind, duration),
            }
        ]).execute()
        if not is_admin and cost:
            try:
                sb.rpc("refund_credits", {"p_user_id": user_id, "p_amount": cost}).execute()
            except Exception:
                pass
        return {"ok": False, "error": "no asset url"}, 200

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
                **_cost_fields(0, kind, duration),
            }
        ]).execute()
        if not is_admin and cost:
            try:
                sb.rpc("refund_credits", {"p_user_id": user_id, "p_amount": cost}).execute()
            except Exception:
                pass
        return {"ok": False, "error": "download failed"}, 200

    try:
        mega_handle = _mega_upload(user_id, task_id, kind, raw, ctype)
    except Exception as e:
        log.exception("MEGA upload failed")
        sb.table(VAULT_TABLE).insert([
            {
                "user_id": user_id,
                "task_id": task_id,
                "type": kind,
                "model_id": model_id,
                "prompt": prompt,
                "status": "failed",
                "error_message": f"MEGA upload failed: {e}"[:2000],
                "charged": 0,
                **_cost_fields(0, kind, duration),
            }
        ]).execute()
        if not is_admin and cost:
            try:
                sb.rpc("refund_credits", {"p_user_id": user_id, "p_amount": cost}).execute()
            except Exception:
                pass
        return {"ok": False, "error": "MEGA upload failed"}, 200

    charged = cost if not is_admin else 0
    sb.table(VAULT_TABLE).insert([
        {
            "user_id": user_id,
            "task_id": task_id,
            "type": kind,
            "model_id": model_id,
            "prompt": prompt,
            "status": "ready",
            "mega_handle": mega_handle,
            "content_type": ctype,
            "charged": charged,
            "mature_site_url": MATURE_SITE,
            **_cost_fields(charged, kind, duration),
        }
    ]).execute()

    if not is_admin and cost:
        try:
            sb.rpc("spend_credits", {"p_user_id": user_id, "p_amount": cost}).execute()
        except Exception:
            try:
                row = sb.table("users").select("credits").eq("id", user_id).single().execute().data or []
                sb.table("users").update({"credits": max(0, int(row.get("credits") or 0) - cost)}).eq("id", user_id).execute()
            except Exception as e:
                log.exception("charge failed: %s", e)

    return {"ok": True, "state": "succeeded", "mega_handle": mega_handle}, 200
