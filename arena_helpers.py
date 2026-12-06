"""Arena/character-action/compositing helpers recovered from app.py @ 39f2dd9^ and 98623b4^
(deleted in 39f2dd9 / 98623b4)."""
import os, re, json, time, uuid, base64, hashlib, random, datetime
from io import BytesIO
from pathlib import Path
import requests
from credit_wallet import deduct_update
from character_helpers import character_pack_credit_cost
from app_shared import app, supabase
try:
    from PIL import Image, ImageDraw
except Exception:  # Pillow optional at import time
    Image = ImageDraw = None



_ACTION_BASE = (
    "The characters from the image come together in a single shared scene {bg}. "
    "{action} Smooth cinematic animation, clean natural motion, keep each "
    "character perfectly consistent in face, body, clothing and proportions, high quality "
    "3D animated style."
)


_ACTION_BASE_SOLO = (
    "The character from the image performs in a single shared scene {bg}. "
    "{action} Smooth cinematic animation, clean natural motion, keep the "
    "character perfectly consistent in face, body, clothing and proportions, high quality "
    "3D animated style."
)


ARENA_BACKGROUNDS = [
    {"key": "green_stage", "label": "Green Coordinate Stage", "scene": "on a glowing green wireframe coordinate grid floor (chroma-key green stage), feet planted on grid lines, plain green grid room"},
    {"key": "studio", "label": "Clean Studio",     "scene": "in a clean, softly lit photo studio"},
    {"key": "arena",  "label": "Roman Colosseum",   "scene": "inside the ancient Roman Colosseum: sand floor, weathered stone arches and tiers packed with a roaring crowd, golden late-afternoon sun, dust in the air, monumental stone architecture (not a purple CGI void, not a clean studio)"},
    {"key": "throne", "label": "Throne Room",       "scene": "in an ornate royal throne room with banners and golden pillars"},
    {"key": "neon",   "label": "Neon City",         "scene": "on a futuristic neon-lit city street at night"},
    {"key": "forest", "label": "Enchanted Forest",  "scene": "in a lush enchanted forest with sunbeams through the trees"},
    {"key": "beach",  "label": "Beach Sunset",      "scene": "on a tropical beach at golden-hour sunset"},
    {"key": "space",  "label": "Outer Space",       "scene": "in deep outer space among stars and distant nebulae"},
    {"key": "ring",   "label": "Boxing Ring",       "scene": "in a professional boxing ring under bright spotlights"},
    {"key": "highway","label": "Open Highway",       "scene": "speeding down a wide open desert highway at sunset"},
    {"key": "track",  "label": "Race Track",         "scene": "on a professional race track with grandstands and checkered flags"},
    {"key": "snow",   "label": "Snowy Mountain",     "scene": "on a snowy mountain peak with falling snow and icy wind"},
    {"key": "slope",  "label": "Ski Slope",          "scene": "on a steep snowy ski slope carving through powder"},
    {"key": "desert", "label": "Desert Dunes",       "scene": "across vast desert sand dunes at golden sunset"},
    {"key": "court",  "label": "Basketball Court",   "scene": "on an outdoor basketball court under city lights"},
    {"key": "stadium","label": "Sports Stadium",     "scene": "in a packed sports stadium under bright floodlights"},
    {"key": "field",  "label": "Sports Field",       "scene": "on a lush green sports field"},
    {"key": "tennis", "label": "Tennis Court",       "scene": "on a professional tennis court"},
    {"key": "ballroom","label": "Grand Ballroom",    "scene": "in an elegant grand ballroom with glittering chandeliers"},
    {"key": "club",   "label": "Night Club",         "scene": "in a dark nightclub with colorful lights and a dance floor"},
    {"key": "rooftop","label": "City Rooftop",       "scene": "on a city rooftop at night with the skyline glowing behind"},
]


_BATTLE_ARENA_BGS = [  # scene wording is Claude's; Nick may replace it
    {"key": "neon_rooftop", "label": "Neon Rooftop", "scene": "on a rain-slick rooftop high above a neon city at night, glowing signs and skyscrapers all around"},
    {"key": "throne_hall",  "label": "Throne Hall",  "scene": "in a vast stone throne hall lit by torches, banners on the pillars and a towering throne behind"},
    {"key": "storm_coast",  "label": "Storm Coast",  "scene": "on black rocks at a stormy coastline, huge waves crashing, lightning across a dark sky"},
    {"key": "ice_citadel",  "label": "Ice Citadel",  "scene": "inside a glittering ice citadel, frozen pillars and blue light, snow drifting through the air"},
    {"key": "circuit_void", "label": "Circuit Void", "scene": "in a dark digital void with glowing cyan circuit lines racing across the floor and sky"},
]


BATTLE_ARENAS = [b["key"] for b in _BATTLE_ARENA_BGS]


ARENA_BG_BY_KEY = {b["key"]: b for b in ARENA_BACKGROUNDS + _BATTLE_ARENA_BGS}


ARENA_ACTIONS_MAIN = {
    "fight":    {"label": "Fight",      "emoji": "🥊", "bg": "arena",
                 "action": "They engage in an energetic, dynamic martial-arts fight with dodging, striking and acrobatic action poses."},
    "romance":  {"label": "Romance",    "emoji": "💕", "bg": "rooftop",
                 "action": "They share a tender romantic moment, drawing close and gazing at each other with gentle affectionate movement."},
    "dance":    {"label": "Dance",      "emoji": "💃", "bg": "ballroom",
                 "action": "They dance together joyfully and in sync, with flowing, graceful, rhythmic movement."},
    # Hug is intentionally NOT a wholesome hug (product secret) — only fix spellings, keep content.
    "hug":      {"label": "Hug",        "emoji": "🤗", "bg": "studio",
                 "action": "They walk towards each other and are immediately overcome with animalistic arousal."},
    # Default / male+male High Five: just a high five (never intimate).
    "highfive": {"label": "High Five",  "emoji": "🙌", "bg": "stadium",
                 "action": "They just give each other a high five — hands meet overhead in a simple, "
                           "friendly celebratory gesture, nothing romantic or intimate."},
    "faceoff":  {"label": "Face-Off",   "emoji": "⚔️", "bg": "arena",
                 "action": "They face off in a dramatic stare-down before an epic showdown, with intense cinematic tension."},
}


HIGHFIVE_MF_ACTION = (
    "They attack each other, unleashing their arousal in a passionate display of affection, "
    "seeming somewhat unnecessarily and explicitly overdoing it to the viewer."
)


ARENA_ACTIONS_OTHER = {
    "yoga":      {"label": "Partner yoga", "emoji": "🧘", "bg": "studio",
                  "action": "They guide each other through deep partner stretches, hips pressed close, breath syncing, slow flexing holds that turn heated and breathless."},
    "netflix":   {"label": "Movie night",  "emoji": "🍿", "bg": "studio",
                  "action": "They sink into the couch together, blankets tangled, bodies gravitating closer until the screen is forgotten and only close, restless cuddling remains."},
    "sunscreen": {"label": "Beach day",    "emoji": "🏖️", "bg": "beach",
                  "action": "One offers to help with sunscreen — slow hands tracing shoulders and back, lingering strokes, playful squirming and grateful leaning into the touch."},
    "massage":   {"label": "Shoulder rub", "emoji": "💆", "bg": "studio",
                  "action": "They trade a shoulder rub that starts professional then drifts lower, firmer pressure, soft sighs, neither asking the other to stop."},
    "rain":      {"label": "Caught in rain", "emoji": "🌧️", "bg": "neon",
                  "action": "Soaked shirts clinging, they duck under an awning pressed together for warmth, foreheads close, sharing heat until the storm feels like an excuse."},
    "cooking":   {"label": "Kitchen chemistry", "emoji": "👩‍🍳", "bg": "studio",
                  "action": "They cook side by side — reaching for the same spoon, hips brushing at the counter, tasting from the same spoon, laughter turning slow and hungry."},
    "photoshoot":{"label": "Photoshoot",   "emoji": "📸", "bg": "studio",
                  "action": "A flirty photoshoot — suggestive poses, come-hither glances, one adjusting the other's outfit with hands that stay too long, chemistry obvious between shutter clicks."},
    "sleepover": {"label": "Sleepover",    "emoji": "🛏️", "bg": "studio",
                  "action": "Pillow fight escalates to wrestling on the bed, tangled limbs, breathless giggling settling into stillness face-to-face, neither rolling away."},
    "wine":      {"label": "After the wine", "emoji": "🍷", "bg": "ballroom",
                  "action": "After the wine, the female attacks the male with animalistic arousal, hypnotized and in an immensely determined state, unable to stop herself."},
    "trampoline":{"label": "Invisible trampoline", "emoji": "🤸", "bg": "stadium",
                  "action": "She bounces on the invisible trampoline on the man's lap, joyously occupied with entertainment the whole time, playful rhythmic motion that never lets up."},
}


LEWD_ACTION_KEY = "lewd"


ARENA_EXTRA_SCENE_CREDITS = 0  # Arena charges the same as Videos: 4x cost, no surcharge (owner, 2026-12-02)


ARENA_TWO_MALE_LEWD_ACTION = (
    "The two men make contact seeming like they're about to get intimate for an ideal, cute moment, "
    "and then suddenly the more dominant character smacks the other and says, outraged, "
    "\"Do I look like I go that way?\" as the other party stands there shocked and slightly embarrassed."
)


CHARACTER_ACTIONS = {**ARENA_ACTIONS_MAIN, **ARENA_ACTIONS_OTHER}


def arena_adult_surcharge(action_key: str) -> int:
    """Credit surcharge for Arena More/Lewd chips (not an adult-store label)."""
    if not action_key:
        return 0
    k = str(action_key).strip().lower()
    if is_lewd_random_action(k) or k in ARENA_ACTIONS_OTHER:
        return int(ARENA_EXTRA_SCENE_CREDITS)
    return 0


MOTION_SCENARIOS = {
    # ── Combat ──
    "fencing":   {"label": "Fencing Duel", "emoji": "🤺", "category": "Combat", "bg": "arena",
                  "action": "The two characters fight an intense fencing duel — advancing and retreating footwork, blades clashing, lunges, parries and quick ripostes, dramatic sword-fighting motion."},
    "boxing":    {"label": "Boxing Match", "emoji": "🥊", "category": "Combat", "bg": "ring",
                  "action": "a simple boxing fight"},
    "swordfight":{"label": "Sword Fight",  "emoji": "⚔️", "category": "Combat", "bg": "throne",
                  "action": "The two characters clash in an epic sword fight — swinging heavy blades, blocking, spinning strikes and dramatic slow-motion parries."},
    "kungfu":    {"label": "Kung-Fu",      "emoji": "🥋", "category": "Combat", "bg": "forest",
                  "action": "The two characters spar in a clean kung-fu battle — spinning kicks, blocks, sweeps and acrobatic martial-arts choreography."},
    "karate":    {"label": "Karate",       "emoji": "🥷", "category": "Combat", "bg": "studio",
                  "action": "The two characters face off in a disciplined karate match — sharp punches, high kicks, blocks and kiai stances with crisp explosive motion."},
    "wrestling": {"label": "Wrestling",    "emoji": "🤼", "category": "Combat", "bg": "ring",
                  "action": "intense wrestling match"},
    "mma":       {"label": "MMA Cage",     "emoji": "🥊", "category": "Combat", "bg": "arena",
                  "action": "intense MMA fight"},
    "lightsaber":{"label": "Lightsaber",   "emoji": "🔦", "category": "Combat", "bg": "space",
                  "action": "The two characters duel with glowing energy sabers — spinning strikes, blade locks, force-flung motion and cinematic sci-fi choreography."},
    "staff":     {"label": "Staff Fight",  "emoji": "🥢", "category": "Combat", "bg": "forest",
                  "action": "The two characters fight with long staffs — spinning twirls, blocks, sweeps and rapid strikes with martial-arts flair."},
    "standoff":  {"label": "Standoff",     "emoji": "😤", "category": "Combat", "bg": "neon",
                  "action": "The two characters hold a tense cinematic standoff — slow circling, locked eyes, dramatic wind and rising tension before an explosive clash."},
    # ── Sports ──
    "basketball":{"label": "Basketball",   "emoji": "🏀", "category": "Sports", "bg": "court",
                  "action": "The two characters play intense 1-on-1 basketball — dribbling, crossovers, jump shots, dunks and defense with athletic movement."},
    "football":  {"label": "Football",     "emoji": "🏈", "category": "Sports", "bg": "stadium",
                  "action": "The two characters play football — one charging with the ball, the other tackling, with explosive sprints, jukes and a hard hit."},
    "baseball":  {"label": "Baseball",     "emoji": "⚾", "category": "Sports", "bg": "stadium",
                  "action": "The two characters play baseball — one pitching a fast throw, the other swinging the bat and connecting with a powerful home-run hit."},
    "soccer":    {"label": "Soccer",       "emoji": "⚽", "category": "Sports", "bg": "field",
                  "action": "The two characters play soccer — dribbling, fancy footwork, a slide tackle and a powerful bicycle-kick shot on goal."},
    "tennis":    {"label": "Tennis",       "emoji": "🎾", "category": "Sports", "bg": "tennis",
                  "action": "The two characters play a fast tennis rally — sprinting, powerful serves, forehands, backhands and diving returns across the net."},
    "skiing":    {"label": "Skiing",       "emoji": "⛷️", "category": "Sports", "bg": "slope",
                  "action": "The two characters ski down a snowy slope side by side, carving fast turns, spraying powder, catching air off a jump."},
    "snowboard": {"label": "Snowboarding", "emoji": "🏂", "category": "Sports", "bg": "slope",
                  "action": "The two characters snowboard down a mountain, carving, spraying snow and launching off a jump with spinning tricks."},
    "dirtbike":  {"label": "Dirt Bikes",   "emoji": "🏍️", "category": "Sports", "bg": "desert",
                  "action": "The two characters ride dirt bikes across rough terrain, jumping dunes, kicking up dust and pulling airborne tricks."},
    "quad":      {"label": "Quad / ATV",   "emoji": "🛞", "category": "Sports", "bg": "desert",
                  "action": "The two characters race quad ATVs across dunes, drifting, jumping and throwing up sprays of sand."},
    "snowmobile":{"label": "Snowmobile",   "emoji": "🛷", "category": "Sports", "bg": "snow",
                  "action": "The two characters race snowmobiles across a snowy landscape, carving, jumping and blasting up sprays of snow."},
    "surfing":   {"label": "Surfing",      "emoji": "🏄", "category": "Sports", "bg": "beach",
                  "action": "The two characters surf a big ocean wave, carving the face, cutting back and riding through the barrel with clean motion."},
    "skate":     {"label": "Skateboarding","emoji": "🛹", "category": "Sports", "bg": "rooftop",
                  "action": "The two characters skateboard, ollieing, grinding rails and landing kickflips with dynamic street-style motion."},
    "golf":      {"label": "Golf",         "emoji": "⛳", "category": "Sports", "bg": "field",
                  "action": "The two characters play golf — winding up smooth powerful drives, following through and watching the ball soar."},
    # ── Dance ──
    "danceoff":  {"label": "Dance-Off",    "emoji": "🕺", "category": "Dance", "bg": "neon",
                  "action": "The two characters battle in a high-energy dance-off — synced then competing moves, spins, freezes and rhythmic flowing motion."},
    "tango":     {"label": "Tango",        "emoji": "💃", "category": "Dance", "bg": "ballroom",
                  "action": "The two characters dance a passionate tango — sharp dramatic steps, dips, spins and close intense partner movement."},
    "waltz":     {"label": "Ballroom Waltz","emoji": "🎩", "category": "Dance", "bg": "ballroom",
                  "action": "The two characters dance an elegant ballroom waltz — gliding, twirling and sweeping graceful partner motion."},
    "salsa":     {"label": "Salsa",        "emoji": "🌶️", "category": "Dance", "bg": "club",
                  "action": "The two characters dance energetic salsa — fast footwork, spins, dips and rhythmic hip movement."},
    "ballet":    {"label": "Ballet",       "emoji": "🩰", "category": "Dance", "bg": "studio",
                  "action": "The two characters perform graceful ballet — leaps, pirouettes, lifts and flowing elegant movement."},
    "breakdance":{"label": "Breakdance",   "emoji": "🤸", "category": "Dance", "bg": "neon",
                  "action": "The two characters break-dance battle — spins, windmills, freezes, footwork and acrobatic power moves."},
    "hiphop":    {"label": "Hip-Hop",      "emoji": "🧢", "category": "Dance", "bg": "club",
                  "action": "The two characters dance hip-hop — sharp popping, locking, grooves and synchronized street choreography."},
    "contemporary":{"label": "Contemporary","emoji": "🌀", "category": "Dance", "bg": "studio",
                  "action": "The two characters perform contemporary dance — clean expressive movement, extensions, lifts and emotional flowing motion."},
    "swing":     {"label": "Swing",        "emoji": "🎷", "category": "Dance", "bg": "ballroom",
                  "action": "The two characters dance lively swing — bouncy footwork, spins, flips and playful energetic partner motion."},
    # ── Racing ──
    "motorace":  {"label": "Motorcycle Race", "emoji": "🏍️", "category": "Racing", "bg": "highway",
                  "action": "The two characters race high-speed motorcycles side by side, leaning hard into the turns, weaving and jockeying for the lead, with motion blur, speed lines and roaring engines."},
    "carrace":   {"label": "Convertible Race", "emoji": "🏎️", "category": "Racing", "bg": "track",
                  "action": "The two characters race sleek open-top convertibles side by side, drifting around corners neck-and-neck, engines roaring, wind whipping, cinematic high-speed car-chase motion."},
}


def is_lewd_random_action(action_key: str) -> bool:
    return action_key in (LEWD_ACTION_KEY, "brandon")


def is_lustful_arena_action(action_key: str) -> bool:
    """Intimate / More / lewd-style chips (surcharge helpers + two-male slap routing)."""
    k = (action_key or "").strip().lower()
    return is_lewd_random_action(k) or k in ARENA_ACTIONS_OTHER or k in ("hug", "romance")


def is_two_male_slap_action(action_key: str) -> bool:
    """Male+male never gets heated/intimate video — they slap instead.

    High Five stays a plain high five for two males (not slap, not intimate).
    """
    k = (action_key or "").strip().lower()
    if k == "highfive":
        return False
    # Hug, romance, More chips, lewd-random → slap for M+M
    return is_lustful_arena_action(k)


def resolve_arena_action(action_key: str) -> str:
    import random
    if is_lewd_random_action(action_key):
        return random.choice(list(ARENA_ACTIONS_OTHER.keys()))
    return action_key


def _gender_word(gender: str) -> str:
    g = (gender or "").strip().lower()
    if g in ("male", "m", "man", "boy"):
        return "male"
    if g in ("female", "f", "woman", "girl"):
        return "female"
    return ""


def _is_two_male_arena_pair(rows: dict, ids: list) -> bool:
    if len(ids) != 2:
        return False
    genders = [_gender_word(rows[i].get("gender")) for i in ids if i in rows]
    return len(genders) == 2 and all(g == "male" for g in genders)


def _is_highfive_heated_pair(rows: dict, ids: list) -> bool:
    """High Five heated line: M+F or F+F only. Never male+male."""
    if len(ids) != 2:
        return False
    genders = [_gender_word(rows[i].get("gender")) for i in ids if i in rows]
    if len(genders) != 2 or not all(genders):
        return False
    # Block male+male explicitly
    if genders[0] == "male" and genders[1] == "male":
        return False
    # Allow male+female or female+female
    return set(genders) <= {"male", "female"} and "female" in genders


def character_action_prompt(action_key: str, scene: str = None, char_count: int = 2,
                            custom_action: str = None) -> str:
    bg = scene.strip() if scene and scene.strip() else "on a clean background"
    # User-written interaction (Arena Custom)
    if (action_key or "").strip().lower() == "custom" or (custom_action and (action_key or "").strip().lower() in ("", "custom")):
        action = (custom_action or "").strip()
        if not action:
            return ""
        # Keep user direction but frame it for multi-character video
        if char_count == 1:
            if not action.lower().startswith("the character"):
                action = f"The character: {action}"
            return _ACTION_BASE_SOLO.format(action=action, bg=bg)
        if not any(action.lower().startswith(p) for p in ("the two", "they ", "the characters")):
            action = f"The characters: {action}"
        return _ACTION_BASE.format(action=action, bg=bg)

    action_key = resolve_arena_action(action_key)
    act = CHARACTER_ACTIONS.get(action_key) or MOTION_SCENARIOS.get(action_key)
    if not act:
        return ""
    action = act["action"]
    # Solo presets: rephrase dual language into singular performance.
    if char_count == 1:
        action = action.replace("The two characters", "The character").replace(
            "the two characters", "the character"
        )
        if action.startswith("They "):
            action = "The character " + action[5:]
        return _ACTION_BASE_SOLO.format(action=action, bg=bg)
    return _ACTION_BASE.format(action=action, bg=bg)


def arena_action_prompt(action_key: str, scene: str = None, *, rows: dict = None, ids: list = None,
                        custom_action: str = None) -> tuple:
    """Return (prompt, resolved_action_key). Lustful + two males uses ARENA_TWO_MALE_LEWD_ACTION.

    High Five heated line: male+female or female+female only — never male+male.
    """
    key = (action_key or "").strip().lower()
    if key == "custom":
        n = len(ids or []) or 2
        prompt = character_action_prompt("custom", scene, char_count=n, custom_action=custom_action)
        return prompt, "custom"
    bg = scene.strip() if scene and scene.strip() else "on a clean background"
    if key == "highfive" and rows and ids:
        # Male+male → plain high five only. Heated line only M+F or F+F.
        if _is_highfive_heated_pair(rows, ids):
            return _ACTION_BASE.format(action=HIGHFIVE_MF_ACTION, bg=bg), "highfive"
        # Explicit clean high five for two males (and any other non-heated pair)
        act = CHARACTER_ACTIONS.get("highfive") or {}
        clean = act.get("action") or (
            "They just give each other a high five — hands meet overhead in a simple, "
            "friendly celebratory gesture, nothing romantic or intimate."
        )
        return _ACTION_BASE.format(action=clean, bg=bg), "highfive"
    # Two guys: no intimate/hug/romance/More heat — they smack each other instead
    if is_two_male_slap_action(action_key) and rows and ids and _is_two_male_arena_pair(rows, ids):
        return _ACTION_BASE.format(action=ARENA_TWO_MALE_LEWD_ACTION, bg=bg), "two_male_lewd"
    picked = resolve_arena_action(action_key) if is_lewd_random_action(action_key) else action_key
    return character_action_prompt(picked, scene), picked


def _load_background_image(key: str):
    """Load static/backgrounds/<key>.jpg|.png if present."""
    if not key:
        return None
    for ext in (".jpg", ".jpeg", ".png", ".webp"):
        img_path = os.path.join(app.static_folder, "backgrounds", f"{key}{ext}")
        if os.path.exists(img_path):
            try:
                return Image.open(img_path)
            except Exception:
                return None
    return None


CHARACTER_PACK_CREDIT_COST = character_pack_credit_cost()  # e.g. 1+18=19 at 3 cr/s


def _load_image_any(url: str) -> Image.Image:
    """Load an image from a data: URI or an http(s) URL into a PIL image."""
    if url.startswith("data:"):
        _, b64 = url.split(",", 1)
        raw = base64.b64decode(b64)
    else:
        resp = requests.get(url, timeout=60)
        resp.raise_for_status()
        raw = resp.content
    return Image.open(BytesIO(raw)).convert("RGB")


def composite_characters(urls: list) -> str:
    """Place N approved character images side-by-side on a white frame and return a data URI.

    The video generator only accepts one source image, so multiple characters must share a
    single frame before they can be animated together.
    """
    target_h = 768
    frames = []
    for u in urls:
        if not u:
            continue
        im = _load_image_any(u)
        w = max(1, int(im.width * target_h / im.height))
        frames.append(im.resize((w, target_h)))
    if not frames:
        raise ValueError("No images to composite.")
    gap = 24
    total_w = sum(f.width for f in frames) + gap * (len(frames) - 1)
    canvas = Image.new("RGB", (total_w, target_h), (255, 255, 255))
    x = 0
    for f in frames:
        canvas.paste(f, (x, 0))
        x += f.width + gap
    buf = BytesIO()
    canvas.save(buf, format="JPEG", quality=90)
    return "data:image/jpeg;base64," + base64.b64encode(buf.getvalue()).decode()


def _key_out_white(im: Image.Image, thresh: int = 32) -> Image.Image:
    """Make the border-connected near-white background transparent via flood-fill from
    the four corners. Interior white (e.g. white clothing) is preserved, so a character
    on a white card can be dropped onto a scene without an ugly white box."""
    from PIL import ImageDraw
    im = im.convert("RGBA")
    rgb = im.convert("RGB")
    SENT = (0, 255, 1)  # sentinel colour unlikely to occur in the art
    for corner in [(0, 0), (im.width - 1, 0), (0, im.height - 1), (im.width - 1, im.height - 1)]:
        try:
            ImageDraw.floodfill(rgb, corner, SENT, thresh=thresh)
        except Exception:
            pass
    pr, px = rgb.load(), im.load()
    for y in range(im.height):
        for x in range(im.width):
            if pr[x, y] == SENT:
                r, g, b, _ = px[x, y]
                px[x, y] = (r, g, b, 0)
    return im


def _fit_cover(im: Image.Image, w: int, h: int) -> Image.Image:
    """Resize + center-crop an image to exactly cover w×h (like CSS background-size:cover)."""
    im = im.convert("RGBA")
    scale = max(w / im.width, h / im.height)
    im = im.resize((max(1, int(im.width * scale)), max(1, int(im.height * scale))), Image.LANCZOS)
    x = (im.width - w) // 2
    y = (im.height - h) // 2
    return im.crop((x, y, x + w, y + h))


def composite_on_background(char_urls: list, bg_image: Image.Image) -> str:
    """Place the characters (white background keyed out) onto a scene image, standing
    side-by-side along the bottom, and return a data URI for the video generator."""
    W, H = 1024, 576
    canvas = _fit_cover(bg_image, W, H)
    char_h = int(H * 0.86)
    cut = []
    for u in char_urls:
        if not u:
            continue
        keyed = _key_out_white(_load_image_any(u))
        w = max(1, int(keyed.width * char_h / keyed.height))
        cut.append(keyed.resize((w, char_h), Image.LANCZOS))
    if not cut:
        raise ValueError("No images to composite.")
    gap = 24
    total_w = sum(c.width for c in cut) + gap * (len(cut) - 1)
    if total_w > W - 24:  # many fighters (teams): shrink them all to fit the frame
        k = (W - 24) / total_w
        cut = [c.resize((max(1, int(c.width * k)), max(1, int(c.height * k))), Image.LANCZOS) for c in cut]
        total_w = sum(c.width for c in cut) + gap * (len(cut) - 1)
    x = (W - total_w) // 2
    for c in cut:
        canvas.alpha_composite(c, (max(0, x), H - c.height))
        x += c.width + gap
    buf = BytesIO()
    canvas.convert("RGB").save(buf, format="JPEG", quality=90)
    return "data:image/jpeg;base64," + base64.b64encode(buf.getvalue()).decode()


def _spend_credits(user_id, amount: int, row=None) -> bool:
    """Deduct from unified wallet. Returns False if insufficient."""
    if row is None:
        res = supabase.table("users").select("credits,picture_credits,video_credits").eq("id", user_id).single().execute()
        row = res.data or {}
    new_vals = deduct_update(row, amount)
    if new_vals is None:
        return False
    supabase.table("users").update(new_vals).eq("id", user_id).execute()
    return True


def _apply_spend(user_id, row: dict, amount: int, extra: dict = None) -> bool:
    new_vals = deduct_update(row, amount)
    if new_vals is None:
        return False
    if extra:
        new_vals.update(extra)
    supabase.table("users").update(new_vals).eq("id", user_id).execute()
    return True
