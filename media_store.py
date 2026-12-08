"""Small shared media helper: upload image bytes to the public previews bucket.
Lives in its own module so studios_hub does not depend on any blueprint module."""
import uuid

from app_shared import SUPABASE_URL, supabase


def _persist_image_bytes(data: bytes, *, ext: str = "png", content_type: str = "image/png") -> str:
    """Upload raw image bytes to public previews bucket; return absolute URL."""
    path = f"cards/{uuid.uuid4().hex}.{ext}"
    supabase.storage.from_("previews").upload(
        path, data,
        file_options={"content-type": content_type, "upsert": "true"},
    )
    return f"{SUPABASE_URL}/storage/v1/object/public/previews/{path}"
