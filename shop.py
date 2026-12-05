"""Unified Shop blueprint — Card Shop and Character Shop.

Routes:
  Card Shop:    /studios/card-shop, /shop/cards, /api/card-shop/*
  Character:    /studios/character-shop, /studios/premade-characters, /api/character-shop/*
  Battle Cards: /studios/battle-cards
  Arena:        /studios/percfectcharacter/arena
"""
from flask import Blueprint, request, jsonify, redirect, url_for, flash, render_template, current_app, session, Response, send_file, abort
from flask_login import login_required, current_user
import os
import re
import datetime
import json
import base64
import requests
shop_bp = Blueprint("shop", __name__)

def init_app(app):
    if shop_bp.name not in getattr(app, "blueprints", {}):
        app.register_blueprint(shop_bp)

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


@shop_bp.route("/proto/cards-page")
@shop_bp.route("/prototype/cards-page")
def card_shop_proto_page():
    """Nick banner prototype — does NOT replace live Card Shop until approved."""
    return render_template("card_shop_proto.html")


@shop_bp.route("/proto/home")
@shop_bp.route("/prototype/home")
@shop_bp.route("/proto/")
def proto_home_page():
    """Alias → live home."""
    return redirect("/")


@shop_bp.route("/proto/build")
@shop_bp.route("/prototype/build")
def proto_build_page():
    """Alias → live Build hub."""
    return redirect("/build")


@shop_bp.route("/proto/create")
@shop_bp.route("/prototype/create")
def proto_create_page():
    """Alias → live Create hub."""
    return redirect("/create")


@shop_bp.route("/studios/card-shop")
@shop_bp.route("/studios/cards-shop")
@shop_bp.route("/shop/cards")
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


@shop_bp.route("/api/card-shop/admin/restamp", methods=["POST"])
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


@shop_bp.route("/api/card-shop")
def card_shop_api():
    listings = _card_shop_listings()
    owned = _user_card_deck(current_user.id) if current_user.is_authenticated else []
    return jsonify({"listings": listings, "owned": owned, "count": len(listings)})


@shop_bp.route("/api/card-shop/claim", methods=["POST"])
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


@shop_bp.route("/studios/trading-cards/export-static", methods=["POST"])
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


@shop_bp.route("/studios/trading-cards/export-spin", methods=["POST"])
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


@shop_bp.route("/studios/battle-cards")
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


@shop_bp.route("/studios/battle-cards/buy-tickets", methods=["POST"])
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


@shop_bp.route("/studios/battle-cards/generate", methods=["POST"])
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


@shop_bp.route("/3d")
@shop_bp.route("/studios/3d")
@shop_bp.route("/studios/3d-games")
@shop_bp.route("/studios/play/3d")
@shop_bp.route("/play/3d")
@shop_bp.route("/the-dome")
@shop_bp.route("/studios/the-dome")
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


@shop_bp.route("/motion-lab/<path:filename>")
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


@shop_bp.route("/static/prototypes/<path:filename>")
def static_prototypes_compat(filename):
    """Compat alias for board/GLB under /static/prototypes/*."""
    return motion_lab_assets(filename)


@shop_bp.route("/proto/stage-board")
def proto_stage_board():
    """3D stage board prototype (future 3D page) — ADMIN ONLY, under development."""
    if not (current_user.is_authenticated and getattr(current_user, "is_admin", False)):
        return jsonify({"error": "Not found."}), 404
    return send_from_directory("prototypes", "stage-board.html")


@shop_bp.route("/proto/city-street-stage")
def proto_city_street_stage():
    """City Street 3D stage — photo-mapped floor + side walls + world grid. ADMIN ONLY."""
    if not (current_user.is_authenticated and getattr(current_user, "is_admin", False)):
        return jsonify({"error": "Not found."}), 404
    return send_from_directory("prototypes", "city-street-stage.html")


@shop_bp.route("/proto/spin-studio")
def proto_spin_studio():
    """360 spin turntable for GLB characters (free spin capture) — ADMIN ONLY."""
    if not (current_user.is_authenticated and getattr(current_user, "is_admin", False)):
        return jsonify({"error": "Not found."}), 404
    return send_from_directory("prototypes", "spin-studio.html")


@shop_bp.route("/proto/stage-assets/<path:filename>")
def proto_stage_assets(filename):
    """Assets for the 3D stage prototype (GLB mesh) — ADMIN ONLY."""
    if not (current_user.is_authenticated and getattr(current_user, "is_admin", False)):
        return jsonify({"error": "Not found."}), 404
    return send_from_directory("prototypes", filename)


@shop_bp.route("/studios/hero-cards")
@login_required
def hero_cards_page():
    """Alias → Trading Cards product page."""
    return redirect("/studios/trading-cards")


@shop_bp.route("/proto/card-lab")
def proto_card_lab():
    """Card Lab — browser-composited 3D trading card template — ADMIN ONLY, under development."""
    if not (current_user.is_authenticated and getattr(current_user, "is_admin", False)):
        return jsonify({"error": "Not found."}), 404
    return render_template("proto_card_lab.html")


@shop_bp.route("/proto/arena")
@shop_bp.route("/prototype/arena")
def proto_arena_stage():
    """Same full-page stage as live Arena (kept for short URL / bookmarks)."""
    return render_template("proto_arena_stage.html", **_arena_page_context())


@shop_bp.route("/proto/dual-agent-fight")
@shop_bp.route("/prototype/dual-agent-fight")
def proto_dual_agent_fight():
    """PROTOTYPE: dual-agent fight board + Meshy-6 mesh (not production Motion pipeline)."""
    path = os.path.join(app.root_path, "frontend_previews", "dual-agent-fight-proto.html")
    if not os.path.isfile(path):
        abort(404)
    return send_from_directory(
        os.path.join(app.root_path, "frontend_previews"),
        "dual-agent-fight-proto.html",
    )





# ── Character Shop routes (merged) ──
def _shop_catalog():
    catalog = char_shop.load_catalog(supabase, current_app.logger, fallback_path=_SHOP_FALLBACK)

    # Backfill PERCFECT watermarks for older listings that only stored clean masters
    try:
        changed = False
        for item in catalog.get("listings") or []:
            if item.get("active") is False:
                continue
            if item.get("preview_image_url"):
                continue
            try:
                char_shop.apply_shop_watermarks(item, supabase)
                changed = True
            except Exception as e:
                current_app.logger.warning("shop watermark backfill failed for %s: %s", item.get("id"), e)
        if changed:
            char_shop.save_catalog(
                supabase, catalog, current_app.logger, fallback_path=_SHOP_FALLBACK
            )
    except Exception:
        current_app.logger.exception("shop watermark backfill error")
    return catalog


@shop_bp.route("/studios/character-shop")
@shop_bp.route("/studios/premade-characters")
def character_shop_page():
    """Browse and buy premade characters (up to ~25 listings)."""
    user_data = None
    bal = 0
    if current_user.is_authenticated:
        reset_daily_if_needed(current_user.id)
        res = supabase.table("users").select(
            "picture_credits,video_credits,is_admin"
        ).eq("id", current_user.id).single().execute()
        user_data = dict(res.data or {})
        user_data["has_purchased"] = bool(user_data.get("is_admin"))
        bal = _user_credits(user_data)
    catalog = _shop_catalog()
    listings = [char_shop.public_listing_view(x) for x in char_shop.active_listings(catalog)]
    return render_template(
        "character_shop.html",
        user=user_data,
        listings=listings,
        balance=bal,
        max_listings=int(catalog.get("max_listings") or char_shop.SHOP_MAX_DEFAULT),
        default_price=int(catalog.get("default_price_credits") or char_shop.SHOP_PRICE_DEFAULT),
        is_admin=bool(current_user.is_authenticated and current_user.is_admin),
    )


@shop_bp.route("/api/character-shop")
@shop_bp.route("/studios/character-shop/list")
def character_shop_api():
    catalog = _shop_catalog()
    listings = [char_shop.public_listing_view(x) for x in char_shop.active_listings(catalog)]
    return jsonify({
        "listings": listings,
        "count": len(listings),
        "max_listings": int(catalog.get("max_listings") or char_shop.SHOP_MAX_DEFAULT),
        "default_price_credits": int(catalog.get("default_price_credits") or char_shop.SHOP_PRICE_DEFAULT),
    })


@shop_bp.route("/api/character-shop/buy", methods=["POST"])
@shop_bp.route("/studios/character-shop/buy", methods=["POST"])
@login_required
def character_shop_buy():
    """Spend credits → clone premade snapshot onto buyer's roster."""
    reset_daily_if_needed(current_user.id)
    body = request.get_json(silent=True) or {}
    listing_id = str(body.get("listing_id") or request.form.get("listing_id") or "").strip()
    if not listing_id:
        return jsonify({"error": "Pick a character to buy."}), 400

    catalog = _shop_catalog()
    listing = char_shop.find_listing(catalog, listing_id)
    if not listing:
        return jsonify({"error": "That premade character is no longer available."}), 404

    # Product floor: 30 credits for now (Trading Cards / shop buy)
    price = max(
        int(TRADING_CARD_BUY_CREDITS),
        int(listing.get("price_credits") or char_shop.SHOP_PRICE_DEFAULT or TRADING_CARD_BUY_CREDITS),
    )
    res = supabase.table("users").select("picture_credits,video_credits").eq(
        "id", current_user.id
    ).single().execute()
    user_row = res.data or {}
    bal = _user_credits(user_row)
    if not current_user.is_admin and bal < price:
        return jsonify({
            "error": f"This card costs {price} credits — you have {bal}. Buy credits first.",
            "needed": price,
            "balance": bal,
        }), 402

    try:
        insert_row = char_shop.clone_insert_row(listing, current_user.id)
    except Exception as e:
        return jsonify({"error": str(e) or "Could not prepare character."}), 400

    # Charge first, then insert (refund on insert failure)
    if not current_user.is_admin:
        if not _spend_credits(current_user.id, price, user_row):
            return jsonify({"error": "Could not charge credits — try again."}), 402

    try:
        row = supabase.table("characters").insert(insert_row).execute()
        saved = (row.data or [None])[0]
        if not saved:
            raise Exception("Insert returned empty.")
    except Exception as e:
        current_app.logger.exception("shop buy insert failed")
        if not current_user.is_admin:
            try:
                _grant_credits(current_user.id, price)
            except Exception:
                pass
        return jsonify({"error": "Purchase failed — you were not charged. Try again."}), 500

    # Refresh balance
    res2 = supabase.table("users").select("picture_credits,video_credits").eq(
        "id", current_user.id
    ).single().execute()
    new_bal = _user_credits(res2.data)

    return jsonify({
        "ok": True,
        "character": _serialize_character(saved),
        "charged": 0 if current_user.is_admin else price,
        "balance": new_bal,
        "message": f"Added “{saved.get('name') or listing.get('name')}” to your roster.",
    })


@shop_bp.route("/api/character-shop/admin/publish", methods=["POST"])
@shop_bp.route("/studios/character-shop/admin/publish", methods=["POST"])
@login_required
def character_shop_publish():
    """Admin: list one of your characters for sale in the premade shop."""
    if not current_user.is_admin:
        return jsonify({"error": "Admin only."}), 403

    body = request.get_json(silent=True) or {}
    char_id = body.get("character_id") or request.form.get("character_id")
    blurb = (body.get("blurb") or request.form.get("blurb") or "").strip()
    try:
        price = int(body.get("price_credits") or request.form.get("price_credits")
                    or char_shop.SHOP_PRICE_DEFAULT)
    except (TypeError, ValueError):
        price = char_shop.SHOP_PRICE_DEFAULT
    featured = str(body.get("featured") or request.form.get("featured") or "").lower() in (
        "1", "true", "yes", "on",
    )
    if not char_id:
        return jsonify({"error": "character_id required."}), 400
    try:
        cid = int(char_id)
    except (TypeError, ValueError):
        cid = char_id

    cres = (
        supabase.table("characters")
        .select("*")
        .eq("id", cid)
        .eq("user_id", current_user.id)
        .maybe_single()
        .execute()
    )
    char = cres.data if cres else None
    if not char:
        # Admin may list any character they own; if not found under their id, try global by id for founders
        cres2 = supabase.table("characters").select("*").eq("id", cid).maybe_single().execute()
        char = cres2.data if cres2 else None
        if not char:
            return jsonify({"error": "Character not found."}), 404

    ser = _serialize_character(char)
    try:
        listing = char_shop.snapshot_from_serialized(
            ser,
            source_character_id=char.get("id"),
            price_credits=price,
            blurb=blurb,
            featured=featured,
            listed_by=current_user.id,
        )
        # Watermark previews for public shop; clean masters only on purchase
        listing = char_shop.apply_shop_watermarks(listing, supabase)
    except Exception as e:
        return jsonify({"error": str(e)}), 400

    catalog = _shop_catalog()
    try:
        catalog = char_shop.publish_listing(catalog, listing)
        char_shop.save_catalog(
            supabase, catalog, current_app.logger, fallback_path=_SHOP_FALLBACK
        )
    except Exception as e:
        return jsonify({"error": str(e)}), 400

    return jsonify({
        "ok": True,
        "listing": char_shop.public_listing_view(listing),
        "count": len(char_shop.active_listings(catalog)),
        "max_listings": int(catalog.get("max_listings") or char_shop.SHOP_MAX_DEFAULT),
        "message": (
            f"Listed “{listing.get('name')}” for {listing.get('price_credits')} credits "
            f"(PERCFECT watermark on previews until purchased)."
        ),
    })


@shop_bp.route("/api/character-shop/admin/unlist", methods=["POST"])
@shop_bp.route("/studios/character-shop/admin/unlist", methods=["POST"])
@login_required
def character_shop_unlist():
    if not current_user.is_admin:
        return jsonify({"error": "Admin only."}), 403
    body = request.get_json(silent=True) or {}
    listing_id = str(body.get("listing_id") or request.form.get("listing_id") or "").strip()
    # Empty listing_id or "all" → unlist every active premade
    catalog = _shop_catalog()
    try:
        if not listing_id or listing_id.lower() in ("all", "*"):
            for item in catalog.get("listings") or []:
                if item.get("active") is not False:
                    item["active"] = False
                    item["unlisted_at"] = char_shop._now_iso()
        else:
            catalog = char_shop.unlist_listing(catalog, listing_id)
        char_shop.save_catalog(
            supabase, catalog, current_app.logger, fallback_path=_SHOP_FALLBACK
        )
    except Exception as e:
        return jsonify({"error": str(e)}), 400
    return jsonify({"ok": True, "count": len(char_shop.active_listings(catalog))})


def _arena_page_context():
    """Shared context for live Arena + proto (full-page stage)."""
    user_data = None
    if current_user.is_authenticated:
        reset_daily_if_needed(current_user.id)
        try:
            res = supabase.table("users").select(
                "picture_credits,video_credits,is_admin"
            ).eq("id", current_user.id).single().execute()
            user_data = dict(res.data or {})
            user_data["has_purchased"] = bool(user_data.get("is_admin"))
        except Exception:
            user_data = None
    backgrounds = []
    for b in ARENA_BACKGROUNDS:
        row = dict(b)
        for ext in (".jpg", ".jpeg", ".png", ".webp"):
            img_path = os.path.join(app.static_folder or "static", "backgrounds", f"{b['key']}{ext}")
            if os.path.exists(img_path):
                row["image_url"] = f"/static/backgrounds/{b['key']}{ext}"
                break
        backgrounds.append(row)
    return dict(
        user=user_data,
        actions=ARENA_ACTIONS_MAIN,
        other_actions=ARENA_ACTIONS_OTHER,
        x18_action_keys=list(ARENA_ACTIONS_OTHER.keys()),
        x18_extra=ARENA_EXTRA_SCENE_CREDITS,
        scenarios=MOTION_SCENARIOS,
        backgrounds=backgrounds,
        video_rate=VIDEO_CREDITS_PER_SECOND,
    )


@shop_bp.route("/studios/percfectcharacter/arena")
def percfect_arena():
    # Full-page stage layout (was 500 on broken percfect_arena.html thrash).
    # Template: proto_arena_stage.html — one big Colosseum stage.
    return render_template("proto_arena_stage.html", **_arena_page_context())


MOTION_ANALYZER_URL = os.getenv(
    "MOTION_ANALYZER_URL", "https://percfect-motion-analyzer.onrender.com"
).rstrip("/")

# Motion 4.5 — async track jobs (disk-backed so multi-thread/worker polls find them).
# In-memory-only caused "started" + "Unknown job_id" at the same time when poll
# hit a different worker or process recycle.
_MOTION_JOB_TTL_SEC = 3600
_MOTION_ANALYZE_TIMEOUT = 600  # analyzer CPU can take several minutes
_MOTION_JOB_DIR = Path(os.environ.get("TMPDIR") or "/tmp") / "percfect_motion_jobs"


def _motion_job_path(job_id: str) -> Path:
    safe = re.sub(r"[^a-zA-Z0-9_-]", "", job_id or "")[:32]
    return _MOTION_JOB_DIR / f"{safe}.json"


def _motion_job_save(job_id: str, job: dict):
    _MOTION_JOB_DIR.mkdir(parents=True, exist_ok=True)
    path = _motion_job_path(job_id)
    tmp = path.with_suffix(".tmp")
    payload = dict(job)
    payload["job_id"] = job_id
    tmp.write_text(json.dumps(payload), encoding="utf-8")
    tmp.replace(path)


def _motion_job_load(job_id: str):
    path = _motion_job_path(job_id)
    if not path.is_file():
        return None
    try:
        return json.loads(path.read_text(encoding="utf-8"))
    except Exception:
        return None


def _motion_jobs_cleanup():
    try:
        _MOTION_JOB_DIR.mkdir(parents=True, exist_ok=True)
        now = datetime.datetime.utcnow().timestamp()
        for path in _MOTION_JOB_DIR.glob("*.json"):
            try:
                age = now - path.stat().st_mtime
                if age > _MOTION_JOB_TTL_SEC:
                    path.unlink(missing_ok=True)
            except Exception:
                pass
    except Exception:
        pass


def _wake_motion_analyzer():
    """Ping analyzer health (cold start on Render can take 30–90s)."""
    try:
        requests.get(f"{MOTION_ANALYZER_URL}/health", timeout=90)
    except Exception:
        pass


def _post_motion_analyze(video_bytes: bytes, filename: str, content_type: str,
                         character_count: int, sample_every_n: int):
    """POST to analyzer with retries on 502/503/504 (Render wake / overload)."""
    form = {
        "character_count": str(character_count),
        "sample_every_n": str(sample_every_n),
    }
    last_err = "Motion analyzer unavailable."
    for attempt in range(4):
        if attempt:
            time.sleep(8 + attempt * 6)
            _wake_motion_analyzer()
        files = {
            "video": (
                filename or "upload.mp4",
                BytesIO(video_bytes),
                content_type or "video/mp4",
            ),
        }
        try:
            resp = requests.post(
                f"{MOTION_ANALYZER_URL}/analyze-motion",
                files=files,
                data=form,
                timeout=_MOTION_ANALYZE_TIMEOUT,
            )
        except requests.exceptions.Timeout:
            last_err = (
                "Motion analysis timed out after 10 minutes — try a shorter clip "
                "(6–15s is ideal)."
            )
            continue
        except requests.exceptions.RequestException as e:
            last_err = f"Could not reach the motion analyzer: {e}"
            continue
        body = None
        try:
            body = resp.json()
        except ValueError:
            snippet = (resp.text or "").strip()[:160]
            last_err = (
                f"Motion analyzer returned an invalid response (HTTP {resp.status_code})."
                + (f" {snippet}" if snippet else "")
            )
            if resp.status_code in (502, 503, 504):
                continue
            return None, last_err
        if resp.status_code in (502, 503, 504):
            detail = ""
            if isinstance(body, dict):
                detail = body.get("detail") or body.get("error") or ""
            last_err = (
                detail
                or f"Motion analyzer waking up or busy (HTTP {resp.status_code}). "
                "Wait ~1 min and retry."
            )
            continue
        if resp.status_code >= 400:
            detail = body.get("detail") if isinstance(body, dict) else None
            if isinstance(detail, list):
                detail = "; ".join(str(d.get("msg") or d) for d in detail)
            return None, detail or f"Analyzer error ({resp.status_code})."
        if not isinstance(body, dict):
            return None, "Analyzer returned unexpected payload."
        return body, None
    return None, last_err


def _run_motion_analyze_job(job_id: str, video_bytes: bytes, filename: str,
                            content_type: str, character_count: str, sample_every_n: str):
    """Background: char extract + BG extract + motion track via analyzer service."""
    job = _motion_job_load(job_id) or {
        "status": "processing",
        "created_ts": datetime.datetime.utcnow().timestamp(),
        "result": None,
        "error": None,
    }
    job["status"] = "processing"
    job["error"] = None
    _motion_job_save(job_id, job)
    try:
        try:
            cc = 2 if int(character_count) == 2 else 1
        except (TypeError, ValueError):
            cc = 1
        try:
            sn = max(1, min(5, int(sample_every_n or 4)))
        except (TypeError, ValueError):
            sn = 4
        body, err = _post_motion_analyze(
            video_bytes, filename, content_type, cc, sn,
        )
        if err:
            job["status"] = "failed"
            job["error"] = err
            _motion_job_save(job_id, job)
            return
        # Force success flag for client poller (some bodies omit it)
        body = dict(body)
        body["status"] = "success"
        body["proxy_job_id"] = job_id
        # Rehost plates + motion JSON to Supabase (analyzer /tmp is ephemeral —
        # without this, skeletal overlay 404s and fails immediately).
        try:
            body = _rehost_motion_result(body, job_id=job_id)
            body["assets_durable"] = True
        except Exception as e:
            current_app.logger.exception("motion asset rehost failed")
            body["assets_durable"] = False
            body["rehost_warning"] = str(e)[:200]
        # PoYo video BG removal ($0.0035/s) primary; MediaPipe plates as fallback.
        try:
            from motion_analyze_poyo import enrich_analysis_with_poyo_bg
            src_path = f"motion_src/{uuid.uuid4().hex}.mp4"
            supabase.storage.from_("previews").upload(
                src_path, video_bytes,
                file_options={"content-type": content_type or "video/mp4", "upsert": "true"},
            )
            public_source_url = f"{SUPABASE_URL}/storage/v1/object/public/previews/{src_path}"
            body = enrich_analysis_with_poyo_bg(
                body, public_source_url,
                rehost_video=lambda url, kind="video": _rehost_motion_asset(url, kind=kind),
            )
        except Exception as e:
            current_app.logger.warning("poyo bg enrich skipped: %s", e)
            body.setdefault("bg_removal_engine", "mediapipe")
        job["status"] = "success"
        job["result"] = body
        job["error"] = None
        _motion_job_save(job_id, job)
    except requests.exceptions.Timeout:
        job["status"] = "failed"
        job["error"] = (
            "Motion analysis timed out after 10 minutes — try a shorter clip "
            "(6–15s is ideal; full length is still preserved)."
        )
        _motion_job_save(job_id, job)
    except requests.exceptions.RequestException as e:
        job["status"] = "failed"
        job["error"] = f"Could not reach the motion analyzer: {e}"
        _motion_job_save(job_id, job)
    except Exception as e:
        job["status"] = "failed"
        job["error"] = f"Motion analysis failed: {e}"
        _motion_job_save(job_id, job)


@shop_bp.route("/api/motion-health")
def motion_health():
    """Fast health for Motion page — never block the browser for 90s.

    Cold-start: return 200 {status:waking} quickly and ping the analyzer in a
    background thread so the client can start the upload without waiting.
    """
    import threading

    def _ping():
        try:
            requests.get(f"{MOTION_ANALYZER_URL}/health", timeout=120)
        except Exception:
            pass

    try:
        # Short timeout so the UI never freezes on cold start
        resp = requests.get(f"{MOTION_ANALYZER_URL}/health", timeout=4)
        try:
            body = resp.json()
        except ValueError:
            body = {"status": "ok" if resp.ok else "error"}
        if not isinstance(body, dict):
            body = {"raw": body}
        body["motion_product"] = "4.5"
        body["async_track"] = True
        body["proxy"] = "percfectstudios"
        return jsonify(body), (200 if resp.ok else resp.status_code)
    except requests.exceptions.Timeout:
        threading.Thread(target=_ping, daemon=True).start()
        return jsonify({
            "status": "waking",
            "motion_product": "4.5",
            "async_track": True,
            "message": "Analyzer cold-starting — upload can proceed.",
        }), 200
    except requests.exceptions.RequestException:
        threading.Thread(target=_ping, daemon=True).start()
        return jsonify({
            "status": "waking",
            "motion_product": "4.5",
            "async_track": True,
            "message": "Analyzer unreachable right now — retrying wake in background.",
        }), 200


@shop_bp.route("/api/analyze-motion", methods=["POST"])
def analyze_motion_proxy():
    """Motion 4.5 async track: return job_id immediately; client polls status.

    Runs character extract + background extract + motion skeleton on the analyzer
    microservice (CPU). Fixes v2 failure mode where the browser hung until proxy 504.
    """
    video = request.files.get("video")
    if not video:
        return jsonify({"detail": "No video file uploaded."}), 400
    try:
        video_bytes = video.read()
    except Exception:
        return jsonify({"detail": "Could not read uploaded video."}), 400
    if not video_bytes:
        return jsonify({"detail": "Empty video file."}), 400
    if len(video_bytes) > 55 * 1024 * 1024:
        return jsonify({"detail": "Video too large (max ~50MB)."}), 413

    _motion_jobs_cleanup()
    job_id = uuid.uuid4().hex[:12]
    character_count = request.form.get("character_count", "1")
    sample_every_n = request.form.get("sample_every_n", "1")
    _motion_job_save(job_id, {
        "status": "queued",
        "created_ts": datetime.datetime.utcnow().timestamp(),
        "result": None,
        "error": None,
    })
    import threading
    t = threading.Thread(
        target=_run_motion_analyze_job,
        args=(
            job_id,
            video_bytes,
            video.filename or "upload.mp4",
            video.content_type or "video/mp4",
            character_count,
            sample_every_n,
        ),
        daemon=True,
    )
    t.start()
    # Use 200 not 202 — some proxies/clients treat 202 oddly; body has status.
    return jsonify({
        "job_id": job_id,
        "status": "processing",
        "async": True,
        "motion_product": "4.5",
        "message": "Tracking started — poll /api/analyze-motion/status/<job_id>",
    }), 200


def _default_stage_json():
    """World-space 3D stage (green grid floor) — not a flat background composite."""
    return {
        "version": 1,
        "type": "3d_stage",
        "world": {
            "up": [0, 1, 0],
            "floor_y": 0,
            "grid": {"spacing": 1.0, "extent_x": 10, "extent_z": 10, "show_axes": True},
        },
        "camera": {
            "fov_deg": 50,
            "position": [0, 1.6, 5],
            "target": [0, 0, 0],
            "near": 0.1,
            "far": 100,
        },
        "floor_plane": {"normal": [0, 1, 0], "point": [0, 0, 0]},
        "calibration_source": "green_grid",
    }


@shop_bp.route("/api/calibrate-stage", methods=["POST", "GET"])
def calibrate_stage():
    """Return stage.json for Three.js world-space grid. Optional job_id loads analyzer stage."""
    job_id = (request.args.get("job_id") or "").strip()
    if request.is_json:
        body = request.get_json(silent=True) or {}
        job_id = job_id or (body.get("job_id") or "").strip()
    if job_id:
        safe = re.sub(r"[^a-zA-Z0-9_-]", "", job_id)[:32]
        job = _motion_job_load(job_id)
        stage_url = None
        if job and job.get("status") == "success":
            stage_url = (job.get("result") or {}).get("stage")
        if stage_url:
            if not str(stage_url).startswith("http"):
                stage_url = _motion_output_url(stage_url)
            try:
                r = requests.get(stage_url, timeout=60)
                r.raise_for_status()
                return jsonify(r.json())
            except Exception:
                pass
    return jsonify(_default_stage_json())


@shop_bp.route("/api/motion-data/<job_id>")
def motion_data_proxy(job_id):
    """Same-origin motion JSON for stage skeleton (avoids CORS + ephemeral analyzer URLs)."""
    _motion_jobs_cleanup()
    safe = re.sub(r"[^a-zA-Z0-9_-]", "", job_id or "")[:32]
    track = (request.args.get("track") or "1").strip()
    cache_path = _MOTION_JOB_DIR / f"{safe}_motion_{track}.json"
    if cache_path.is_file():
        try:
            return jsonify(json.loads(cache_path.read_text(encoding="utf-8")))
        except Exception:
            pass
    job = _motion_job_load(job_id)
    if not job or job.get("status") != "success":
        return jsonify({"error": "Motion job not ready."}), 404
    result = job.get("result") or {}
    key = "motion_data"
    if track == "2" and result.get("motion_data_2"):
        key = "motion_data_2"
    elif result.get("motion_data_1"):
        key = "motion_data_1" if track != "2" else "motion_data_2"
    url = result.get(key) or result.get("motion_data")
    if not url:
        return jsonify({"error": "No motion data for this job."}), 404
    if not str(url).startswith("http"):
        url = _motion_output_url(url)
    try:
        r = requests.get(url, timeout=120)
        r.raise_for_status()
        payload = r.json()
        try:
            cache_path.write_text(json.dumps(payload), encoding="utf-8")
        except Exception:
            pass
        return jsonify(payload)
    except Exception as e:
        return jsonify({"error": f"Could not load motion JSON: {e}"}), 502


@shop_bp.route("/api/analyze-motion/status/<job_id>")
def analyze_motion_status(job_id):
    """Poll async track job (Motion 4.5). Always HTTP 200 with status field."""
    _motion_jobs_cleanup()
    job = _motion_job_load(job_id)
    if not job:
        return jsonify({
            "job_id": job_id,
            "status": "processing",  # brief race after start — client should keep polling
            "motion_product": "4.5",
            "detail": "Job not visible yet — retrying…",
        }), 200
    st = job.get("status") or "processing"
    if st in ("queued", "processing"):
        return jsonify({
            "job_id": job_id,
            "status": "processing",
            "motion_product": "4.5",
        }), 200
    if st == "failed":
        return jsonify({
            "job_id": job_id,
            "status": "failed",
            "detail": job.get("error") or "Motion analysis failed.",
            "motion_product": "4.5",
        }), 200
    # success
    result = dict(job.get("result") or {})
    result["status"] = "success"
    result["motion_product"] = "4.5"
    result["job_id"] = result.get("job_id") or job_id
    result["proxy_job_id"] = job_id
    if result.get("motion_data") or result.get("motion_data_1"):
        result["motion_data_proxy"] = f"/api/motion-data/{job_id}?track=1"
    if result.get("motion_data_2"):
        result["motion_data_2_proxy"] = f"/api/motion-data/{job_id}?track=2"
    return jsonify(result), 200


@shop_bp.route("/studios/percfectmotion")
def percfect_motion():
    """Percfect Motion 4.5 — extract · stage map · skeletal layover (no scene presets)."""
    user_data = None
    if current_user.is_authenticated:
        reset_daily_if_needed(current_user.id)
        res = supabase.table("users").select(
            "picture_credits,video_credits,is_admin"
        ).eq("id", current_user.id).single().execute()
        user_data = dict(res.data or {})
        user_data["has_purchased"] = bool(user_data.get("is_admin"))
    return render_template(
        "percfectmotion.html",
        user=user_data,
        video_credits_per_second=VIDEO_CREDITS_PER_SECOND,
        motion_version="4.5",
    )


@shop_bp.route("/studios/percfectmotion/generate", methods=["POST"])
@login_required
def motion_generate():
    """Motion studio generate: 1–2 roster characters + preset (or capture-informed) motion.

    Reuses Arena composite + async video job. Better than freeform tools: multi-angle
    roster lock, curated scenarios, green coordinate stage, dual capture assign.
    """
    reset_daily_if_needed(current_user.id)
    res = supabase.table("users").select(
        "picture_credits,video_credits,videos_today"
    ).eq("id", current_user.id).single().execute()
    user_data = res.data

    ids = [i.strip() for i in request.form.get("character_ids", "").split(",") if i.strip()]
    action = request.form.get("action", "").strip()
    if len(ids) < 1:
        return jsonify({"error": "Pick at least 1 character from your roster."}), 400
    if len(ids) > 2:
        return jsonify({"error": "Motion supports 1–2 characters (use The Arena for 3)."}), 400

    bg_mode = request.form.get("bg_mode", "preset")
    scene = None
    bg_image = None
    if bg_mode == "preset":
        key = request.form.get("bg_preset", "green_stage") or "green_stage"
        preset = ARENA_BG_BY_KEY.get(key)
        if preset:
            scene = preset.get("scene")
            bg_image = _load_background_image(preset["key"])
        if bg_image is None and key == "green_stage":
            scene = ARENA_BG_BY_KEY.get("green_stage", {}).get("scene") or scene
            bg_image = _load_background_image("green_stage")
    elif bg_mode == "text":
        scene = request.form.get("bg_text", "").strip() or None
    elif bg_mode == "upload":
        f = request.files.get("bg_file")
        if f and f.filename:
            try:
                bg_image = _load_image_any(_file_to_data_uri(f))
            except Exception:
                return jsonify({"error": "Couldn't read that background image."}), 400
    elif bg_mode == "none":
        scene = None
        bg_image = None

    # Capture path: optional freeform motion description (from BYO performance analysis).
    capture_note = (request.form.get("capture_motion_note") or "").strip()
    if action:
        prompt = character_action_prompt(action, scene, char_count=len(ids))
    elif capture_note:
        bg = scene.strip() if scene and scene.strip() else "on a clean background"
        if len(ids) == 1:
            prompt = _ACTION_BASE_SOLO.format(
                action=(
                    f"The character reenacts this performance motion with matching body "
                    f"language and timing: {capture_note[:500]}"
                ),
                bg=bg,
            )
        else:
            prompt = _ACTION_BASE.format(
                action=(
                    f"The characters reenact this dual performance with matching body "
                    f"language and timing: {capture_note[:500]}"
                ),
                bg=bg,
            )
    else:
        return jsonify({"error": "Pick a motion preset or finish custom capture."}), 400

    if not prompt:
        return jsonify({"error": "Could not build motion prompt."}), 400

    # Optional skeletal / mapping metadata for generation log (not charged extra).
    motion_meta = {
        "source": request.form.get("motion_source", "preset"),  # preset | capture
        "job_id": (request.form.get("analysis_job_id") or "").strip() or None,
        "character_count": len(ids),
        "sample_every_n": request.form.get("sample_every_n"),
    }

    try:
        duration = int(request.form.get("duration", 6))
    except (TypeError, ValueError):
        duration = 6
    duration = max(5, min(15, duration))
    cost = video_cost(duration)
    bal = _user_credits(user_data)
    if not current_user.is_admin and bal < cost:
        return jsonify({
            "error": (
                f"This needs {cost} credits ({duration}s @ {VIDEO_CREDITS_PER_SECOND}/sec) "
                f"— you have {bal}. Buy credits or redeem a coupon code."
            )
        }), 402

    cres = supabase.table("characters").select("*").in_("id", ids).eq(
        "user_id", current_user.id
    ).execute()
    rows = {str(c["id"]): c for c in (cres.data or [])}
    raw_vids = [v.strip() for v in (request.form.get("character_version_ids") or "").split(",")]
    primaries = _primaries_for_ids(rows, ids, raw_vids)
    if len(primaries) != len(ids):
        return jsonify({"error": "One or more characters could not be loaded."}), 400

    # Prefer green coordinate stage for motion when no BG chosen (mapping skill default).
    if bg_image is None and bg_mode == "preset":
        bg_image = _load_background_image("green_stage")

    try:
        composite = (
            composite_on_background(primaries, bg_image)
            if bg_image is not None
            else composite_characters(primaries)
        )
    except Exception as e:
        return jsonify({"error": str(e)}), 500

    # Enrich prompt with mapping anchors when profiles exist (skeletal-align hints for model).
    try:
        profiles = []
        for i in ids:
            if i not in rows:
                continue
            mp = rows[i].get("motion_profile") or _default_motion_profile()
            if isinstance(mp, dict) and mp.get("anchor"):
                a = mp["anchor"]
                profiles.append(
                    f"char feet_y={a.get('feet_y')}, body_h={a.get('body_height_norm')}"
                )
        if profiles:
            prompt = (
                prompt
                + " Ground feet on the floor plane; keep body proportions stable. "
                + " ".join(profiles[:2])
            )
    except Exception:
        pass

    if motion_meta.get("job_id"):
        prompt += (
            f" Match the extracted performance timing from motion capture job "
            f"{motion_meta['job_id']}."
        )

    payload = {
        "prompt": prompt,
        "composite": _persist_data_uri(composite),
        "duration": duration,
        "cost": cost,
        "is_admin": current_user.is_admin,
        "motion_meta": motion_meta,
    }
    return jsonify(async_payload(enqueue(studio_jobs, current_user.id, "arena", payload)))


@shop_bp.route("/studios/percfectmotion/my-motions")
@login_required
def motion_my_motions():
    """Recent video generations for the Motion gallery."""
    try:
        res = (
            supabase.table("generations")
            .select("id,type,prompt,output_url,created_at")
            .eq("user_id", current_user.id)
            .eq("type", "video")
            .order("created_at", desc=True)
            .limit(24)
            .execute()
        )
        return jsonify({"motions": res.data or []})
    except Exception as e:
        return jsonify({"motions": [], "error": str(e)}), 200


def _motion_output_url(path_or_url: str) -> str:
    """Resolve analyzer /outputs/... path to absolute URL."""
    p = (path_or_url or "").strip()
    if not p:
        return ""
    if p.startswith("http://") or p.startswith("https://"):
        return p
    if not p.startswith("/"):
        p = "/" + p
    return f"{MOTION_ANALYZER_URL}{p}"


def _rehost_motion_asset(path_or_url: str, *, kind: str = "bin",
                         cache_path: Path = None) -> str:
    """Download analyzer /outputs asset and rehost on Supabase so overlay survives.

    Analyzer stores files under ephemeral /tmp — Render restarts wipe them, so
    retarget would 404 immediately. Permanent public URL after rehost.
    """
    src = _motion_output_url(path_or_url)
    if not src:
        return ""
    if SUPABASE_URL and src.startswith(f"{SUPABASE_URL}/storage/"):
        return src
    try:
        r = requests.get(src, timeout=180)
        r.raise_for_status()
        data = r.content
        if cache_path is not None:
            try:
                cache_path.parent.mkdir(parents=True, exist_ok=True)
                cache_path.write_bytes(data)
            except Exception:
                pass
        min_bytes = 1 if (kind == "json" or str(src).endswith(".json")) else 32
        if not data or len(data) < min_bytes:
            return src
        if kind == "json" or src.endswith(".json"):
            ext, ctype, folder = "json", "application/json", "motion_json"
        elif kind == "video" or src.endswith((".mp4", ".webm", ".mov")):
            ext, ctype, folder = "mp4", "video/mp4", "motion_vid"
        else:
            ext, ctype, folder = "bin", "application/octet-stream", "motion_bin"
        path = f"{folder}/{uuid.uuid4().hex}.{ext}"
        supabase.storage.from_("previews").upload(
            path, data,
            file_options={"content-type": ctype, "upsert": "true"},
        )
        return f"{SUPABASE_URL}/storage/v1/object/public/previews/{path}"
    except Exception as e:
        current_app.logger.warning("motion rehost failed %s: %s", src[:120], e)
        return src


def _rehost_motion_result(body: dict, *, job_id: str = "") -> dict:
    """Rewrite analyzer result paths to durable Supabase URLs."""
    if not isinstance(body, dict):
        return body
    out = dict(body)
    video_keys = (
        "background_video", "character_video",
        "character_1_video", "character_2_video",
        "skeleton_overlay",
    )
    json_keys = (
        "motion_data", "motion_data_1", "motion_data_2", "metadata",
        "stage", "perimeter_track",
    )
    for k in video_keys:
        if out.get(k):
            out[k] = _rehost_motion_asset(out[k], kind="video")
    track_cache = {"motion_data": "1", "motion_data_1": "1", "motion_data_2": "2"}
    for k in json_keys:
        if out.get(k):
            cache = None
            if job_id and k in track_cache:
                safe = re.sub(r"[^a-zA-Z0-9_-]", "", job_id)[:32]
                cache = _MOTION_JOB_DIR / f"{safe}_motion_{track_cache[k]}.json"
            out[k] = _rehost_motion_asset(out[k], kind="json", cache_path=cache)
    # Absolute URLs so the browser / retarget never depend on analyzer host
    for k in list(out.keys()):
        if (
            k.endswith("_video")
            or k.startswith("motion_data")
            or k in ("metadata", "skeleton_overlay", "stage", "perimeter_track")
        ):
            if out.get(k) and not str(out[k]).startswith("http"):
                out[k] = _motion_output_url(out[k])
    return out


@shop_bp.route("/studios/percfectmotion/retarget", methods=["POST"])
@login_required
def motion_retarget():
    """Plug roster character(s) into an analyzed performance — they mimic the upload.

    CPU retarget: background plate + motion_data landmarks + keyed roster cutouts.
    No cloud video model, no GPU. Async job.
    """
    reset_daily_if_needed(current_user.id)
    res = supabase.table("users").select(
        "picture_credits,video_credits,videos_today"
    ).eq("id", current_user.id).single().execute()
    user_data = res.data

    raw_ids = [i.strip() for i in request.form.get("character_ids", "").split(",") if i.strip()]
    if len(raw_ids) < 1:
        return jsonify({"error": "Pick at least 1 roster character to plug into the video."}), 400
    if len(raw_ids) > 2:
        return jsonify({"error": "Retarget supports 1–2 characters."}), 400

    # Coerce numeric ids (Postgres int) while keeping UUID strings intact
    ids = []
    for i in raw_ids:
        try:
            ids.append(int(i))
        except (TypeError, ValueError):
            ids.append(i)

    bg_path = (request.form.get("background_video") or "").strip()
    md1 = (request.form.get("motion_data") or request.form.get("motion_data_1") or "").strip()
    md2 = (request.form.get("motion_data_2") or "").strip()
    if not bg_path or not md1:
        return jsonify({
            "error": "Missing analysis outputs. Upload a video and wait for capture to finish first.",
        }), 400

    dual = len(ids) == 2
    if dual and not md2:
        # Soft: allow single-track overlay with first character only
        dual = False
        ids = ids[:1]

    try:
        duration_sec = float(request.form.get("duration_sec") or 6)
    except (TypeError, ValueError):
        duration_sec = 6.0
    duration_sec = max(1.0, min(45.0, duration_sec))

    from motion_retarget import estimate_retarget_credits
    cost = estimate_retarget_credits(duration_sec, VIDEO_CREDITS_PER_SECOND)
    bal = _user_credits(user_data)
    if not current_user.is_admin and bal < cost:
        return jsonify({
            "error": (
                f"Retarget needs {cost} credits for this clip — you have {bal}. "
                "Buy credits or redeem a coupon."
            ),
            "needed": cost,
            "have": bal,
        }), 402

    if dual and len({str(x) for x in ids}) < 2:
        return jsonify({"error": "Pick two different roster characters for dual overlay."}), 400

    cres = supabase.table("characters").select("*").in_("id", ids).eq(
        "user_id", current_user.id
    ).execute()
    rows = {str(c["id"]): c for c in (cres.data or [])}
    raw_vids = [v.strip() for v in (request.form.get("character_version_ids") or "").split(",")]
    while len(raw_vids) < len(ids):
        raw_vids.append("")
    char_payload = []
    for idx, i in enumerate(ids):
        c = rows.get(str(i))
        if not c:
            return jsonify({
                "error": f"Could not load character id={i} from your roster. Re-pick from Library.",
            }), 400
        look = _resolve_character_version(c, raw_vids[idx] or None)
        primary = look.get("primary_image_url")
        if not primary:
            return jsonify({
                "error": f"Could not load character id={i} from your roster. Re-pick from Library.",
            }), 400
        char_payload.append({
            "id": c["id"],
            "name": c.get("name"),
            "primary_image_url": primary,
            "images": look.get("images") or [primary],
            "version_id": look.get("id") or "v1",
            "motion_profile": c.get("motion_profile") or _default_motion_profile(),
        })

    # Prefer absolute durable URLs (already rehosted after extract when possible)
    bg_url = bg_path if bg_path.startswith("http") else _motion_output_url(bg_path)
    md1_url = md1 if md1.startswith("http") else _motion_output_url(md1)
    md2_url = None
    if dual and md2:
        md2_url = md2 if md2.startswith("http") else _motion_output_url(md2)

    payload = {
        "characters": char_payload,
        "background_video": bg_url,
        "motion_data": md1_url,
        "motion_data_2": md2_url,
        "duration_sec": duration_sec,
        "fps": request.form.get("fps") or None,
        "analysis_job_id": (request.form.get("analysis_job_id") or "").strip() or None,
        "cost": cost,
        "is_admin": current_user.is_admin,
    }
    return jsonify(async_payload(enqueue(studio_jobs, current_user.id, "motion_retarget", payload)))


@shop_bp.route("/studios/percfectmotion/build-character-preview", methods=["POST"])
@login_required
def motion_build_character_preview():
    """Step 1: first front photo only · 1 credit. User reviews before the 50-credit pack."""
    reset_daily_if_needed(current_user.id)
    res = supabase.table("users").select(
        "picture_credits,video_credits,images_today"
    ).eq("id", current_user.id).single().execute()
    u = res.data or {}
    bal = credit_balance(u)
    if not current_user.is_admin and bal < 1:
        return jsonify({
            "error": f"First photo needs 1 credit — you have {bal}.",
            "needed": 1,
            "have": bal,
        }), 402

    char_video = (request.form.get("character_video") or "").strip()
    if not char_video:
        return jsonify({"error": "Missing character extract video."}), 400
    name = (request.form.get("name") or "Motion Character").strip()[:80]
    gender = (request.form.get("gender") or "").strip()

    # Prefer durable URL if already absolute (rehosted extract)
    cv = char_video if char_video.startswith("http") else _motion_output_url(char_video)
    payload = {
        "character_video": cv,
        "name": name,
        "gender": gender,
        "is_admin": current_user.is_admin,
    }
    return jsonify(async_payload(
        enqueue(studio_jobs, current_user.id, "motion_build_character_preview", payload)
    ))


@shop_bp.route("/studios/percfectmotion/build-character", methods=["POST"])
@login_required
def motion_build_character():
    """Step 2: approved front → sides + back + 360 · CHARACTER_PACK_CREDIT_COST credits.

    Only call after user liked the preview photo — avoids wasting 50 credits on bad fronts.
    """
    reset_daily_if_needed(current_user.id)
    res = supabase.table("users").select(
        "picture_credits,video_credits,images_today"
    ).eq("id", current_user.id).single().execute()
    u = res.data or {}
    pack_cost = CHARACTER_PACK_CREDIT_COST
    bal = credit_balance(u)
    if not current_user.is_admin and bal < pack_cost:
        return jsonify({
            "error": (
                f"Full pack (sides + back + 360) needs {pack_cost} credits — you have {bal}. "
                "Buy credits or redeem a coupon code."
            ),
            "needed": pack_cost,
            "have": bal,
        }), 402

    primary = (request.form.get("primary_image_url") or request.form.get("url") or "").strip()
    if not primary:
        return jsonify({
            "error": "Approve a first photo first (generate preview, then Approve pack).",
        }), 400
    name = (request.form.get("name") or "Motion Character").strip()[:80]
    gender = (request.form.get("gender") or "").strip()
    prompt = (request.form.get("prompt") or "").strip()
    seed_url = (request.form.get("seed_url") or "").strip()
    seed_urls_raw = (request.form.get("seed_urls") or "").strip()
    seed_urls = [s for s in seed_urls_raw.split(",") if s.strip()] if seed_urls_raw else []

    payload = {
        "primary_image_url": primary,
        "prompt": prompt,
        "name": name,
        "gender": gender,
        "seed_url": seed_url,
        "seed_urls": seed_urls,
        "is_admin": current_user.is_admin,
    }
    return jsonify(async_payload(enqueue(studio_jobs, current_user.id, "motion_build_character", payload)))


@shop_bp.route("/studios/percfectmotion/save-background", methods=["POST"])
@login_required
def motion_save_background():
    """Background plate → Studio photo fill-in-the-blanks → library Backgrounds + Arena.

    1 credit. Result is tagged for /api/my-library Backgrounds and Arena drag-drop.
    """
    reset_daily_if_needed(current_user.id)
    res = supabase.table("users").select(
        "picture_credits,video_credits,images_today"
    ).eq("id", current_user.id).single().execute()
    u = res.data or {}
    if not current_user.is_admin and credit_balance(u) < 1:
        return jsonify({
            "error": "Filling a background needs 1 credit.",
            "needed": 1,
            "have": credit_balance(u),
        }), 402

    bg_video = (request.form.get("background_video") or "").strip()
    if not bg_video:
        return jsonify({"error": "Missing background extract video."}), 400

    payload = {
        "background_video": _motion_output_url(bg_video),
        "is_admin": current_user.is_admin,
        "label": (request.form.get("label") or "Motion scene").strip()[:80],
    }
    return jsonify(async_payload(enqueue(studio_jobs, current_user.id, "motion_save_background", payload)))


STREETS_USER_AGENT = (
    "PercfectAI-GlobeSelect/1.0 (https://percfectai.com; support@percfectproposal.com)"
)
STREETS_BROWSER_UA = (
    "Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) AppleWebKit/537.36 "
    "(KHTML, like Gecko) Chrome/120.0.0.0 Safari/537.36"
)
STREETS_CAPTURE_WIDTH = 1280
STREETS_CAPTURE_HEIGHT = 720
STREETS_MIN_IMAGE_BYTES = 8000
STREETS_PREVIEW_WIDTH = 960
STREETS_PREVIEW_HEIGHT = 540
STREETS_PREVIEW_MIN_BYTES = 2500
_streets_chromium_ready = False


def _ensure_streets_chromium():
    """Install/locate Chromium on Render if the Docker layer was missed."""
    global _streets_chromium_ready
    if _streets_chromium_ready:
        return

    browsers_path = os.environ.get("PLAYWRIGHT_BROWSERS_PATH", "").strip()
    if browsers_path and browsers_path != "0":
        root = Path(browsers_path)
        if root.exists() and any(root.glob("chromium-*/chrome-linux/chrome")):
            _streets_chromium_ready = True
            return

    import subprocess
    import sys

    if not browsers_path:
        os.environ["PLAYWRIGHT_BROWSERS_PATH"] = "0"
    try:
        from playwright._impl._driver import compute_driver_executable

        driver = compute_driver_executable()
        subprocess.run(
            [sys.executable, driver, "install", "chromium"],
            check=False,
            capture_output=True,
            timeout=180,
        )
    except Exception:
        subprocess.run(
            [sys.executable, "-m", "playwright", "install", "chromium"],
            check=False,
            capture_output=True,
            timeout=180,
        )
    _streets_chromium_ready = True


def _streets_parse_view(data: dict):
    mode = (data.get("mode") or "streetview").strip().lower()
    if mode not in ("streetview", "street", "pano", ""):
        return None, ("Only Street View is allowed — no map or satellite.", 400)
    try:
        lat = float(data.get("lat"))
        lng = float(data.get("lng"))
    except (TypeError, ValueError):
        return None, ("Invalid map coordinates.", 400)
    heading = max(0, min(360, float(data.get("heading", 34))))
    pitch = max(-90, min(90, float(data.get("pitch", 10))))
    fov = max(10, min(120, float(data.get("fov", 90))))
    pano = (data.get("pano") or "").strip() or None
    return {
        "lat": lat,
        "lng": lng,
        "heading": heading,
        "pitch": pitch,
        "fov": fov,
        "pano": pano,
    }, None


def _streets_static_capture(data: dict, *, preview: bool = False):
    """Street View Static API — same pose as Maps JS iframe (second API key)."""
    if not GOOGLE_MAPS_SNAP_KEY:
        return None, None

    view, err = _streets_parse_view(data)
    if err:
        return None, err

    w = STREETS_PREVIEW_WIDTH if preview else STREETS_CAPTURE_WIDTH
    h = STREETS_PREVIEW_HEIGHT if preview else STREETS_CAPTURE_HEIGHT
    min_bytes = STREETS_PREVIEW_MIN_BYTES if preview else STREETS_MIN_IMAGE_BYTES
    params = {
        "size": f"{w}x{h}",
        "heading": view["heading"],
        "pitch": view["pitch"],
        "fov": view["fov"],
        "source": "outdoor",
        "key": GOOGLE_MAPS_SNAP_KEY,
    }
    if view["pano"]:
        params["pano"] = view["pano"]
    else:
        params["location"] = f"{view['lat']},{view['lng']}"

    try:
        resp = requests.get(
            "https://maps.googleapis.com/maps/api/streetview",
            params=params,
            timeout=45,
        )
    except requests.exceptions.RequestException:
        return None, ("Could not reach Google Street View Static API.", 502)

    if resp.status_code != 200 or not resp.content:
        return None, (
            "Snap demo key failed — enable Street View Static API on GOOGLE_MAPS_SNAP_DEMO_KEY.",
            400,
        )
    if len(resp.content) < min_bytes:
        return None, (
            "No Street View here — drag pegman to a blue street or try another spot.",
            400,
        )
    return resp.content, None


def _streets_capture(data: dict, *, preview: bool = False):
    """Demo key 2 — Street View Static API, same pose as iframe panorama."""
    image_bytes, err = _streets_static_capture(data, preview=preview)
    if image_bytes:
        return image_bytes, None
    if err:
        return None, err
    return None, (
        "Add GOOGLE_MAPS_SNAP_DEMO_KEY on Render (Street View Static API demo key).",
        503,
    )


def _streets_streetview_url(lat: float, lng: float, heading: float, pitch: float, fov: float) -> str:
    params = urllib.parse.urlencode({
        "api": "1",
        "map_action": "pano",
        "viewpoint": f"{lat},{lng}",
        "heading": heading,
        "pitch": pitch,
        "fov": fov,
    })
    return f"https://www.google.com/maps/@?{params}"


def _page_is_streetview(page) -> bool:
    """True only when Playwright landed on a panorama, not map/satellite."""
    url = (page.url or "").lower()
    if "map_action=pano" in url:
        return True
    if re.search(r"3a,\d+y", url) or "1e3" in url or "!1e1" in url or "!2e10" in url:
        return True
    try:
        if page.locator("canvas.widget-scene-canvas, #scene canvas, .widget-scene, canvas").count() > 0:
            return True
    except Exception:
        pass
    return False


def _streets_playwright_capture(data: dict, *, preview: bool = False):
    """Playwright fallback when GOOGLE_MAPS_SNAP_KEY is not configured."""
    view, err = _streets_parse_view(data)
    if err:
        return None, err
    lat, lng = view["lat"], view["lng"]
    heading, pitch, fov = view["heading"], view["pitch"], view["fov"]
    url = _streets_streetview_url(lat, lng, heading, pitch, fov)

    try:
        from playwright.sync_api import sync_playwright
    except ImportError:
        return None, ("Playwright is not available on the server.", 503)

    _ensure_streets_chromium()
    cap_w = STREETS_PREVIEW_WIDTH if preview else STREETS_CAPTURE_WIDTH
    cap_h = STREETS_PREVIEW_HEIGHT if preview else STREETS_CAPTURE_HEIGHT
    min_bytes = STREETS_PREVIEW_MIN_BYTES if preview else STREETS_MIN_IMAGE_BYTES
    jpeg_q = 78 if preview else 88
    wait_ms = 5500 if preview else 7000

    last_err = ("Could not capture Street View — try again.", 500)
    for attempt in range(2):
        browser = None
        try:
            with sync_playwright() as pw:
                browser = pw.chromium.launch(
                    headless=True,
                    args=[
                        "--disable-blink-features=AutomationControlled",
                        "--no-sandbox",
                        "--disable-dev-shm-usage",
                    ],
                )
                context = browser.new_context(
                    viewport={"width": cap_w, "height": cap_h},
                    user_agent=STREETS_BROWSER_UA,
                    locale="en-US",
                )
                page = context.new_page()
                page.goto(url, wait_until="domcontentloaded", timeout=60_000)
                page.wait_for_timeout(wait_ms if attempt == 0 else wait_ms + 4000)
                if not _page_is_streetview(page):
                    last_err = (
                        "Street View only — no coverage at this spot. "
                        "Search a city street or famous landmark.",
                        400,
                    )
                    browser.close()
                    continue
                page.evaluate("""() => {
                    document.querySelectorAll(
                        'header, [role="banner"], .scene-footer, #minimap, .app-viewcard-strip'
                    ).forEach(el => { el.style.visibility = 'hidden'; });
                }""")
                page.wait_for_timeout(400)
                image_bytes = page.screenshot(type="jpeg", quality=jpeg_q)
                browser.close()
                browser = None
                if image_bytes and len(image_bytes) >= min_bytes:
                    return image_bytes, None
                last_err = (
                    "No Street View here — search a city street or famous landmark.",
                    400,
                )
        except Exception as exc:
            current_app.logger.exception("Street View capture failed: %s", exc)
            if browser:
                try:
                    browser.close()
                except Exception:
                    pass
            last_err = ("Could not capture Street View — try again.", 500)
    return None, last_err


def _streets_capture_via_worker(data: dict, *, preview: bool = False):
    """Run Playwright in a child process so gunicorn does not fight the browser."""
    import subprocess
    import sys
    import tempfile

    with tempfile.NamedTemporaryFile("w", suffix=".json", delete=False) as tmp:
        json.dump(data, tmp)
        payload_path = tmp.name
    cmd = [sys.executable, str(Path(__file__).resolve().parent / "scripts" / "street_capture_worker.py")]
    if preview:
        cmd.append("--preview")
    cmd.append(payload_path)
    try:
        proc = subprocess.run(cmd, capture_output=True, text=True, timeout=150)
        raw = (proc.stdout or "").strip()
        if not raw:
            current_app.logger.error("Street worker empty output stderr=%s", proc.stderr[:500])
            return None, ("Could not capture Street View — try again.", 500)
        result = json.loads(raw)
        if result.get("error"):
            return None, (result["error"], int(result.get("status", 500)))
        image_b64 = result.get("image_b64")
        if not image_b64:
            return None, ("Could not capture Street View — try again.", 500)
        return base64.b64decode(image_b64), None
    except subprocess.TimeoutExpired:
        return None, ("Street View capture timed out — try again.", 504)
    except Exception as exc:
        current_app.logger.exception("Street worker failed: %s", exc)
        return None, ("Could not capture Street View — try again.", 500)
    finally:
        try:
            os.unlink(payload_path)
        except OSError:
            pass


@shop_bp.route("/studios/percfect-globe-snap")
@shop_bp.route("/studios/percfect-globe-snap/<path:_unused>")
def percfect_globe_snap_hidden(_unused=None):
    """Globe Snap hidden — kept in repo only; not linked anywhere."""
    abort(404)


@shop_bp.route("/studios/take-it-to-the-streets")
@shop_bp.route("/studios/take-it-to-the-streets/<path:_unused>")
def take_it_to_the_streets_redirect(_unused=None):
    """Retired — Globe Select lives on The Arena."""
    return redirect(url_for("character_shop.percfect_arena"))


@shop_bp.route("/studios/percfectcharacter/arena/street-picker")
def arena_street_picker():
    """Google Maps JS iframe picker; snap uses GOOGLE_MAPS_SNAP_KEY (Static API)."""
    return render_template(
        "arena_street_picker.html",
        maps_iframe_key=GOOGLE_MAPS_IFRAME_KEY,
        maps_configured=bool(GOOGLE_MAPS_IFRAME_KEY),
        snap_configured=bool(GOOGLE_MAPS_SNAP_KEY),
    )


@shop_bp.route("/studios/percfectcharacter/arena/street-search")
def arena_street_search():
    q = (request.args.get("q") or "").strip()
    if len(q) < 2:
        return jsonify([])
    try:
        resp = requests.get(
            "https://nominatim.openstreetmap.org/search",
            params={"q": q, "format": "json", "limit": 6},
            headers={"User-Agent": STREETS_USER_AGENT},
            timeout=12,
        )
        return jsonify(resp.json()), resp.status_code
    except requests.exceptions.RequestException:
        return jsonify({"error": "Place search unavailable — try again."}), 502


@shop_bp.route("/studios/percfectcharacter/arena/street-preview")
def arena_street_preview():
    """Server-rendered Street View preview (Google blocks iframe embed)."""
    data = {
        "lat": request.args.get("lat"),
        "lng": request.args.get("lng"),
        "heading": request.args.get("heading", 34),
        "pitch": request.args.get("pitch", 10),
        "fov": request.args.get("fov", 90),
        "mode": "streetview",
    }
    image_bytes, err = _streets_capture(data, preview=True)
    if err:
        return jsonify({"error": err[0]}), err[1]
    return Response(image_bytes, mimetype="image/jpeg")


@shop_bp.route("/studios/percfectcharacter/arena/street-capture", methods=["POST"])
def arena_street_capture():
    data = request.get_json(silent=True) or {}
    image_bytes, err = _streets_capture(data, preview=False)
    if err:
        return jsonify({"error": err[0]}), err[1]
    b64 = base64.b64encode(image_bytes).decode("ascii")
    return jsonify({
        "image": f"data:image/jpeg;base64,{b64}",
        "filename": "globe-select.jpg",
    })


@shop_bp.route("/studios/percfectcharacter/arena/generate", methods=["POST"])
@login_required
def arena_generate():
    reset_daily_if_needed(current_user.id)
    res = supabase.table("users").select("picture_credits,video_credits,videos_today").eq("id", current_user.id).single().execute()
    user_data = res.data

    ids = [i.strip() for i in request.form.get("character_ids", "").split(",") if i.strip()]
    action = request.form.get("action", "")
    if len(ids) < 2:
        return jsonify({"error": "Pick at least 2 characters."}), 400
    if len(ids) > 3:
        return jsonify({"error": "The Arena supports up to 3 characters."}), 400

    bg_mode = request.form.get("bg_mode", "none")
    scene = None
    bg_image = None
    if bg_mode == "preset":
        preset = ARENA_BG_BY_KEY.get(request.form.get("bg_preset", ""))
        if preset:
            scene = preset.get("scene")
            bg_image = _load_background_image(preset["key"])
    elif bg_mode == "text":
        scene = request.form.get("bg_text", "").strip() or None
    elif bg_mode == "upload":
        f = request.files.get("bg_file")
        if f and f.filename:
            try:
                bg_image = _load_image_any(_file_to_data_uri(f))
            except Exception:
                return jsonify({"error": "Couldn't read that background image."}), 400

    custom_action = (request.form.get("custom_action") or request.form.get("custom_prompt") or "").strip()
    if not action and custom_action:
        action = "custom"
    if not action:
        return jsonify({"error": "Pick an interaction or write a custom one."}), 400
    if (action or "").strip().lower() == "custom":
        if len(custom_action) < 8:
            return jsonify({"error": "Describe your custom interaction (a short sentence is enough)."}), 400
        if len(custom_action) > 500:
            custom_action = custom_action[:500]

    try:
        duration = int(request.form.get("duration", 6))
    except (TypeError, ValueError):
        duration = 6
    duration = max(5, min(15, duration))
    adult_surcharge = arena_adult_surcharge(action)
    cost = video_cost(duration) + adult_surcharge
    bal = _user_credits(user_data)
    if not current_user.is_admin and bal < cost:
        err_extra = f" (+{adult_surcharge})" if adult_surcharge else ""
        return jsonify({
            "error": f"This needs {cost} credits ({duration}s @ {VIDEO_CREDITS_PER_SECOND}/sec{err_extra}) — "
                     f"you have {bal}. Buy credits or redeem a coupon code.",
        }), 402

    cres = supabase.table("characters").select("*").in_("id", ids).eq("user_id", current_user.id).execute()
    rows = {str(c["id"]): c for c in (cres.data or [])}
    prompt, picked_action = arena_action_prompt(
        action, scene, rows=rows, ids=ids, custom_action=custom_action,
    )
    if not prompt:
        return jsonify({"error": "Pick an interaction or write a custom one."}), 400
    # Optional extra direction on top of a preset (not used for full custom)
    if (action or "").strip().lower() != "custom":
        extra = (request.form.get("custom_prompt") or "").strip()
        if extra and extra != custom_action:
            prompt = f"{prompt} Additional direction: {extra[:300]}"

    raw_vids = [v.strip() for v in (request.form.get("character_version_ids") or "").split(",")]
    primaries = _primaries_for_ids(rows, ids, raw_vids)
    if len(primaries) != len(ids):
        return jsonify({"error": "One or more characters could not be loaded."}), 400

    try:
        composite = composite_on_background(primaries, bg_image) if bg_image is not None \
            else composite_characters(primaries)
    except Exception as e:
        return jsonify({"error": str(e)}), 500

    payload = {
        "prompt": prompt,
        "composite": _persist_data_uri(composite),
        "duration": duration,
        "cost": cost,
        "is_admin": current_user.is_admin,
    }
    if is_lewd_random_action(action):
        payload["lewd_pick"] = picked_action
    job_id = enqueue(studio_jobs, current_user.id, "arena", payload)
    resp = async_payload(job_id)
    if is_lewd_random_action(action):
        resp["lewd_pick"] = picked_action
    return jsonify(resp)




@shop_bp.route("/percfectstudios/princess-batch", methods=["POST"])
@login_required
def princess_batch():
    """Legacy alias — same as perchance-generate (Playwright removed)."""
    return perchance_generate()



