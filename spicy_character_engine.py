"""Spicy Characters engine — runs the normal Character steps (studio_task_handlers) unchanged, Spicy.

Every Character feature (first shot, Percfect Precision, refine, restyle, edit, split/set version,
pack, finalize, 360 spin, roster, delete, download) generates through a handful of app functions.
Inside `spicy_mode(...)` those are swapped:

  • a.generate_image_xai  → the person's chosen Spicy photo model (same path as Spicy Pictures)
  • a.generate_video_xai  → the person's chosen Spicy video tier (same path as Spicy Videos)
  • a._apply_spend        → no-op: each Spicy generation is charged at the Spicy price when it starts
                            (held, refunded on failure) — so nothing is charged twice
  • a._persist_image/_persist_video/_persist_image_bytes → keep the private vault link as-is
                            (the callback already saved it in the private bucket); never public storage
  • supabase table "characters" → "spicy_characters"; "generations" (the public library) → ignored

Normal vs Spicy boundary (owner rule): nothing here writes to public tables or buckets, and these
routes are only reachable from the vault backend (X-Vault-Secret).
"""
from __future__ import annotations

import contextlib
import contextvars
import logging
import time

log = logging.getLogger(__name__)

_CTX: contextvars.ContextVar = contextvars.ContextVar("spicy_character_ctx", default=None)
BUCKET = "private-library-media"
POLL_SECONDS = 600


def active():
    return _CTX.get()


@contextlib.contextmanager
def spicy_mode(user_id: int, photo_model: str | None = None, video_tier: str | None = None,
               duration: int = 6, resolution: str = "480p", is_admin: bool = False):
    tok = _CTX.set({"user_id": int(user_id), "photo_model": photo_model or None, "video_tier": video_tier or None,
                    "duration": int(duration or 6), "resolution": resolution or "480p", "is_admin": bool(is_admin)})
    try:
        yield
    finally:
        _CTX.reset(tok)


# ── one Spicy generation, waited for ──────────────────────────────────────────
def _sign(sb, path: str) -> str:
    from app_shared import SUPABASE_URL
    signed = sb.storage.from_(BUCKET).create_signed_url(path, 6 * 3600)
    u = (signed.get("signedURL") or signed.get("signedUrl") or "") if isinstance(signed, dict) else ""
    if u and not u.startswith("http"):
        u = (SUPABASE_URL or "").rstrip("/") + (u if u.startswith("/storage") else "/storage/v1" + u)
    return u


def _run(kind: str, payload: dict) -> str:
    """Start one Spicy task through the normal Spicy dispatcher (prices, holds, refunds, vault save)
    and wait for the callback to land it in the private bucket. Returns a short-lived signed link."""
    from flask import current_app
    from studio_task_handlers import dispatch
    from studio_jobs_spicy import SpicyUserError, settle_user_tasks

    ctx = active() or {}
    user_id = ctx["user_id"]
    payload = dict(payload, user_id=user_id, is_admin=ctx.get("is_admin", False))
    result = dispatch(kind, user_id, payload)          # raises SpicyUserError on no credits / bad input
    task_id = result["task_id"]
    sb = current_app.supabase
    deadline = time.time() + POLL_SECONDS
    while time.time() < deadline:
        time.sleep(4)
        try:
            settle_user_tasks(user_id)
        except Exception:
            pass
        row = (sb.table("spicy_tasks").select("status,storage_path,error_message")
               .eq("task_id", task_id).limit(1).execute().data or [None])[0]
        if not row:
            continue
        if row.get("status") == "ready" and row.get("storage_path"):
            return _sign(sb, row["storage_path"])
        if row.get("status") == "failed":
            raise SpicyUserError("That Spicy generation failed. Your credits were refunded.")
    raise SpicyUserError("Still working — it will appear in your Library.")


NUDE = " Adult (18+). Fully nude."


def _nude(prompt: str) -> str:
    """Owner rule: Spicy Characters use the exact same premade character prompts, plus "fully nude"."""
    p = (prompt or "").rstrip()
    return p if "fully nude" in p.lower() else p + NUDE


def spicy_image(prompt, image_url=None, n=1, aspect_ratio=None, image_urls=None, **_kw):
    refs = [u for u in (image_urls or ([image_url] if image_url else [])) if isinstance(u, str) and u.startswith("https://")][:5]
    ctx = active() or {}
    url = _run("image_spicy", {"prompt": _nude(prompt), "image_urls": refs, "aspect_ratio": aspect_ratio or "",
                               "photo_model": ctx.get("photo_model")})
    return {"data": [{"url": url}], "provider": "spicy"}


def spicy_video(prompt, image_url=None, duration=None, api_key=None, reference_images=None,
                resolution=None, aspect_ratio="", **_kw):
    ctx = active() or {}
    refs = [u for u in ([image_url] if image_url else []) + list(reference_images or [])
            if isinstance(u, str) and u.startswith("https://")][:4]
    url = _run("video_spicy", {"prompt": _nude(prompt), "image_urls": refs,
                               "duration_seconds": int(duration or ctx.get("duration") or 6),
                               "resolution": resolution or ctx.get("resolution") or "480p",
                               "aspect_ratio": aspect_ratio or "", "tier_id": ctx.get("video_tier")})
    return {"video": {"url": url}, "url": url, "provider": "spicy"}


# ── proxies handed to the Character handlers ──────────────────────────────────
class _NoopQuery:
    data = []
    def __getattr__(self, _):
        return lambda *a, **k: self
    def execute(self):
        return self


class _SB:
    def __init__(self, sb):
        self._sb = sb
    def table(self, name):
        if name == "characters":
            return self._sb.table("spicy_characters")
        if name == "generations":          # the public library — Spicy never goes there
            return _NoopQuery()
        return self._sb.table(name)
    def __getattr__(self, k):
        return getattr(self._sb, k)


class SpicyApp:
    """Wraps the Flask app object the handlers use (`a = _app()`)."""
    def __init__(self, a):
        self._a = a
        self.supabase = _SB(a.supabase)
    def __getattr__(self, k):
        return getattr(self._a, k)
    generate_image_xai = staticmethod(spicy_image)
    generate_video_xai = staticmethod(spicy_video)
    @staticmethod
    def _apply_spend(*_a, **_k):
        return True
    @staticmethod
    def _persist_image(src_url, *a, **k):
        return src_url
    @staticmethod
    def _persist_video(src_url, *a, **k):
        return src_url
    def _persist_image_bytes(self, data, ext="jpg", content_type="image/jpeg", **_k):
        from flask import current_app
        import uuid
        ctx = active() or {}
        path = f"{ctx.get('user_id')}/characters/{uuid.uuid4().hex}.{ext}"
        current_app.supabase.storage.from_(BUCKET).upload(path, data, {"content-type": content_type})
        return _sign(current_app.supabase, path)
    def _public_image_url_for_xai(self, u, *a, **k):
        return u


# ── vault entry point: /api/spicy/vault-character/<step> ──────────────────────
# The vault's copy of the Character page sends each Character call here (through its backend,
# signed with X-Vault-Secret + the person's user_id). We act as that user for this one request and
# run the normal Character route, with Spicy settings attached.
STEPS = {
    "generate-one", "precision-seed", "pack", "finalize", "refine", "restyle", "split-version",
    "generate-spin", "edit", "characters", "delete", "set-version",
}


def register(bp):
    from flask import g, request, current_app, jsonify

    @bp.route("/api/spicy/vault-character/<path:step>", methods=["POST"])
    def vault_character(step):
        from spicy_generate_route import _vault_auth
        err = _vault_auth()
        if err:
            return err
        src = request.form if request.form else (request.get_json(silent=True) or {})
        try:
            user_id = int(src.get("user_id") or request.args.get("user_id"))
        except (TypeError, ValueError):
            return {"ok": False, "error": "Missing user."}, 400
        loader = current_app.login_manager._user_callback
        user = loader(str(user_id)) if loader else None
        if not user:
            return {"ok": False, "error": "Log in required"}, 401
        g._login_user = user
        g.spicy_char = {
            "photo_model": (src.get("photo_model") or "")[:20] or None,
            "video_tier": (src.get("tier_id") or src.get("video_tier") or "")[:20] or None,
            "duration": int(src.get("duration_seconds") or 6),
            "resolution": (src.get("resolution") or "480p")[:8],
        }
        if step.startswith("generation-job/"):
            view = current_app.view_functions.get("studios_hub.studio_generation_job")
            return view(step.split("/", 1)[1]) if view else ({"error": "Not found"}, 404)
        if step.startswith("download/"):
            view = current_app.view_functions.get("studios_hub.character_download")
            return view(int(step.split("/", 1)[1])) if view else ({"error": "Not found"}, 404)
        if step not in STEPS:
            return {"ok": False, "error": "Not available."}, 404
        adapter = current_app.url_map.bind("")
        try:
            endpoint, args = adapter.match("/studios/percfectcharacter/" + step,
                                           method="GET" if step == "characters" else "POST")
        except Exception:
            return {"ok": False, "error": "Not available."}, 404
        return current_app.view_functions[endpoint](**args)
