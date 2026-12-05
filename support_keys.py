"""Per-person xAI support keys. Recovered from app.py @ 665ab5e^ (deleted in 665ab5e)."""
import os


def _support_agent_key(role: str = "debug") -> str:
    """One person / one job → one env key. NO mixing, NO fallthrough, NO image pool.

    Named after the people (set these on Render exactly):

      Vanessa (chat)  → XAI_VANESSA_API_KEY
      Mira (chat)     → XAI_MIRA_API_KEY
      Sal (chat)      → XAI_DEBUG_SUPPORT_API_KEY   (or XAI_SAL_API_KEY)
      Ashley (chat)   → XAI_USER_SUPPORT_API_KEY    (or XAI_ASHLEY_API_KEY)
      Ara voice/TTS   → XAI_TTS_API_KEY

    Image/video only  → XAI_API_KEYS  (separate pool — never used here)
    """
    role = (role or "debug").strip().lower()

    def _own(env: str) -> str:
        k = (os.getenv(env) or "").strip()
        if not k:
            return ""
        # Never treat a comma-list as one key
        if "," in k:
            k = k.split(",")[0].strip()
        return k

    # Prefer person-named envs, then legacy names that still mean ONLY that person.
    # Vanessa uses THREE silos (never mix):
    #   chat  → XAI_VANESSA_API_KEY
    #   hear  → XAI_VANESSA_STT_API_KEY / XAI_STT_API_KEY  (speech-to-text)
    #   speak → XAI_VANESSA_TTS_API_KEY / XAI_TTS_API_KEY  (text-to-speech Ara)
    if role in ("vanessa", "nessa", "admin_companion"):
        return _own("XAI_VANESSA_API_KEY") or ""
    if role in ("mira",):
        return _own("XAI_MIRA_API_KEY") or ""
    if role in ("tts",):
        # Speak only — never chat key, never image pool
        return _own("XAI_VANESSA_TTS_API_KEY") or _own("XAI_TTS_API_KEY") or ""
    if role in ("stt", "speech_to_text", "transcribe"):
        # Hear: dedicated STT key preferred; else Vanessa's own key (so her key is used).
        # Never TTS key (speak silo). Never image pool.
        return (
            _own("XAI_VANESSA_STT_API_KEY")
            or _own("XAI_STT_API_KEY")
            or _own("XAI_VANESSA_API_KEY")
            or ""
        )
    if role in ("debug", "admin", "architect", "multi", "sal"):
        return _own("XAI_SAL_API_KEY") or _own("XAI_DEBUG_SUPPORT_API_KEY") or ""
    if role in ("user", "front", "customer", "help", "ashley"):
        return _own("XAI_ASHLEY_API_KEY") or _own("XAI_USER_SUPPORT_API_KEY") or ""
    return ""
