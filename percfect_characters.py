"""Blueprint: percfect_characters"""
from flask import Blueprint, request, jsonify, redirect, url_for, flash, render_template, current_app, session, Response, send_file, abort
from flask_login import login_required, current_user
import os
import re
import datetime
import json
import base64
import requests
from credit_wallet import _user_credits
bp = Blueprint("percfect_characters", __name__)

def init_app(app):
    if bp.name not in getattr(app, "blueprints", {}):
        app.register_blueprint(bp)

# ── Percfect Characters ───────────────────────────────────
def _load_bytes(url: str) -> bytes:
    if url.startswith("data:"):
        return base64.b64decode(url.split(",", 1)[1])
    r = requests.get(url, timeout=60)
    r.raise_for_status()
    return r.content


def _user_has_purchased(user_id) -> bool:
    """Admins always pass. has_purchased is optional on V2 schemas."""
    try:
        res = supabase.table("users").select("is_admin").eq("id", user_id).single().execute()
        d = res.data or {}
        if bool(d.get("is_admin")):
            return True
    except Exception:
        return False
    try:
        res = supabase.table("users").select("has_purchased").eq("id", user_id).single().execute()
        return bool((res.data or {}).get("has_purchased"))
    except Exception:
        return False


# Embedded in characters.images JSON when DB columns versions/active_version_id
# are missing (migration 20260710_character_versions.sql not applied yet).
VERSIONS_META_FLAG = "__percfect_versions__"


def _parse_versions_field(raw) -> list:
    if raw is None:
        return []
    if isinstance(raw, str):
        try:
            raw = json.loads(raw)
        except Exception:
            return []
    return raw if isinstance(raw, list) else []


def _split_images_field(raw):
    """Unpack shots + optional embedded version pack from characters.images.

    Returns (shot_urls: list[str], versions: list|None, active_version_id: str|None).
    Supports:
      - plain list of URL strings (legacy)
      - list of URLs + trailing meta dict {__percfect_versions__: true, versions, active_version_id}
      - dict {shots|images, versions, active_version_id}
    """
    if raw is None:
        return [], None, None
    if isinstance(raw, dict):
        shots = raw.get("shots") or raw.get("images") or []
        urls = [x for x in shots if isinstance(x, str) and x]
        vers = raw.get("versions")
        active = raw.get("active_version_id") or raw.get("active")
        return urls, (vers if isinstance(vers, list) else None), (str(active) if active else None)
    if not isinstance(raw, list):
        return [], None, None
    if raw and isinstance(raw[-1], dict) and raw[-1].get(VERSIONS_META_FLAG):
        meta = raw[-1]
        urls = [x for x in raw[:-1] if isinstance(x, str) and x]
        vers = meta.get("versions")
        active = meta.get("active_version_id") or meta.get("active")
        return urls, (vers if isinstance(vers, list) else None), (str(active) if active else None)
    return [x for x in raw if isinstance(x, str) and x], None, None


def _pack_images_field(shots, versions=None, active_version_id=None):
    """Store active look shots; when versions provided, append embed meta (no extra columns)."""
    urls = [x for x in (shots or []) if isinstance(x, str) and x]
    if not versions:
        return urls
    # Sanitize version image lists so we never nest meta objects
    clean_vers = []
    for v in versions:
        if not isinstance(v, dict):
            continue
        vimgs = [x for x in (v.get("images") or []) if isinstance(x, str) and x]
        primary = v.get("primary_image_url") or (vimgs[0] if vimgs else "")
        if not primary:
            continue
        clean_vers.append({
            "id": str(v.get("id") or f"v{len(clean_vers)+1}"),
            "label": (v.get("label") or v.get("id") or "Look")[:80],
            "images": vimgs if vimgs else [primary],
            "primary_image_url": primary,
            "spin_video_url": v.get("spin_video_url"),
            "created_at": v.get("created_at"),
        })
    meta = {
        VERSIONS_META_FLAG: True,
        "versions": clean_vers,
        "active_version_id": str(active_version_id or "v1"),
    }
    return urls + [meta]


def _hydrate_character_row(c: dict) -> dict:
    """Normalize a DB character row: plain shot list + versions/active from columns or embed."""
    if not c:
        return {}
    out = dict(c)
    shots, emb_vers, emb_active = _split_images_field(out.get("images"))
    out["images"] = shots
    col_vers = _parse_versions_field(out.get("versions"))
    if not col_vers and emb_vers:
        out["versions"] = emb_vers
    if not out.get("active_version_id") and emb_active:
        out["active_version_id"] = emb_active
    return out


def _character_versions(c: dict) -> list:
    """List of looks: v1 original + outfit versions. Always at least one entry."""
    if not c:
        return []
    c = _hydrate_character_row(c)
    vers = _parse_versions_field(c.get("versions"))
    cleaned = []
    for v in vers:
        if not isinstance(v, dict):
            continue
        vid = str(v.get("id") or "").strip() or f"v{len(cleaned)+1}"
        imgs = [x for x in (v.get("images") or []) if isinstance(x, str) and x]
        primary = v.get("primary_image_url") or (imgs[0] if imgs else "")
        if not primary and imgs:
            primary = imgs[0]
        if not primary:
            continue
        cleaned.append({
            "id": vid,
            "label": (v.get("label") or vid)[:80],
            "images": imgs if imgs else [primary],
            "primary_image_url": primary,
            "spin_video_url": v.get("spin_video_url"),
            "created_at": v.get("created_at"),
        })
    # Seed Original from top-level fields if missing
    if not any(v["id"] == "v1" for v in cleaned):
        primary = c.get("primary_image_url")
        imgs = [x for x in (c.get("images") or []) if isinstance(x, str) and x]
        if primary or imgs:
            cleaned.insert(0, {
                "id": "v1",
                "label": "Original",
                "images": imgs if imgs else ([primary] if primary else []),
                "primary_image_url": primary or (imgs[0] if imgs else None),
                "spin_video_url": c.get("spin_video_url"),
                "created_at": c.get("created_at"),
            })
    if not cleaned and c.get("primary_image_url"):
        cleaned = [{
            "id": "v1",
            "label": "Original",
            "images": [x for x in (c.get("images") or []) if isinstance(x, str) and x] or [c.get("primary_image_url")],
            "primary_image_url": c.get("primary_image_url"),
            "spin_video_url": c.get("spin_video_url"),
        }]
    return cleaned


def _resolve_character_version(c: dict, version_id: str = None) -> dict:
    """Active look for a character (images + primary + spin)."""
    c = _hydrate_character_row(c)
    vers = _character_versions(c)
    if not vers:
        shots = [x for x in (c.get("images") or []) if isinstance(x, str) and x]
        return {
            "id": "v1",
            "label": "Original",
            "images": shots,
            "primary_image_url": c.get("primary_image_url"),
            "spin_video_url": c.get("spin_video_url"),
        }
    want = (version_id or c.get("active_version_id") or "v1")
    want = str(want).strip()
    for v in vers:
        if str(v.get("id")) == want:
            return v
    return vers[0]


def _character_save_payload(shots, versions, active_version_id, primary=None, extra=None):
    """Build character update dicts: prefer real columns, always embed pack in images."""
    vers = list(versions or [])
    active_id = str(active_version_id or "v1")
    active = None
    for v in vers:
        if str(v.get("id")) == active_id:
            active = v
            break
    if active is None and vers:
        active = vers[0]
        active_id = str(active.get("id") or "v1")
    active = active or {}
    shot_list = [x for x in (shots or active.get("images") or []) if isinstance(x, str) and x]
    primary_url = primary or active.get("primary_image_url") or (shot_list[0] if shot_list else None)
    packed = _pack_images_field(shot_list, vers, active_id)
    base = {
        "images": packed,
        "primary_image_url": primary_url,
        "updated_at": datetime.datetime.now(datetime.timezone.utc).isoformat(),
    }
    if extra:
        base.update(extra)
    # Full payload includes columns (may fail if migration not applied)
    with_cols = {
        **base,
        "versions": vers,
        "active_version_id": active_id,
    }
    return with_cols, base


def _update_character_row(char_id, user_id, with_cols: dict, fallback: dict):
    """Update character; fall back when versions columns are missing.

    supabase-py 2.5.x: update().eq() returns SyncFilterRequestBuilder without .select().
    Always update then re-read the row.
    """
    def _do_update(payload: dict):
        supabase.table("characters").update(payload).eq("id", char_id).eq(
            "user_id", user_id
        ).execute()

    try:
        _do_update(with_cols)
    except Exception as e:
        current_app.logger.warning("character update with versions columns failed: %s", e)
        try:
            _do_update(fallback)
        except Exception as e2:
            current_app.logger.exception("character update fallback failed: %s", e2)
            return None
    try:
        row = (
            supabase.table("characters")
            .select("*")
            .eq("id", char_id)
            .eq("user_id", user_id)
            .maybe_single()
            .execute()
        )
        saved = row.data if row else None
    except Exception:
        saved = None
    if saved is not None:
        saved = dict(saved)
        if "versions" in with_cols:
            saved["versions"] = with_cols["versions"]
        if "active_version_id" in with_cols:
            saved["active_version_id"] = with_cols["active_version_id"]
    return saved


def _primaries_for_ids(rows: dict, ids: list, version_ids: list = None) -> list:
    """Resolve primary stills for character id list + optional parallel version ids."""
    vids = list(version_ids or [])
    while len(vids) < len(ids):
        vids.append("")
    out = []
    for idx, i in enumerate(ids):
        key = str(i)
        if key not in rows:
            continue
        look = _resolve_character_version(rows[key], vids[idx] or None)
        url = look.get("primary_image_url")
        if url:
            out.append(url)
    return out


def _serialize_character(c: dict) -> dict:
    c = _hydrate_character_row(c)
    mp = c.get("motion_profile") or {}
    if not isinstance(mp, dict) or not mp.get("anchor"):
        mp = _default_motion_profile()
    vers = _character_versions(c)
    active = _resolve_character_version(c, c.get("active_version_id"))
    active_imgs = [x for x in (active.get("images") or []) if isinstance(x, str) and x]
    if not active_imgs:
        active_imgs = [x for x in (c.get("images") or []) if isinstance(x, str) and x]
    raw_prompt = c.get("prompt") or ""
    display_prompt = user_facing_character_prompt(raw_prompt)
    progress = character_card_progress(
        c, gender=c.get("gender") or "", name=c.get("name") or "", char_id=c.get("id"),
    )
    return {
        "id": c.get("id"),
        "name": c.get("name"),
        "gender": c.get("gender"),
        # Active look (backward compatible fields) — always plain URL lists
        "images": active_imgs,
        "primary_image_url": active.get("primary_image_url") or c.get("primary_image_url"),
        "spin_video_url": active.get("spin_video_url") if active.get("spin_video_url") is not None else c.get("spin_video_url"),
        "versions": vers,
        "active_version_id": active.get("id") or "v1",
        "motion_profile": mp,
        # Never leak full engine / xAI templates to roster · profile · library
        "prompt": display_prompt,
        # Card progression (levels 1–4 · abilities unlock)
        "card_level": progress.get("level") or 1,
        "card_xp": progress.get("xp") or 0,
        "card_xp_to_next": progress.get("xp_to_next"),
        "card_abilities": progress.get("abilities") or [],
    }


@bp.route("/studios/percfectcharacter")
def percfect_character():
    """Character builder — full studio (base + library 📚 bottom-right). Mock shell at /characters-mock."""
    return percfect_character_legacy()


@bp.route("/studios/percfectcharacter-mock")
def percfect_character_mock():
    return render_template(
        "characters_live.html",
        user=_studio_user_credits(),
    )


@bp.route("/studios/percfectcharacter-legacy")
def percfect_character_legacy():
    user_data = None
    initial_characters = []
    if current_user.is_authenticated:
        reset_daily_if_needed(current_user.id)
        res = supabase.table("users").select(
            "picture_credits,video_credits,images_today,videos_today,is_admin"
        ).eq("id", current_user.id).single().execute()
        user_data = dict(res.data or {})
        user_data["has_purchased"] = bool(user_data.get("is_admin"))
        # Template badges: show unified wallet (one number for all studio spends)
        bal = _user_credits(user_data)
        user_data["picture_credits"] = bal
        user_data["video_credits"] = bal
        try:
            cres = supabase.table("characters").select("*").eq(
                "user_id", current_user.id
            ).order("created_at", desc=True).execute()
            initial_characters = []
            for c in (cres.data or []):
                try:
                    initial_characters.append(_serialize_character(c))
                except Exception as e:
                    current_app.logger.warning("serialize character %s failed: %s", c.get("id"), e)
        except Exception:
            current_app.logger.exception("character page initial roster load failed")
            initial_characters = []
    return render_template(
        "percfect_character.html",
        user=user_data,
        initial_characters=initial_characters,
        is_admin=bool(current_user.is_authenticated and current_user.is_admin),
        pack_cost=character_pack_credit_cost(),
        packages=CREDIT_PACKAGES,
        stripe_pk=os.getenv("STRIPE_PUBLISHABLE_KEY"),
    )


@bp.route("/studios/percfectcharacter/generate-one", methods=["POST"])
@login_required
def character_generate_one():
    """Step 1: generate a SINGLE shot for the user to approve.

    Percfect Precision (super_accuracy=1): **5 credits flat** — web-search portrait.
    Regular Generate: **1 credit flat** (one reference photo free).
    Characters allow **one** reference photo only (not multi-ref like Photos).
    """
    reset_daily_if_needed(current_user.id)
    res = supabase.table("users").select(
        "picture_credits,video_credits,images_today"
    ).eq("id", current_user.id).single().execute()
    u = res.data or {}
    bal = _user_credits(u)

    super_accuracy = str(request.form.get("super_accuracy") or "").strip().lower() in (
        "1", "true", "yes", "on",
    )
    description = request.form.get("description", "").strip()
    gender = request.form.get("gender", "").strip()
    provider = "xai"  # Characters always use the one built-in engine; no choice is offered

    # Characters product: max 1 reference photo
    ref_images = [] if super_accuracy else _get_form_reference_images(1)
    # Legacy single-field fallback
    if not ref_images and not super_accuracy:
        one = _get_form_image_url()
        if one:
            ref_images = [one]
    ref_images = [u for u in (ref_images or []) if u][:1]
    source_image = ref_images[0] if ref_images else None
    n_refs = len(ref_images)
    cost = character_generate_cost(n_refs, super_accuracy=super_accuracy)

    if not current_user.is_admin and bal < cost:
        return jsonify({
            "error": (
                f"{'Percfect Precision needs' if super_accuracy else 'You need'} {cost} "
                f"credit{'s' if cost != 1 else ''} — you have {bal}. "
                "Buy credits or redeem a coupon code."
            ),
            "needed": cost,
            "ref_count": n_refs,
            "percfect_precision": super_accuracy,
        }), 402

    # Precision may pass a seed already fetched (client inserted into ref slot)
    seed_image_url = (request.form.get("seed_image_url") or "").strip()
    search_query = (request.form.get("search_query") or "").strip()
    source_page_image = (request.form.get("source_page_image") or "").strip()

    if super_accuracy:
        # Prompt box text is Google-only (used on precision-seed). Generate needs seed photo
        # + gender; do not require description and do not pass it for xAI.
        if not seed_image_url and not description:
            return jsonify({
                "error": "Percfect Precision needs a name to search, or a seed photo already found.",
            }), 400
    elif not ref_images and not description:
        return jsonify({"error": "Upload photo(s) or describe your character."}), 400

    payload = {
        "source_image": source_image,
        "source_images": ref_images,
        # Precision gen: ignore frontend prompt text (empty). Seed step already searched.
        "description": "" if (super_accuracy and seed_image_url) else description,
        "gender": gender,
        "is_admin": current_user.is_admin,
        "super_accuracy": super_accuracy,
        "cost": cost,
        "ref_count": n_refs,
        "provider": provider,
        "seed_image_url": seed_image_url if super_accuracy else "",
        "search_query": search_query if super_accuracy else "",
        "source_page_image": source_page_image if super_accuracy else "",
    }
    return jsonify(async_payload(enqueue(studio_jobs, current_user.id, "character_one", payload)))


@bp.route("/studios/percfectcharacter/precision-seed", methods=["POST"])
@login_required
def character_precision_seed():
    """Percfect Precision step 1: search \"portrait of {name}\" → first usable seed URL.

    No charge. Client keeps seed in memory (magic), then auto-calls generate-one
    with super_accuracy=1 (5 credits).
    """
    description = request.form.get("description", "").strip()
    if not description:
        return jsonify({
            "error": "Percfect Precision needs the character name so we can search "
                     'for a picture of it. Type the name, then try again.',
        }), 400
    payload = {
        "description": description,
        "is_admin": current_user.is_admin,
    }
    return jsonify(
        async_payload(enqueue(studio_jobs, current_user.id, "character_precision_seed", payload))
    )


@bp.route("/studios/percfectcharacter/pack", methods=["POST"])
@login_required
def character_pack():
    """After preview approve: 360 video FIRST (6s 480p), then 4 stills from that video.

    Cost: 1 image credit + 1× video_cost(6). Preview (1st shot) already charged few credits.
    """
    reset_daily_if_needed(current_user.id)
    res = supabase.table("users").select(
        "picture_credits,video_credits,images_today,videos_today"
    ).eq("id", current_user.id).single().execute()
    u = res.data or {}

    primary = request.form.get("primary_image_url", "").strip()
    prompt = request.form.get("prompt", "").strip()
    gender = request.form.get("gender", "").strip()
    name = (request.form.get("name", "").strip() or "Unnamed Character")[:80]
    source_mode = request.form.get("source_mode", "describe").strip()
    if not primary:
        return jsonify({"error": "Generate a first shot first."}), 400

    pack_cost = character_pack_credit_cost()
    bal = _user_credits(u)
    if not current_user.is_admin and bal < pack_cost:
        return jsonify({
            "error": (
                f"Character pack needs {pack_cost} credits "
                f"(1 image + 6s video) — you have {bal}."
            ),
            "needed": pack_cost,
        }), 402

    payload = {
        "primary_image_url": primary,
        "prompt": prompt,
        "gender": gender,
        "name": name,
        "source_mode": source_mode,
        "is_admin": current_user.is_admin,
        "pack_cost": pack_cost,
    }
    return jsonify(async_payload(enqueue(studio_jobs, current_user.id, "character_pack", payload)))


@bp.route("/studios/percfectcharacter/finalize", methods=["POST"])
@login_required
def character_finalize():
    """Legacy: image-edit L/R/back. Prefer /pack (360 first → snapshot 4 from video)."""
    reset_daily_if_needed(current_user.id)
    res = supabase.table("users").select(
        "picture_credits,video_credits,images_today"
    ).eq("id", current_user.id).single().execute()
    u = res.data or {}

    primary = request.form.get("primary_image_url", "").strip()
    prompt = request.form.get("prompt", "").strip()
    gender = request.form.get("gender", "").strip()
    name = (request.form.get("name", "").strip() or "Unnamed Character")[:80]
    source_mode = request.form.get("source_mode", "describe").strip()
    if not primary:
        return jsonify({"error": "Approve a shot first."}), 400

    pack_cost = character_pack_credit_cost()
    bal = _user_credits(u)
    if not current_user.is_admin and bal < pack_cost:
        return jsonify({
            "error": f"You need {pack_cost} credits for the full character — you have {bal}.",
            "needed": pack_cost,
        }), 402

    # Prefer new pack path (360 first, then stills from video)
    payload = {
        "primary_image_url": primary,
        "prompt": prompt,
        "gender": gender,
        "name": name,
        "source_mode": source_mode,
        "is_admin": current_user.is_admin,
        "pack_cost": pack_cost,
    }
    return jsonify(async_payload(enqueue(studio_jobs, current_user.id, "character_pack", payload)))


@bp.route("/studios/percfectcharacter/refine", methods=["POST"])
@login_required
def character_refine():
    """Fix one of the 4 profile shots from a text note (e.g. 'ponytail not hair down').
    Edits just that pose; the frontend re-runs generate-spin afterward. Costs 1 image credit."""
    reset_daily_if_needed(current_user.id)
    res = supabase.table("users").select(
        "picture_credits,video_credits,images_today"
    ).eq("id", current_user.id).single().execute()
    u = res.data or {}

    char_id = request.form.get("character_id", "").strip()
    correction = request.form.get("correction", "").strip()
    try:
        slot = int(request.form.get("slot", "-1"))
    except ValueError:
        slot = -1
    if not correction:
        return jsonify({"error": "Describe what to change."}), 400

    cres = supabase.table("characters").select("*").eq("id", char_id).eq("user_id", current_user.id).maybe_single().execute()
    char = cres.data if cres else None
    if not char:
        return jsonify({"error": "Character not found."}), 404
    images = char.get("images") or []
    if slot < 0 or slot >= len(images):
        return jsonify({"error": "Pick which photo to fix."}), 400

    bal = _user_credits(u)
    if not current_user.is_admin and bal < 1:
        return jsonify({"error": f"You need 1 credit — you have {bal}. Buy credits or redeem a coupon code.", "needed": 1}), 402

    payload = {
        "char_id": char_id,
        "correction": correction,
        "slot": slot,
        "is_admin": current_user.is_admin,
    }
    return jsonify(async_payload(enqueue(studio_jobs, current_user.id, "character_refine", payload)))


@bp.route("/studios/percfectcharacter/restyle", methods=["POST"])
@login_required
def character_restyle():
    """Version 2+ on the same player card (outfit / look · 10 credits).

    Always full look — no separate prop tier (users just build another Version).
    Use /split-version for a separate card + 360 (30).
    """
    reset_daily_if_needed(current_user.id)
    res = supabase.table("users").select(
        "picture_credits,video_credits,images_today"
    ).eq("id", current_user.id).single().execute()
    u = res.data or {}

    char_id = request.form.get("character_id", "").strip()
    change = (
        request.form.get("change")
        or request.form.get("outfit")
        or request.form.get("adjust")
        or ""
    ).strip()
    if not change:
        return jsonify({
            "error": "Describe the new outfit (e.g. red leather jacket and boots).",
        }), 400

    cres = (
        supabase.table("characters")
        .select("id,primary_image_url")
        .eq("id", char_id if not str(char_id).isdigit() else int(char_id))
        .eq("user_id", current_user.id)
        .limit(1)
        .execute()
    )
    char = (cres.data or [None])[0]
    if not char or not char.get("primary_image_url"):
        # retry raw id if coerce path missed
        try:
            cres2 = (
                supabase.table("characters")
                .select("id,primary_image_url")
                .eq("id", int(char_id) if str(char_id).isdigit() else char_id)
                .eq("user_id", current_user.id)
                .limit(1)
                .execute()
            )
            char = (cres2.data or [None])[0]
        except Exception:
            char = None
    if not char or not char.get("primary_image_url"):
        return jsonify({"error": "Character not found."}), 404

    # Always full Version look (10) — prop/light tier removed
    cost = VERSION_FULL_COST
    bal = _user_credits(u)
    if not current_user.is_admin and bal < cost:
        return jsonify({
            "error": f"New outfit needs {cost} credits — you have {bal}. Buy credits or redeem a coupon code.",
            "needed": cost,
        }), 402

    try:
        cid = int(char_id)
    except (TypeError, ValueError):
        cid = char_id
    payload = {
        "char_id": cid,
        "change": change,
        "outfit": change,
        "tier": "full",
        "cost": cost,
        "is_admin": current_user.is_admin,
    }
    return jsonify(async_payload(enqueue(studio_jobs, current_user.id, "character_restyle", payload)))


@bp.route("/studios/percfectcharacter/split-version", methods=["POST"])
@login_required
def character_split_version():
    """Promote active (or chosen) Version look → NEW separate player card + 360 spin.

    Costs VERSION_SPLIT_COST (30). Original character and its Version list stay untouched.
    """
    reset_daily_if_needed(current_user.id)
    res = supabase.table("users").select(
        "picture_credits,video_credits,images_today,videos_today"
    ).eq("id", current_user.id).single().execute()
    u = res.data or {}
    bal = _user_credits(u)
    cost = VERSION_SPLIT_COST
    if not current_user.is_admin and bal < cost:
        return jsonify({
            "error": (
                f"Separate player card needs {cost} credits — you have {bal}. "
                "This clones the active outfit and builds its own 360° spin."
            ),
            "needed": cost,
        }), 402

    char_id = request.form.get("character_id", "").strip()
    version_id = (request.form.get("version_id") or "").strip() or None
    try:
        cid = int(char_id) if str(char_id).isdigit() else char_id
    except (TypeError, ValueError):
        cid = char_id

    payload = {
        "char_id": cid,
        "version_id": version_id,
        "cost": cost,
        "is_admin": current_user.is_admin,
        "name": (request.form.get("name") or "").strip()[:80],
    }
    return jsonify(async_payload(enqueue(studio_jobs, current_user.id, "character_split_version", payload)))


@bp.route("/studios/percfectcharacter/generate-spin", methods=["POST"])
@login_required
def character_generate_spin():
    reset_daily_if_needed(current_user.id)
    res = supabase.table("users").select(
        "picture_credits,video_credits,videos_today"
    ).eq("id", current_user.id).single().execute()
    user_data = res.data or {}

    char_id = request.form.get("character_id", "").strip()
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
        return jsonify({"error": "Character not found."}), 404
    if not char.get("primary_image_url"):
        return jsonify({"error": "This character has no image."}), 400

    # Pack path (4 angles + 360): frontend sends pack_included=1 after approve —
    # spin is part of the pack gate; do not charge a second full video fee or 402
    # right after finalize spent angle credits.
    pack_raw = (request.form.get("pack_included") or request.form.get("pack") or "").strip().lower()
    pack_included = pack_raw in ("1", "true", "yes", "on")

    # Spin is 6s video → unified rate (credits per second)
    duration = CHARACTER_SPIN_DURATION_SEC
    cost = 0 if (pack_included or current_user.is_admin) else video_cost(duration)
    bal = _user_credits(user_data)
    if not current_user.is_admin and not pack_included and bal < cost:
        return jsonify({
            "error": f"360° spin needs {cost} credits ({VIDEO_CREDITS_PER_SECOND}/sec × {duration}s) — you have {bal}.",
            "needed": cost,
        }), 402

    # Ensure primary is publicly fetchable before queueing (fixes pack 360 after angles)
    try:
        fixed = _public_image_url_for_xai(char.get("primary_image_url") or "")
        if fixed and fixed != char.get("primary_image_url"):
            supabase.table("characters").update({"primary_image_url": fixed}).eq("id", cid).execute()
    except Exception as e:
        current_app.logger.warning("spin primary rehost skip: %s", e)

    payload = {
        "char_id": cid,
        # pack_included → skip wallet debit inside handle_spin (same as admin)
        "is_admin": bool(current_user.is_admin or pack_included),
        "cost": cost,
        "duration": duration,
        "pack_included": pack_included,
    }
    return jsonify(async_payload(enqueue(studio_jobs, current_user.id, "spin", payload)))


@bp.route("/studios/percfectcharacter/edit", methods=["POST"])
@login_required
def character_edit():
    """Rename / gender / prompt — free. Version 2 appearance goes through /restyle."""
    raw_id = request.form.get("character_id", "").strip()
    if not raw_id:
        return jsonify({"error": "Missing character id."}), 400
    try:
        char_id = int(raw_id)
    except (TypeError, ValueError):
        char_id = raw_id

    try:
        cres = (
            supabase.table("characters")
            .select("*")
            .eq("id", char_id)
            .eq("user_id", current_user.id)
            .limit(1)
            .execute()
        )
        char = (cres.data or [None])[0]
    except Exception as e:
        current_app.logger.exception("character edit load failed")
        return jsonify({"error": f"Could not load character: {e}"}), 500
    if not char:
        return jsonify({"error": "Character not found."}), 404

    updates = {}
    name = request.form.get("name", "").strip()
    gender = request.form.get("gender", "").strip()
    adjust = (
        request.form.get("adjust", "").strip()
        or request.form.get("change", "").strip()
        or request.form.get("outfit", "").strip()
    )
    if "prompt" in request.form:
        updates["prompt"] = (request.form.get("prompt") or "").strip()[:2000]
    if name:
        updates["name"] = name[:80]
    if gender:
        updates["gender"] = gender

    if adjust:
        # Version 2+ on same character — always full look (10 credits)
        reset_daily_if_needed(current_user.id)
        ures = supabase.table("users").select(
            "picture_credits,video_credits,images_today"
        ).eq("id", current_user.id).single().execute()
        u = ures.data or {}
        cost = VERSION_FULL_COST
        bal = _user_credits(u)
        if not current_user.is_admin and bal < cost:
            return jsonify({
                "error": f"New outfit needs {cost} credits — you have {bal}.",
                "needed": cost,
            }), 402
        payload = {
            "char_id": char_id,
            "change": adjust,
            "outfit": adjust,
            "adjust": adjust,
            "tier": "full",
            "cost": cost,
            "name": name,
            "gender": gender,
            "is_admin": current_user.is_admin,
        }
        return jsonify(async_payload(enqueue(studio_jobs, current_user.id, "character_restyle", payload)))

    if not updates:
        return jsonify({"error": "Nothing to update. Type a name, then Save name."}), 400

    bare = dict(updates)
    try:
        supabase.table("characters").update(bare).eq("id", char_id).eq(
            "user_id", current_user.id
        ).execute()
    except Exception as e:
        current_app.logger.warning("character edit failed, retry without updated_at: %s", e)
        bare2 = {k: v for k, v in bare.items() if k != "updated_at"}
        try:
            supabase.table("characters").update(bare2).eq("id", char_id).eq(
                "user_id", current_user.id
            ).execute()
        except Exception as e2:
            current_app.logger.exception("character name/edit update failed")
            err = str(e2)
            if "select" in err.lower():
                err = "Could not save name (database update). Try again or hard-refresh."
            return jsonify({"error": err}), 500

    try:
        reread = (
            supabase.table("characters")
            .select("*")
            .eq("id", char_id)
            .eq("user_id", current_user.id)
            .limit(1)
            .execute()
        )
        saved = (reread.data or [None])[0]
    except Exception:
        saved = None
    if not saved:
        saved = dict(char)
        saved.update(updates)

    if updates.get("name"):
        saved = dict(saved)
        saved["name"] = updates["name"]

    try:
        character = _serialize_character(saved)
    except Exception:
        character = {
            "id": saved.get("id") or char_id,
            "name": saved.get("name") or updates.get("name") or "Unnamed",
            "gender": saved.get("gender"),
            "images": [x for x in (saved.get("images") or []) if isinstance(x, str)],
            "primary_image_url": saved.get("primary_image_url"),
            "spin_video_url": saved.get("spin_video_url"),
            "versions": [],
            "active_version_id": "v1",
            "prompt": saved.get("prompt"),
        }
    if updates.get("name"):
        character["name"] = updates["name"]
    return jsonify({"ok": True, "character": character})


@bp.route("/studios/percfectcharacter/characters")
@login_required
def character_list():
    """Same roster as library — never 500 the whole list if one row is messy."""
    try:
        res = (
            supabase.table("characters")
            .select("*")
            .eq("user_id", current_user.id)
            .order("created_at", desc=True)
            .execute()
        )
    except Exception as e:
        current_app.logger.exception("character_list select failed")
        return jsonify({"characters": [], "error": str(e)[:200]}), 500
    chars = []
    for c in (res.data or []):
        try:
            chars.append(_serialize_character(c))
        except Exception as e:
            current_app.logger.warning("serialize character %s failed: %s", c.get("id"), e)
            # Minimal safe row so Arena/Motion still see the character
            chars.append({
                "id": c.get("id"),
                "name": c.get("name") or "Unnamed",
                "gender": c.get("gender"),
                "images": c.get("images") or [],
                "primary_image_url": c.get("primary_image_url"),
                "spin_video_url": c.get("spin_video_url"),
                "versions": [{
                    "id": "v1",
                    "label": "Original",
                    "images": c.get("images") or [],
                    "primary_image_url": c.get("primary_image_url"),
                    "spin_video_url": c.get("spin_video_url"),
                }] if c.get("primary_image_url") else [],
                "active_version_id": "v1",
                "motion_profile": _default_motion_profile(),
            })
    return jsonify({"characters": chars, "can_download": _user_has_purchased(current_user.id)})


@bp.route("/studios/percfectcharacter/delete", methods=["POST"])
@login_required
def character_delete():
    body = request.get_json(silent=True) or {}
    char_id = (
        request.form.get("character_id")
        or body.get("character_id")
        or body.get("id")
        or ""
    )
    char_id = str(char_id).strip()
    if not char_id:
        return jsonify({"error": "character_id required"}), 400
    try:
        supabase.table("characters").delete().eq("id", char_id).eq("user_id", current_user.id).execute()
    except Exception as e:
        current_app.logger.exception("character_delete failed")
        return jsonify({"error": str(e)[:200]}), 500
    return jsonify({"ok": True})


@bp.route("/studios/percfectcharacter/set-version", methods=["POST"])
@login_required
def character_set_version():
    """Switch active outfit version on a character (v1 original / v2+ looks)."""
    body = request.get_json(silent=True) or {}
    char_id = str(body.get("character_id") or request.form.get("character_id") or "").strip()
    version_id = str(body.get("version_id") or request.form.get("version_id") or "").strip()
    if not char_id or not version_id:
        return jsonify({"error": "character_id and version_id required."}), 400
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
        return jsonify({"error": "Character not found."}), 404
    char = _hydrate_character_row(char)
    vers = _character_versions(char)
    look = next((v for v in vers if str(v.get("id")) == str(version_id)), None)
    if not look:
        return jsonify({"error": f"Version {version_id} not found on this character."}), 404
    shots = [x for x in (look.get("images") or []) if isinstance(x, str) and x]
    with_cols, fallback = _character_save_payload(
        shots,
        vers,
        look.get("id") or version_id,
        primary=look.get("primary_image_url"),
    )
    saved = _update_character_row(cid, current_user.id, with_cols, fallback)
    if not saved:
        return jsonify({"error": "Could not switch version."}), 500
    return jsonify({"ok": True, "character": _serialize_character(saved), "version_id": look.get("id")})


@bp.route("/studios/percfectcharacter/download/<int:char_id>")
@login_required
def character_download(char_id):
    import zipfile, re
    cres = supabase.table("characters").select("*").eq("id", char_id).eq("user_id", current_user.id).maybe_single().execute()
    char = cres.data if cres else None
    if not char:
        return jsonify({"error": "Character not found."}), 404
    if not _user_has_purchased(current_user.id):
        return jsonify({"error": "Buy credits to unlock downloading your character pack."}), 402

    name = (char.get("name") or "character").strip() or "character"
    safe = re.sub(r"[^A-Za-z0-9 _-]", "", name).strip().replace(" ", "_") or "character"
    images = char.get("images") or []

    buf = BytesIO()
    with zipfile.ZipFile(buf, "w", zipfile.ZIP_DEFLATED) as z:
        z.writestr(f"{safe}/info.txt",
                   f"Name: {name}\nGender: {char.get('gender','')}\nPrompt: {char.get('prompt','')}\n")
        for i, url in enumerate(images, 1):
            try:
                z.writestr(f"{safe}/shot{i}.jpg", _load_bytes(url))
            except Exception:
                pass
        spin = char.get("spin_video_url")
        if spin:
            try:
                z.writestr(f"{safe}/{safe}_360.mp4", _load_bytes(spin))
            except Exception:
                pass
    buf.seek(0)
    return Response(buf.getvalue(), mimetype="application/zip",
                    headers={"Content-Disposition": f'attachment; filename="{safe}.zip"'})



