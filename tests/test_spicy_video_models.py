"""Spicy Videos model tiers: LTX 2.3 Spicy LoRA is the default; prices follow cost x4 rounded up (1 credit = 1 cent);
request fields; the button catalog. Run:  python tests/test_spicy_video_models.py   (or pytest). No network, no Supabase."""
import math, os, sys
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

import spicy_video_models as vm
import studio_jobs_spicy as sj

LORA = "lightricks/ltx-2.3-spicy-lora/image-to-video"
LTX = "lightricks/ltx-2.3-spicy/image-to-video"


def test_lora_is_the_default():
    assert sj.DEFAULT_VIDEO_TIER == "t3_lora" and sj.VIDEO_TIER_MODELS["t3_lora"] == LORA
    assert sj.tier_model(None) == LORA and sj.tier_model("") == LORA and sj.tier_model("nonsense") == LORA
    assert sj.video_quote(1, 5, "480p")["model"] == LORA
    assert vm.catalog(1, 5, "480p")["default"] == "t3_lora"


def test_nothing_was_removed():
    for tid, model in {"t1_high": "bytedance/seedance-2.5-spicy/image-to-video", "t1_low": "alibaba/wan-2.7-spicy/image-to-video",
                       "t2_high": "alibaba/wan-3.0-spicy/image-to-video", "t2_low": "bytedance/seedance-2.0-mini-spicy/image-to-video",
                       "t3_high": "minimax/h3-spicy/image-to-video", "t3_low": LTX}.items():
        assert sj.VIDEO_TIER_MODELS[tid] == model and sj.video_quote(1, 5, "480p", tier_id=tid)["model"] == model
    ids = [m["id"] for t in vm.catalog(1)["tiers"] for m in t["models"]]
    assert set(ids) == set(sj.VIDEO_TIER_MODELS) and len(ids) == 8
    assert sj.video_quote(2, 6, "480p")["model"] == "minimax/h3-lite/reference-to-video"   # 2+ photos unchanged
    assert sj.extend_model_for(18) == "lightricks/ltx-2.3-spicy/video-extend"            # extend unchanged


def test_lora_price_math():
    rate = {"480p": 0.0285, "720p": 0.0475, "1080p": 0.0665}
    for res, r in rate.items():
        for secs in (3, 5, 6, 10, 15, 20):
            q = sj.video_quote(1, secs, res)
            assert q["credits"] == math.ceil(round(r * secs * 4 / 0.01, 6)), (res, secs)
            assert abs(q["usd"] - r * secs) < 1e-9 and q["resolution"] == res and q["duration"] == secs
    assert [sj.video_quote(1, s, "480p")["credits"] for s in (3, 5, 10, 20)] == [35, 57, 114, 228]
    assert sj.video_quote(1, 5, "720p")["credits"] == 95 and sj.video_quote(1, 20, "1080p")["credits"] == 532


def test_lora_length_limits():
    q = sj.video_quote(1, 30, "480p")
    assert q["duration"] == 20 and any("20 seconds" in n for n in q["notes"])
    assert sj.video_quote(1, 1, "480p")["duration"] == 3


def test_catalog_shape_and_updates_with_settings():
    c = vm.catalog(1, 5, "480p")
    assert [t["label"] for t in c["tiers"]] == ["Tier 1", "Tier 2", "Tier 3"]
    lora = next(m for t in c["tiers"] for m in t["models"] if m["id"] == "t3_lora")
    assert lora["name"] == "LTX 2.3 Spicy LoRA" and lora["credits"] == 57 and lora["usd_text"] == "$0.1425" and lora["default"] and lora["enabled"]
    assert next(m for t in vm.catalog(1, 10, "720p")["tiers"] for m in t["models"] if m["id"] == "t3_lora")["credits"] == 190
    assert vm.catalog(0)["multi_photo"] is False and all(m["enabled"] for t in vm.catalog(0)["tiers"] for m in t["models"])
    multi = vm.catalog(2)
    assert multi["multi_photo"] and not any(m["enabled"] for t in multi["tiers"] for m in t["models"])


def test_owner_grouping():
    got = [(t["label"], [m["name"] for m in t["models"]]) for t in vm.catalog(1)["tiers"]]
    assert got == [("Tier 1", ["LTX 2.3 Spicy LoRA", "LTX 2.3 Spicy", "MiniMax H3 Spicy"]),
                   ("Tier 2", ["Seedance 2.5 Spicy", "Seedance 2.0 Mini Spicy", "P-Video 2 Pro"]),
                   ("Tier 3", ["Wan 3.0 Spicy", "Wan 2.7 Spicy"])], got
    shorts = [m["short"] for t in vm.catalog(1)["tiers"] for m in t["models"]]
    assert shorts == ["LX", "LX2", "MH3", "SD2.5", "SD2", "PV2", "W3", "W27"], shorts
    # ids stay the same keys the server accepts (saved picks keep working)
    assert {m["id"] for t in vm.catalog(1)["tiers"] for m in t["models"]} == set(sj.VIDEO_TIER_MODELS)


def test_request_fields_match_spicyapi():
    # SpicyAPI inputFields for LTX 2.3 Spicy LoRA i2v: duration_seconds, image_url, loras, preset, prompt, resolution, seed.
    assert LORA in sj.LTX_VIDEO_MODELS and LORA in sj.NO_LAST_FRAME_MODELS and LORA not in sj.AUDIO_VIDEO_MODELS
    inp = {}
    sj._video_extras(LORA, {"look": "original", "seed": 7, "last_image_url": "https://x/y.png", "sound": "on"}, inp)
    assert inp == {"seed": 7, "preset": "original"}   # no closing frame, no audio flag; `loras` is never sent




def test_photo_codes_on_buttons_and_hints():
    import spicy_photo_models as pm
    assert [m["short"] for t in pm.catalog(1) for m in t["models"]] == ["SD4.5", "SD5.5", "Q", "Q2T", "Q3"]
    assert pm.quote("q3", 1)["credits"] == 12 == pm.quote("q3", 0)["credits"]
    assert pm.quote("q3", 0)["model"] == "alibaba/qwen-image-3.0/text-to-image" and pm.quote("q3", 3)["model"] == "alibaba/qwen-image-3.0/edit"
    assert pm.quote("q3", 3)["ok"] and not pm.quote("q3", 4)["ok"]
    inp = pm.input_for(pm.get("q3"), "edit", "hi", ["https://x/a.png"], "16:9", 5)
    assert inp == {"prompt": "hi", "image_urls": ["https://x/a.png"], "resolution": "2k", "aspect_ratio": "16:9", "seed": 5}
    assert pm.quote("qes", 0)["hint"].startswith("Q needs a photo") and pm.quote("qes", 2)["hint"].startswith("Q takes one photo")


if __name__ == "__main__":
    for k, f in list(globals().items()):
        if k.startswith("test_"):
            f(); print("ok", k)


def test_p_video_2_pro():
    q = sj.video_quote(1, 6, "720p", tier_id="t2_pv2")
    assert q["model"] == "pruna-ai/p-video-2-pro/image-to-video" and q["resolution"] == "768p"
    assert abs(q["usd"] - 0.21) < 1e-9 and sj.video_quote(1, 3, "480p", tier_id="t2_pv2")["duration"] == 5
    m = "pruna-ai/p-video-2-pro/image-to-video"
    assert m not in sj.AUDIO_VIDEO_MODELS and m not in sj.LTX_VIDEO_MODELS   # no generate_audio / preset fields
