"""Normal Videos: xAI direct fails (the owner has no xAI credits) -> SpicyAPI's Grok Imagine Video 1.5.
Fake requests only: no network, no generation. Run: pytest tests/test_video_spicyapi_fallback.py"""
import os, sys
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

import pytest
import studio_task_handlers as sth


class Resp:
    def __init__(self, status, body): self.status_code, self._b, self.headers = status, body, {}
    def json(self): return self._b


class FakeRequests:
    class exceptions:
        class RequestException(Exception): pass

    def __init__(self, script): self.script, self.posts = script, []
    def post(self, url, headers=None, json=None, timeout=None):
        self.posts.append((headers["Authorization"], json)); return self.script("POST", headers["Authorization"])
    def get(self, url, params=None, headers=None, timeout=None): return self.script("GET", headers["Authorization"])


DONE = {"code": 200, "data": {"taskId": "v1", "state": "succeeded", "output": {"assets": [{"url": "https://cdn.spicyapi.ai/v.mp4"}]}}}


class A:  # stands in for the app helpers
    def _public_image_url_for_xai(self, u): return u.replace("data:", "https://pub/")


@pytest.fixture(autouse=True)
def keys(monkeypatch):
    monkeypatch.setattr(sth, "load_spicyapi_keys", lambda: [("spicy", "k1"), ("Spicy3", "k2")])
    it = iter([("spicy", "k1"), ("Spicy3", "k2")] * 5)
    monkeypatch.setattr(sth, "next_spicyapi_key", lambda: next(it))


def run(**kw):
    fr = FakeRequests(kw.pop("script", lambda m, k: Resp(200, DONE)))
    out = sth._generate_video_spicyapi_xai(A(), requests_mod=fr, sleep=lambda s: None, **kw)
    return out, fr


def test_two_or_more_photos_use_reference_to_video_with_every_photo_and_1_based_tags():
    out, fr = run(prompt="<IMAGE_1> dances with <IMAGE_2> near <IMAGE_3>",
                  reference_images=["https://a/1.jpg", "https://a/2.jpg", "data:3"], duration=6, aspect_ratio="9:16")
    body = fr.posts[0][1]
    assert body["model"] == "xai/grok-imagine-video-1.5/reference-to-video"
    assert body["input"]["reference_image_urls"] == ["https://a/1.jpg", "https://a/2.jpg", "https://pub/3"]
    assert body["input"]["prompt"] == "@image1 dances with @image2 near @image3"
    assert body["input"]["duration_seconds"] == 6 and body["input"]["resolution"] == "480p" and body["input"]["aspect_ratio"] == "9:16"
    assert "image_url" not in body["input"]
    assert out["url"] == "https://cdn.spicyapi.ai/v.mp4" and out["provider"] == "spicyapi-xai"


def test_reference_limits_and_unsupported_settings():
    _, fr = run(prompt="x", reference_images=["https://a/%d.jpg" % i for i in range(9)], duration=40,
                resolution="1080p", aspect_ratio="4:3")
    inp = fr.posts[0][1]["input"]
    assert len(inp["reference_image_urls"]) == 7 and inp["duration_seconds"] == 15 and inp["resolution"] == "480p"
    assert "aspect_ratio" not in inp  # 4:3 isn't offered with references; the model default is used


def test_one_photo_is_image_to_video_and_no_photo_is_text_to_video():
    _, fr = run(prompt="walk", image_url="https://a/1.jpg")
    b = fr.posts[0][1]
    assert b["model"].endswith("/image-to-video") and b["input"]["image_url"] == "https://a/1.jpg" and b["input"]["aspect_ratio"] == "auto"
    _, fr = run(prompt="a cat", aspect_ratio="16:9")
    b = fr.posts[0][1]
    assert b["model"].endswith("/text-to-video") and "image_url" not in b["input"] and b["input"]["aspect_ratio"] == "16:9"


def test_a_spent_key_moves_to_the_next_key():
    def script(m, key):
        return Resp(402, {"code": 402, "msg": "insufficient balance"}) if key == "Bearer k1" else Resp(200, DONE)
    out, fr = run(prompt="<IMAGE_1> <IMAGE_2>", reference_images=["https://a/1.jpg", "https://a/2.jpg"], script=script)
    assert [p[0] for p in fr.posts] == ["Bearer k1", "Bearer k2"] and out["key_label"] == "Spicy3"


def test_handle_video_falls_back_on_xai_402_with_all_photos(monkeypatch):
    calls = {}

    class App(A):
        supabase = None
        def video_cost(self, s, n=0): return 6 * s
        def generate_video_xai(self, *a, **k):
            raise Exception('xAI video error 402 model=grok-imagine-video-1.5: {"code":"permission-denied","error":"used all available credits"}')
        def _persist_video(self, u): return "https://sb/v.mp4"

    class DB:
        def table(self, n): return self
        def select(self, *a): return self
        def eq(self, *a): return self
        def single(self): return self
        def execute(self):
            class R: data = {"credits": 999, "picture_credits": 999, "video_credits": 0, "videos_today": 0}
            return R()
    app = App(); app.supabase = DB()
    monkeypatch.setattr(sth, "_app", lambda: app)
    monkeypatch.setattr(sth, "_job_media_key", lambda: "k")

    def fake_fallback(a, prompt, **kw):
        calls.update(prompt=prompt, **kw); return {"url": "https://cdn/v.mp4", "key_label": "spicy", "model": "m"}
    monkeypatch.setattr(sth, "_generate_video_spicyapi_xai", fake_fallback)
    import video_chains
    monkeypatch.setattr(video_chains, "insert_video_generation", lambda *a, **k: {"id": 1, "chain_id": "c"})
    # This test exercises the SpicyAPI fallback + reference-tag handling, not billing. Call the inner
    # handler directly (bypass the prepaid wrapper) with _prepaid set, so no wallet move happens here.
    out = sth.TASK_HANDLERS["video"].__wrapped__(7, {"prompt": "<IMAGE_1> hugs <IMAGE_2>", "reference_images": ["https://a/1.jpg", "https://a/2.jpg"],
                                         "duration": 6, "is_admin": True, "_prepaid": True})
    assert out["url"] == "https://sb/v.mp4"
    assert calls["reference_images"] == ["https://a/1.jpg", "https://a/2.jpg"]
    assert calls["prompt"] == "<IMAGE_1> hugs <IMAGE_2>"   # 1-based reaches the fallback; xAI's 0-based shift does not
