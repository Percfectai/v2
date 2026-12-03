"""Card shop — premium art, free starters, paid unlocks, trading cards."""
from flask import Blueprint, request, jsonify, redirect, url_for, flash, render_template, current_app, session, Response, send_file, abort
from flask_login import login_required, current_user
import os
import re
import datetime
import json
import base64
import requests
bp = Blueprint("card_shop", __name__)

def init_app(app):
    if bp.name not in getattr(app, "blueprints", {}):
        app.register_blueprint(bp)

# ── Official Card Shop (premium Nick art · free starters · paid unlocks) ──

_CARD_CATALOG_PATHS = (
    os.path.join(os.path.dirname(__file__), "static", "assets", "cards", "catalog", "official_catalog.json"),
    os.path.join(os.path.dirname(__file__), "HANDOFFS", "cards_official_catalog.json"),
)


def _load_official_card_catalog() -> dict:
    for path in _CARD_CATALOG_PATHS:
        try:
            if os.path.isfile(path):
                with open(path, "r", encoding="utf-8") as f:
                    data = json.load(f)
                if isinstance(data, dict) and data.get("characters"):
                    return data
        except Exception:
            continue
    return {"version": 0, "characters": [], "chrome": {}}


def _premium_card_art_url(card_id: str) -> str:
    """Shop face: full draft card first, then premium cutout, then mockups.

    Prefer drafts/{id}_draft.png — those are composited on theme (looks like a real card).
    Never spam-gen official shop faces.
    """
    cid = (card_id or "").strip().lower().replace(" ", "_")
    if not cid:
        return ""
    # 1) Full composited draft (name + scene + stats) — what shop should show
    for draft_name in (f"{cid}_draft.png", f"{cid}.png"):
        draft = os.path.join(app.root_path, "static", "assets", "cards", "drafts", draft_name)
        if os.path.isfile(draft):
            return f"/static/assets/cards/drafts/{draft_name}"
    # 2) Premium drop-in
    base = os.path.join(app.root_path, "static", "assets", "cards", "premium")
    for ext in (".png", ".jpg", ".jpeg", ".webp"):
        path = os.path.join(base, cid + ext)
        if os.path.isfile(path):
            return f"/static/assets/cards/premium/{cid}{ext}"
    # 3) Mockups (Snow White full card, etc.)
    mock = os.path.join(app.root_path, "static", "assets", "cards", "mockups")
    if os.path.isdir(mock):
        try:
            for name in sorted(os.listdir(mock)):
                low = name.lower()
                if low.startswith(cid + "_") or low.startswith(cid + ".") or low == cid + ".png":
                    if low.endswith((".png", ".jpg", ".jpeg", ".webp")):
                        return f"/static/assets/cards/mockups/{name}"
        except OSError:
            pass
    return ""


def _card_shop_listings() -> list:
    """Public shop — EMPTY until Nick sets shop_visible on a card he stamped.

    Old agent drafts / catalog junk never show. No base-only auto-list either
    (Maleficent base exists but Nick said nothing stamped by him is ready).
    """
    cat = _load_official_card_catalog()
    out = []
    for c in cat.get("characters") or []:
        if not isinstance(c, dict) or not c.get("id"):
            continue
        # Hard gate: Nick must explicitly enable the card for shop
        if c.get("shop_visible") is not True:
            continue
        not_for_sale = bool(c.get("not_for_sale") or c.get("obtain") in (
            "packs_or_tournaments", "packs", "tournaments", "exclusive",
        ))
        price = int(c.get("price_credits") if c.get("price_credits") is not None else 250)
        if not_for_sale:
            price = 0
        num = int(c.get("number") or 1)
        theme_key = (c.get("theme_key") or "princess").strip()
        theme_scene = c.get("theme_scene") or f"/static/assets/cards/themes/{theme_key}/scene.jpg"
        image_url = (c.get("image_url") or "").strip()
        if not image_url:
            image_url = _premium_card_art_url(str(c["id"]))
        if not image_url:
            continue
        obtain_label = (c.get("obtain_label") or "").strip() or (
            "Not for sale — packs or tournaments only" if not_for_sale else ""
        )
        out.append({
            "id": str(c["id"]),
            "name": c.get("name") or "Card",
            "number": num,
            "number_label": f"{num:02d}",
            "edition": int(c.get("edition") or 500),
            "gender": c.get("gender") or "female",
            "stats": c.get("stats") or {},
            "price_credits": price,
            "free": (price <= 0 and not not_for_sale),
            "not_for_sale": not_for_sale,
            "obtain": c.get("obtain") or ("packs_or_tournaments" if not_for_sale else "shop"),
            "obtain_label": obtain_label,
            "theme_key": theme_key,
            "theme_scene": theme_scene,
            "image_url": image_url,
            "premium_art": bool(image_url),
            "blurb": c.get("blurb") or (c.get("theme") or "Official Percfect card")[:90],
            "character_desc": c.get("character_desc") or "",
        })
    out.sort(key=lambda x: (
        0 if x.get("free") else 1,
        0 if x.get("not_for_sale") else 1,
        x["number"],
    ))
    return out


def _user_card_deck(user_id) -> list:
    try:
        res = (
            supabase.table("users")
            .select("card_deck")
            .eq("id", user_id)
            .limit(1)
            .execute()
        )
        row = (res.data or [None])[0] or {}
        raw = row.get("card_deck")
        if raw is None:
            return []
        if isinstance(raw, list):
            return [str(x) for x in raw]
        if isinstance(raw, str) and raw.strip():
            try:
                data = json.loads(raw)
                if isinstance(data, list):
                    return [str(x) for x in data]
            except Exception:
                return [x.strip() for x in raw.split(",") if x.strip()]
    except Exception:
        pass
    return []


def _save_user_card_deck(user_id, deck: list) -> bool:
    deck = [str(x) for x in deck]
    try:
        supabase.table("users").update({"card_deck": deck}).eq("id", user_id).execute()
        return True
    except Exception:
        try:
            supabase.table("users").update({"card_deck": json.dumps(deck)}).eq("id", user_id).execute()
            return True
        except Exception:
            try:
                current_app.logger.warning(
                    "card_deck save failed — add column: alter table users add column if not exists card_deck jsonb default '[]'"
                )
            except Exception:
                pass
    return False


@bp.route("/proto/cards-page")
@bp.route("/prototype/cards-page")
def card_shop_proto_page():
    """Nick banner prototype — does NOT replace live Card Shop until approved."""
    return render_template("card_shop_proto.html")


@bp.route("/proto/home")
@bp.route("/prototype/home")
@bp.route("/proto/")
def proto_home_page():
    """Alias → live home."""
    return redirect("/")


@bp.route("/proto/build")
@bp.route("/prototype/build")
def proto_build_page():
    """Alias → live Build hub."""
    return redirect("/build")


@bp.route("/proto/create")
@bp.route("/prototype/create")
def proto_create_page():
    """Alias → live Create hub."""
    return redirect("/create")


@bp.route("/studios/card-shop")
@bp.route("/studios/cards-shop")
@bp.route("/shop/cards")
def card_shop_page():
    """Public Card Shop — free starters + paid official cards for advertising / sales."""
    user_data = None
    bal = 0
    owned = []
    is_admin = False
    if current_user.is_authenticated:
        reset_daily_if_needed(current_user.id)
        try:
            res = supabase.table("users").select(
                "picture_credits,video_credits,is_admin"
            ).eq("id", current_user.id).single().execute()
            user_data = res.data
            bal = _user_credits(user_data)
            is_admin = bool((user_data or {}).get("is_admin") or current_user.is_admin)
        except Exception:
            user_data = None
            is_admin = bool(getattr(current_user, "is_admin", False))
        owned = _user_card_deck(current_user.id)
    listings = _card_shop_listings()
    return render_template(
        "card_shop.html",
        user=user_data,
        balance=bal,
        logged_in=bool(current_user.is_authenticated),
        listings=listings,
        owned_ids=owned,
        is_admin=is_admin,
    )


@bp.route("/api/card-shop/admin/restamp", methods=["POST"])
@login_required
def card_shop_admin_restamp():
    """Admin only: type name + card # + 4 stats → stamp on Nick base art.

    That's it — no art regen. Base must exist at bases/{id}_base.webp.
    """
    if not (getattr(current_user, "is_admin", False) or current_user.is_admin):
        return jsonify({"error": "Admin only."}), 403
    body = request.get_json(silent=True) or {}
    card_id = str(body.get("card_id") or "").strip().lower()
    name = str(body.get("name") or "").strip()
    raw_stats = body.get("stats") or {}
    if not card_id and name:
        import re
        card_id = re.sub(r"[^a-z0-9]+", "_", name.lower()).strip("_")
    if not card_id:
        return jsonify({"error": "card_id or name required"}), 400
    try:
        number = int(body.get("number") if body.get("number") is not None else 1)
    except (TypeError, ValueError):
        return jsonify({"error": "Card number must be an integer."}), 400
    if not isinstance(raw_stats, dict) or not raw_stats:
        return jsonify({"error": "Pass stats, e.g. Attack/Defence/Speed/Swag."}), 400
    try:
        stats = {str(k): int(v) for k, v in raw_stats.items()}
    except (TypeError, ValueError):
        return jsonify({"error": "Stats must be integers 0–50."}), 400
    gender = str(body.get("gender") or "").strip()
    theme_key = str(body.get("theme_key") or "").strip()
    try:
        from card_stamp import restamp_card

        ok, msg = restamp_card(
            card_id,
            stats,
            name=name,
            number=number,
            gender=gender,
            theme_key=theme_key,
        )
    except Exception as e:
        current_app.logger.exception("restamp failed")
        return jsonify({"error": str(e)}), 500
    if not ok:
        return jsonify({"error": msg}), 404
    return jsonify({
        "ok": True,
        "card_id": card_id,
        "name": (name or card_id).upper(),
        "number": number,
        "stats": {k: max(0, min(50, int(v))) for k, v in stats.items()},
        "image_url": msg,
        "message": f"Stamped {name or card_id} · N{number:02d} — tweak any field anytime.",
    })


@bp.route("/api/card-shop")
def card_shop_api():
    listings = _card_shop_listings()
    owned = _user_card_deck(current_user.id) if current_user.is_authenticated else []
    return jsonify({"listings": listings, "owned": owned, "count": len(listings)})


@bp.route("/api/card-shop/claim", methods=["POST"])
@login_required
def card_shop_claim():
    """Claim free official card or buy with credits (premium Nick art catalog)."""
    reset_daily_if_needed(current_user.id)
    body = request.get_json(silent=True) or {}
    card_id = str(body.get("card_id") or request.form.get("card_id") or "").strip()
    if not card_id:
        return jsonify({"error": "Pick a card."}), 400

    listings = {str(x["id"]): x for x in _card_shop_listings()}
    item = listings.get(card_id)
    if not item:
        return jsonify({"error": "That card is not in the shop."}), 404

    deck = _user_card_deck(current_user.id)
    if card_id in deck:
        return jsonify({
            "ok": True,
            "already": True,
            "owned": deck,
            "message": f"You already own {item['name']}.",
        })

    if item.get("not_for_sale"):
        return jsonify({
            "error": item.get("obtain_label")
            or "Not for sale — only available in card packs or tournaments.",
            "not_for_sale": True,
            "obtain": item.get("obtain") or "packs_or_tournaments",
        }), 403

    price = int(item.get("price_credits") or 0)
    bal = 0
    try:
        res = supabase.table("users").select(
            "picture_credits,video_credits"
        ).eq("id", current_user.id).single().execute()
        user_data = res.data or {}
        bal = _user_credits(user_data)
    except Exception:
        user_data = {}
        bal = 0

    is_admin = bool(current_user.is_admin)
    if price > 0 and not is_admin:
        if bal < price:
            return jsonify({
                "error": f"{item['name']} needs {price} credits — you have {bal}.",
                "needed": price,
                "balance": bal,
            }), 402
        if not _apply_spend(current_user.id, user_data, price, {}):
            return jsonify({"error": "Could not charge credits."}), 402
        bal = max(0, bal - price)
    elif is_admin:
        bal = _user_credits(user_data)

    deck.append(card_id)
    saved = _save_user_card_deck(current_user.id, deck)
    msg = (
        f"Free card unlocked: {item['name']}"
        if price <= 0
        else f"Purchased {item['name']} · −{price} credits"
    )
    if is_admin and price > 0:
        msg = f"Admin claimed {item['name']} (no charge)"
    if not saved:
        msg += " · ownership may not persist until card_deck column exists"

    return jsonify({
        "ok": True,
        "card_id": card_id,
        "name": item["name"],
        "price": 0 if is_admin else price,
        "balance": bal,
        "owned": deck,
        "persisted": saved,
        "message": msg,
    })


def _compose_trading_card_image(
    src_url: str,
    *,
    name: str,
    rarity: str = "rare",
    frame: str = "legend",
    stats: dict = None,
    gender: str = "",
    tagline: str = "",
    serial_num: int = None,
    edition: int = 1000,
    char_id=None,
    stats_on_front: bool = False,
) -> bytes:
    """Rasterize static card PNG: theme background + border + name + stats.

    Layouts (theme['layout']):
      legend  — cracked mat, gold window, name plate top, stats bottom-left (Ned ref)
      loading — thick black frame, big name top-left, brick bars bottom-right (Robin ref)
      default — gold rings, centered name banner, stats corner
    """
    from PIL import ImageDraw, ImageFont

    if (src_url or "").startswith("data:"):
        header, b64 = src_url.split(",", 1)
        raw = base64.b64decode(b64)
    else:
        r = requests.get(src_url, timeout=40)
        r.raise_for_status()
        raw = r.content

    char = Image.open(BytesIO(raw)).convert("RGBA")
    W, H = 750, 1050
    rarity = (rarity or "rare").lower()
    theme = _card_theme(frame or "princess")
    layout = (theme.get("layout") or "vintage").lower()
    bg1 = _hex_rgba(theme.get("bg1") or "#0a0a0c")
    bg2 = _hex_rgba(theme.get("bg2") or "#050508")
    outer = _hex_rgba(theme.get("outer") or "#ffc107")
    mid = _hex_rgba(theme.get("mid") or "#1a1a1a")
    inner = _hex_rgba(theme.get("inner") or "#ffffff", 220)
    name_col = _hex_rgba(theme.get("name_color") or "#ffc107")
    accent = _hex_rgba(theme.get("accent") or theme.get("outer") or "#ffc107")
    stat_border = _hex_rgba(theme.get("stat_border") or "#ffc107", 220)

    _res = getattr(Image, "Resampling", Image)
    _lanczos = getattr(_res, "LANCZOS", Image.LANCZOS)

    # --- LAYER 1: scene background (real theme art) ---
    card = Image.new("RGBA", (W, H), bg2)
    scene_path = theme.get("scene") or ""
    if scene_path.startswith("/static/"):
        scene_path = os.path.join(app.root_path, scene_path.lstrip("/"))
    if scene_path and os.path.isfile(scene_path):
        try:
            scene = Image.open(scene_path).convert("RGBA")
            sw, sh = scene.size
            sc = max(W / float(sw), H / float(sh))
            scene = scene.resize((max(1, int(sw * sc)), max(1, int(sh * sc))), _lanczos)
            sx = (scene.size[0] - W) // 2
            sy = (scene.size[1] - H) // 2
            card.paste(scene.crop((sx, sy, sx + W, sy + H)), (0, 0))
        except Exception:
            pass
    draw = ImageDraw.Draw(card)

    # Portrait window
    if layout == "legend":
        inset_l, inset_t, inset_r, inset_b = 55, 100, 55, 55
    elif layout == "loading":
        inset_l, inset_t, inset_r, inset_b = 22, 22, 22, 22
    else:
        inset_l = inset_t = inset_r = inset_b = 28

    # LAYER 2: character on scene (contain, bottom-weighted — scene shows around her)
    # Full white-key so princess 360 / white-card spins don't paint a white wall over the theme.
    art_x, art_y = inset_l, inset_t
    art_w, art_h = W - inset_l - inset_r, H - inset_t - inset_b
    try:
        char = _key_out_white(char, thresh=42)
    except Exception:
        pass
    # Soft mop for leftover near-white (gradients / compression) not corner-connected
    try:
        px = char.load()
        cw0, ch0 = char.size
        for yy in range(ch0):
            for xx in range(cw0):
                r, g, b, a = px[xx, yy]
                if a < 8:
                    continue
                lum = (r + g + b) / 3.0
                spread = max(r, g, b) - min(r, g, b)
                if lum > 245 and spread < 18:
                    px[xx, yy] = (r, g, b, 0)
                elif lum > 228 and spread < 16:
                    px[xx, yy] = (r, g, b, max(0, int(a * (245 - lum) / 28)))
    except Exception:
        pass
    cw, ch = char.size
    scale = min(art_w / float(cw), art_h / float(ch)) * 0.98
    nw, nh = max(1, int(cw * scale)), max(1, int(ch * scale))
    char = char.resize((nw, nh), _lanczos)
    ox = art_x + (art_w - nw) // 2
    oy = art_y + art_h - nh  # stand on bottom of art window
    card.paste(char, (ox, oy), char)

    draw = ImageDraw.Draw(card)
    name_txt = (name or "UNKNOWN").strip().upper()[:28]
    tag = (tagline or theme.get("label") or "").strip().upper()[:18]
    if serial_num is None:
        serial_num, edition = character_card_serial(char_id or name_txt, name_txt, edition)
    else:
        edition = max(1, int(edition or 1000))
        serial_num = max(1, min(edition, int(serial_num)))
    serial_txt = _format_card_serial(serial_num, edition)

    font_name = font_sm = font_stat = None
    for path in (
        "/usr/share/fonts/truetype/dejavu/DejaVuSans-Bold.ttf",
        "/System/Library/Fonts/Supplemental/Arial Bold.ttf",
        "/System/Library/Fonts/Helvetica.ttc",
        "/Library/Fonts/Arial Bold.ttf",
    ):
        try:
            font_name = ImageFont.truetype(path, 48 if layout == "legend" else 52)
            font_sm = ImageFont.truetype(path, 18)
            font_stat = ImageFont.truetype(path, 22)
            break
        except Exception:
            pass
    if font_name is None:
        font_name = ImageFont.load_default()
        font_sm = font_stat = font_name

    stats = stats or {}
    if not stats:
        stats = character_card_stats(char_id or 0, name_txt, gender)
    lines = list(stats.items())[:4]

    def _paste_logo(xy, size=56, *, path=None, circle=False):
        """Paste Percfect mark. Default crown; corner stamp can use logo-cut."""
        try:
            logo_path = os.path.join(app.root_path, path or TRADING_CARD_LOGO_PATH)
            if not os.path.isfile(logo_path):
                logo_path = os.path.join(app.root_path, TRADING_CARD_LOGO_PATH)
            if os.path.isfile(logo_path):
                logo = Image.open(logo_path).convert("RGBA").resize((size, size), _lanczos)
                if circle:
                    # Round badge for bottom-right corner stamp
                    mask = Image.new("L", (size, size), 0)
                    ImageDraw.Draw(mask).ellipse([0, 0, size - 1, size - 1], fill=255)
                    out = Image.new("RGBA", (size, size), (0, 0, 0, 0))
                    out.paste(logo, (0, 0))
                    out.putalpha(mask)
                    # gold ring
                    ring = ImageDraw.Draw(out)
                    ring.ellipse([1, 1, size - 2, size - 2], outline=(255, 193, 7, 255), width=3)
                    card.paste(out, xy, out)
                else:
                    card.paste(logo, xy, logo)
                return True
        except Exception:
            pass
        return False

    def _draw_serial(corner="tr"):
        # Official numbered card mark
        sb = draw.textbbox((0, 0), serial_txt, font=font_sm)
        sw, sh = sb[2] - sb[0], sb[3] - sb[1]
        pad = 8
        if corner == "tr":
            x1, y1 = W - sw - pad * 2 - 18, 18
        else:
            x1, y1 = 18, H - sh - pad * 2 - 18
        draw.rounded_rectangle(
            [x1, y1, x1 + sw + pad * 2, y1 + sh + pad * 2],
            radius=6, fill=(0, 0, 0, 210), outline=outer, width=2,
        )
        draw.text((x1 + pad, y1 + pad), serial_txt, fill=accent, font=font_sm)

    # --- BORDER ---
    if layout == "legend":
        # Gold double window around art
        for t, col in ((0, outer), (6, mid), (10, inner)):
            draw.rectangle(
                [art_x - 12 + t, art_y - 12 + t, art_x + art_w + 11 - t, art_y + art_h + 11 - t],
                outline=col,
            )
        # Top name plate
        plate_y = 28
        plate_h = 56
        draw.rounded_rectangle(
            [100, plate_y, W - 40, plate_y + plate_h],
            radius=6, fill=(10, 10, 12, 255), outline=outer, width=4,
        )
        # Circular badge (Percfect logo)
        bx, by, br = 70, plate_y + plate_h // 2, 34
        draw.ellipse([bx - br, by - br, bx + br, by + br], fill=outer, outline=mid, width=3)
        draw.ellipse([bx - br + 8, by - br + 8, bx + br - 8, by + br - 8], outline=accent, width=2)
        if not _paste_logo((bx - 20, by - 20), 40):
            draw.text((bx - 10, by - 14), "P", fill=(10, 10, 12, 255), font=font_stat)
        else:
            draw = ImageDraw.Draw(card)

        bbox = draw.textbbox((0, 0), name_txt, font=font_name)
        tw = bbox[2] - bbox[0]
        draw.text((100 + (W - 140 - tw) // 2, plate_y + 8), name_txt, fill=name_col, font=font_name)
        _draw_serial("tr")

        # Corner stamp bottom-right (room for Nick's new logo asset later)
        _paste_logo(
            (W - 78, H - 78), 64,
            path=TRADING_CARD_LOGO_PATH,
            circle=True,
        )
        draw = ImageDraw.Draw(card)

        if stats_on_front:
            # Stats bottom-left
            box_w, line_h = 150, 28
            box_h = 12 + line_h * max(1, len(lines))
            sx, sy = 22, H - box_h - 22
            draw.rectangle([sx, sy, sx + box_w, sy + box_h], fill=(0, 0, 0, 230), outline=outer, width=2)
            yy = sy + 6
            for k, v in lines:
                lab = str(k)[:8].upper()
                short = {
                    "ATTACK": "ATK", "DEFENCE": "DEF", "DEFENSE": "DEF",
                    "SPEED": "SPD", "SWAG": "SWG", "SEDUCTION": "SED",
                    "BEAUTY": "BTY", "POWER": "ATK", "STYLE": "SWG",
                }.get(lab, lab[:6])
                val = int(v) if isinstance(v, (int, float)) or str(v).isdigit() else v
                draw.text((sx + 10, yy), f"{short}", fill=(200, 200, 200, 255), font=font_sm)
                draw.text((sx + box_w - 48, yy - 2), str(val), fill=accent, font=font_stat)
                yy += line_h

        if tag:
            tb = draw.textbbox((0, 0), tag, font=font_stat)
            tw, th = tb[2] - tb[0], tb[3] - tb[1]
            tx = art_x + art_w - tw - 16
            ty = art_y + art_h - th - 18
            draw.rectangle([tx - 8, ty - 4, tx + tw + 8, ty + th + 6], fill=(0, 0, 0, 200))
            draw.text((tx, ty), tag, fill=accent, font=font_stat)

    elif layout in ("loading", "vintage", "tcg"):
        # Thick black outer border
        for t in range(0, 16):
            draw.rectangle([t, t, W - 1 - t, H - 1 - t], outline=outer)
        draw.rectangle([18, 18, W - 19, H - 19], outline=inner)
        # Big name top-left
        try:
            font_big = ImageFont.truetype(
                "/usr/share/fonts/truetype/dejavu/DejaVuSans-Bold.ttf", 64
            )
        except Exception:
            try:
                font_big = ImageFont.truetype(
                    "/System/Library/Fonts/Supplemental/Arial Bold.ttf", 64
                )
            except Exception:
                font_big = font_name
        # Name top-left with outline
        for ox, oy in ((-2, 0), (2, 0), (0, -2), (0, 2), (2, 2)):
            draw.text((28 + ox, 24 + oy), name_txt, fill=(0, 0, 0, 255), font=font_big)
        draw.text((28, 24), name_txt, fill=name_col if name_col[0] > 40 else (245, 240, 230, 255), font=font_big)
        # Name top-left already drawn; logo bottom-right; serial top-right
        _paste_logo(
            (W - 78, H - 78), 64,
            path=TRADING_CARD_LOGO_PATH,
            circle=True,
        )
        draw = ImageDraw.Draw(card)
        _draw_serial("tr")
        # Series / tagline under name
        sub = tag or (theme.get("series") or theme.get("label") or "PERCFECT")
        draw.text((32, 90), str(sub).upper()[:28], fill=accent, font=font_sm)

        if stats_on_front or layout == "tcg":
            # Compact 4-stat block bottom-left (not full-width plate over art)
            box_w, line_h = 168, 30
            box_h = 14 + line_h * max(1, len(lines))
            sx, sy = 22, H - box_h - 22
            draw.rounded_rectangle(
                [sx, sy, sx + box_w, sy + box_h],
                radius=8, fill=(0, 0, 0, 230), outline=outer, width=2,
            )
            yy = sy + 8
            for k, v in lines:
                val = int(v) if isinstance(v, (int, float)) or str(v).isdigit() else 70
                lab = str(k)[:8].upper()
                short = {
                    "ATTACK": "ATK", "DEFENCE": "DEF", "DEFENSE": "DEF",
                    "SPEED": "SPD", "SWAG": "SWG", "SEDUCTION": "SED", "BEAUTY": "BTY",
                }.get(lab, lab[:4])
                draw.text((sx + 10, yy), short, fill=(200, 200, 200, 255), font=font_sm)
                draw.text((sx + box_w - 48, yy - 2), str(val), fill=accent, font=font_stat)
                yy += line_h

    else:
        # Default: name top-left · logo bottom-right · stats bottom-left · serial top-right
        for t in range(0, 12):
            draw.rectangle([t, t, W - 1 - t, H - 1 - t], outline=outer)
        draw.rectangle([14, 14, W - 15, H - 15], outline=mid)
        draw.rectangle([20, 20, W - 21, H - 21], outline=inner)
        # Name plate top-left
        draw.rounded_rectangle(
            [18, 18, min(W - 120, 18 + 420), 100],
            radius=10, fill=(0, 0, 0, 210), outline=outer, width=2,
        )
        draw.text((28, 28), name_txt[:22], fill=name_col, font=font_name)
        # Never print "Rare" on the face — series/theme only
        sub = str(theme.get("label") or "Percfect")[:32]
        draw.text((28, 72), sub, fill=(200, 200, 210, 220), font=font_sm)
        _paste_logo(
            (W - 78, H - 78), 64,
            path=TRADING_CARD_LOGO_PATH,
            circle=True,
        )
        draw = ImageDraw.Draw(card)
        _draw_serial("tr")
        if stats_on_front:
            box_w, line_h = 168, 30
            box_h = 14 + line_h * max(1, len(lines))
            sx, sy = 22, H - box_h - 22
            draw.rounded_rectangle(
                [sx, sy, sx + box_w, sy + box_h],
                radius=10, fill=(0, 0, 0, 210), outline=stat_border, width=2,
            )
            yy = sy + 8
            for k, v in lines:
                draw.text((sx + 12, yy), str(k)[:10].upper(), fill=(160, 155, 150, 255), font=font_sm)
                val = str(int(v)) if isinstance(v, (int, float)) or str(v).isdigit() else str(v)[:4]
                draw.text((sx + box_w - 44, yy - 2), val, fill=name_col, font=font_stat)
                yy += line_h

    out = BytesIO()
    card.convert("RGB").save(out, format="PNG", optimize=True)
    return out.getvalue()


def _persist_image_bytes(data: bytes, *, ext: str = "png", content_type: str = "image/png") -> str:
    """Upload raw image bytes to public previews bucket; return absolute URL."""
    path = f"cards/{uuid.uuid4().hex}.{ext}"
    supabase.storage.from_("previews").upload(
        path, data,
        file_options={"content-type": content_type, "upsert": "true"},
    )
    return f"{SUPABASE_URL}/storage/v1/object/public/previews/{path}"


@bp.route("/studios/trading-cards/export-static", methods=["POST"])
@login_required
def trading_cards_export_static():
    """Save a static trading card image · CARD_STATIC_CREDITS (2).

    New Card Studio posts {card, face}. Legacy GTA path still accepts character_id.
    """
    body = request.get_json(silent=True) or {}
    if isinstance(body.get("card"), dict):
        import card_studio

        return card_studio.export_plate_http()
    reset_daily_if_needed(current_user.id)
    res = supabase.table("users").select(
        "picture_credits,video_credits,images_today"
    ).eq("id", current_user.id).single().execute()
    user_data = res.data or {}
    is_admin = bool(current_user.is_admin)
    cost = CARD_STATIC_CREDITS
    bal = _user_credits(user_data)
    if not is_admin and bal < cost:
        return jsonify({
            "error": f"Static card needs {cost} credits — you have {bal}.",
            "needed": cost,
            "balance": bal,
        }), 402

    body = request.get_json(silent=True) or {}
    char_id = body.get("character_id") or request.form.get("character_id")
    name = (body.get("name") or request.form.get("name") or "").strip()
    rarity = (body.get("rarity") or request.form.get("rarity") or "rare").strip().lower()
    frame = (body.get("frame") or request.form.get("frame") or "legend").strip().lower()
    tagline = (body.get("tagline") or request.form.get("tagline") or "").strip()[:40]
    stats = body.get("stats") if isinstance(body.get("stats"), dict) else {}
    if not stats:
        raw = request.form.get("stats") or ""
        if raw:
            try:
                stats = json.loads(raw)
            except Exception:
                stats = {}

    if not char_id:
        return jsonify({"error": "Pick a character first."}), 400
    try:
        cid = int(char_id)
    except (TypeError, ValueError):
        cid = char_id

    cres = (
        supabase.table("characters")
        .select("*")
        .eq("id", cid)
        .eq("user_id", current_user.id)
        .limit(1)
        .execute()
    )
    char = (cres.data or [None])[0]
    if not char:
        return jsonify({"error": "Character not found on your roster."}), 404
    try:
        ser = _serialize_character(char)
    except Exception:
        ser = char
    src = (
        ser.get("primary_image_url")
        or (ser.get("images") or [None])[0]
        or char.get("primary_image_url")
        or ""
    )
    if not src:
        return jsonify({"error": "Character needs a portrait first."}), 400
    if not name:
        name = (ser.get("name") or char.get("name") or "Unknown").strip()
    gender = (ser.get("gender") or char.get("gender") or "").strip()
    if not stats:
        stats = character_card_stats(cid, name, gender)

    edition = 1000
    serial_num = None
    try:
        edition = int(body.get("edition") or request.form.get("edition") or 1000)
    except (TypeError, ValueError):
        edition = 1000
    try:
        if body.get("serial_num") or request.form.get("serial_num"):
            serial_num = int(body.get("serial_num") or request.form.get("serial_num"))
    except (TypeError, ValueError):
        serial_num = None
    if serial_num is None:
        serial_num, edition = character_card_serial(cid, name, edition)
    stats_on_front = str(body.get("stats_on_front") or request.form.get("stats_on_front") or "").lower() in (
        "1", "true", "yes", "front",
    )

    try:
        png = _compose_trading_card_image(
            src, name=name, rarity=rarity, frame=frame, stats=stats, gender=gender,
            tagline=tagline, serial_num=serial_num, edition=edition, char_id=cid,
            stats_on_front=stats_on_front,
        )
        url = _persist_image_bytes(png, ext="png", content_type="image/png")
    except Exception as e:
        current_app.logger.exception("card static compose failed")
        return jsonify({"error": f"Could not build card: {e}"}), 500

    if not is_admin:
        if not _apply_spend(
            current_user.id, user_data, cost,
            {"images_today": int(user_data.get("images_today") or 0) + 1},
        ):
            return jsonify({"error": "Could not charge credits."}), 402

    try:
        supabase.table("generations").insert({
            "user_id": current_user.id,
            "type": "image",
            "prompt": f"[card_static] {name} · {rarity} · {frame}",
            "output_url": url,
            "created_at": datetime.datetime.utcnow().isoformat(),
        }).execute()
    except Exception:
        pass

    new_bal = bal if is_admin else max(0, bal - cost)
    return jsonify({
        "ok": True,
        "url": url,
        "mode": "static",
        "charged": 0 if is_admin else cost,
        "balance": new_bal,
        "name": name,
        "rarity": rarity,
        "frame": frame,
        "stats": stats,
        "serial_num": serial_num,
        "edition": edition,
        "serial": _format_card_serial(serial_num, edition),
        "message": f"Static card saved · {_format_card_serial(serial_num, edition)} · {0 if is_admin else cost} credits",
    })


@bp.route("/studios/trading-cards/export-spin", methods=["POST"])
@login_required
def trading_cards_export_spin():
    """Save spinning card (character 360) · CARD_SPIN_CREDITS (5)."""
    reset_daily_if_needed(current_user.id)
    res = supabase.table("users").select(
        "picture_credits,video_credits,videos_today"
    ).eq("id", current_user.id).single().execute()
    user_data = res.data or {}
    is_admin = bool(current_user.is_admin)
    cost = CARD_SPIN_CREDITS
    bal = _user_credits(user_data)
    if not is_admin and bal < cost:
        return jsonify({
            "error": f"Spinning card needs {cost} credits — you have {bal}.",
            "needed": cost,
            "balance": bal,
        }), 402

    body = request.get_json(silent=True) or {}
    char_id = body.get("character_id") or request.form.get("character_id")
    name = (body.get("name") or request.form.get("name") or "").strip()
    rarity = (body.get("rarity") or request.form.get("rarity") or "rare").strip().lower()
    frame = (body.get("frame") or request.form.get("frame") or "hero").strip().lower()
    stats = body.get("stats") if isinstance(body.get("stats"), dict) else {}

    if not char_id:
        return jsonify({"error": "Pick a character first."}), 400
    try:
        cid = int(char_id)
    except (TypeError, ValueError):
        cid = char_id

    cres = (
        supabase.table("characters")
        .select("*")
        .eq("id", cid)
        .eq("user_id", current_user.id)
        .limit(1)
        .execute()
    )
    char = (cres.data or [None])[0]
    if not char:
        return jsonify({"error": "Character not found on your roster."}), 404
    try:
        ser = _serialize_character(char)
    except Exception:
        ser = char
    spin = (ser.get("spin_video_url") or char.get("spin_video_url") or "").strip()
    if not spin:
        return jsonify({
            "error": "This character has no 360° yet. Finish the spin on Characters first.",
        }), 400
    if not name:
        name = (ser.get("name") or char.get("name") or "Unknown").strip()
    gender = (ser.get("gender") or char.get("gender") or "").strip()
    if not stats:
        stats = character_card_stats(cid, name, gender)

    # Re-persist spin so the card delivery URL is durable
    try:
        spin_url = _persist_video(spin) if not (
            SUPABASE_URL and spin.startswith(f"{SUPABASE_URL}/storage/")
        ) else spin
    except Exception:
        spin_url = spin

    if not is_admin:
        if not _apply_spend(
            current_user.id, user_data, cost,
            {"videos_today": int(user_data.get("videos_today") or 0) + 1},
        ):
            return jsonify({"error": "Could not charge credits."}), 402

    try:
        supabase.table("generations").insert({
            "user_id": current_user.id,
            "type": "video",
            "prompt": f"[card_spin] {name} · {rarity} · {frame} · stats={stats}",
            "output_url": spin_url,
            "created_at": datetime.datetime.utcnow().isoformat(),
        }).execute()
    except Exception:
        pass

    # Also ship a static poster frame for share thumbnails
    poster_url = None
    try:
        src = (
            ser.get("primary_image_url")
            or (ser.get("images") or [None])[0]
            or char.get("primary_image_url")
            or ""
        )
        if src:
            sn, ed = character_card_serial(cid, name, 1000)
            png = _compose_trading_card_image(
                src, name=name, rarity=rarity, frame=frame, stats=stats, gender=gender,
                serial_num=sn, edition=ed, char_id=cid, stats_on_front=False,
            )
            poster_url = _persist_image_bytes(png, ext="png", content_type="image/png")
    except Exception:
        pass

    sn, ed = character_card_serial(cid, name, 1000)
    new_bal = bal if is_admin else max(0, bal - cost)
    return jsonify({
        "ok": True,
        "url": spin_url,
        "poster_url": poster_url,
        "mode": "spin",
        "charged": 0 if is_admin else cost,
        "balance": new_bal,
        "name": name,
        "rarity": rarity,
        "frame": frame,
        "stats": stats,
        "serial_num": sn,
        "edition": ed,
        "serial": _format_card_serial(sn, ed),
        "message": f"Spinning card saved · {_format_card_serial(sn, ed)} · {0 if is_admin else cost} credits",
    })


@bp.route("/studios/battle-cards")
def battle_cards_page():
    """Battle Cards — fight with tickets. Human vs Human (2 cards) or vs AI."""
    user_data = None
    bal = 0
    tickets = 0
    if current_user.is_authenticated:
        reset_daily_if_needed(current_user.id)
        try:
            res = supabase.table("users").select(
                "picture_credits,video_credits,tickets,tickets_daily_at"
            ).eq("id", current_user.id).single().execute()
            user_data = res.data
            bal = _user_credits(user_data)
            tickets = _user_tickets(user_data)
        except Exception:
            try:
                res = supabase.table("users").select(
                    "picture_credits,video_credits"
                ).eq("id", current_user.id).single().execute()
                user_data = res.data
                bal = _user_credits(user_data)
            except Exception:
                user_data = None
    backgrounds = [{"key": k, "label": ARENA_BG_BY_KEY[k]["label"]} for k in BATTLE_ARENAS]
    return render_template(
        "battle_cards.html",
        user=user_data,
        balance=bal,
        tickets=tickets,
        backgrounds=backgrounds,
        video_rate=VIDEO_CREDITS_PER_SECOND,
        logged_in=bool(current_user.is_authenticated),
        ticket_cost={6: battle_ticket_cost(6), 10: battle_ticket_cost(10), 15: battle_ticket_cost(15)},
        ticket_win={6: battle_ticket_win(6), 10: battle_ticket_win(10), 15: battle_ticket_win(15)},
        credits_per_ticket=CREDITS_PER_TICKET,
        daily_free_tickets=DAILY_FREE_TICKETS,
    )


@bp.route("/studios/battle-cards/buy-tickets", methods=["POST"])
@login_required
def battle_cards_buy_tickets():
    """Spend credits → tickets. Default 5 credits per ticket."""
    reset_daily_if_needed(current_user.id)
    body = request.get_json(silent=True) or {}
    try:
        n = int(body.get("amount") or request.form.get("amount") or 1)
    except (TypeError, ValueError):
        n = 1
    n = max(1, min(100, n))
    rate = int(CREDITS_PER_TICKET)
    cost = n * rate
    res = supabase.table("users").select(
        "picture_credits,video_credits,tickets"
    ).eq("id", current_user.id).single().execute()
    user_data = res.data or {}
    if not current_user.is_admin and _user_credits(user_data) < cost:
        return jsonify({
            "error": f"Need {cost} credits for {n} ticket(s) ({rate} cr each) — you have {_user_credits(user_data)}.",
            "needed": cost,
            "balance": _user_credits(user_data),
        }), 402
    if not current_user.is_admin:
        if not _apply_spend(current_user.id, user_data, cost):
            return jsonify({"error": "Could not charge credits."}), 402
    new_tix = _grant_tickets(current_user.id, n, "bought")
    return jsonify({
        "ok": True,
        "bought": n,
        "credits_spent": 0 if current_user.is_admin else cost,
        "tickets": new_tix,
        "credits": max(0, _user_credits(user_data) - (0 if current_user.is_admin else cost)),
        "message": f"+{n} ticket(s) · {cost} credits",
    })


def _battle_ai_opponent(exclude_id=None) -> dict:
    """Pick an AI opponent: prefer shop listing, else stock fighter with theme art."""
    # Try character shop catalog
    try:
        catalog = _shop_catalog()
        listings = char_shop.active_listings(catalog) if catalog else []
        import random
        random.shuffle(listings)
        for item in listings:
            img = (
                item.get("primary_image_url")
                or (item.get("images") or [None])[0]
                or item.get("preview_primary_url")
            )
            if not img:
                continue
            name = (item.get("name") or "AI Challenger").strip()
            gender = (item.get("gender") or "").strip()
            cid = f"ai-shop-{item.get('id') or name}"
            return {
                "id": cid,
                "name": name + " (AI)",
                "gender": gender,
                "primary_image_url": img,
                "images": [img],
                "is_ai": True,
                "stats": character_card_stats(cid, name, gender),
            }
    except Exception:
        pass
    # Fallback stock AI using theme scene as stand-in art
    import random
    roster = [
        ("Iron Shade", "male", "/static/assets/cards/themes/dc/scene.jpg"),
        ("Crimson Bolt", "male", "/static/assets/cards/themes/marvel/scene.jpg"),
        ("Night Venom", "female", "/static/assets/cards/themes/villain/scene.jpg"),
        ("Crown Frost", "female", "/static/assets/cards/themes/princess/scene.jpg"),
        ("Pixel Knight", "male", "/static/assets/cards/themes/nintendo/scene.jpg"),
        ("Winter Blade", "male", "/static/assets/cards/themes/got/scene.jpg"),
    ]
    name, gender, img = random.choice(roster)
    cid = f"ai-stock-{name.replace(' ', '-').lower()}"
    return {
        "id": cid,
        "name": name + " (AI)",
        "gender": gender,
        "primary_image_url": img,
        "images": [img],
        "is_ai": True,
        "stats": character_card_stats(cid, name, gender),
    }


def _battle_winner_from_stats(stats_a: dict, stats_b: dict, name_a: str, name_b: str) -> dict:
    """Pick winner by total stats (tie → slight edge to higher Attack)."""
    def tot(s):
        return sum(int(v) for v in (s or {}).values() if str(v).isdigit() or isinstance(v, (int, float)))
    ta, tb = tot(stats_a), tot(stats_b)
    if ta > tb:
        return {"side": 0, "name": name_a, "total": ta}
    if tb > ta:
        return {"side": 1, "name": name_b, "total": tb}
    aa = int((stats_a or {}).get("Attack") or 0)
    ab = int((stats_b or {}).get("Attack") or 0)
    if aa >= ab:
        return {"side": 0, "name": name_a, "total": ta, "tiebreak": "attack"}
    return {"side": 1, "name": name_b, "total": tb, "tiebreak": "attack"}


def _battle_resolve(a: dict, b: dict, finisher: str = "", rolls=None) -> dict:
    """Dice + skills (handoff sept 18, Part 2). a/b: {name, level, stats{}, skills[4]{name, text}}.

    Each side rolls one die. 1-4: that level's skill, or the highest unlocked one below it.
    5: no skill. 6: pick any unlocked skill (the one that helps most). Level 4 + a 6: the
    finisher, an automatic win. Effects: L1 weakest stat +50 (never wins on its own), L2 the
    opponent's strongest stat -> 0, L3 all stats +50, L4 automatic win vs a lower level; vs
    another level 4 it plays the strongest stat (+50) instead.
    """
    import random

    def apply(sa, sb):
        A, B = dict(a["stats"]), dict(b["stats"])
        auto = [False, False]
        for side, (me, skill, opp_level) in enumerate(((A, sa, b["level"]), (B, sb, a["level"]))):
            if not me:
                continue
            if skill == 1:
                me[min(me, key=me.get)] += 50
            elif skill == 3:
                for k in me:
                    me[k] += 50
            elif skill == 4:
                if opp_level < 4:
                    auto[side] = True
                else:
                    me[max(me, key=me.get)] += 50
        # Shutdowns land after the boosts, on the other side's strongest stat.
        if sa == 2 and B:
            B[max(B, key=B.get)] = 0
        if sb == 2 and A:
            A[max(A, key=A.get)] = 0
        return A, B, auto

    def decide(sa, sb, fin):
        A, B, auto = apply(sa, sb)
        auto = [auto[0] or fin[0], auto[1] or fin[1]]
        if auto[0] != auto[1]:
            return (0 if auto[0] else 1), A, B
        ta, tb = sum(A.values()), sum(B.values())
        if ta != tb:
            return (0 if ta > tb else 1), A, B
        aa, ab = A.get("Attack", 0), B.get("Attack", 0)
        if aa != ab:
            return (0 if aa > ab else 1), A, B
        return None, A, B

    def best_pick(side, level, other, fin):
        best, best_key = 1, None
        for s in range(1, level + 1):
            w, A, B = decide(*((s, other) if side == 0 else (other, s)), fin)
            margin = sum(A.values()) - sum(B.values())
            key = (w == side, margin if side == 0 else -margin)
            if best_key is None or key > best_key:
                best, best_key = s, key
        return best

    levels = [max(1, min(4, int(a["level"]))), max(1, min(4, int(b["level"])))]
    rolls = [int(r) for r in rolls] if rolls else [random.randint(1, 6), random.randint(1, 6)]
    fin = [rolls[i] == 6 and levels[i] >= 4 for i in (0, 1)]
    skills = [min(r, lv) if r <= 4 else 0 for r, lv in zip(rolls, levels)]
    if rolls[0] == 6 and not fin[0]:
        skills[0] = best_pick(0, levels[0], skills[1] or (levels[1] if rolls[1] == 6 and not fin[1] else 0), fin)
    if rolls[1] == 6 and not fin[1]:
        skills[1] = best_pick(1, levels[1], skills[0], fin)
    side, A, B = decide(skills[0], skills[1], fin)
    if side is None:
        side = random.randint(0, 1)
    winner = a if side == 0 else b

    def beat(f, roll, skill, is_fin, custom):
        if is_fin:
            return f"{f['name']} rolls a 6 at max level and lands the finisher: {custom or f['skills'][3]['text']}"
        if not skill:
            return f"{f['name']} rolls a 5: no special skill this round."
        s = f["skills"][skill - 1]
        return f"{f['name']} rolls {roll} and uses {s['name']}: {s['text']}"

    story = " ".join([
        beat(a, rolls[0], skills[0], fin[0], finisher),
        beat(b, rolls[1], skills[1], fin[1], ""),
        f"{winner['name']} wins.",
    ])
    return {
        "side": side,
        "name": winner["name"],
        "rolls": rolls,
        "skills": skills,
        "finisher": fin,
        "totals": [sum(A.values()), sum(B.values())],
        "stats_after": [A, B],
        "story": story,
        "dice_line": f"🎲 {a['name']} rolled {rolls[0]} · {b['name']} rolled {rolls[1]}",
    }


def _battle_fighter_from_row(c: dict) -> dict:
    """A card on the Battle page: its level, unlocked skills, and the stats its creator set in Card Studio."""
    import battle_agent

    cid = str(c["id"])
    try:
        ser = _serialize_character(c)
    except Exception:
        ser = c
    name = ser.get("name") or c.get("name") or "Fighter"
    gender = ser.get("gender") or c.get("gender") or ""
    prog = character_card_progress(c, gender=gender)
    stats = battle_agent.card_stats(c) or character_card_stats(cid, name, gender)
    try:
        primary = (_primaries_for_ids({cid: c}, [cid], []) or [""])[0]
    except Exception:
        primary = ""
    return {
        "id": cid,
        "name": name,
        "gender": gender,
        "is_ai": False,
        "level": max(1, min(CARD_MAX_LEVEL, int(prog["level"]))),
        "stats": {k: int(v) for k, v in stats.items()},
        "skills": _card_abilities_catalog(gender, c.get("card_abilities")),
        "portrait": primary,
        "card_art_url": c.get("card_art_url") or "",
    }


def _battle_ai_fighter(mine: dict) -> dict:
    """The house AI card: your level, a stat total within about 8% of yours, so it is a fair fight."""
    import random as _random

    import battle_agent

    ai = _battle_ai_opponent(exclude_id=mine["id"])
    base = {k: int(v) for k, v in (ai.get("stats") or {}).items()} or {
        k: int(v) for k, v in character_card_stats(ai["id"], ai["name"], ai.get("gender") or "").items()
    }
    target = int(sum(mine["stats"].values()) * _random.uniform(0.92, 1.08))
    return {
        "id": str(ai["id"]),
        "name": ai["name"],
        "gender": ai.get("gender") or "",
        "is_ai": True,
        "level": mine["level"],
        "stats": battle_agent.scale_stats(base, target),
        "skills": _card_abilities_catalog(ai.get("gender") or ""),
        "portrait": ai.get("primary_image_url") or "",
        "card_art_url": "",
    }


@bp.route("/studios/battle-cards/generate", methods=["POST"])
@login_required
def battle_cards_generate():
    """Battle Cards fight video. Tickets, never credits (Battle Cards Build Spec, 2026-09-19).

    mode=human → 2 of your cards (blue vs red) · mode=ai → 1 card vs a fair house AI card ·
    mode=teams → 6 of your cards, 3 blue vs 3 red, fought in a server-shuffled order.
    Real dice are rolled in code, the rules engine rules on them, and the live agent writes the story
    that becomes the video prompt (battle_agent.py). Entry: 6s=5 · 10s=7 · 15s=15 tickets.
    Only a card that beats the house AI wins tickets: two of YOUR cards fighting each other is
    XP only, otherwise every self-fight would print tickets (and free videos).
    """
    import secrets

    import battle_agent

    reset_daily_if_needed(current_user.id)
    try:
        res = supabase.table("users").select(
            "picture_credits,video_credits,videos_today,tickets,tickets_daily_at"
        ).eq("id", current_user.id).single().execute()
    except Exception:
        res = supabase.table("users").select(
            "picture_credits,video_credits,videos_today"
        ).eq("id", current_user.id).single().execute()
    user_data = res.data or {}

    mode = (request.form.get("mode") or "human").strip().lower()
    if mode not in ("human", "ai", "teams"):
        mode = "human"
    ids = [i.strip() for i in request.form.get("character_ids", "").split(",") if i.strip()]
    if mode == "ai":
        ids = ids[:1]
    need = {"human": 2, "ai": 1, "teams": 6}[mode]
    if len(ids) != need:
        return jsonify({"error": {
            "human": "Pick 2 cards (or switch to vs AI).",
            "ai": "Pick your card to fight the AI.",
            "teams": "Teams needs 6 cards: 3 for each side.",
        }[mode]}), 400
    if len(set(ids)) != len(ids):
        return jsonify({"error": "Pick a different card for each slot."}), 400

    bg_key = (request.form.get("bg_preset") or "arena").strip()
    preset = ARENA_BG_BY_KEY.get(bg_key) or ARENA_BG_BY_KEY.get("arena") or {}
    bg_image = _load_background_image(preset["key"]) if preset.get("key") else None
    arena_label, arena_scene = preset.get("label") or "Arena", preset.get("scene") or ""
    upload = request.files.get("bg_file")
    if upload and upload.filename:
        try:
            bg_image = Image.open(upload.stream).convert("RGB")
        except Exception:
            return jsonify({"error": "That arena picture could not be opened. Try a JPG or PNG."}), 400
        arena_label, arena_scene = "Your arena", "in the setting shown in the background image"

    try:
        duration = int(request.form.get("duration", 6))
    except (TypeError, ValueError):
        duration = 6
    if duration not in (6, 10, 15):
        duration = 6 if duration < 10 else (10 if duration < 15 else 15)

    tix_cost = battle_ticket_cost(duration)
    tix_bal = _user_tickets(user_data)
    if not current_user.is_admin and tix_bal < tix_cost:
        return jsonify({
            "error": (
                f"Battle needs {tix_cost} tickets ({duration}s) — you have {tix_bal}. "
                f"Daily free: {DAILY_FREE_TICKETS} · buy tickets with credits."
            ),
            "needed_tickets": tix_cost,
            "tickets": tix_bal,
            "credits_per_ticket": CREDITS_PER_TICKET,
        }), 402

    cres = (
        supabase.table("characters")
        .select("*")
        .in_("id", ids)
        .eq("user_id", current_user.id)
        .execute()
    )
    rows = {str(c["id"]): c for c in (cres.data or [])}
    if any(i not in rows for i in ids):
        return jsonify({"error": "One or more of those cards could not be loaded from your library."}), 400

    if mode == "teams":
        blue_ids, red_ids = list(ids[:3]), list(ids[3:])
        shuffler = secrets.SystemRandom()  # the real order is decided here, on the server
        shuffler.shuffle(blue_ids)
        shuffler.shuffle(red_ids)
        blue = [_battle_fighter_from_row(rows[i]) for i in blue_ids]
        red = [_battle_fighter_from_row(rows[i]) for i in red_ids]
    elif mode == "ai":
        mine = _battle_fighter_from_row(rows[ids[0]])
        blue, red = [mine], [_battle_ai_fighter(mine)]
    else:
        blue, red = [_battle_fighter_from_row(rows[ids[0]])], [_battle_fighter_from_row(rows[ids[1]])]
    duels = list(zip(blue, red))

    portraits = [f["portrait"] for f in blue + red]
    if not all(portraits):
        return jsonify({"error": "Every fighter needs a portrait image."}), 400
    try:
        composite = (
            composite_on_background(portraits, bg_image)
            if bg_image is not None
            else composite_characters(portraits)
        )
    except Exception as e:
        return jsonify({"error": str(e)}), 500

    finisher = (request.form.get("finisher") or "").strip()[:200]
    outcome = battle_agent.resolve_battle(duels, duration, finisher, mode, arena=arena_scene)
    winner_side = outcome["winner_side"]
    if mode == "teams":
        winner_name = "Blue team" if winner_side == 0 else "Red team"
    else:
        winner_name = (blue if winner_side == 0 else red)[0]["name"]

    # Money: only a card that beats the house AI wins tickets.
    tix_win = tix_refund = 0
    if mode == "ai":
        if winner_side == 0:
            tix_win = battle_ticket_payout(duration, blue[0]["level"], red[0]["level"])
        else:
            tix_refund = battle_loss_refund(duration, blue[0]["level"], red[0]["level"])
    # XP: every one of your cards earns it, win or lose (never withheld for a loss).
    xp_awards = []
    for (fb, fr), d in zip(duels, outcome["duels"]):
        won, lost = (fb, fr) if d["winner_side"] == 0 else (fr, fb)
        for fighter, xp in (
            (won, CARD_BATTLE_XP[(won["level"], lost["level"])][0]),
            (lost, CARD_BATTLE_XP[(lost["level"], won["level"])][1]),
        ):
            if not fighter.get("is_ai"):
                xp_awards.append({"char_id": fighter["id"], "xp": int(xp)})

    if not current_user.is_admin:
        if not _spend_tickets(current_user.id, tix_cost, user_data, "battle entry"):
            return jsonify({
                "error": f"Could not spend {tix_cost} tickets.",
                "tickets": _user_tickets(user_data),
            }), 402
    battle_agent.log_battle(
        current_user.id, mode, duration, duels, outcome,
        {"entry": tix_cost, "win": tix_win, "refund": tix_refund, "admin": bool(current_user.is_admin)},
    )

    d0 = outcome["duels"][0]
    dice_line = "" if mode == "teams" else (
        f"🎲 {blue[0]['name']} rolled {d0['dice']['blue']} · {red[0]['name']} rolled {d0['dice']['red']}"
    )
    payload = {
        "prompt": outcome["video_prompt"],
        "composite": _persist_data_uri(composite),
        "duration": duration,
        "cost": 0,  # tickets already charged — do not burn credits
        "is_admin": current_user.is_admin,
        "source": "battle_cards",
        "ticket_cost": tix_cost,
        "ticket_win": tix_win,
        "ticket_refund": tix_refund,
        "dice_line": dice_line,
        "winner_name": winner_name,
        "winner_side": winner_side,
        "battle_mode": mode,
        "xp_awards": xp_awards,
    }
    job_id = enqueue(studio_jobs, current_user.id, "arena", payload)
    resp = async_payload(job_id)

    def _card(f):
        return {"id": f["id"], "name": f["name"], "level": f["level"], "is_ai": bool(f.get("is_ai")),
                "stats": f["stats"], "art": f["card_art_url"] or f["portrait"]}

    resp.update({
        "mode": "battle_cards",
        "battle_mode": mode,
        "duration": duration,
        "arena": arena_label,
        "ticket_cost": tix_cost,
        "ticket_win": tix_win,
        "ticket_refund": tix_refund,
        "tickets": max(0, tix_bal - (0 if current_user.is_admin else tix_cost)),
        "self_fight": mode != "ai",
        "winner": {"side": winner_side, "name": winner_name},
        "user_wins": (winner_side == 0) if mode == "ai" else None,
        "beats": outcome["beats"],
        "agent_ok": outcome["agent_ok"],
        "order": {"blue": [f["id"] for f in blue], "red": [f["id"] for f in red]},
        "duels": [
            {**d, "blue_fighter": _card(fb), "red_fighter": _card(fr)}
            for (fb, fr), d in zip(duels, outcome["duels"])
        ],
    })
    return jsonify(resp)


@bp.route("/3d")
@bp.route("/studios/3d")
@bp.route("/studios/3d-games")
@bp.route("/studios/play/3d")
@bp.route("/play/3d")
@bp.route("/the-dome")
@bp.route("/studios/the-dome")
def percfect_3d_page():
    """Dedicated 3D stage page — serves the Three.js Dome Stage."""
    board_path = os.path.join(app.root_path, "prototypes", "eternal-rivals-board.html")
    if os.path.isfile(board_path):
        return send_from_directory(os.path.join(app.root_path, "prototypes"), "eternal-rivals-board.html")
    return render_template("percfect_3d.html")


def _motion_lab_allowlist() -> frozenset:
    """Files served by /motion-lab/<name>: everything directly in static/motion-lab
    plus legacy names that pages still reference (served if present on disk)."""
    names = {
        "agent-field.html", "agent-stage.html", "aethelgard-stage.html",
        "colosseum-duel.html", "colosseum-stage.html", "controller.html",
        "retarget_v2.html", "meshy6_character.glb",
        "eternal-rivals-board.html", "stage-board.html", "city-street-stage.html",
    }
    try:
        folder = os.path.join(os.path.dirname(os.path.abspath(__file__)), "static", "motion-lab")
        names.update(n for n in os.listdir(folder) if os.path.isfile(os.path.join(folder, n)))
    except OSError:
        pass
    return frozenset(names)


_MOTION_LAB_ALLOW = _motion_lab_allowlist()


@bp.route("/motion-lab/<path:filename>")
def motion_lab_assets(filename):
    """Public 3D lab assets (agent stage + character GLB). Allowlisted only.

    Looks in static/motion-lab first, then prototypes/ (legacy).
    """
    base = os.path.basename(filename or "")
    if base not in _MOTION_LAB_ALLOW:
        return jsonify({"error": "Not found."}), 404
    for rel in (
        os.path.join(app.root_path, "static", "motion-lab", base),
        os.path.join(app.root_path, "prototypes", base),
            os.path.join(app.root_path, "assets_3d", "stages", base),
    ):
        if os.path.isfile(rel):
            return send_from_directory(os.path.dirname(rel), base)
    return jsonify({"error": "Not found."}), 404


@bp.route("/static/prototypes/<path:filename>")
def static_prototypes_compat(filename):
    """Compat alias for board/GLB under /static/prototypes/*."""
    return motion_lab_assets(filename)


@bp.route("/proto/stage-board")
def proto_stage_board():
    """3D stage board prototype (future 3D page) — ADMIN ONLY, under development."""
    if not (current_user.is_authenticated and getattr(current_user, "is_admin", False)):
        return jsonify({"error": "Not found."}), 404
    return send_from_directory("prototypes", "stage-board.html")


@bp.route("/proto/city-street-stage")
def proto_city_street_stage():
    """City Street 3D stage — photo-mapped floor + side walls + world grid. ADMIN ONLY."""
    if not (current_user.is_authenticated and getattr(current_user, "is_admin", False)):
        return jsonify({"error": "Not found."}), 404
    return send_from_directory("prototypes", "city-street-stage.html")


@bp.route("/proto/spin-studio")
def proto_spin_studio():
    """360 spin turntable for GLB characters (free spin capture) — ADMIN ONLY."""
    if not (current_user.is_authenticated and getattr(current_user, "is_admin", False)):
        return jsonify({"error": "Not found."}), 404
    return send_from_directory("prototypes", "spin-studio.html")


@bp.route("/proto/stage-assets/<path:filename>")
def proto_stage_assets(filename):
    """Assets for the 3D stage prototype (GLB mesh) — ADMIN ONLY."""
    if not (current_user.is_authenticated and getattr(current_user, "is_admin", False)):
        return jsonify({"error": "Not found."}), 404
    return send_from_directory("prototypes", filename)


@bp.route("/studios/hero-cards")
@login_required
def hero_cards_page():
    """Alias → Trading Cards product page."""
    return redirect("/studios/trading-cards")


@bp.route("/proto/card-lab")
def proto_card_lab():
    """Card Lab — browser-composited 3D trading card template — ADMIN ONLY, under development."""
    if not (current_user.is_authenticated and getattr(current_user, "is_admin", False)):
        return jsonify({"error": "Not found."}), 404
    return render_template("proto_card_lab.html")


@bp.route("/proto/arena")
@bp.route("/prototype/arena")
def proto_arena_stage():
    """Same full-page stage as live Arena (kept for short URL / bookmarks)."""
    return render_template("proto_arena_stage.html", **_arena_page_context())


@bp.route("/proto/dual-agent-fight")
@bp.route("/prototype/dual-agent-fight")
def proto_dual_agent_fight():
    """PROTOTYPE: dual-agent fight board + Meshy-6 mesh (not production Motion pipeline)."""
    path = os.path.join(app.root_path, "frontend_previews", "dual-agent-fight-proto.html")
    if not os.path.isfile(path):
        abort(404)
    return send_from_directory(
        os.path.join(app.root_path, "frontend_previews"),
        "dual-agent-fight-proto.html",
    )



