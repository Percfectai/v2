"""Card Shop — buy official cards with credits.

Path: Build → Cards → Card Shop (/studios/card-shop)

UNDER CONSTRUCTION — catalog is empty until cards are marked shop_visible.
"""
from flask import Blueprint, jsonify, render_template, request, current_app
from flask_login import login_required, current_user
from app_shared import supabase
import json

bp = Blueprint("card_shop", __name__)

DEFAULT_PRICE = 250  # credits


def init_app(app):
    if bp.name not in getattr(app, "blueprints", {}):
        app.register_blueprint(bp)


def _catalog() -> list:
    """Cards marked shop_visible in the official catalog."""
    try:
        from card_shop import _load_official_card_catalog
        cat = _load_official_card_catalog()
    except Exception:
        cat = {"characters": []}
    out = []
    for c in cat.get("characters") or []:
        if not isinstance(c, dict) or not c.get("id"):
            continue
        if c.get("shop_visible") is not True:
            continue
        price = int(c.get("price_credits") if c.get("price_credits") is not None else DEFAULT_PRICE)
        out.append({
            "id": str(c["id"]),
            "name": c.get("name") or "Card",
            "price_credits": price,
            "image_url": (c.get("image_url") or "").strip(),
            "blurb": c.get("blurb") or "",
        })
    return out


def _user_deck(user_id) -> list:
    try:
        res = supabase.table("users").select("card_deck").eq("id", user_id).single().execute()
        raw = (res.data or {}).get("card_deck")
        if isinstance(raw, list):
            return [str(x) for x in raw]
        if isinstance(raw, str) and raw.strip():
            return json.loads(raw) if raw.startswith("[") else [x.strip() for x in raw.split(",") if x.strip()]
    except Exception:
        pass
    return []


def _save_deck(user_id, deck: list) -> bool:
    try:
        supabase.table("users").update({"card_deck": deck}).eq("id", user_id).execute()
        return True
    except Exception:
        return False


def _balance(user_id) -> int:
    try:
        res = supabase.table("users").select("picture_credits,video_credits,credits").eq("id", user_id).single().execute()
        row = res.data or {}
        if row.get("credits") is not None:
            return int(row["credits"] or 0)
        return int(row.get("picture_credits") or 0) + int(row.get("video_credits") or 0)
    except Exception:
        return 0


def _charge(user_id, amount: int) -> bool:
    try:
        from credit_wallet import add_credits_update
        res = supabase.table("users").select("*").eq("id", user_id).single().execute()
        update = add_credits_update(res.data or {}, -amount)
        supabase.table("users").update(update).eq("id", user_id).execute()
        return True
    except Exception:
        return False


@bp.route("/studios/card-shop")
@bp.route("/shop/cards")
def card_shop_page():
    """Card Shop — under construction until catalog is populated."""
    cards = _catalog()
    owned = _user_deck(current_user.id) if current_user.is_authenticated else []
    bal = _balance(current_user.id) if current_user.is_authenticated else 0
    return render_template(
        "under_construction.html",
        product="Card Shop",
        cards=cards,
        owned=owned,
        balance=bal,
        logged_in=current_user.is_authenticated,
    )


@bp.route("/api/card-shop")
def card_shop_api():
    return jsonify({"cards": _catalog(), "count": len(_catalog())})


@bp.route("/api/card-shop/buy", methods=["POST"])
@login_required
def card_shop_buy():
    """Buy a card with credits."""
    body = request.get_json(silent=True) or {}
    card_id = str(body.get("card_id") or "").strip()
    if not card_id:
        return jsonify({"error": "Pick a card."}), 400

    cards = {c["id"]: c for c in _catalog()}
    card = cards.get(card_id)
    if not card:
        return jsonify({"error": "That card is not for sale."}), 404

    deck = _user_deck(current_user.id)
    if card_id in deck:
        return jsonify({"ok": True, "already": True, "message": f"You already own {card['name']}."})

    price = card["price_credits"]
    bal = _balance(current_user.id)
    if not current_user.is_admin and bal < price:
        return jsonify({"error": f"{card['name']} costs {price} credits. You have {bal}."}), 402

    if not current_user.is_admin and price > 0:
        if not _charge(current_user.id, price):
            return jsonify({"error": "Could not charge credits."}), 402

    deck.append(card_id)
    if not _save_deck(current_user.id, deck):
        return jsonify({"error": "Purchase failed — deck not saved."}), 500

    return jsonify({
        "ok": True,
        "card": card["name"],
        "charged": 0 if current_user.is_admin else price,
        "balance": _balance(current_user.id),
        "message": f"Purchased {card['name']}.",
    })
