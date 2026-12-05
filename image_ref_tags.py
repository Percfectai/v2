"""Photos ref-emoji -> xAI <IMAGE_N> tags. Restored from app.py (removed in 39f2dd9)."""


def _normalize_image_ref_tags(text: str) -> str:
    """Map user-facing ref emojis → xAI <IMAGE_N> (server-side only).

    Photos UI drops two emojis when you click a filled ref:
      📸1️⃣ → <IMAGE_1>   📸2️⃣ → <IMAGE_2>   📸3️⃣ → <IMAGE_3>
    Also accepts reverse order 1️⃣📸, plain 📸1, and legacy tags.
    """
    if not text:
        return text
    import re as _re

    out = text

    def _to_img(n):
        try:
            n = int(n)
        except (TypeError, ValueError):
            n = 1
        n = max(1, min(7, n))
        return f"<IMAGE_{n}>"

    # Already engine tags: leave as-is (normalize IMAGE1 → IMAGE_1)
    out = _re.sub(
        r"<\s*IMAGE\s*_?\s*(\d+)\s*>",
        lambda m: _to_img(m.group(1)),
        out,
        flags=_re.IGNORECASE,
    )

    # Camera FIRST then keycap digit — Photos click-to-ref: 📸1️⃣ 📸2️⃣ 📸3️⃣
    cam = r"[\U0001F4F7\U0001F4F8\U0001F5BC\U0001F4F9]\uFE0F?"
    keycap = r"([1-9])\uFE0F?\u20E3\uFE0F?"
    out = _re.sub(
        cam + r"[\u200D\uFE0F\s]*" + keycap,
        lambda m: _to_img(m.group(1)),
        out,
    )
    # Keycap digit FIRST then camera — 1️⃣📸  2️⃣📷  3️⃣🖼️
    out = _re.sub(
        keycap + r"[\u200D\uFE0F\s]*" + cam,
        lambda m: _to_img(m.group(1)),
        out,
    )
    # Camera + plain digit: 📸1 📸2 📸3
    out = _re.sub(
        cam + r"\s*([1-9])(?!\d)",
        lambda m: _to_img(m.group(1)),
        out,
    )
    # Plain digit + camera: 1📸 2📷
    out = _re.sub(
        r"(?<!\d)([1-9])\s*" + cam,
        lambda m: _to_img(m.group(1)),
        out,
    )
    # Bare cameras left → sequential (only if no digit paired)
    seq = [0]

    def _bare(_m):
        seq[0] += 1
        return _to_img(min(7, seq[0]))

    out = _re.sub(cam, _bare, out)
    # Legacy @Image 1 / Image_1
    out = _re.sub(
        r"@?\s*[Ii]mage[\s_]*(\d+)",
        lambda m: _to_img(m.group(1)),
        out,
    )
    return out


def _user_credits(row) -> int:
    return credit_balance(row)


def _grant_credits(user_id, amount: int) -> None:
    res = supabase.table("users").select("picture_credits,video_credits").eq("id", user_id).single().execute()
    row = res.data or {"picture_credits": 0, "video_credits": 0}
    supabase.table("users").update(add_credits_update(row, amount)).eq("id", user_id).execute()
