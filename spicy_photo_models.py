"""Spicy Photos: the model tiers a person can pick (Tier 1, Tier 2, ...).

ONE table drives everything: the server allow-list, the price, which SpicyAPI endpoint
runs (edit vs text-to-image), the reference limit, and the buttons on the Photos page
(the page reads this list from /api/price, it has no copy of it).

ADD A MODEL / TIER 3: append one dict to PHOTO_MODELS below and nothing else. A tier with no
models is never shown. The fields are explained at the top of the list.

Pricing rule (owner, 2026-12-06): provider cost x 4, rounded UP to a whole credit, 1 credit = 1 cent
(studio_jobs_spicy.usd_to_credits). Prices and request fields come from SpicyAPI's catalog
(https://spicyapi.ai/api/agent) and each model's page, checked 2026-12-06.
"""
from __future__ import annotations

DEFAULT_PHOTO_MODEL = "sd45"

# Fields
#   id        short id the page sends as `photo_model` (server allow-list key)
#   tier      1, 2, 3 ... (the page groups by this; empty tiers are not shown)
#   name      full name (button tooltip only);  short = the owner's code shown on the button ("SD4.5")
#   legacy    True = today's built-in path in studio_jobs_spicy.run_spicy_image (Seedream 4.5 for
#             photos, Z-Image Spicy Pro for words only). Nothing here changes for it.
#   edit      model id used when the person adds at least one photo (image-to-image)
#   edit_usd  provider price per image for `edit`
#   t2i       model id used with no photo (text-to-image), or None if it has none
#   t2i_usd   provider price per image for `t2i`;  t2i_name = what runs with no photo, for the hint
#   max_refs  most photos the model accepts (SpicyAPI limit)
#   min_refs  fewest photos it needs for `edit`
#   ref_field "image_urls" (a list) or "image_url" (one photo)
#   edit_in / t2i_in  fixed extra request fields (e.g. the resolution tier that keeps the price)
#   aspects   ratios the model accepts, or None to send no ratio
#   auto      what "auto" shape means: "nearest" = pick the nearest supported ratio to photo 1,
#             "omit" = send nothing (the model keeps the photo's shape / defaults)
#   seed      True if the model takes a seed
#   note      one line the page shows under the buttons when this model is picked
PHOTO_MODELS = [
    {
        "id": "sd45", "tier": 1, "name": "Seedream 4.5", "short": "SD4.5", "legacy": True,
        "edit": "bytedance/seedream-4.5/edit", "edit_usd": 0.04,
        "t2i": "alibaba/z-image-spicy-pro/text-to-image", "t2i_usd": 0.019,
        "t2i_name": "Z-Image Spicy Pro",
        "max_refs": 14, "min_refs": 1,
        "note": "",
    },
    {
        # Owner 2026-12-08: Z-Image Spicy as its own pick, words only (no photos).
        "id": "zs", "tier": 1, "name": "Z-Image Spicy", "short": "ZS",
        "edit": None, "edit_usd": 0,
        "t2i": "alibaba/z-image-spicy/text-to-image", "t2i_usd": 0.01235,
        "t2i_name": "Z-Image Spicy",
        "max_refs": 0, "min_refs": 0,
        "note": "Words only. Remove the photos to use it.",
    },
    {
        "id": "sd55", "tier": 1, "name": "Seedream 5.5", "short": "SD5.5",
        "edit": "bytedance/seedream-5.5/edit", "edit_usd": 0.02,
        "t2i": "bytedance/seedream-5.5/text-to-image", "t2i_usd": 0.02, "t2i_name": "Seedream 5.5",
        "max_refs": 10, "min_refs": 1, "ref_field": "image_urls",
        # 1k and 1.5k cost $0.02, 2k costs $0.035, 3k $0.079: always ask for 1.5k so the price holds.
        "edit_in": {"resolution": "1.5k"}, "t2i_in": {"resolution": "1.5k"},
        "aspects": ("1:1", "4:3", "3:4", "16:9", "9:16", "3:2", "2:3", "21:9"), "auto": "nearest",
        "seed": False,
        "note": "Pictures come out at 1.5K, the size the $0.02 price covers.",
    },
    {
        "id": "qes", "tier": 2, "name": "Qwen Image Edit Spicy", "short": "Q",
        "edit": "alibaba/qwen-image-spicy-edit/edit", "edit_usd": 0.038,
        "t2i": None, "t2i_usd": 0, "t2i_name": "",
        "max_refs": 1, "min_refs": 1, "ref_field": "image_url",
        "aspects": None, "auto": "omit", "seed": True,
        "note": "Takes exactly one photo and keeps its shape. Needs a photo.",
    },
    {
        "id": "q2t", "tier": 2, "name": "Qwen Image 2.1 Turbo", "short": "Q2T",
        "edit": "alibaba/qwen-image-2.1-turbo/edit", "edit_usd": 0.0144,
        "t2i": "alibaba/qwen-image-2.1-turbo/text-to-image", "t2i_usd": 0.0144,
        "t2i_name": "Qwen Image 2.1 Turbo",
        "max_refs": 10, "min_refs": 1, "ref_field": "image_urls",
        "aspects": ("1:1", "16:9", "9:16", "4:3", "3:4", "3:2", "2:3", "21:9", "9:21", "2:1", "1:2",
                    "3:1", "1:3", "5:4", "4:5"),
        "auto": "omit", "seed": True,
        "note": "",
    },
    {
        # Owner's pick 2026-12-06. SpicyAPI lists it as policyTier "unrestricted" but mature: false.
        "id": "q3", "tier": 2, "name": "Qwen Image 3.0", "short": "Q3",
        "edit": "alibaba/qwen-image-3.0/edit", "edit_usd": 0.03,
        "t2i": "alibaba/qwen-image-3.0/text-to-image", "t2i_usd": 0.03, "t2i_name": "Qwen Image 3.0",
        "max_refs": 3, "min_refs": 1, "ref_field": "image_urls",
        # 1k and 2k are both $0.03: always ask for 2k.
        "edit_in": {"resolution": "2k"}, "t2i_in": {"resolution": "2k"},
        "aspects": ("1:1", "16:9", "9:16", "4:3", "3:4", "3:2", "2:3", "21:9"), "auto": "omit",
        "seed": True,
        "note": "",
    },
    # TIER 3 goes here: copy a dict above, set "tier": 3, and fill in the SpicyAPI model ids, prices and limits.
]

_BY_ID = {m["id"]: m for m in PHOTO_MODELS}
WORDS_ONLY_MODELS = ("zs", "sd55")
PAGE_MAX_REFS = 4  # photo slots on the Photos page in Spicy mode


def get(photo_model):
    """The table entry for an id, or None. Only ids in PHOTO_MODELS are ever accepted."""
    return _BY_ID.get(str(photo_model or "").strip().lower())


def from_request(d):
    """The id a request asks for: `photo_model`, or the vault carrier `look="model:<id>"`
    (the vault's relay forwards `look` but not new fields). Returns "" when nothing was asked."""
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
    """Price and routing for a model with n photos.

    Returns {id, model, kind ("edit"/"t2i"), usd, credits, max_refs, ok, hint, notes}.
    ok=False means this model can't run with that many photos (hint says why)."""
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
    """Everything the page needs to draw the buttons for n photos, grouped by tier.

    [{"tier": 1, "label": "Tier 1", "models": [{id, name, short, usd, usd_text, credits, max_refs,
                                                  enabled, hint, via}]}]"""
    tiers = {}
    n = max(0, int(n_refs or 0))
    for spec in PHOTO_MODELS:
        # Owner 2026-12-08: words only shows just Z-Image Spicy and Seedream 5.5; with photos,
        # only the models that can take that many photos. Anything that can't run is hidden.
        if n == 0 and spec["id"] not in WORDS_ONLY_MODELS:
            continue
        q = quote(spec["id"], n_refs)
        if not q["ok"]:
            continue
        tiers.setdefault(int(spec["tier"]), []).append({
            "id": spec["id"], "name": spec["name"], "short": spec["short"],
            "usd": q["usd"], "usd_text": _usd_text(q["usd"]), "credits": q["credits"],
            "max_refs": q["max_refs"], "enabled": q["ok"], "hint": q["hint"],
            "via": spec["t2i_name"] if (int(n_refs or 0) == 0 and spec.get("t2i_name")) else spec["name"],
        })
    return [{"tier": t, "label": "Tier %d" % t, "models": ms} for t, ms in sorted(tiers.items()) if ms]


def input_for(spec, kind, prompt, refs, aspect, seed, nearest_aspect=None):
    """The createTask `input` for a NEW-path model (not legacy). `nearest_aspect(url, allowed)` is
    studio_jobs_spicy._nearest_aspect, passed in so this file stays free of server imports."""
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
