"""
spicy_callback.py — SpicyAPI webhook receiver. Spicy results never touch the public site.

SpicyAPI POSTs here when a task finishes. This route:
  1. Verifies the signature (the Spicy "Webhook signing key").
  2. Looks the job up in spicy_tasks (the user and the held credits live there).
  3. Downloads the finished file.
  4. Saves it in the PRIVATE bucket `private-library-media`, folder = the user's id.
  5. Adds a row to `private_library_items` for that user.
  6. On failure, gives the held credits back.

The vault site (pornvault.si) logs the same users in against public.users and reads
`private_library_items` + the bucket, so a creation appears there under the same
username and password. Never write to the public generations table or a public bucket.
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
from credit_wallet import add_credits

log = logging.getLogger("spicy_callback")

cb = Blueprint("spicy_callback", __name__)

VAULT_TABLE = "private_library_items"   # the vault; the companion site reads this table
VAULT_BUCKET = "private-library-media"  # private files, one folder per user id
TASKS_TABLE = "spicy_tasks"             # pending/ready/failed + held credits


def _refund(user_id, amount: int) -> bool:
    """Give held credits back to the person's current balance. True only when the credits were written."""
    if not amount:
        return True
    try:
        sb = getattr(current_app, "supabase", None)
        if sb is None:
            return False
        add_credits(sb, user_id, int(amount))
        return True
    except Exception as e:
        log.exception("spicy refund failed user=%s amount=%s: %s", user_id, amount, e)
        return False


def _refund_task(sb, task_id, user_id, held: int) -> None:
    """Refund one failed task exactly once.

    The task's `charged` is claimed first with a conditional update (charged = held -> 0), the same claim the
    settle sweep (studio_jobs_spicy.settle_user_tasks) uses, so whichever of the two gets there first is the only
    one that pays. If the refund then fails, `charged` is put back so the sweep can pay it later."""
    if held <= 0:
        return
    try:
        claimed = (sb.table(TASKS_TABLE).update({"charged": 0})
                   .eq("task_id", task_id).eq("charged", held).execute().data or [])
    except Exception:
        log.exception("spicy refund claim failed task=%s; left for the settle sweep", task_id)
        return
    if not claimed:
        return  # already refunded (settle sweep or a repeated callback)
    if not _refund(user_id, held):
        try:
            sb.table(TASKS_TABLE).update({"charged": held}).eq("task_id", task_id).eq("charged", 0).execute()
        except Exception:
            log.exception("SPICY REFUND LOST task=%s user=%s amount=%s", task_id, user_id, held)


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


def _vault_client():
    """Supabase client that may write to the private vault bucket (service role key)."""
    from supabase import create_client

    url = (os.environ.get("SUPABASE_URL") or "").strip()
    key = (os.environ.get("SUPABASE_SERVICE_ROLE_KEY") or os.environ.get("SUPABASE_KEY") or "").strip()
    if not url or not key:
        raise RuntimeError("SUPABASE_URL / SUPABASE_SERVICE_ROLE_KEY not set")
    return create_client(url, key)


def _vault_upload(user_id, task_id, kind, raw_bytes, content_type):
    """Save the file in the private vault bucket, in the user's own folder.
    The vault site reads exactly this bucket (private-library-media) with signed links."""
    ctype = (content_type or "").lower().split(";")[0].strip()
    ext = {"image/jpeg": "jpg", "image/webp": "webp", "image/png": "png", "video/webm": "webm",
           "video/quicktime": "mov"}.get(ctype) or ("mp4" if kind == "video" else "png")
    path = f"{int(user_id)}/{task_id}.{ext}"
    _vault_client().storage.from_(VAULT_BUCKET).upload(
        path, raw_bytes, file_options={"content-type": ctype or ("video/mp4" if kind == "video" else "image/png"), "upsert": "true"}
    )
    return path


def _vault_thumb(user_id, task_id, ref_links) -> str | None:
    """Preview picture for a vault video: the first reference photo, saved next to the video.
    Returns its storage path (the vault site signs it), or None. Never blocks the save."""
    if not ref_links:
        return None
    try:
        import requests
        r = requests.get(ref_links[0], timeout=30)
        r.raise_for_status()
        ctype = (r.headers.get("Content-Type") or "image/jpeg").lower().split(";")[0].strip()
        if not ctype.startswith("image/"):
            return None
        ext = {"image/png": "png", "image/webp": "webp"}.get(ctype, "jpg")
        path = f"{int(user_id)}/{task_id}_thumb.{ext}"
        _vault_client().storage.from_(VAULT_BUCKET).upload(
            path, r.content, file_options={"content-type": ctype, "upsert": "true"}
        )
        return path
    except Exception:
        log.exception("vault preview picture failed for task %s (video is stored)", task_id)
        return None


def _update(sb, task_id, fields: dict) -> None:
    fields = dict(fields)
    if fields.get("status") in ("ready", "failed"):
        import datetime
        fields["finished_at"] = datetime.datetime.now(datetime.timezone.utc).isoformat()
    sb.table(TASKS_TABLE).update(fields).eq("task_id", task_id).execute()


def _fail(sb, task_id, row: dict, message: str) -> None:
    """Mark failed and give back the credits held when the task was created."""
    held = int(row.get("charged") or 0)
    _update(sb, task_id, {"status": "failed", "error_message": message[:2000]})
    _refund_task(sb, task_id, row.get("user_id"), held)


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

    # The task row holds the reference photo links until the line below overwrites them.
    ref_links = [u for u in str(row.get("storage_path") or "").split(",") if u.startswith("https://")]
    try:
        storage_path = _vault_upload(user_id, task_id, kind, body, ctype)
    except Exception as e:
        log.exception("vault upload failed")
        _fail(sb, task_id, row, f"vault upload failed: {e}")
        return {"ok": True, "error": "vault upload failed"}, 200

    # Credits were taken when the task was created; nothing more to charge.
    _update(sb, task_id, {"status": "ready", "storage_path": storage_path, "content_type": ctype})
    # The vault row, in the layout the vault site reads. Nothing here names a model:
    # the vault site returns this row to the user's browser.
    try:
        title = "PercfectAI video" if kind == "video" else "PercfectAI image"
        thumb = _vault_thumb(user_id, task_id, ref_links) if kind == "video" else None
        sb.table(VAULT_TABLE).insert([{
            "user_id": user_id,
            "title": title,
            "prompt": row.get("prompt") or None,
            "media_type": "video" if kind == "video" else "image",
            "storage_path": storage_path,
            "thumbnail_url": thumb,
            "collection": "PercfectAI",
            "tags": ["percfectai"],
            "source_app": "percfectai",
            "metadata": {"task_id": task_id},
        }]).execute()
    except Exception:
        log.exception("vault row insert failed for task %s (file is stored)", task_id)
    return {"ok": True, "state": "succeeded", "stored": True}, 200
