"""
credits_migration.py — one-time switch from 10-cent credits to 1-cent credits.

Every balance (picture_credits, video_credits) and every free-credit promo code
in the database is multiplied by 10, exactly once.

Lock + progress live in one promo_codes row (code is UNIQUE, row is inactive so
it can never be redeemed):
  code            = MIGRATION_CODE
  description     = "running" | "done"
  uses_count      = last users.id converted (resume point)
Only the process that inserts that row runs the automatic pass. If a pass is
interrupted, POST /admin/credits-migration (admin only) resumes from uses_count.
"""
from __future__ import annotations

import logging
import threading

log = logging.getLogger("credits_migration")

MIGRATION_CODE = "SYSMIGRATECENTSV1"
FACTOR = 10
_run_lock = threading.Lock()


def _lock_row(sb):
    res = sb.table("promo_codes").select("id,description,uses_count").eq("code", MIGRATION_CODE).limit(1).execute()
    return (res.data or [None])[0]


def _claim(sb) -> bool:
    """True only for the first process to insert the lock row."""
    try:
        sb.table("promo_codes").insert({
            "code": MIGRATION_CODE,
            "description": "running",
            "image_credits": 0,
            "video_credits": 0,
            "max_uses": 0,
            "uses_count": 0,
            "active": False,
        }).execute()
        return True
    except Exception:
        return False


def _convert(sb) -> dict:
    row = _lock_row(sb)
    if not row:
        return {"ok": False, "error": "lock row missing"}
    if row.get("description") == "done":
        return {"ok": True, "status": "done"}
    last_id = int(row.get("uses_count") or 0)
    converted = 0
    while True:
        batch = (
            sb.table("users").select("id,picture_credits,video_credits")
            .gt("id", last_id).order("id").limit(200).execute().data or []
        )
        if not batch:
            break
        for u in batch:
            uid = int(u["id"])
            sb.table("users").update({
                "picture_credits": int(u.get("picture_credits") or 0) * FACTOR,
                "video_credits": int(u.get("video_credits") or 0) * FACTOR,
            }).eq("id", uid).execute()
            # progress after every user, so a crash never converts anyone twice
            sb.table("promo_codes").update({"uses_count": uid}).eq("code", MIGRATION_CODE).execute()
            last_id = uid
            converted += 1
    # free-credit promo codes stored in the DB (canonical ones are synced from code)
    promos = sb.table("promo_codes").select("id,code,image_credits,video_credits").neq("code", MIGRATION_CODE).execute().data or []
    for p in promos:
        sb.table("promo_codes").update({
            "image_credits": int(p.get("image_credits") or 0) * FACTOR,
            "video_credits": int(p.get("video_credits") or 0) * FACTOR,
        }).eq("id", p["id"]).execute()
    sb.table("promo_codes").update({"description": "done"}).eq("code", MIGRATION_CODE).execute()
    log.warning("credits-to-cents migration finished: %s users this pass", converted)
    return {"ok": True, "status": "done", "converted_this_pass": converted}


def run_once_on_startup(sb) -> None:
    """Called at app start. Converts only if this process wins the lock."""
    def _go():
        with _run_lock:
            try:
                if _claim(sb):
                    _convert(sb)
            except Exception:
                log.exception("credits-to-cents migration failed; resume from /admin/credits-migration")
    threading.Thread(target=_go, name="credits-migration", daemon=True).start()


def resume(sb) -> dict:
    """Admin resume after an interrupted pass. Safe to call any time."""
    with _run_lock:
        row = _lock_row(sb)
        if not row:
            if not _claim(sb):
                return {"ok": False, "error": "could not claim lock"}
        return _convert(sb)


def status(sb) -> dict:
    row = _lock_row(sb)
    if not row:
        return {"ok": True, "status": "not started"}
    return {"ok": True, "status": row.get("description"), "last_user_id": row.get("uses_count")}
