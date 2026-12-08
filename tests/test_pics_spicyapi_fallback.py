"""Unit tests for the Pics xAI -> SpicyAPI-xAI fallback in studio_task_handlers.handle_image.
Run: python -m pytest tests/test_pics_spicyapi_fallback.py   (or python tests/test_pics_spicyapi_fallback.py)
No network, no Supabase: requests and the app helpers are faked."""
import logging, os, sys, threading, types
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

for k in list(os.environ):
    if k.lower().startswith("spicy"):
        del os.environ[k]
for i, n in enumerate(["spicy", "Spicy3", "Spicy4", "Spicy5", "Spicy6", "Spicy7", "Spicy8", "Spicy9", "Spicy10"]):
    os.environ[n] = f"sk-spicy-test-{i}"
os.environ["SPICY_API_KEYS"] = "sk-spicy-test-0,sk-spicy-test-extra"  # test-0 duplicate must dedupe

import studio_task_handlers as sth


class Resp:
    def __init__(self, status, body, headers=None):
        self.status_code, self._b, self.headers = status, body, headers or {}
    def json(self): return self._b


class FakeRequests:
    class exceptions:
        class RequestException(Exception): pass
    def __init__(self, script):
        self.script, self.calls = script, []
    def post(self, url, headers=None, json=None, timeout=None):
        self.calls.append(("POST", url, headers["Authorization"], json)); return self.script("POST", headers["Authorization"], url)
    def get(self, url, params=None, headers=None, timeout=None):
        self.calls.append(("GET", url, headers["Authorization"], params)); return self.script("GET", headers["Authorization"], url)


OK = {"code": 200, "data": {"taskId": "job_1", "state": "succeeded",
      "output": {"assets": [{"url": "https://cdn.spicyapi.ai/r.png"}]}}}


class FakeApp:
    def __init__(self, xai_raises=True):
        self.xai_raises, self.spend, self.inserts, self.persisted, self.xai_kwargs = xai_raises, [], [], [], []
        outer = self
        class T:
            def __init__(s, n): s.n = n
            def select(s, *a): return s
            def eq(s, *a): return s
            def single(s): return s
            def execute(s): return types.SimpleNamespace(data={"credits": 100, "images_today": 0})
            def insert(s, row): outer.inserts.append(row); return s
        self.supabase = types.SimpleNamespace(table=lambda n: T(n))
    def generate_image_xai(self, *a, **kw):
        self.xai_kwargs.append(kw)
        if self.xai_raises:
            raise Exception("xAI image error 402 credits exhausted")
        return {"data": [{"url": "https://xai.example/x.png"}]}
    def generate_image_gemini(self, *a, **kw): raise Exception("gemini off")
    def _persist_image(self, u): self.persisted.append(u); return "https://sb.example/storage/v1/object/public/previews/gen/abc.png"
    def _apply_spend(self, uid, row, amount, extra=None): self.spend.append(amount); return True


def run(app, fake_req, monkey_key=True):
    sys.modules["requests"] = fake_req
    sth._app = lambda: app
    sth._job_media_key = lambda: "xai-key"
    sth.reload_spicyapi_keys()
    return sth.handle_image(7, {"full_prompt": "a red fox", "cost": 8, "aspect_ratio": "3:4"})


def test_pool_dedupes_and_labels():
    sth.reload_spicyapi_keys()
    pool = sth.load_spicyapi_keys()
    assert len(pool) == 10, pool  # 9 named (spicy,Spicy3..10 = 9) + test-extra; test-0 deduped
    assert len({k for _, k in pool}) == 10
    assert "Spicy3" in [l for l, _ in pool] and "Spicy10" in [l for l, _ in pool]


def test_fallback_success_goes_to_regular_library_and_charges_once():
    app = FakeApp()
    fr = FakeRequests(lambda m, k, u: Resp(200, OK))
    out = run(app, fr)
    assert out["url"].startswith("https://sb.example/storage/v1/object/public/previews/gen/"), out
    assert out["charged"] == 8 and app.spend == [8]
    assert len(app.inserts) == 1 and app.inserts[0]["type"] == "image" and app.inserts[0]["output_url"] == out["url"]
    assert app.persisted == ["https://cdn.spicyapi.ai/r.png"]
    assert app.xai_kwargs[0].get("gemini_fallback") is False
    post = [c for c in fr.calls if c[0] == "POST"][0]
    assert post[3]["model"] == "xai/grok-imagine-image-2.0/text-to-image"
    assert post[3]["input"] == {"prompt": "a red fox", "aspect_ratio": "2:3"}
    assert "createTask?wait=" in post[1]
    assert not any("xai" in str(c[2]).lower() and "spicy" not in c[2].lower() for c in fr.calls)  # only spicy keys used


def test_xai_success_never_calls_spicy():
    app = FakeApp(xai_raises=False)
    fr = FakeRequests(lambda *a: (_ for _ in ()).throw(AssertionError("spicy called")))
    out = run(app, fr)
    assert out["charged"] == 8 and app.spend == [8] and fr.calls == []


def test_key_rejected_moves_to_next_key_and_charges_once():
    app = FakeApp()
    seen = []
    def script(m, key, url):
        seen.append(key)
        return Resp(402, {"code": 40201, "msg": "no balance"}) if len(seen) == 1 else Resp(200, OK)
    out = run(app, FakeRequests(script))
    assert len(seen) == 2 and seen[0] != seen[1] and app.spend == [8] and out["url"]


def test_async_poll_path():
    app = FakeApp()
    def script(m, key, url):
        if m == "POST": return Resp(202, {"code": 200, "data": {"taskId": "job_9", "state": "queued"}})
        return Resp(200, OK)
    fr = FakeRequests(script)
    sth_sleep = []
    import time; real = time.sleep; time.sleep = lambda s: sth_sleep.append(s)
    try: out = run(app, fr)
    finally: time.sleep = real
    assert any("recordInfo" in c[1] for c in fr.calls) and app.spend == [8]


def test_all_fail_no_charge_no_library_row():
    app = FakeApp()
    fr = FakeRequests(lambda m, k, u: Resp(429, {"code": 429, "msg": "slow"}))
    try: run(app, fr); assert False, "should raise"
    except Exception as e: assert "NOT charged" in str(e)
    assert app.spend == [] and app.inserts == []
    assert len([c for c in fr.calls if c[0] == "POST"]) == 10  # tried each key once


def test_charge_uses_fresh_balance_not_job_start_snapshot():
    """Balance changes while the job runs (promo / other job): the charge must be computed from the
    balance at charge time, otherwise a stale value is written back and nothing seems deducted."""
    app = FakeApp()
    reads = []
    def execute(self_):
        reads.append(1)
        return types.SimpleNamespace(data={"credits": 100 if len(reads) == 1 else 60, "images_today": 0})
    T = type(app.supabase.table("users"))
    T.execute = execute
    seen_rows = []
    app._apply_spend = lambda uid, row, amount, extra=None: seen_rows.append(dict(row)) or True
    run(app, FakeRequests(lambda m, k, u: Resp(200, OK)))
    assert seen_rows and seen_rows[0]["credits"] == 60, seen_rows


def test_concurrent_generations_use_distinct_consecutive_keys():
    sth.reload_spicyapi_keys()
    got, lock = [], threading.Lock()
    def w():
        l, _ = sth.next_spicyapi_key()
        with lock: got.append(l)
    ts = [threading.Thread(target=w) for _ in range(10)]
    [t.start() for t in ts]; [t.join() for t in ts]
    assert len(set(got)) == 10, got


def test_refs_use_edit_model():
    app = FakeApp(); app._public_image_url_for_xai = lambda u: "https://pub/" + u
    fr = FakeRequests(lambda m, k, u: Resp(200, OK))
    sys.modules["requests"] = fr; sth._app = lambda: app; sth._job_media_key = lambda: "x"; sth.reload_spicyapi_keys()
    sth.handle_image(7, {"full_prompt": "p", "cost": 5, "source_image": "r1.png"})
    post = [c for c in fr.calls if c[0] == "POST"][0]
    assert post[3]["model"] == "xai/grok-imagine-image-2.0/edit" and post[3]["input"]["image_urls"] == ["https://pub/r1.png"]


if __name__ == "__main__":
    logging.basicConfig(level=logging.INFO)
    for n, f in list(globals().items()):
        if n.startswith("test_"):
            f(); print("PASS", n)
