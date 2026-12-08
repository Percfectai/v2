"""Failed Spicy tasks refund exactly once, whether the webhook or the settle sweep gets there first.
Fake database only: no network, no Supabase. Run:  pytest tests/test_spicy_callback_refund.py"""
import os, sys
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

import pytest
from flask import Flask

import credit_wallet as cw
import spicy_callback as cb
import studio_jobs_spicy as sj

_REAL_GRANT = cw._grant_credits


class _Res:
    def __init__(self, data): self.data = data


class FakeDB:
    def __init__(self, credits, charged, status="pending"):
        self.t = {
            "users": [{"id": 7, "credits": credits, "picture_credits": credits, "video_credits": 0}],
            "spicy_tasks": [{"task_id": "t1", "user_id": 7, "status": status, "charged": charged, "kind": "video"}],
        }
        self.break_users_update = False

    def table(self, name): return _Q(self, name)


class _Q:
    def __init__(self, db, name): self.db, self.name, self.op, self.vals, self.f, self.one = db, name, None, None, [], False
    def select(self, cols="*", **k): self.op = "select"; return self
    def update(self, v): self.op, self.vals = "update", dict(v); return self
    def insert(self, v): self.op, self.vals = "insert", v; return self
    def eq(self, c, v): self.f.append(lambda r, c=c, v=v: r.get(c) == v); return self
    def gt(self, c, v): self.f.append(lambda r, c=c, v=v: (r.get(c) or 0) > v); return self
    def is_(self, c, v): self.f.append(lambda r, c=c: r.get(c) is None); return self
    def gte(self, c, v): return self
    def limit(self, n): return self
    def single(self): self.one = True; return self

    def execute(self):
        rows = [r for r in self.db.t.setdefault(self.name, []) if all(f(r) for f in self.f)]
        if self.op == "select":
            data = [dict(r) for r in rows]
            return _Res(data[0] if self.one and data else data)
        if self.op == "update":
            if self.name == "users" and self.db.break_users_update:
                raise RuntimeError("db down")
            for r in rows: r.update(self.vals)
            return _Res([dict(r) for r in rows])
        if self.op == "insert":
            self.db.t[self.name].extend(self.vals if isinstance(self.vals, list) else [self.vals])
        return _Res([])


@pytest.fixture
def ctx(monkeypatch):
    monkeypatch.setattr(cw, "_grant_credits", _REAL_GRANT)  # another test file swaps it out
    def make(credits=43, charged=57, status="pending"):
        db = FakeDB(credits, charged, status)
        app = Flask("t"); app.supabase = db
        return db, app
    return make


def task(db): return db.t["spicy_tasks"][0]
def bal(db): return db.t["users"][0]["credits"]


def test_failed_webhook_task_refunds_exactly_once(ctx):
    db, app = ctx()
    with app.app_context():
        cb._fail(db, "t1", dict(task(db)), "task failed")
        assert bal(db) == 100 and task(db)["charged"] == 0 and task(db)["status"] == "failed"
        cb._fail(db, "t1", {"user_id": 7, "charged": 57}, "repeat callback")   # stale row from a repeat
        sj.settle_user_tasks(7)                                                # and the sweep after it
    assert bal(db) == 100


def test_sweep_first_then_webhook_does_not_double_refund(ctx):
    db, app = ctx(status="failed")
    with app.app_context():
        row = dict(task(db))           # webhook read the row before the sweep ran
        sj.settle_user_tasks(7)
        assert bal(db) == 100
        cb._fail(db, "t1", row, "late callback")
    assert bal(db) == 100 and task(db)["charged"] == 0


def test_failed_refund_leaves_charged_for_the_sweep(ctx):
    db, app = ctx()
    with app.app_context():
        db.break_users_update = True
        cb._fail(db, "t1", dict(task(db)), "task failed")
        assert bal(db) == 43 and task(db)["charged"] == 57 and task(db)["status"] == "failed"
        db.break_users_update = False
        sj.settle_user_tasks(7)                  # the sweep pays it later, once
        sj.settle_user_tasks(7)
    assert bal(db) == 100 and task(db)["charged"] == 0


def test_success_does_not_refund(ctx, monkeypatch):
    import json, time, hmac, hashlib, base64
    db, app = ctx()
    monkeypatch.setenv("SPICY_WEBHOOK_SECRET", "s")
    monkeypatch.setattr(cb, "_vault_upload", lambda *a, **k: "7/t1.mp4")
    class R:
        content = b"x"; headers = {"Content-Type": "video/mp4"}
        def raise_for_status(self): pass
    import requests
    monkeypatch.setattr(requests, "get", lambda *a, **k: R())
    body = json.dumps({"data": {"taskId": "t1", "state": "succeeded", "output": {"assets": [{"url": "https://a/v.mp4"}]}}}).encode()
    ts = str(int(time.time()))
    sig = base64.b64encode(hmac.new(b"s", f"t1.{ts}.{hashlib.sha256(body).hexdigest()}".encode(), hashlib.sha256).digest()).decode()
    app.register_blueprint(cb.cb)
    r = app.test_client().post("/api/spicy/callback", data=body, headers={
        "X-Webhook-Timestamp": ts, "X-Webhook-Signature": sig, "X-Webhook-Payload-Version": "2"})
    assert r.status_code == 200 and r.get_json()["stored"]
    assert bal(db) == 43 and task(db)["status"] == "ready" and task(db)["charged"] == 57
