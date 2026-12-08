"""Character card level / XP / abilities. Recovered from app.py @ 665ab5e^
(deleted in 665ab5e "Remove Eternal Rivals section from app.py")."""

CARD_LEVEL_XP = (0, 1000, 3000, 7000)  # Lv1 / Lv2 / Lv3 / Lv4


CARD_MAX_LEVEL = 4


CARD_SKILL_EFFECTS = (
    "Weakest stat +50",
    "Opponent's best stat → 0",
    "All stats +50",
    "Wins vs any lower level",
)


CARD_SKILL_DEFAULT_NAMES = ("Level 1", "Level 2", "Level 3", "Level 4")


def _card_level_from_xp(xp: int) -> int:
    xp = max(0, int(xp or 0))
    level = 1
    for i, need in enumerate(CARD_LEVEL_XP):
        if xp >= need:
            level = i + 1
    return min(CARD_MAX_LEVEL, level)


def _card_abilities_catalog(gender: str = "", written=None) -> list:
    """Four skills, one per level. Uses the character's AI-written skills when saved."""
    out = []
    for i, effect in enumerate(CARD_SKILL_EFFECTS):
        w = written[i] if isinstance(written, list) and i < len(written) and isinstance(written[i], dict) else {}
        out.append({
            "id": f"skill_{i + 1}",
            "level": i + 1,
            "name": w.get("name") or CARD_SKILL_DEFAULT_NAMES[i],
            "text": w.get("description") or effect,
            "effect": effect,
        })
    return out


def character_card_progress(char_row: dict = None, *, gender: str = "", name: str = "", char_id=None) -> dict:
    """Level, XP, and unlocked abilities for a roster character."""
    row = char_row or {}
    try:
        xp = max(0, int(row.get("card_xp") or 0))
    except (TypeError, ValueError):
        xp = 0
    try:
        level = int(row.get("card_level") or 0)
    except (TypeError, ValueError):
        level = 0
    if level < 1:
        level = _card_level_from_xp(xp)
    level = max(1, min(CARD_MAX_LEVEL, level))
    # Re-sync level from XP (XP is source of truth)
    level = _card_level_from_xp(xp)
    g = gender or row.get("gender") or ""
    catalog = _card_abilities_catalog(g, row.get("card_abilities"))
    abilities = []
    for ab in catalog:
        unlocked = level >= int(ab["level"])
        abilities.append({
            **ab,
            "unlocked": unlocked,
            "locked": not unlocked,
        })
    next_need = None
    if level < CARD_MAX_LEVEL:
        next_need = CARD_LEVEL_XP[level]  # XP to reach level+1
    return {
        "level": level,
        "xp": xp,
        "xp_to_next": None if next_need is None else max(0, next_need - xp),
        "xp_next_threshold": next_need,
        "max_level": CARD_MAX_LEVEL,
        "abilities": abilities,
        "unlocked_count": sum(1 for a in abilities if a["unlocked"]),
    }


