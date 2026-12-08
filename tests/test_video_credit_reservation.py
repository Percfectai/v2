"""Video jobs take their price before spending provider money; unknown models and short wallets are refused.
Fake database only: no network, no Supabase, no real generation. Run:  pytest tests/test_video_credit_reservation.py"""
import os, sys, threading
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

import pytest
import credit_wallet as cw
import studio_task_handlers as sth


class _Res:
    def __init__(self, data): self.data = data


class FakeDB:
    """users table with compare-and-set updates (update ... where id=? and credits=?), like Postgres."""
    def __init__(self, rows, race=None):
        self.rows = {k: dict(v) for k, v in rows.items()}
        self.lock = threading.Lock()
        self.race = race  # called once between a select and the next update, to simulate another writer
        self.generations = []

    def table(self, name):
        return _Q(self, name)


class _Q:
    def __init__(self, db, name):
        self.db, self.name, self.op, self.cols, self.vals, self.f, self.is_single = db, name, None, None, None, [], False

    def select(self, cols="*"): self.op, self.cols = "select", cols; return self
    def update(self, vals): self.op, self.vals = "update", dict(vals); return self
    def insert(self, vals): self.op, self.vals = "insert", vals; return self
    def eq(self, c, v): self.f.append((c, "eq", v)); return self
    def is_(self, c, v): self.f.append((c, "is", v)); return self
    def single(self): self.is_single = True; return self
    def limit(self, n): return self

    def _match(self, row):
        for c, k, v in self.f:
            if k == "eq" and row.get(c) != v: return False
            if k == "is" and row.get(c) is not None: return False
        return True

    def execute(self):
        db = self.db
        with db.lock:
            if self.name != "users":
                if self.op == "insert": db.generations.append(self.vals)
                return _Res([])
            hits = [r for r in db.rows.values() if self._match(r)]
            if self.op == "select":
                data = [{c: r.get(c) for c in self.cols.split(",")} for r in hits]
                if db.race and self.is_single:
                    cb, db.race = db.race, None
                    cb(db)
                return _Res(data[0] if self.is_single and data else data)
            if self.op == "update":
                for r in hits: r.update(self.vals)
                return _Res([dict(r) for r in hits])
        return _Res([])


class FakeApp:
    EXTEND_SECONDS = 6
    CHARACTER_SPIN_DURATION_SEC = 6
    CHARACTER_PACK_CREDIT_COST = 56

    def __init__(self, db, fail=False, free_video=True):
        self.supabase, self.fail, self.calls = db, fail, 0
        self.spends = []

    def video_cost(self, s, n=0): return cw.video_cost(s, n)
    def generate_video_xai(self, *a, **k):
        self.calls += 1
        if self.fail: raise Exception("provider refused")
        return {"url": "https://x/v.mp4"}
    def extend_video_xai(self, *a, **k): return self.generate_video_xai()
    def _persist_video(self, u): return u
    def _apply_spend(self, *a, **k):  # the old end-of-job charge must never run for a prepaid job
        self.spends.append(a); return True


@pytest.fixture
def env(monkeypatch):
    def make(credits, **kw):
        db = FakeDB({7: {"id": 7, "credits": credits, "picture_credits": credits, "video_credits": 0, "videos_today": 0}},
                    race=kw.pop("race", None))
        app = FakeApp(db, **kw)
        monkeypatch.setattr(sth, "_app", lambda: app)
        monkeypatch.setattr(sth, "_job_media_key", lambda: "k")
        # Normal videos fall back to SpicyAPI's xAI model when xAI direct fails; never touch the network here.
        def _spicy_video(*a, **k):
            raise Exception("spicy fallback refused too")
        monkeypatch.setattr(sth, "_generate_video_spicyapi_xai", _spicy_video)
        import video_chains
        monkeypatch.setattr(video_chains, "insert_video_generation", lambda *a, **k: {"id": 1, "chain_id": "c"})
        return db, app
    return make


def bal(db): return db.rows[7]["credits"]


# ---- the wallet helpers ----
def test_reserve_takes_from_fresh_balance_and_refuses_when_short():
    db = FakeDB({7: {"id": 7, "credits": 100, "picture_credits": 100, "video_credits": 0}})
    assert cw.reserve_credits(db, 7, 57) == (True, 43)
    assert cw.reserve_credits(db, 7, 57) == (False, 43)       # 43 < 57: refused, nothing taken
    assert bal(db) == 43


def test_reserve_rereads_when_the_balance_moves_under_it():
    def other_writer(db): db.rows[7].update(credits=60, picture_credits=60)   # a purchase/another job lands mid-way
    db = FakeDB({7: {"id": 7, "credits": 100, "picture_credits": 100, "video_credits": 0}}, race=other_writer)
    assert cw.reserve_credits(db, 7, 57) == (True, 3)           # charged from 60, not the stale 100
    assert bal(db) == 3


def test_legacy_wallet_columns_and_refund():
    db = FakeDB({7: {"id": 7, "credits": None, "picture_credits": 30, "video_credits": 40}})
    assert cw.reserve_credits(db, 7, 57) == (True, 13)
    assert cw.add_credits(db, 7, 57) == 70


def test_parallel_reservations_never_overspend():
    db = FakeDB({7: {"id": 7, "credits": 100, "picture_credits": 100, "video_credits": 0}})
    out = []
    ts = [threading.Thread(target=lambda: out.append(cw.reserve_credits(db, 7, 40)[0])) for _ in range(10)]
    [t.start() for t in ts]; [t.join() for t in ts]
    assert sum(out) == 2 and bal(db) == 20


# ---- jobs ----
VIDEO = {"prompt": "p", "duration": 6, "cost": 48}


def test_video_with_too_few_credits_is_refused_before_the_provider_runs(env):
    db, app = env(10)
    with pytest.raises(Exception, match="Not enough credits"):
        sth.TASK_HANDLERS["video"](7, dict(VIDEO))
    assert app.calls == 0 and bal(db) == 10


def test_video_with_enough_credits_is_charged_once_up_front(env):
    db, app = env(100)
    out = sth.TASK_HANDLERS["video"](7, dict(VIDEO))
    assert out["charged"] == 48 and bal(db) == 52 and app.spends == [] and app.calls == 1
    assert db.rows[7]["videos_today"] == 1


def test_failed_video_is_refunded(env):
    db, app = env(100, fail=True)
    with pytest.raises(Exception, match="provider refused"):
        sth.TASK_HANDLERS["video"](7, dict(VIDEO))
    assert bal(db) == 100 and db.rows[7]["videos_today"] == 0


def test_two_videos_started_together_cannot_both_run_on_credits_for_one(env):
    db, app = env(60)
    res = []
    def go():
        try: sth.TASK_HANDLERS["video"](7, dict(VIDEO)); res.append("ok")
        except Exception as e: res.append(str(e)[:20])
    ts = [threading.Thread(target=go) for _ in range(6)]
    [t.start() for t in ts]; [t.join() for t in ts]
    assert res.count("ok") == 1 and app.calls == 1 and bal(db) == 12


def test_a_client_sent_prepaid_flag_is_ignored(env):
    db, app = env(10)
    with pytest.raises(Exception, match="Not enough credits"):
        sth.TASK_HANDLERS["video"](7, dict(VIDEO, _prepaid=48))
    assert app.calls == 0


def test_admin_is_charged_like_a_user(env):
    # Owner rule 2026-12-08: no free generations — admins pay P×4 like anyone else.
    # With no credits the admin is refused before the provider runs, same as a user.
    db, app = env(0)
    with pytest.raises(Exception, match="Not enough credits"):
        sth.TASK_HANDLERS["video"](7, dict(VIDEO, is_admin=True))
    assert app.calls == 0 and bal(db) == 0
    # With credits, the admin is charged up front exactly like a user.
    db, app = env(100)
    out = sth.TASK_HANDLERS["video"](7, dict(VIDEO, is_admin=True))
    assert out["charged"] == 48 and bal(db) == 52 and app.calls == 1 and app.spends == []


def test_extend_battle_cards_fight_spin_each_refused_when_short(env):
    for kind, payload in [
        ("extend", {"prompt": "p", "video_url": "u", "secs": 6, "cost": 120}),
        ("arena", {"prompt": "p", "composite": "c", "duration": 6, "cost": 48, "source": "battle_cards"}),
        ("fight", {"character_ids": ["1", "2"], "cost": 48}),
        ("api_video", {"prompt": "p", "duration": 6, "cost": 48}),
    ]:
        db, app = env(5)
        with pytest.raises(Exception, match="Not enough credits"):
            sth.TASK_HANDLERS[kind](7, dict(payload))
        assert app.calls == 0 and bal(db) == 5, kind


def test_battle_cards_charged_on_success_and_refunded_on_failure(env):
    p = {"prompt": "p", "composite": "c", "duration": 10, "cost": 80, "source": "battle_cards"}
    db, app = env(200)
    db.table("generations")
    out = sth.TASK_HANDLERS["arena"](7, dict(p))
    assert out["charged"] == 80 and bal(db) == 120
    db, app = env(200, fail=True)
    with pytest.raises(Exception): sth.TASK_HANDLERS["arena"](7, dict(p))
    assert bal(db) == 200


def test_spin_free_only_when_pack_included(env, monkeypatch):
    spin = sth.TASK_HANDLERS["spin"]
    assert getattr(spin, "_prepaid_wrapper", False)
    db, app = env(5)
    with pytest.raises(Exception, match="Not enough credits"):
        spin(7, {"char_id": 1, "cost": 48, "duration": 6})
    # pack_included (route already validated it and charged the pack) is the ONLY free case.
    # Owner rule 2026-12-08: admins are NOT free — they pay the spin price like a user.
    monkeypatch.setattr(sth, "_app", lambda: app)
    assert sth._cost_spin(app, {"char_id": 1, "pack_included": True}) == 0
    assert sth._cost_spin(app, {"char_id": 1, "is_admin": True}) == 48
    assert sth._cost_spin(app, {"char_id": 1}) == 48


def test_every_video_kind_is_wrapped_exactly_once():
    for k in sth._PREPAID_KINDS:
        f = sth.TASK_HANDLERS[k]
        assert f._prepaid_wrapper and not getattr(f.__wrapped__, "_prepaid_wrapper", False), k
    sth._install_prepaid_kinds()  # a second install must not double-wrap (double charge)
    assert not getattr(sth.TASK_HANDLERS["video"].__wrapped__, "_prepaid_wrapper", False)


def test_pack_without_video_is_refunded(env, monkeypatch):
    db, app = env(600)
    def fake_motion(uid, payload):
        assert payload["_prepaid"] == 500
        return {"charged": 0}            # the 360 never rendered, so nothing is kept
    wrapped = sth._prepaid("motion_build_character", fake_motion, sth._cost_motion_pack, {"videos_today": 1}, False)
    app.CHARACTER_PACK_CREDIT_COST = 500
    wrapped(7, {})
    assert bal(db) == 600


# ---- Spicy (Videos page tiers) ----
import studio_jobs_spicy as sj
_REAL_GRANT = cw._grant_credits
_REAL_CREATE = sj._create   # other test files swap sj._create out; put the real one back for these
from flask import Flask


@pytest.fixture
def spicy(monkeypatch):
    def make(credits):
        db = FakeDB({7: {"id": 7, "credits": credits, "picture_credits": credits, "video_credits": 0}})
        flask_app = Flask("t"); flask_app.supabase = db
        monkeypatch.setattr(sj, "_create", _REAL_CREATE)
        monkeypatch.setattr(cw, "_grant_credits", _REAL_GRANT)
        monkeypatch.setattr(sj, "_clean_refs", lambda payload, uid=None: ["https://r/1.png"])
        started = []
        monkeypatch.setattr(sj.spicy_keys, "use_key_labeled", lambda: ("k1", "key"))
        monkeypatch.setattr(sj, "settle_user_tasks", lambda uid: None)
        monkeypatch.setattr(sj, "_check_capacity", lambda uid: None)
        def fake_create(**k): started.append(k); return {"task_id": "t1"}
        monkeypatch.setattr(sj.spicy_media, "create_task_with_callback", fake_create)
        return db, flask_app, started
    return make


def test_spicy_default_lora_5s_480p_costs_57_and_is_refused_when_short(spicy):
    db, fa, started = spicy(56)
    with fa.app_context():
        with pytest.raises(sj.SpicyUserError, match="57 credits and you have 56"):
            sj.run_spicy_video(7, {"prompt": "x", "duration_seconds": 5, "resolution": "480p"})
    assert started == [] and bal(db) == 56


def test_spicy_enough_credits_charges_server_price_only(spicy):
    db, fa, started = spicy(100)
    with fa.app_context():
        out = sj.run_spicy_video(7, {"prompt": "x", "duration_seconds": 5, "resolution": "480p", "cost": 1, "credits": 0, "price": 0})
    assert out["credits"] == 57 and bal(db) == 43 and len(started) == 1


def test_spicy_all_tiers_have_a_positive_server_price_and_unknown_tier_is_refused(spicy):
    for tid in sj.VIDEO_TIER_MODELS:
        assert sj.video_quote(1, 5, "480p", tier_id=tid)["credits"] >= 1
    db, fa, started = spicy(10_000)
    with fa.app_context():
        with pytest.raises(sj.SpicyUserError, match="isn't available"):
            sj.run_spicy_video(7, {"prompt": "x", "tier_id": "free", "duration_seconds": 5})
    assert started == [] and bal(db) == 10_000


def test_spicy_expensive_tier_refused_on_a_balance_that_covers_the_cheap_one(spicy):
    db, fa, started = spicy(100)
    with fa.app_context():
        with pytest.raises(sj.SpicyUserError, match="credits"):
            sj.run_spicy_video(7, {"prompt": "x", "tier_id": "t1_high", "duration_seconds": 5, "resolution": "720p"})
    assert started == [] and bal(db) == 100


def test_spicy_provider_failure_gives_the_credits_back(spicy, monkeypatch):
    db, fa, started = spicy(100)
    def boom(**k): raise RuntimeError("down")
    monkeypatch.setattr(sj.spicy_media, "create_task_with_callback", boom)
    with fa.app_context():
        with pytest.raises(RuntimeError):
            sj.run_spicy_video(7, {"prompt": "x", "duration_seconds": 5, "resolution": "480p"})
    assert bal(db) == 100
