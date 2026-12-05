"""Blueprint: character_shop"""
from flask import Blueprint, request, jsonify, redirect, url_for, flash, render_template, current_app, session, Response, send_file, abort
from flask_login import login_required, current_user
import os
import re
import datetime
import json
import base64
import requests
bp = Blueprint("character_shop", __name__)

def init_app(app):
    if bp.name not in getattr(app, "blueprints", {}):
        app.register_blueprint(bp)

# ── Premade character shop (buy finished characters with credits) ──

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


@bp.route("/studios/character-shop")
@bp.route("/studios/premade-characters")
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


@bp.route("/api/character-shop")
@bp.route("/studios/character-shop/list")
def character_shop_api():
    catalog = _shop_catalog()
    listings = [char_shop.public_listing_view(x) for x in char_shop.active_listings(catalog)]
    return jsonify({
        "listings": listings,
        "count": len(listings),
        "max_listings": int(catalog.get("max_listings") or char_shop.SHOP_MAX_DEFAULT),
        "default_price_credits": int(catalog.get("default_price_credits") or char_shop.SHOP_PRICE_DEFAULT),
    })


@bp.route("/api/character-shop/buy", methods=["POST"])
@bp.route("/studios/character-shop/buy", methods=["POST"])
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


@bp.route("/api/character-shop/admin/publish", methods=["POST"])
@bp.route("/studios/character-shop/admin/publish", methods=["POST"])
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


@bp.route("/api/character-shop/admin/unlist", methods=["POST"])
@bp.route("/studios/character-shop/admin/unlist", methods=["POST"])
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


@bp.route("/studios/percfectcharacter/arena")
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


@bp.route("/api/motion-health")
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


@bp.route("/api/analyze-motion", methods=["POST"])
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


@bp.route("/api/calibrate-stage", methods=["POST", "GET"])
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


@bp.route("/api/motion-data/<job_id>")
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


@bp.route("/api/analyze-motion/status/<job_id>")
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


@bp.route("/studios/percfectmotion")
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


@bp.route("/studios/percfectmotion/generate", methods=["POST"])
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


@bp.route("/studios/percfectmotion/my-motions")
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


@bp.route("/studios/percfectmotion/retarget", methods=["POST"])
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


@bp.route("/studios/percfectmotion/build-character-preview", methods=["POST"])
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


@bp.route("/studios/percfectmotion/build-character", methods=["POST"])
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


@bp.route("/studios/percfectmotion/save-background", methods=["POST"])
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


@bp.route("/studios/percfect-globe-snap")
@bp.route("/studios/percfect-globe-snap/<path:_unused>")
def percfect_globe_snap_hidden(_unused=None):
    """Globe Snap hidden — kept in repo only; not linked anywhere."""
    abort(404)


@bp.route("/studios/take-it-to-the-streets")
@bp.route("/studios/take-it-to-the-streets/<path:_unused>")
def take_it_to_the_streets_redirect(_unused=None):
    """Retired — Globe Select lives on The Arena."""
    return redirect(url_for("character_shop.percfect_arena"))


@bp.route("/studios/percfectcharacter/arena/street-picker")
def arena_street_picker():
    """Google Maps JS iframe picker; snap uses GOOGLE_MAPS_SNAP_KEY (Static API)."""
    return render_template(
        "arena_street_picker.html",
        maps_iframe_key=GOOGLE_MAPS_IFRAME_KEY,
        maps_configured=bool(GOOGLE_MAPS_IFRAME_KEY),
        snap_configured=bool(GOOGLE_MAPS_SNAP_KEY),
    )


@bp.route("/studios/percfectcharacter/arena/street-search")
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


@bp.route("/studios/percfectcharacter/arena/street-preview")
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


@bp.route("/studios/percfectcharacter/arena/street-capture", methods=["POST"])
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


@bp.route("/studios/percfectcharacter/arena/generate", methods=["POST"])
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




@bp.route("/percfectstudios/princess-batch", methods=["POST"])
@login_required
def princess_batch():
    """Legacy alias — same as perchance-generate (Playwright removed)."""
    return perchance_generate()



