# archive/

Code and notes kept for reference only. Nothing in this folder is imported, registered, or served by the app.

| File | Why it is here |
|---|---|
| `routes/3d_characters.py` | Alternate PoYo Meshy-6 3D blueprint. Never registered: the live `/api/3d/*` routes come from `three_d_character_gen.py`, and a module name starting with a digit cannot be imported anyway. |
| `handoffs/` | Past hand-off notes (see [handoffs/README.md](handoffs/README.md) for the index). Moved from `HANDOFFS/` on 2026-12-06. |
| `components/ArenaBattleGenerator.jsx` | Stand-alone React prototype for the Arena. Not referenced by any template or build. |

To bring something back, move it out of `archive/`, wire it up explicitly, and check it in a PR first (main auto-deploys).
