"""Videos with 2+ reference photos: Spicy routing/limits/price and the xAI tag numbering. No network, no generation.
Run: pytest tests/test_multi_ref_video.py"""
import math, os, sys
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

import pytest
import studio_jobs_spicy as sj
import arena

LITE, FULL = "minimax/h3-lite/reference-to-video", "minimax/h3/reference-to-video"


@pytest.fixture
def run(monkeypatch):
    seen = {}

    def go(refs, payload=None, clean=None):
        monkeypatch.setattr(sj, "_clean_refs", lambda p, u=None: list(clean if clean is not None else refs))
        monkeypatch.setattr(sj, "_nearest_aspect", lambda u, a: "16:9")

        def fake_create(user_id, payload, kind, model, inp, cost, meta, usd):
            seen.update(model=model, inp=inp, cost=cost, meta=meta)
            return {"task_id": "t"}, cost
        monkeypatch.setattr(sj, "_create", fake_create)
        p = {"prompt": "Image 1 hugs Image 2", "duration_seconds": 6, "resolution": "480p", "aspect_ratio": "16:9",
             "image_urls": list(refs)}
        p.update(payload or {})
        out = sj.run_spicy_video(1, p)
        return out, seen
    return go


def urls(n):
    return ["https://x/%d.jpg" % i for i in range(n)]


def test_every_reference_reaches_the_model_in_order(run):
    for n in (2, 3, 4, 5):
        out, seen = run(urls(n))
        assert seen["model"] == LITE and seen["inp"]["reference_image_urls"] == urls(n)
        assert seen["inp"]["prompt"] and seen["inp"]["resolution"] == "480p" and seen["inp"]["aspect_ratio"] == "16:9"
        assert out["credits"] == seen["cost"] == sj.video_quote(n, 6, "480p")["credits"]


def test_one_photo_still_uses_the_picked_tier(run):
    _, seen = run(urls(1))
    assert seen["model"] == sj.tier_model(None) and seen["inp"]["image_url"] == "https://x/0.jpg"


def test_too_many_photos_is_a_clear_refusal_not_a_silent_cut(run):
    with pytest.raises(sj.SpicyUserError, match="up to 5 reference photos"):
        run(urls(6))


def test_an_unreadable_photo_is_refused_instead_of_becoming_a_one_photo_video(run):
    with pytest.raises(sj.SpicyUserError, match="couldn't be read"):
        run(urls(2), clean=urls(1))


def test_multi_photo_needs_a_prompt(run):
    with pytest.raises(sj.SpicyUserError, match="prompt"):
        run(urls(2), {"prompt": ""})


def test_same_photo_twice_counts_once(run):
    _, seen = run(["https://x/a.jpg", "https://x/a.jpg"], clean=["https://x/a.jpg"])
    assert seen["inp"]["image_url"] == "https://x/a.jpg"


def test_long_multi_photo_video_is_never_2k_and_price_doubles():
    q = sj.video_quote(2, 20, "1080p")
    assert q["model"] == FULL and q["resolution"] == "768p" and q["duration"] == 20
    assert q["usd"] == pytest.approx(0.037 * 20 * 2) and q["credits"] == math.ceil(round(0.037 * 20 * 2 * 4 / 0.01, 6))
    assert any("double" in n for n in q["notes"])
    q15 = sj.video_quote(2, 15, "1080p")   # 15s is the longest 2k and the last single-rate length
    assert q15["model"] == LITE and not any("double" in n for n in q15["notes"])
    assert q15["usd"] == pytest.approx(0.04 * 15)
    assert sj.video_quote(2, 16, "480p")["credits"] == 2 * math.ceil(round(0.025 * 16 * 4 / 0.01, 6))


def test_price_endpoint_matches_the_charge(run):
    for secs, res in ((6, "480p"), (15, "720p"), (20, "1080p"), (30, "480p")):
        q = sj.video_quote(3, secs, res)
        _, seen = run(urls(3), {"duration_seconds": secs, "resolution": res})
        assert seen["cost"] == q["credits"] and seen["inp"]["resolution"] == q["resolution"]


def test_relative_library_links_are_made_absolute(monkeypatch):
    got = []
    import types
    fake_app = types.SimpleNamespace(_prepare_spicy_ref=lambda u, user_id=None: got.append(u) or "https://signed/" + str(len(got)))
    monkeypatch.setitem(sys.modules, "app", fake_app)
    out = sj._clean_refs({"image_urls": ["/media/a.png", "https://x/b.png"]}, 1)
    assert got[0].startswith("https://") and got[0].endswith("/media/a.png") and len(out) == 2


def test_xai_reference_tags_count_from_zero():
    assert arena.zero_based_image_tags("<IMAGE_1> kisses <IMAGE_2>") == "<IMAGE_0> kisses <IMAGE_1>"
    assert arena.zero_based_image_tags("Use reference image(s) <IMAGE_1> <IMAGE_2> <IMAGE_3>") == \
        "Use reference image(s) <IMAGE_0> <IMAGE_1> <IMAGE_2>"
    assert arena.zero_based_image_tags("no tags") == "no tags" and arena.zero_based_image_tags("") == ""


def test_xai_request_has_zero_based_tags_and_ten_second_cap_on_the_old_model(monkeypatch):
    sent = []

    class R:
        ok = True
        status_code = 200
        text = ""
        def json(self): return {"request_id": "r1"}

    monkeypatch.setattr(arena.requests, "post", lambda url, json=None, **k: (sent.append(json), R())[1])
    monkeypatch.setattr(arena, "_public_image_url_for_xai", lambda u: u)
    monkeypatch.setattr(arena, "_poll_xai_video", lambda *a, **k: {"url": "https://v/1.mp4"}, raising=False)
    import xai_keys
    monkeypatch.setattr(xai_keys, "video_model_ids", lambda: ["grok-imagine-video"])
    try:
        arena.generate_video_xai("<IMAGE_1> meets <IMAGE_2>", duration=15, api_key="k",
                                 reference_images=["https://a/1.jpg", "https://a/2.jpg"])
    except Exception:
        pass  # polling is not part of this test
    assert sent, "no request was built"
    first = sent[0]
    assert first["prompt"] == "<IMAGE_0> meets <IMAGE_1>" and len(first["reference_images"]) == 2
    assert first["model"] == "grok-imagine-video-1.5" and first["duration"] == 15   # the 1.5 model takes 15s with photos
    assert [s["duration"] for s in sent if s["model"] == "grok-imagine-video"] in ([], [10])


def test_first_photo_sent_twice_is_not_a_third_reference():
    """The page sends photo 1 as image_url_0 AND as the plain image_url; that must stay two references, not three."""
    import ast, io, json, re
    from flask import Flask, request
    src = open(os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "app.py")).read()
    fn = next(n for n in ast.parse(src).body if isinstance(n, ast.FunctionDef) and n.name == "_get_form_reference_slots")
    g = {"request": request, "json": json, "re": re, "MAX_REFERENCE_PHOTOS": 4, "_file_to_data_uri": lambda f: "data:" + f.filename}
    exec(ast.get_source_segment(src, fn), g)
    app = Flask(__name__)
    with app.test_request_context("/", method="POST", data={"image_url_0": "https://a/1.jpg", "image_url_1": "https://a/2.jpg", "image_url": "https://a/1.jpg"}):
        assert g["_get_form_reference_slots"](4) == ["https://a/1.jpg", "https://a/2.jpg", None, None]
    with app.test_request_context("/", method="POST", data={"image_file_0": (io.BytesIO(b"x"), "f0"), "image_file_1": (io.BytesIO(b"y"), "f1"), "image_file": (io.BytesIO(b"x"), "f0")}):
        assert g["_get_form_reference_slots"](4) == ["data:f0", "data:f1", None, None]
    with app.test_request_context("/", method="POST", data={"image_url": "https://a/1.jpg"}):  # old clients: plain field only
        assert g["_get_form_reference_slots"](4) == ["https://a/1.jpg", None, None, None]
