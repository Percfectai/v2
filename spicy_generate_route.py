"""Spicy generate route — photos, videos, and extend buttons only.

Regular generate stays on xAI. This route only handles spicy kinds
and rotates SpicyAPI keys via spicy_keys.
"""
from __future__ import annotations

import logging

from flask import Blueprint, current_app, redirect, request
from flask_login import current_user, login_required
from credit_wallet import credit_balance
import spicy_photo_models

log = logging.getLogger("spicy_generate_route")
spicy_gen = Blueprint("spicy_generate", __name__)


def init_app(flask_app) -> None:
    if spicy_gen.name not in getattr(flask_app, "blueprints", {}):
        flask_app.register_blueprint(spicy_gen)
    # Ensure spicy task handlers are registered on first import
    import studio_jobs_spicy  # noqa: F401


def _req_data() -> dict:
    data = dict(request.get_json(silent=True) or {})
    for k in request.form:
        vals = request.form.getlist(k)
        data[k] = vals if k == "image_urls" else vals[0]
    return data


CONSENT_VERSION = "2026-12-03"


def _has_consent(user_id) -> bool:
    sb = getattr(current_app, "supabase", None)
    if sb is None:
        return False
    try:
        r = (sb.table("spicy_consents").select("user_id").eq("user_id", user_id)
             .eq("version", CONSENT_VERSION).limit(1).execute())
        return bool(r.data)
    except Exception as e:
        log.warning("consent lookup failed: %s", e)
        return False


@spicy_gen.route("/api/spicy/alert", methods=["POST"])
def spicy_alert():
    """The vault backend's one-line message: this creation passed or failed.

    Passed: the file is in the vault, the held credits are spent for good.
    Failed: the held credits go straight back to the person's balance.
    It carries no file and no prompt. It is accepted only with the creation's own
    secret token, which only we and the vault backend know."""
    import hmac

    d = request.get_json(silent=True) or {}
    task_id = str(d.get("task_id") or "")
    state = str(d.get("state") or "").lower()
    token = request.args.get("t") or ""
    sb = getattr(current_app, "supabase", None)
    if sb is None or not task_id or state not in ("ready", "failed") or len(token) < 32:
        return {"ok": False}, 400
    try:
        row = (sb.table("spicy_tasks").select("task_id,user_id,status,charged,cb_token")
               .eq("task_id", task_id).limit(1).execute().data or [None])[0]
    except Exception:
        return {"ok": False}, 503
    if not row or not hmac.compare_digest(str(row.get("cb_token") or ""), token):
        return {"ok": False}, 403
    if state == "failed":
        from studio_jobs_spicy import settle_user_tasks
        settle_user_tasks(row["user_id"])
    return {"ok": True}


@spicy_gen.route("/api/spicy/consent", methods=["GET", "POST"])
@login_required
def spicy_consent():
    """GET: has this person accepted the current Spicy terms? POST: record that they did."""
    user_id = getattr(current_user, "id", None)
    if request.method == "GET":
        return {"ok": True, "accepted": _has_consent(user_id), "version": CONSENT_VERSION}
    sb = getattr(current_app, "supabase", None)
    if sb is None:
        return {"ok": False, "error": "Couldn't save that. Please try again."}, 500
    ip = (request.headers.get("X-Forwarded-For") or request.remote_addr or "").split(",")[0].strip()
    try:
        sb.table("spicy_consents").upsert({
            "user_id": user_id, "version": CONSENT_VERSION, "ip": ip,
            "user_agent": (request.headers.get("User-Agent") or "")[:300],
        }, on_conflict="user_id,version").execute()
    except Exception as e:
        log.warning("consent save failed: %s", e)
        return {"ok": False, "error": "Couldn't save that. Please try again."}, 500
    return {"ok": True, "accepted": True}


_UPLOAD_LOG: dict = {}


def _sniff_ref(data: bytes, kind: str):
    """(extension, content type) when the bytes really are an allowed image or audio file."""
    if kind == "video":
        if data[4:8] == b"ftyp":
            return ("mov", "video/quicktime") if data[8:10] == b"qt" else ("mp4", "video/mp4")
        if data[:4] == b"\x1a\x45\xdf\xa3":
            return "webm", "video/webm"
        return None
    if kind == "audio":
        if data[:3] == b"ID3" or (len(data) > 2 and data[0] == 0xFF and (data[1] & 0xE0) == 0xE0):
            return "mp3", "audio/mpeg"
        if data[:4] == b"RIFF" and data[8:12] == b"WAVE":
            return "wav", "audio/wav"
        return None
    if data[:3] == b"\xff\xd8\xff":
        return "jpg", "image/jpeg"
    if data[:8] == b"\x89PNG\r\n\x1a\n":
        return "png", "image/png"
    if data[:4] == b"RIFF" and data[8:12] == b"WEBP":
        return "webp", "image/webp"
    if data[:6] in (b"GIF87a", b"GIF89a"):
        return "gif", "image/gif"
    # iPhone HEIC/HEIF (and AVIF): ISO-BMFF with "ftyp" at bytes 4-8, brand at 8-12.
    # These are what the iOS camera/Photos share by default, so they must be accepted.
    # The saver turns them into an upright JPEG URL; JPEG/PNG/WebP are stored as-is.
    if data[4:8] == b"ftyp":
        brand = data[8:12]
        if brand in (b"heic", b"heix", b"hevc", b"hevx", b"heim", b"heis",
                     b"hevm", b"hevs", b"mif1", b"msf1"):
            return "heic", "image/heic"
        if brand in (b"avif", b"avis"):
            return "avif", "image/avif"
    if data[:2] == b"BM":
        return "bmp", "image/bmp"
    if data[:4] in (b"II*\x00", b"MM\x00*"):
        return "tiff", "image/tiff"
    # Last resort: accept anything Pillow can actually decode. Unsafe formats are
    # converted to an upright JPEG or PNG URL downstream; they are never stretched.
    try:
        from PIL import Image as _Img
        from io import BytesIO as _BIO
        _Img.open(_BIO(data)).verify()
        return "img", "image/*"
    except Exception:
        return None


def _save_ref(user_id, kind, f):
    """Check and save one reference file privately. Returns (json, status)."""
    import time

    if kind not in ("image", "audio", "video") or f is None:
        return {"ok": False, "error": "Choose a file first."}, 400
    now = time.time()
    recent = [x for x in _UPLOAD_LOG.get(user_id, []) if now - x < 3600]
    if len(recent) >= 30:
        return {"ok": False, "error": "That's a lot of uploads. Try again in a little while."}, 429
    limit = {"audio": 8, "image": 12, "video": 45}[kind] * 1024 * 1024
    data = f.read(limit + 1)
    if len(data) > limit:
        return {"ok": False, "error": "That file is too big."}, 413
    sniffed = _sniff_ref(data, kind)
    if not sniffed:
        return {"ok": False, "error": {"image": "That doesn't look like an image file. Try a JPG, PNG, HEIC, WEBP or GIF.", "audio": "Use an MP3 or WAV file.", "video": "Use an MP4, MOV or WEBM video."}[kind]}, 400
    ext, ctype = sniffed
    # Store PRIVATELY and hand back a short-lived signed URL SpicyAPI can fetch.
    # (A base64 data: URI only works for tiny images, so a real photo was silently
    # dropped by the provider — never return base64 here.)
    import app as _app
    try:
        if kind == "image":
            url = _app._prepare_spicy_ref_bytes(data, user_id=user_id)
        else:
            import uuid as _uuid
            path = f"{user_id or 'anon'}/refs/{_uuid.uuid4().hex}.{ext}"
            _app.supabase.storage.from_(_app.SPICY_REF_BUCKET).upload(
                path, data, file_options={"content-type": ctype, "upsert": "true"},
            )
            url = _app._spicy_signed_url(path)
    except Exception:
        log.exception("spicy ref save failed")
        url = ""
    if not url:
        return {"ok": False, "error": "Couldn't save that file. Please try again."}, 502
    _UPLOAD_LOG[user_id] = recent + [now]
    return {"ok": True, "url": url, "kind": kind}, 200


@spicy_gen.route("/api/spicy/upload-ref", methods=["POST"])
@login_required
def spicy_upload_ref():
    """Save a closing-frame picture or a reference sound clip, and hand back a private link
    that works for a few hours. Files go in a private folder, never a public one."""
    kind = (request.form.get("kind") or "").strip().lower()
    return _save_ref(getattr(current_user, "id", None), kind, request.files.get("file"))


def _vault_tokens():
    """The tokens the vault's backend may present. Nothing to set up: both sides already hold the
    same Supabase service key, so each derives the same token from it (the key itself is never
    sent). VAULT_SHARED_SECRET still works if it is set."""
    import hashlib
    import hmac
    import os

    out = []
    explicit = (os.environ.get("VAULT_SHARED_SECRET") or "").strip()
    if explicit:
        out.append(explicit)
    key = (os.environ.get("SUPABASE_KEY") or "").strip()
    if key:
        out.append(hmac.new(key.encode(), b"vault-actions-v1", hashlib.sha256).hexdigest())
    return out


def _vault_auth():
    """Token check only. Returns an error tuple, or None when the request is allowed."""
    import hmac

    tokens = _vault_tokens()
    if not tokens:
        return {"ok": False, "error": "Could not generate (code VAULT-503)", "code": "VAULT-503"}, 503
    given = request.headers.get("X-Vault-Secret", "")
    ok = False
    for t in tokens:
        ok = hmac.compare_digest(given, t) or ok
    if not ok:
        return {"ok": False, "error": "Could not generate (code VAULT-403)", "code": "VAULT-403"}, 403
    return None


# ── One-click sign-in from percfectai.com to the vault ───────────────────────
# The vault is a different site, so it cannot read percfectai.com cookies. Instead the
# vault sends the browser here; if this browser is signed in we hand back a one-time,
# 90-second token (in the URL #fragment, never logged). The vault trades it for a vault
# session through spicy-actions, which asks /api/spicy/vault-sso-exchange to confirm the
# SAME browser (user-agent) and network (IP) came back. Any mismatch = normal login form.
_SSO_RETURN_OK = ("https://pornvault.si", "https://www.pornvault.si")
_SSO_USED: dict = {}


def _sso_ser():
    from itsdangerous import URLSafeTimedSerializer
    return URLSafeTimedSerializer(current_app.secret_key, salt="vault-sso-v1")


def _sso_ip(raw: str = ""):
    import ipaddress
    ip = (raw or request.headers.get("X-Forwarded-For", request.remote_addr or "")).split(",")[0].strip()
    try:
        a = ipaddress.ip_address(ip)
        return ipaddress.ip_network(f"{ip}/{24 if a.version == 4 else 64}", strict=False)
    except ValueError:
        return None


def _sso_ua(raw: str = "") -> str:
    import hashlib
    return hashlib.sha256((raw or request.headers.get("User-Agent", "")).encode()).hexdigest()


@spicy_gen.route("/vault-sso")
def vault_sso():
    ret = (request.args.get("return") or "").split("#")[0]
    if not any(ret == b or ret.startswith(b + "/") for b in _SSO_RETURN_OK):
        return "Not allowed", 400
    if not current_user.is_authenticated:
        return redirect(ret + "#sso=none")
    import secrets
    net = _sso_ip()
    token = _sso_ser().dumps({
        "uid": int(current_user.id), "ip": str(net) if net else "",
        "ua": _sso_ua(), "n": secrets.token_urlsafe(12),
    })
    return redirect(ret + "#sso=" + token)


@spicy_gen.route("/api/spicy/vault-sso-exchange", methods=["POST"])
def vault_sso_exchange():
    err = _vault_auth()
    if err:
        return err
    import time
    b = request.get_json(silent=True) or {}
    try:
        d = _sso_ser().loads(str(b.get("token") or ""), max_age=90)
    except Exception:
        return {"ok": False, "error": "expired"}, 400
    now = time.time()
    for k in [k for k, v in _SSO_USED.items() if v < now]:
        _SSO_USED.pop(k, None)
    if d.get("n") in _SSO_USED:
        return {"ok": False, "error": "used"}, 400
    _SSO_USED[d["n"]] = now + 180  # burn it even if the checks below fail
    net = _sso_ip(str(b.get("ip") or ""))
    if not net or str(net) != d.get("ip") or _sso_ua(str(b.get("ua") or "")) != d.get("ua"):
        return {"ok": False, "error": "device_mismatch"}, 403
    row = (current_app.supabase.table("users").select("id,username,display_name,is_admin")
           .eq("id", d["uid"]).maybe_single().execute().data) or {}
    if not row.get("id"):
        return {"ok": False, "error": "no_user"}, 404
    return {"ok": True, "user": {
        "userId": int(row["id"]), "username": str(row["username"]),
        "displayName": row.get("display_name") or None, "isAdmin": bool(row.get("is_admin")),
    }}


@spicy_gen.route("/api/spicy/vault-ping", methods=["POST"])
def spicy_vault_ping():
    """Lets the vault backend check that both sides agree on the token. Returns nothing else."""
    err = _vault_auth()
    return err if err else {"ok": True}


def _vault_person(user_id):
    """(person row, balance) for a user id, or (None, None)."""
    sb = getattr(current_app, "supabase", None)
    if sb is None:
        return None, None
    try:
        person = (sb.table("users").select("credits,picture_credits,video_credits")
                  .eq("id", user_id).limit(1).execute().data or [None])[0]
    except Exception:
        log.exception("vault person lookup failed")
        return None, None
    if not person:
        return None, None
    try:
        return person, int(credit_balance(person))
    except Exception:
        return person, None


@spicy_gen.route("/api/spicy/vault-balance", methods=["POST"])
def spicy_vault_balance():
    """The person's current credits, for the vault's header. JSON: {user_id}"""
    err = _vault_auth()
    if err:
        return err
    try:
        user_id = int((request.get_json(silent=True) or {}).get("user_id"))
    except (TypeError, ValueError):
        return {"ok": False, "error": "Could not generate (code VAULT-400)", "code": "VAULT-400"}, 400
    person, balance = _vault_person(user_id)
    if person is None or balance is None:
        return {"ok": False, "error": "Could not generate (code VAULT-RETRY)", "code": "VAULT-RETRY"}, 503
    return {"ok": True, "balance": balance}


@spicy_gen.route("/api/spicy/vault-saved-prompts", methods=["POST"])
def spicy_vault_saved_prompts():
    """The vault's Save / Saved prompt buttons, on the same saved_prompts list as PercfectAI.
    JSON: {user_id, op: "list" | "save" | "delete", prompt_text?, prompt_type?, id?}"""
    err = _vault_auth()
    if err:
        return err
    d = request.get_json(silent=True) or {}
    try:
        user_id = int(d.get("user_id"))
    except (TypeError, ValueError):
        return {"status": "error", "message": "Missing details."}, 400
    sb = getattr(current_app, "supabase", None)
    if sb is None:
        return {"status": "error", "message": "Please try again."}, 503
    op = str(d.get("op") or "list")
    try:
        if op == "list":
            res = (sb.table("saved_prompts").select("id,prompt_text,prompt_type,created_at")
                   .eq("user_id", user_id).order("created_at", desc=True).limit(100).execute())
            return {"status": "ok", "prompts": res.data or []}
        if op == "save":
            text = str(d.get("prompt_text") or "").strip()[:4000]
            if not text:
                return {"status": "error", "message": "Please enter a prompt to save"}, 400
            dup = (sb.table("saved_prompts").select("id").eq("user_id", user_id)
                   .eq("prompt_text", text).limit(1).execute())
            if dup.data:
                return {"status": "error", "message": "This prompt is already saved"}, 409
            res = sb.table("saved_prompts").insert({"user_id": user_id, "prompt_text": text,
                                                    "prompt_type": (str(d.get("prompt_type") or "")[:20] or None)}).execute()
            return {"status": "ok", "id": (res.data or [{}])[0].get("id"), "message": "Prompt saved"}, 201
        if op == "delete":
            sb.table("saved_prompts").delete().eq("user_id", user_id).eq("id", int(d.get("id"))).execute()
            return {"status": "ok"}
    except Exception as e:
        current_app.logger.exception("vault saved prompts failed")
        return {"status": "error", "message": "Couldn't reach your saved prompts. Please try again."}, 500
    return {"status": "error", "message": "Missing details."}, 400


@spicy_gen.route("/api/spicy/vault-upload", methods=["POST"])
def spicy_vault_upload():
    """A reference file from the vault, saved privately. Form: user_id, kind, file."""
    err = _vault_auth()
    if err:
        return err
    try:
        user_id = int(request.form.get("user_id"))
    except (TypeError, ValueError):
        return {"ok": False, "error": "Could not generate (code VAULT-400)", "code": "VAULT-400"}, 400
    person, _ = _vault_person(user_id)
    if person is None:
        return {"ok": False, "error": "Could not generate (code VAULT-RETRY)", "code": "VAULT-RETRY"}, 503
    return _save_ref(user_id, (request.form.get("kind") or "").strip().lower(), request.files.get("file"))


@spicy_gen.route("/api/spicy/vault-generate", methods=["POST"])
def spicy_vault_generate():
    """A Photos or Videos creation started from the vault's own pages. Takes the same options as
    the PercfectAI Spicy buttons. Credits are checked and held here; "quote_only" only prices it.

    JSON: {user_id, kind: image_spicy|video_spicy, quote_only?, prompt, image_urls?, aspect_ratio,
           style, seed, expand_prompt, image_size, duration_seconds, resolution, look, sound,
           last_image_url, reference_audio_urls}"""
    from studio_jobs_spicy import SPICY_HANDLERS, SpicyUserError, image_quote, video_quote

    err = _vault_auth()
    if err:
        return err
    d = request.get_json(silent=True) or {}
    kind = str(d.get("kind") or "")
    try:
        user_id = int(d.get("user_id"))
    except (TypeError, ValueError):
        return {"ok": False, "error": "Could not generate (code VAULT-400)", "code": "VAULT-400"}, 400
    if kind not in ("image_spicy", "video_spicy"):
        return {"ok": False, "error": "Could not generate (code VAULT-400)", "code": "VAULT-400"}, 400
    person, balance = _vault_person(user_id)
    if person is None:
        return {"ok": False, "error": "Could not generate (code VAULT-RETRY)", "code": "VAULT-RETRY"}, 503
    if not _has_consent(user_id):
        return {"ok": False, "error": "Could not generate (code CONSENT-403)", "code": "CONSENT-403", "consent_required": True}, 403

    refs = [u for u in (d.get("image_urls") or []) if isinstance(u, str) and u.startswith("https://")][:5]
    if kind == "image_spicy":
        q = image_quote(len(refs), spicy_photo_models.from_request(d) or None)
        q.setdefault("duration", 0)
        if q.get("ok") is False:
            return {"ok": False, "error": q.get("hint") or "That photo model can't run with these photos."}, 400
    else:
        q = video_quote(len(refs), d.get("duration_seconds"), d.get("resolution"),
                        tier_id=d.get("tier_id"))
    if d.get("quote_only"):
        return {"ok": True, "credits": q["credits"], "balance": balance,
                "enough": balance is None or balance >= q["credits"], "notes": q.get("notes", [])}
    if balance is not None and balance < q["credits"]:
        return {"ok": False, "credits": q["credits"], "balance": balance,
                "error": f"This needs {q['credits']:,} credits and you have {balance:,}. Add credits on PercfectAI to continue."}, 402

    payload = {
        "user_id": user_id, "is_admin": False,
        "tier_id": d.get("tier_id"),
        "prompt": str(d.get("prompt") or "")[:4000],
        "image_url": refs[0] if refs else None, "image_urls": refs,
        "duration_seconds": d.get("duration_seconds") or 6,
        "resolution": d.get("resolution") or "", "aspect_ratio": d.get("aspect_ratio") or "",
        "style": d.get("style") or "", "seed": d.get("seed"),
        "expand_prompt": d.get("expand_prompt"), "image_size": d.get("image_size") or "",
        "look": d.get("look") or "", "photo_model": d.get("photo_model"), "sound": d.get("sound"),
        "last_image_url": d.get("last_image_url") or "",
        "reference_audio_urls": d.get("reference_audio_urls") or [],
    }
    try:
        result = SPICY_HANDLERS[kind](user_id, payload)
        return {"ok": True, **result}, 200
    except SpicyUserError as e:
        return {"ok": False, "error": str(e)}, (402 if "credits" in str(e) else 400)
    except Exception:
        log.exception("vault generate failed kind=%s user=%s", kind, user_id)
        return {"ok": False, "error": "Could not generate (code GEN-500)", "code": "GEN-500"}, 500


def _vault_gate(want_type):
    """Shared checks for requests that come from the vault site.

    Returns (ctx, None) when fine, or (None, (json, status)) to send back. ctx holds user_id,
    the library item, the person's balance, and a 6-hour private link to the item's file.
    Nothing is held or charged here."""
    import re

    err = _vault_auth()
    if err:
        return None, err
    d = request.get_json(silent=True) or {}
    sb = getattr(current_app, "supabase", None)
    item_id = str(d.get("item_id") or "").strip().lower()
    try:
        user_id = int(d.get("user_id"))
    except (TypeError, ValueError):
        return None, ({"ok": False, "error": "Could not generate (code VAULT-400)", "code": "VAULT-400"}, 400)
    if not re.fullmatch(r"[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}", item_id):
        return None, ({"ok": False, "error": "Could not generate (code VAULT-400)", "code": "VAULT-400"}, 400)
    if sb is None:
        return None, ({"ok": False, "error": "Could not generate (code VAULT-RETRY)", "code": "VAULT-RETRY"}, 503)
    try:
        item = (sb.table("private_library_items").select("id,user_id,media_type,storage_path")
                .eq("id", item_id).eq("user_id", user_id).limit(1).execute().data or [None])[0]
        person = (sb.table("users").select("credits,picture_credits,video_credits")
                  .eq("id", user_id).limit(1).execute().data or [None])[0]
    except Exception:
        log.exception("vault lookup failed")
        return None, ({"ok": False, "error": "Could not generate (code VAULT-RETRY)", "code": "VAULT-RETRY"}, 503)
    if not item or item.get("media_type") != want_type or not item.get("storage_path") or not person:
        what = "video" if want_type == "video" else "photo"
        return None, ({"ok": False, "error": f"That {what} wasn't found in your library."}, 404)
    if not _has_consent(user_id):
        return None, ({"ok": False, "error": "Could not generate (code CONSENT-403)", "code": "CONSENT-403",
                       "consent_required": True}, 403)
    try:
        balance = int(credit_balance(person))
    except Exception:
        balance = None
    return {"d": d, "user_id": user_id, "item": item, "balance": balance, "sb": sb}, None


def _vault_sign(ctx):
    import os

    try:
        signed = ctx["sb"].storage.from_("private-library-media").create_signed_url(ctx["item"]["storage_path"], 6 * 3600)
        url = (signed.get("signedURL") or signed.get("signedUrl") or "") if isinstance(signed, dict) else ""
    except Exception:
        log.exception("vault sign failed")
        return ""
    if url and not url.startswith("http"):
        base = (os.environ.get("SUPABASE_URL") or "").rstrip("/")
        url = base + (url if url.startswith("/storage") else "/storage/v1" + url)
    return url


def _vault_run(ctx, q, handler_key, payload):
    """Quote, balance check, hold, start. Credits are held only after the balance check passes,
    and the handler gives them straight back if the provider refuses."""
    from studio_jobs_spicy import SPICY_HANDLERS, SpicyUserError

    d, balance, user_id = ctx["d"], ctx["balance"], ctx["user_id"]
    if d.get("quote_only"):
        return {"ok": True, "credits": q["credits"], "duration": q["duration"], "balance": balance,
                "enough": balance is None or balance >= q["credits"], "notes": q.get("notes", [])}, 200
    if balance is not None and balance < q["credits"]:
        return {"ok": False, "credits": q["credits"], "balance": balance,
                "error": f"This needs {q['credits']:,} credits and you have {balance:,}. Buy credits on PercfectAI to continue."}, 402
    url = _vault_sign(ctx)
    if not url:
        return {"ok": False, "error": "Could not generate (code VAULT-RETRY)", "code": "VAULT-RETRY"}, 503
    payload = dict(payload, user_id=user_id, is_admin=False, **{payload.pop("_url_key"): url})
    try:
        result = SPICY_HANDLERS[handler_key](user_id, payload)
        return {"ok": True, **result}, 200
    except SpicyUserError as e:
        return {"ok": False, "error": str(e)}, (402 if "credits" in str(e) else 400)
    except Exception:
        log.exception("vault %s failed user=%s", handler_key, user_id)
        return {"ok": False, "error": "Could not generate (code GEN-500)", "code": "GEN-500"}, 500


@spicy_gen.route("/api/spicy/vault-extend", methods=["POST"])
def spicy_vault_extend():
    """Extend a creation from inside the vault.

    The vault site can't take credits. Its backend sends this one request, signed with the shared
    secret (env VAULT_SHARED_SECRET, header X-Vault-Secret), naming the person and the library
    item. PercfectAI does everything that involves money, in this order: check the item is the
    person's own video, price it, check their balance, hold the credits, then start the creation.
    If anything fails the credits are not taken (or are given straight back).
    With "quote_only": true it only returns the price and the person's balance.

    JSON: {user_id, item_id (uuid), duration_seconds, resolution, prompt?, seed?, look?, sound?,
           quote_only?}"""
    from studio_jobs_spicy import video_quote

    ctx, err = _vault_gate("video")
    if err:
        return err
    d = ctx["d"]
    q = video_quote(0, d.get("duration_seconds"), d.get("resolution"), extend=True)
    return _vault_run(ctx, q, "extend_spicy", {
        "_url_key": "video_url", "prompt": d.get("prompt") or "",
        "duration_seconds": d.get("duration_seconds") or 6, "resolution": d.get("resolution") or "",
        "seed": d.get("seed"), "look": d.get("look") or "", "sound": d.get("sound"),
    })


@spicy_gen.route("/api/spicy/vault-make-video", methods=["POST"])
def spicy_vault_make_video():
    """Turn a library photo into a video from inside the vault. Same rules as vault-extend:
    secret, ownership, price, balance, hold, then start; "quote_only" just prices it.

    JSON: {user_id, item_id (uuid), prompt, duration_seconds, resolution, aspect_ratio?, seed?,
           look?, sound?, quote_only?}"""
    from studio_jobs_spicy import video_quote

    ctx, err = _vault_gate("image")
    if err:
        return err
    d = ctx["d"]
    q = video_quote(1, d.get("duration_seconds"), d.get("resolution"), tier_id=d.get("tier_id"))
    return _vault_run(ctx, q, "video_spicy", {
        "_url_key": "image_url", "prompt": d.get("prompt") or "",
        "tier_id": d.get("tier_id"),
        "duration_seconds": d.get("duration_seconds") or 6, "resolution": d.get("resolution") or "",
        "aspect_ratio": d.get("aspect_ratio") or "", "seed": d.get("seed"),
        "look": d.get("look") or "", "sound": d.get("sound"),
    })


@spicy_gen.route("/percfectstudios/generate-spicy", methods=["POST"])
@login_required
def generate_spicy():
    from studio_task_handlers import dispatch
    from studio_jobs_spicy import SpicyUserError

    d = _req_data()
    kind = (d.get("kind") or "").strip()
    if kind not in ("image_spicy", "video_spicy", "extend_spicy"):
        return {"ok": False, "error": "Invalid spicy kind"}, 400

    user = current_user
    user_id = getattr(user, "id", None)
    if not user_id:
        return {"ok": False, "error": "Log in required"}, 401

    if not getattr(user, "is_admin", False) and not _has_consent(user_id):
        return {"ok": False, "error": "Please accept the Spicy terms first.", "consent_required": True}, 403

    payload = {
        "user_id": user_id,
        "prompt": d.get("prompt") or "",
        "image_url": d.get("image_url"),
        "image_urls": d.get("image_urls") or [],
        "video_url": d.get("video_url"),
        "duration_seconds": d.get("duration_seconds") or 6,
        "resolution": d.get("resolution") or "",
        "aspect_ratio": d.get("aspect_ratio") or "",
        "style": d.get("style") or "",
        "seed": d.get("seed"),
        "expand_prompt": d.get("expand_prompt"),
        "image_size": d.get("image_size") or "",
        "look": d.get("look") or "",
        "sound": d.get("sound"),
        "last_image_url": d.get("last_image_url") or "",
        "reference_audio_urls": d.get("reference_audio_urls") or [],
        "tier_id": d.get("tier_id"),
        "photo_model": d.get("photo_model"),
        "is_admin": bool(getattr(user, "is_admin", False)),
    }

    try:
        result = dispatch(kind, user_id, payload)
        return {"ok": True, **result}, 200
    except SpicyUserError as e:
        code = 402 if "credits" in str(e) else 400
        # Not enough credits for the price on the button: send the person to the buy-credits page.
        if code == 402:
            return {"ok": False, "error": str(e), "redirect": "/buy-credits"}, 402
        return {"ok": False, "error": str(e)}, code
    except Exception as e:
        log.exception("spicy generate failed kind=%s user=%s: %s", kind, user_id, e)
        return {"ok": False, "error": "Generation couldn't start. You were not charged. Please try again."}, 500


@spicy_gen.route("/api/price", methods=["GET"])
def price_all():
    """Every generate button's price for the current settings, from the same
    functions the charge uses. Query: img_refs, img_url_refs, vid_refs,
    vid_url_refs, duration, ext_duration, resolution."""
    import spicy_photo_models
    import spicy_video_models
    from credit_wallet import extend_video_cost, photo_generate_cost, video_cost
    from studio_jobs_spicy import image_quote, video_quote

    def _int(name, default=0):
        try:
            return max(0, int(request.args.get(name) or default))
        except ValueError:
            return default

    res = (request.args.get("resolution") or "480p").strip().lower()
    dur = _int("duration", 6) or 6
    ext = _int("ext_duration", 6) or 6
    vid_url_refs = _int("vid_url_refs")
    _tier = (request.args.get("tier_id") or request.args.get("model_tier") or "").strip() or None
    spicy_vid = video_quote(max(1, vid_url_refs), dur, res, tier_id=_tier)
    spicy_ext = video_quote(0, ext, res, extend=True)
    img_url_refs = _int("img_url_refs")
    photo_model = (request.args.get("photo_model") or "").strip().lower() or None
    img_q = image_quote(img_url_refs, photo_model)
    img_notes = list(img_q.get("notes") or [])
    if img_url_refs == 1 and not img_notes:
        img_notes.append("With one reference, the picture keeps your image's shape.")
    if img_q.get("ok") is False and img_q.get("hint"):
        img_notes.append(img_q["hint"])
    return {
        "video_spicy_notes": spicy_vid["notes"],
        "extend_spicy_notes": spicy_ext["notes"],
        "image_spicy_notes": img_notes,
        "ok": True,
        "image": photo_generate_cost(_int("img_refs")),
        "image_spicy": img_q["credits"],
        "photo_models": spicy_photo_models.catalog(img_url_refs),
        "video_models": spicy_video_models.catalog(vid_url_refs, dur, res),
        "photo_model": spicy_photo_models.get(photo_model)["id"] if spicy_photo_models.get(photo_model) else "sd45",
        "video": video_cost(dur, num_reference_images=_int("vid_refs")),
        "video_spicy": spicy_vid["credits"],
        "extend": extend_video_cost(ext),
        "extend_spicy": spicy_ext["credits"],
        "resolution": res if res in ("480p", "720p", "1080p") else "480p",
    }


@spicy_gen.route("/api/spicy/quote", methods=["GET"])
def spicy_quote():
    """Credit price for the spicy buttons, so labels always match what is charged."""
    from studio_jobs_spicy import image_quote, video_quote

    kind = request.args.get("kind") or "image"
    try:
        refs = max(0, int(request.args.get("refs") or 0))
    except ValueError:
        refs = 0
    if kind == "image":
        q = image_quote(refs, (request.args.get("photo_model") or "").strip().lower() or None)
    else:
        q = video_quote(refs, request.args.get("duration") or 6, request.args.get("resolution"),
                        extend=(kind == "extend"), tier_id=request.args.get("tier_id"))
    return {"ok": True, "credits": q["credits"], "duration": q.get("duration")}


@spicy_gen.route("/api/spicy/task-status/<task_id>", methods=["GET"])
@login_required
def spicy_task_status(task_id):
    """Poll spicy task status for the signed-in person."""
    user_id = getattr(current_user, "id", None)
    if not user_id:
        return {"ok": False, "error": "Log in required"}, 401
    return _task_status_for(user_id, task_id)


@spicy_gen.route("/api/spicy/vault-task-status", methods=["POST"])
def spicy_vault_task_status():
    """Same status, for the vault's pages. JSON: {user_id, task_id}"""
    err = _vault_auth()
    if err:
        return err
    d = request.get_json(silent=True) or {}
    try:
        user_id = int(d.get("user_id"))
    except (TypeError, ValueError):
        return {"ok": False, "error": "Could not generate (code VAULT-400)", "code": "VAULT-400"}, 400
    return _task_status_for(user_id, str(d.get("task_id") or "")[:80], with_url=True)


@spicy_gen.route("/api/spicy/vault-consent", methods=["POST"])
def spicy_vault_consent():
    """The Spicy terms, for the vault's pages. JSON: {user_id, accept?}. Without accept it only
    reports whether the terms were accepted; with accept it records that they were."""
    err = _vault_auth()
    if err:
        return err
    d = request.get_json(silent=True) or {}
    try:
        user_id = int(d.get("user_id"))
    except (TypeError, ValueError):
        return {"ok": False, "error": "Could not generate (code VAULT-400)", "code": "VAULT-400"}, 400
    person, _ = _vault_person(user_id)
    if person is None:
        return {"ok": False, "error": "Could not generate (code VAULT-RETRY)", "code": "VAULT-RETRY"}, 503
    if not d.get("accept"):
        return {"ok": True, "accepted": _has_consent(user_id), "version": CONSENT_VERSION}
    sb = getattr(current_app, "supabase", None)
    try:
        sb.table("spicy_consents").upsert({
            "user_id": user_id, "version": CONSENT_VERSION, "ip": "vault",
            "user_agent": "vault",
        }, on_conflict="user_id,version").execute()
    except Exception as e:
        log.warning("vault consent save failed: %s", e)
        return {"ok": False, "error": "Couldn't save that. Please try again."}, 500
    return {"ok": True, "accepted": True}


def _task_status_for(user_id, task_id, with_url=False):
    """Checks the vault table first (the callback may have landed), then asks SpicyAPI."""
    label = None
    sb = getattr(current_app, "supabase", None)
    if sb:
        try:
            from studio_jobs_spicy import settle_user_tasks
            settle_user_tasks(user_id)
        except Exception as e:
            log.debug("settle failed: %s", e)
        try:
            row = (
                sb.table("spicy_tasks")
                .select("status,error_message,key_label,storage_path")
                .eq("task_id", task_id)
                .eq("user_id", user_id)
                .limit(1)
                .execute()
            )
            if row.data:
                r = row.data[0]
                label = r.get("key_label")
                vault_status = r.get("status", "")
                if vault_status == "ready":
                    out = {"ok": True, "status": "done", "message": "Ready in your vault"}
                    # Vault pages only (with_url): a short-lived private link so the vault's Characters page can
                    # show the shot and use it as the next reference. Never returned on percfectai.com.
                    if with_url and r.get("storage_path"):
                        try:
                            signed = sb.storage.from_("private-library-media").create_signed_url(r["storage_path"], 3600)
                            u = (signed.get("signedURL") or signed.get("signedUrl") or "") if isinstance(signed, dict) else ""
                            if u and not u.startswith("http"):
                                from app_shared import SUPABASE_URL
                                u = (SUPABASE_URL or "").rstrip("/") + (u if u.startswith("/storage") else "/storage/v1" + u)
                            if u.startswith("https://"):
                                out["url"] = u
                        except Exception as e:
                            log.debug("vault sign failed: %s", e)
                    return out
                if vault_status == "failed":
                    return {"ok": True, "status": "failed", "error": "Generation failed. Your credits were refunded."}
        except Exception as e:
            log.debug("vault check failed: %s", e)

    # No result yet. Ask SpicyAPI with the SAME key that created the task
    # (other keys get "not found"); fall back to any key only for older tasks.
    import spicy_keys

    key = None
    try:
        key = spicy_keys.key_for_label(label) or spicy_keys.use_key()
    except Exception:
        pass
    if key:
        try:
            import requests as _req
            r = _req.get(
                f"https://api.spicyapi.ai/api/v1/jobs/getTask/{task_id}",
                headers={"Authorization": f"Bearer {key}"},
                timeout=10,
            )
            if r.ok:
                d = r.json()
                td = d.get("data") or d
                state = (td.get("state") or td.get("status") or "").lower()
                progress = td.get("progress")
                msg = td.get("message") or td.get("msg") or ""
                if state in ("succeeded", "completed"):
                    return {"ok": True, "status": "done", "message": "Callback processing…"}
                if state in ("failed", "error", "cancelled"):
                    return {"ok": True, "status": "failed", "error": "Generation failed. Your credits were refunded."}
                # Still running
                result = {"ok": True, "status": state or "processing"}
                if progress is not None:
                    result["progress"] = progress
                return result
        except Exception as e:
            log.debug("SpicyAPI task check failed: %s", e)

    # No info yet — still pending
    return {"ok": True, "status": "pending", "message": "Waiting in queue…"}


@spicy_gen.route("/admin/spicy-keys", methods=["GET"])
@login_required
def admin_spicy_keys():
    """Admin check: which Spicy keys this server loaded (labels and last 4 characters only)."""
    if not getattr(current_user, "is_admin", False):
        return {"error": "Not found."}, 404
    import os

    import spicy_callback
    import spicy_keys
    import studio_task_handlers

    secret_fn = getattr(spicy_callback, "_webhook_secret", None)
    secret_set = bool(secret_fn()) if secret_fn else bool((os.environ.get("SPICY_WEBHOOK_SECRET") or "").strip())
    keys = spicy_keys.describe()
    return {
        "keys_loaded": len(keys),
        "keys": keys,
        "webhook_secret_set": secret_set,
        "direct_callback": bool((os.environ.get("SPICY_CALLBACK_BASE") or "").strip()),
        "handlers": sorted(k for k in studio_task_handlers.TASK_HANDLERS if k.endswith("_spicy")),
    }


# Spicy Characters (vault): /api/spicy/vault-character/<step>
import spicy_character_engine as _sce  # noqa: E402
_sce.register(spicy_gen)
