"""Spicy Photos model tiers: prices, routing, request fields, allow-list, refund.
Run:  python tests/test_spicy_photo_models.py   (or pytest). No network, no Supabase."""
import os, sys, types
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

import spicy_photo_models as pm
import studio_jobs_spicy as sj


def _creds(pid, n):
    return pm.quote(pid, n)["credits"]


def test_prices_follow_the_rule_cost_x4_rounded_up():
    # owner's numbers: SD4.5 16, SD5.5 8, Q 16, Q2T 6
    assert _creds("sd45", 1) == 16 and _creds("sd55", 1) == 8 and _creds("qes", 1) == 16 and _creds("q2t", 1) == 6
    assert _creds("sd55", 0) == 8 and _creds("q2t", 0) == 6
    # no photo with the default = today's words-only model (Z-Image Spicy Pro $0.019 -> 8)
    assert _creds("sd45", 0) == 8 == sj.image_quote(0)["credits"]
    assert sj.image_quote(1)["credits"] == 16  # unchanged legacy path


def test_price_is_flat_per_photo_count():
    for pid in ("sd45", "sd55", "q2t"):
        seen = {_creds(pid, n) for n in range(1, pm.get(pid)["max_refs"] + 1)}
        assert len(seen) == 1, (pid, seen)


def test_limits_and_needs_a_photo():
    assert pm.quote("qes", 0)["ok"] is False and "needs a photo" in pm.quote("qes", 0)["hint"]
    assert pm.quote("qes", 1)["ok"] is True
    assert pm.quote("qes", 2)["ok"] is False and "one photo" in pm.quote("qes", 2)["hint"]
    assert pm.quote("q2t", 10)["ok"] and not pm.quote("q2t", 11)["ok"]
    assert pm.quote("sd55", 10)["ok"] and not pm.quote("sd55", 11)["ok"]
    assert pm.quote("sd45", 14)["ok"] and not pm.quote("sd45", 15)["ok"]


def test_catalog_groups_tiers_and_hides_empty():
    cat = pm.catalog(1)
    assert [t["tier"] for t in cat] == [1, 2]
    assert [m["id"] for m in cat[0]["models"]] == ["sd45", "sd55"]
    assert [m["id"] for m in cat[1]["models"]] == ["qes", "q2t", "q3"]
    m = cat[1]["models"][1]
    assert m["usd_text"] == "$0.0144" and m["credits"] == 6 and m["name"] == "Qwen Image 2.1 Turbo"
    assert cat[0]["models"][0]["usd_text"] == "$0.04" and cat[0]["models"][1]["usd_text"] == "$0.02"
    # a new tier is one table entry; a tier with no models never shows
    extra = {"id": "x9", "tier": 3, "name": "X", "short": "X", "edit": "a/b/edit", "edit_usd": 0.01,
             "t2i": None, "t2i_usd": 0, "t2i_name": "", "max_refs": 1, "min_refs": 1}
    pm.PHOTO_MODELS.append(extra); pm._BY_ID["x9"] = extra
    try:
        assert [t["tier"] for t in pm.catalog(1)] == [1, 2, 3]
    finally:
        pm.PHOTO_MODELS.remove(extra); del pm._BY_ID["x9"]
    assert [t["tier"] for t in pm.catalog(1)] == [1, 2]


def test_request_fields_per_model():
    near = lambda url, allowed: "3:4"
    sd55 = pm.get("sd55")
    e = pm.input_for(sd55, "edit", "p", ["https://r/1", "https://r/2"], "auto", None, near)
    assert e == {"prompt": "p", "image_urls": ["https://r/1", "https://r/2"], "resolution": "1.5k", "aspect_ratio": "3:4"}
    t = pm.input_for(sd55, "t2i", "p", [], "16:9", 5, near)
    assert t == {"prompt": "p", "resolution": "1.5k", "aspect_ratio": "16:9"}  # no seed field on 5.5
    q = pm.input_for(pm.get("qes"), "edit", "p", ["https://r/1"], "16:9", 7, near)
    assert q == {"prompt": "p", "image_url": "https://r/1", "seed": 7}  # one photo, no ratio field
    t2 = pm.get("q2t")
    e = pm.input_for(t2, "edit", "p", ["https://r/1"], "auto", 9, near)
    assert e == {"prompt": "p", "image_urls": ["https://r/1"], "seed": 9}  # auto: omit, keeps the photo's shape
    e = pm.input_for(t2, "edit", "p", ["https://r/1"], "9:21", None, near)
    assert e["aspect_ratio"] == "9:21"
    assert pm.input_for(t2, "t2i", "p", [], "auto", None, near) == {"prompt": "p"}


def test_request_carrier_for_the_vault_relay():
    assert pm.from_request({"photo_model": "Q2T"}) == "q2t"
    assert pm.from_request({"look": "model:sd55"}) == "sd55"
    assert pm.from_request({"look": "tuned"}) == ""


# ---- the handler -------------------------------------------------------
class _Capture:
    def __init__(self): self.calls = []
    def __call__(self, user_id, payload, kind, model, inp, cost, meta, usd=0.0):
        self.calls.append(dict(model=model, inp=inp, cost=cost, usd=usd, meta=meta, kind=kind))
        return {"task_id": "t1"}, cost


def _run(payload, refs):
    cap = _Capture()
    sj._clean_refs = lambda p, uid=None: list(refs)
    sj._model_https = lambda urls: list(urls)
    sj._create = cap
    sj._nearest_aspect = lambda url, allowed: "3:4"
    sj._styled = lambda p, d: p
    out = sj.run_spicy_image(1, dict(payload, prompt="a red fox", image_urls=list(refs)))
    return cap.calls, out


def test_handler_routes_each_model():
    calls, _ = _run({"photo_model": "q2t"}, ["https://r/1"])
    assert calls[0]["model"] == "alibaba/qwen-image-2.1-turbo/edit" and calls[0]["cost"] == 6
    assert calls[0]["inp"] == {"prompt": "a red fox", "image_urls": ["https://r/1"]}
    calls, _ = _run({"photo_model": "q2t"}, [])
    assert calls[0]["model"] == "alibaba/qwen-image-2.1-turbo/text-to-image" and calls[0]["cost"] == 6
    calls, _ = _run({"photo_model": "sd55", "aspect_ratio": "auto"}, ["https://r/1", "https://r/2"])
    assert calls[0]["model"] == "bytedance/seedream-5.5/edit" and calls[0]["cost"] == 8
    assert calls[0]["inp"]["resolution"] == "1.5k" and calls[0]["inp"]["aspect_ratio"] == "3:4"
    calls, _ = _run({"photo_model": "sd55"}, [])
    assert calls[0]["model"] == "bytedance/seedream-5.5/text-to-image" and calls[0]["cost"] == 8
    calls, _ = _run({"photo_model": "qes"}, ["https://r/1"])
    assert calls[0]["model"] == "alibaba/qwen-image-spicy-edit/edit" and calls[0]["cost"] == 16
    assert calls[0]["inp"]["image_url"] == "https://r/1"
    # vault relay carrier
    calls, _ = _run({"look": "model:q2t"}, ["https://r/1"])
    assert calls[0]["model"] == "alibaba/qwen-image-2.1-turbo/edit"


def test_default_is_todays_behaviour():
    for p in ({}, {"photo_model": "sd45"}):
        calls, _ = _run(p, ["https://r/1"])
        assert calls[0]["model"] == "bytedance/seedream-4.5/edit" and calls[0]["cost"] == 16
        assert calls[0]["inp"]["resolution"] == "2k"
        calls, _ = _run(p, [])
        assert calls[0]["model"] == "alibaba/z-image-spicy-pro/text-to-image" and calls[0]["cost"] == 8


def test_bad_requests_never_reach_the_provider_or_charge():
    for payload, refs, word in (({"photo_model": "evil/model"}, ["https://r/1"], "isn't available"),
                                ({"photo_model": "qes"}, [], "needs a photo"),
                                ({"photo_model": "qes"}, ["https://r/1", "https://r/2"], "one photo"),
                                ({"photo_model": "q2t"}, ["https://r/%d" % i for i in range(11)], "up to 10")):
        cap = _Capture(); sj._create = cap
        try:
            _run(payload, refs); assert False, "should refuse"
        except sj.SpicyUserError as e:
            assert word in str(e) and "not charged" in str(e)
    # _create is where credits are held, and it is replaced by a new _Capture in _run; check explicitly:
    seen = []
    sj._clean_refs = lambda p, uid=None: ["https://r/1", "https://r/2"]
    sj._model_https = lambda u: list(u)
    sj._create = lambda *a, **k: seen.append(1)
    try:
        sj.run_spicy_image(1, {"prompt": "x", "photo_model": "qes", "image_urls": ["https://r/1", "https://r/2"]})
    except sj.SpicyUserError:
        pass
    assert seen == []


def test_refund_writes_the_balance():
    import credit_wallet
    got = []
    credit_wallet._grant_credits = lambda uid, n: got.append((uid, n))
    sj._release(5, 16)
    assert got == [(5, 16)]
    sj._release(5, 0)
    assert got == [(5, 16)]


if __name__ == "__main__":
    for n, f in list(globals().items()):
        if n.startswith("test_"):
            f(); print("PASS", n)


def test_catalog_shows_only_models_that_fit_the_photos():
    ids = lambda n: [m["id"] for t in pm.catalog(n) for m in t["models"]]
    assert ids(0) == ["zs", "sd55"]
    assert "zs" not in ids(1) and "qes" in ids(1)
    assert "qes" not in ids(2)


def test_photo_ref_markers_become_words():
    from studio_jobs_spicy import _photo_ref_words
    out = _photo_ref_words("the person on the left is \U0001F4F81️⃣ and right is \U0001F4F82️⃣")
    assert out == "the person on the left is image 1 and right is image 2"
