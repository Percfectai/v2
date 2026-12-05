"""Explicit, import-safe access to objects that still live in app.py.

Blueprint modules are imported while app.py is still loading, so they cannot do
``from app import supabase`` at import time (circular import). Import from here
instead: every name below resolves to the live object in app.py when it is USED
(at request time), never at import time. This replaces relying on
app._bind_shared_app_globals() to inject bare names.

When a helper moves out of app.py into its own module, import it from that
module directly and drop its forwarder here.
"""
import os
import sys
from pathlib import Path

from werkzeug.local import LocalProxy


def _app_module():
    mod = sys.modules.get("app")
    if mod is None or not hasattr(mod, "app"):
        main = sys.modules.get("__main__")
        if main is not None and hasattr(main, "supabase"):
            return main
        import app as mod  # noqa: F811 (only reached outside the normal gunicorn app:app boot)
    return mod


def app_attr(name):
    """Look up a top-level name in app.py at call time."""
    return getattr(_app_module(), name)


# ── Live objects created in app.py ───────────────────────────────────────────
app = LocalProxy(lambda: _app_module().app)
supabase = LocalProxy(lambda: _app_module().supabase)
studio_jobs = LocalProxy(lambda: _app_module().studio_jobs)

# ── Settings (same expressions as app.py) ────────────────────────────────────
SUPABASE_URL = os.getenv("SUPABASE_URL")
_SHOP_FALLBACK = str(Path(__file__).resolve().parent / "static" / "data" / "premade_shop.json")
XAI_BASE_URL = "https://api.x.ai/v1"
_GOOGLE_MAPS_API_KEY = os.getenv("GOOGLE_MAPS_API_KEY", "").strip()
GOOGLE_MAPS_IFRAME_KEY = (
    os.getenv("GOOGLE_MAPS_IFRAME_DEMO_KEY", "").strip()
    or os.getenv("GOOGLE_MAPS_IFRAME_KEY", "").strip()
    or _GOOGLE_MAPS_API_KEY
)
GOOGLE_MAPS_SNAP_KEY = (
    os.getenv("GOOGLE_MAPS_SNAP_DEMO_KEY", "").strip()
    or os.getenv("GOOGLE_MAPS_SNAP_KEY", "").strip()
)
FAL_KEY = os.getenv("FAL_KEY")
FAL_MODEL = "fal-ai/flux/schnell"
STRIPE_WEBHOOK_SECRET = os.getenv("STRIPE_WEBHOOK_SECRET", "")


# ── Helper functions defined in app.py (forwarded at call time) ───────────────
def _forward(name):
    def _call(*args, **kwargs):
        return getattr(_app_module(), name)(*args, **kwargs)
    _call.__name__ = name
    _call.__qualname__ = name
    _call.__doc__ = f"Calls app.{name} (defined in app.py)."
    return _call


User = _forward("User")
reset_daily_if_needed = _forward("reset_daily_if_needed")
_user_tickets = _forward("_user_tickets")
_spend_tickets = _forward("_spend_tickets")
_grant_tickets = _forward("_grant_tickets")
_file_to_data_uri = _forward("_file_to_data_uri")
_get_form_image_url = _forward("_get_form_image_url")
_get_form_reference_slots = _forward("_get_form_reference_slots")
_get_form_reference_images = _forward("_get_form_reference_images")
_align_photo_prompt_and_refs = _forward("_align_photo_prompt_and_refs")
_rehost_ref_slots = _forward("_rehost_ref_slots")
_public_image_url_for_xai = _forward("_public_image_url_for_xai")
_persist_data_uri = _forward("_persist_data_uri")
_persist_video = _forward("_persist_video")
_persist_video_bytes = _forward("_persist_video_bytes")
_ensure_mp4_bytes = _forward("_ensure_mp4_bytes")
_ffmpeg_trim_mp4 = _forward("_ffmpeg_trim_mp4")
_ffmpeg_concat_mp4 = _forward("_ffmpeg_concat_mp4")
_ffmpeg_still_jpg = _forward("_ffmpeg_still_jpg")
_twitter_handle = _forward("_twitter_handle")
_layout_page_html = _forward("_layout_page_html")
_site_base_url = _forward("_site_base_url")
