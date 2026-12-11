"""Spicy Photos: the model tiers a person can pick (Tier 1, Tier 2, Tier 3).

ONE table drives everything: the server allow-list, the price, which SpicyAPI endpoint
runs (edit vs text-to-image), the reference limit, and the buttons on the Photos page
(the page reads this list from /api/price, it has no copy of it).

Pricing rule (owner, 2026-12-06): provider cost x 4, rounded UP to a whole credit, 1 credit = 1 cent
(studio_jobs_spicy.usd_to_credits). Prices and request fields come from SpicyAPI's catalog.
"""
from __future__ import annotations

DEFAULT_PHOTO_MODEL = "sd45"

# Fields
#   id        short id the page sends as `photo_model` (server allow-list key)
#   tier      1, 2, 3 ... (the page groups by this; empty tiers are not shown)
#   name      full name (button tooltip only);  short = the owner's code shown on the button
#   legacy    True = today's built-in path in studio_jobs_spicy.run_spicy_image
#   edit      model id used when the person adds at least one photo (image-to-image)
#   edit_usd  provider price per image for `edit`
#   t2i       model id used with no photo (text-to-image), or None if it has none
#   t2i_usd   provider price per image for `t2i`
#   max_refs  most photos the model accepts
#   min_refs  fewest photos it needs for `edit`
#   ref_field "image_urls" (a list) or "image_url" (one photo)
#   edit_in / t2i_in  fixed extra request fields
#   aspects   ratios the model accepts, or None to send no ratio
#   auto      what "auto" shape means
#   seed      True if the model takes a seed
#   note      one line the page shows under the buttons when this model is picked
PHOTO_MODELS = [
    {
        "id": "zs", "tier": 1, "name": "Z-Image Spicy", "short": "T1",
        "edit": None, "edit_usd": 0,
        "t2i": "alibaba/z-image-spicy/text-to-image", "t2i_usd": 0.01235,
        "t2i_name": "Z-Image Spicy",
        "max_refs": 0, "min_refs": 0,
        "note": "",
    },
    {
        "id": "q3", "tier": 2, "name": "Qwen Image 3.0", "short": "T2",
        "edit": "alibaba/qwen-image-3.0/edit", "edit_usd": 0.03,
        "t2i": "alibaba/qwen-image-3.0/text-to-image", "t2i_usd": 0.03,
        "t2i_name": "Qwen Image 3.0",
        "max_refs": 3, "min_refs": 1, "ref_field": "image_urls",
        "edit_in": {"resolution": "2k"}, "t2i_in": {"resolution": "2k"},
        "aspects": ("1:1", "16:9", "9:16", "4:3", "3:4", "3:2", "2:3", "21:9"),
        "auto": "omit", "seed": True,
        "note": "",
    },
    {
        "id": "sd45", "tier": 3, "name": "Seedream 4.5", "short": "T3",
        "legacy": True,
        "edit": "bytedance/seedream-4.5/edit", "edit_usd": 0.04,
        "t2i": "alibaba/z-image-spicy-pro/text-to-image", "t2i_usd": 0.019,
        "t2i_name": "Z-Image Spicy Pro",
        "max_refs": 14, "min_refs": 1,
        "note": "",
    },
]

_BY_ID = {m["id"]: m for m in PHOTO_MODELS}
WORDS_ONLY_MODELS = ("zs",)
PAGE_MAX_REFS = 4


def get(photo_model):
    """The table entry for an id, or None. Only ids in PHOTO_MODELS are ever accepted."""
    return _BY_ID.get(str(photo_model or "").strip().lower())


def from_request(d):
    """The id a request asks for: `photo_model`, or the vault carrier `look="model:<id>"`."""
    if not isinstance(d, dict):
        return ""
    raw = str(d.get("photo_model") or "").strip().lower()
    if not raw:
        look = str(d.get("look") or "").strip().lower()
        if look.startswith("model:"):
            raw = look[6:]
    return raw


def _credits(usd):
    from studio_jobs_spicy import usd_to_credits
    return usd_to_credits(usd)


def _usd_text(usd):
    s = ("%.4f" % float(usd)).rstrip("0")
    if s.endswith("."):
        s += "0"
    if len(s.split(".")[1]) < 2:
        s += "0" * (2 - len(s.split(".")[1]))
    return "$" + s


def quote(photo_model, n_refs):
    """Price and routing for a model with n photos."""
    spec = get(photo_model) or _BY_ID[DEFAULT_PHOTO_MODEL]
    n = max(0, int(n_refs or 0))
    max_refs = int(spec["max_refs"])
    if n == 0:
        if spec["t2i"]:
            kind, model, usd = "t2i", spec["t2i"], float(spec["t2i_usd"])
            ok, hint = True, ""
        else:
            kind, model, usd = "edit", spec["edit"], float(spec["edit_usd"])
            ok, hint = False, "%s needs a photo. Add one to use it." % spec["short"]
    elif not spec["edit"]:
        kind, model, usd = "t2i", spec["t2i"], float(spec["t2i_usd"])
        ok, hint = False, "%s is words only. Remove the photos to use it." % spec["short"]
    else:
        kind, model, usd = "edit", spec["edit"], float(spec["edit_usd"])
        ok, hint = True, ""
        if n > max_refs:
            ok = False
            hint = ("%s takes one photo only. Remove the extra photos to use it." % spec["short"]
                    if max_refs == 1 else
                    "%s takes up to %d photos. Remove some to use it." % (spec["short"], max_refs))
    notes = []
    if n == 0 and spec["t2i"] and spec.get("t2i_name") and spec["t2i_name"] != spec["name"]:
        notes.append("With no photo, words only: %s makes the picture." % spec["t2i_name"])
    if spec.get("note") and ok:
        notes.append(spec["note"])
    return {"id": spec["id"], "model": model, "kind": kind, "usd": usd, "credits": _credits(usd),
            "max_refs": max_refs, "ok": ok, "hint": hint, "notes": notes}


def catalog(n_refs):
    """Everything the page needs to draw the buttons for n photos, grouped by tier."""
    tiers = {}
    n = max(0, int(n_refs or 0))
    for spec in PHOTO_MODELS:
        if n == 0 and spec["id"] not in WORDS_ONLY_MODELS:
            continue
        q = quote(spec["id"], n_refs)
        if not q["ok"]:
            continue
        tiers.setdefault(int(spec["tier"]), []).append({
            "id": spec["id"], "name": spec["name"], "short": spec["short"],
            "credits": q["credits"],
            "max_refs": q["max_refs"], "enabled": q["ok"], "hint": q["hint"],
            "via": spec["t2i_name"] if (int(n_refs or 0) == 0 and spec.get("t2i_name")) else spec["name"],
        })
    return [{"tier": t, "label": "Tier %d" % t, "models": ms} for t, ms in sorted(tiers.items()) if ms]


def input_for(spec, kind, prompt, refs, aspect, seed, nearest_aspect=None):
    """The createTask `input` for a NEW-path model (not legacy)."""
    inp = {"prompt": prompt}
    if kind == "edit":
        if spec.get("ref_field") == "image_url":
            inp["image_url"] = refs[0]
        else:
            inp["image_urls"] = list(refs)
        inp.update(spec.get("edit_in") or {})
    else:
        inp.update(spec.get("t2i_in") or {})
    allowed = spec.get("aspects")
    aspect = (aspect or "").strip()
    if allowed:
        if aspect == "auto":
            if spec.get("auto") == "nearest" and kind == "edit" and refs and nearest_aspect:
                near = nearest_aspect(refs[0], allowed)
                if near:
                    inp["aspect_ratio"] = near
        elif aspect in allowed:
            inp["aspect_ratio"] = aspect
    if spec.get("seed") and seed:
        inp["seed"] = seed
    return inp
