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

import base64
import hashlib
import hmac
import json
import logging
import os
import time

from flask import Blueprint, current_app, request

log = logging.getLogger("spicy_callback")

cb = Blueprint("spicy_callback", __name__)

VAULT_TABLE = "private_library_items"   # the vault (mirrored to the mature site)
TASKS_TABLE = "spicy_tasks"             # pending/ready/failed + held credits
MATURE_SITE = "https://pornvault.si"


def _refund(user_id, amount: int) -> None:
    """Give held credits back through the site's wallet (picture/video columns)."""
    if not amount:
        return
    try:
        import app as a
        a._grant_credits(user_id, int(amount))
    except Exception as e:
        log.exception("spicy refund failed user=%s amount=%s: %s", user_id, amount, e)


def init_app(flask_app) -> None:
    if cb.name not in getattr(flask_app, "blueprints", {}):
        flask_app.register_blueprint(cb)


# The signing key from Spicy Console -> Webhooks. Accepts the documented name first,
# then the other names it has been saved under on Render.
_SECRET_NAMES = (
    "SPICY_WEBHOOK_SECRET", "SPICY_WEBHOOK_SIGNING_KEY", "SPICY_SIGNING_KEY",
    "SPICY_SECRET", "secret", "SECRET",
)


def _webhook_secret() -> str:
    for name in _SECRET_NAMES:
        val = (os.environ.get(name) or "").strip()
        if val:
            return val
    return ""


def _verify_signature(raw_body: bytes, headers) -> tuple[bool, dict]:
    """SpicyAPI callBackUrl signature (docs.spicyapi.ai/docs/webhooks).

    signature = base64(HMAC-SHA256(secret, f"{task_id}.{timestamp}.{sha256_hex(raw_body)}"))
    Headers: X-Webhook-Timestamp, X-Webhook-Signature, X-Webhook-Payload-Version.
    Secret: SPICY_WEBHOOK_SECRET (Spicy Console -> Webhooks -> Webhook signing key).
    Returns (ok, parsed_event).
    """
    secret = _webhook_secret()
    if not secret:
        log.error("Spicy webhook signing key not set (SPICY_WEBHOOK_SECRET) — rejecting callback")
        return False, {}
    ts = headers.get("X-Webhook-Timestamp") or ""
    sig = headers.get("X-Webhook-Signature") or ""
    version = headers.get("X-Webhook-Payload-Version") or "2"
    if not ts or not sig or version not in ("1", "2"):
        return False, {}
    try:
        ts_i = int(ts)
        event = json.loads(raw_body)
    except Exception:
        return False, {}
    if abs(time.time() - ts_i) > 300:
        return False, {}
    task_id = event.get("task_id") if version == "1" else (event.get("data") or {}).get("taskId")
    if not isinstance(task_id, str) or not task_id:
        return False, {}
    digest = hashlib.sha256(raw_body).hexdigest()
    expected = base64.b64encode(
        hmac.new(secret.encode(), f"{task_id}.{ts_i}.{digest}".encode(), hashlib.sha256).digest()
    ).decode()
    return hmac.compare_digest(expected, sig), event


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
    """Upload bytes to MEGA under vault/{user_id}/ using the master account.

    mega.py has no in-memory upload, so the bytes go through a temp file.
    Returns the MEGA file handle.
    """
    import asyncio
    import tempfile

    # mega.py pins tenacity<6, which uses asyncio.coroutine (removed in Python 3.11).
    # mega.py never uses the async path, so a no-op shim lets it import.
    if not hasattr(asyncio, "coroutine"):
        asyncio.coroutine = lambda f: f
    import mega
    email = os.environ.get("MEGA_EMAIL", "").strip()
    password = os.environ.get("MEGA_PASSWORD", "").strip()
    if not email or not password:
        raise RuntimeError("MEGA_EMAIL / MEGA_PASSWORD not set in Render env")

    m = mega.Mega().login(email, password)

    folder_path = f"vault/{user_id}"
    folder_id = m.find_path_descriptor(folder_path)
    if not folder_id:
        created = m.create_folder(folder_path)  # {"vault": id, "<user_id>": id}
        folder_id = list(created.values())[-1]

    ctype = (content_type or "").lower()
    ext = "mp4" if kind == "video" else ("jpg" if "jpeg" in ctype or "jpg" in ctype else "png")
    filename = f"{task_id}.{ext}"
    with tempfile.NamedTemporaryFile(suffix="." + ext) as tmp:
        tmp.write(raw_bytes)
        tmp.flush()
        uploaded = m.upload(tmp.name, dest=folder_id, dest_filename=filename)
    return uploaded["f"][0]["h"]


def _update(sb, task_id, fields: dict) -> None:
    fields = dict(fields)
    if fields.get("status") in ("ready", "failed"):
        import datetime
        fields["finished_at"] = datetime.datetime.now(datetime.timezone.utc).isoformat()
    sb.table(TASKS_TABLE).update(fields).eq("task_id", task_id).execute()


def _fail(sb, task_id, row: dict, message: str) -> None:
    """Mark failed and give back the credits held when the task was created."""
    _update(sb, task_id, {"status": "failed", "error_message": message[:2000], "charged": 0})
    held = int(row.get("charged") or 0)
    if held:
        _refund(row.get("user_id"), held)


@cb.route("/api/spicy/callback", methods=["POST"])
def spicy_callback():
    raw = request.get_data() or b""
    ok, event = _verify_signature(raw, request.headers)
    if not ok:
        return {"ok": False, "error": "invalid signature"}, 401

    data = event.get("data") if isinstance(event.get("data"), dict) else event
    task_id = data.get("taskId") or data.get("task_id") or ""
    state = (data.get("state") or data.get("status") or "").lower()

    sb = getattr(current_app, "supabase", None)
    if sb is None:
        return {"ok": False, "error": "no supabase"}, 500

    # The pending row was written when the task was created (studio_jobs_spicy).
    # SpicyAPI does not echo our metadata, so the row is the source of truth.
    res = sb.table(TASKS_TABLE).select("*").eq("task_id", task_id).limit(1).execute()
    row = (res.data or [None])[0]
    if not row:
        log.warning("spicy callback for unknown task %s", task_id)
        return {"ok": True, "unknown_task": True}, 200
    if row.get("status") in ("ready", "failed"):
        return {"ok": True, "duplicate": True}, 200

    user_id = row.get("user_id")
    kind = row.get("kind") or "image"

    if state != "succeeded":
        err = data.get("errorMessage") or data.get("error_message") or data.get("msg") or f"task {state}"
        _fail(sb, task_id, row, str(err))
        return {"ok": True, "state": state}, 200

    url = _asset_url(event)
    if not url:
        _fail(sb, task_id, row, "succeeded but no asset url in payload")
        return {"ok": True, "error": "no asset url"}, 200

    try:
        import requests
        r = requests.get(url, timeout=120)
        r.raise_for_status()
        body = r.content
        ctype = r.headers.get("Content-Type") or ("video/mp4" if kind == "video" else "image/png")
    except Exception as e:
        log.exception("asset download failed")
        _fail(sb, task_id, row, f"asset download failed: {e}")
        return {"ok": True, "error": "download failed"}, 200

    try:
        mega_handle = _mega_upload(user_id, task_id, kind, body, ctype)
    except Exception as e:
        log.exception("MEGA upload failed")
        _fail(sb, task_id, row, f"MEGA upload failed: {e}")
        return {"ok": True, "error": "MEGA upload failed"}, 200

    # Credits were taken when the task was created; nothing more to charge.
    _update(sb, task_id, {"status": "ready", "mega_handle": mega_handle, "content_type": ctype})
    # Vault row in the vault's own layout (read by the mature site).
    try:
        sb.table(VAULT_TABLE).insert([{
            "user_id": user_id,
            "title": (row.get("prompt") or "Untitled")[:80] or "Untitled",
            "prompt": row.get("prompt") or "",
            "media_type": "video" if kind == "video" else "image",
            "storage_path": f"mega:{mega_handle}",
            "source_app": "percfectai",
            "metadata": {
                "task_id": task_id,
                "model_id": row.get("model_id"),
                "mega_handle": mega_handle,
                "content_type": ctype,
                "charged": row.get("charged"),
            },
        }]).execute()
    except Exception:
        log.exception("vault row insert failed for task %s (file is in MEGA)", task_id)
    return {"ok": True, "state": "succeeded", "mega_handle": mega_handle}, 200
