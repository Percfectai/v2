# Handoffs archive (index)

Past hand-off notes, kept for history. **Nothing here is read by the app.** Current rules are in [../../AGENTS.md](../../AGENTS.md), the code map in [../../docs/NAVIGATION.md](../../docs/NAVIGATION.md), and the running change record in [../../docs/AI_LOGBOOK.md](../../docs/AI_LOGBOOK.md).

> Paths inside these files are historical. `HANDOFFS/<file>` now means `archive/handoffs/<file>`. Mentions of `~/percfectstudios`, `nickpelectrical/percfectstudios`, `percfectstudios.onrender.com` or Supabase project `biofeygmxomcpaxqkgfe` refer to the **retired** stack. Never point code at them. Files they mention that were not carried over (`HANDOFFS/vision/…`, `ACTIVE_AGENTS.md`, `3D_PRIVATE.md`, `13_CARDS.md`, `02_CHARACTERS.md`) are not in this repo.

| Date | File | Topic | Read it when |
|---|---|---|---|
| 2026-09-24 | [2026-09-24_STRIPE_MONEY_SAFETY.md](2026-09-24_STRIPE_MONEY_SAFETY.md) | Stripe grant hardening: grant only on `paid` with `amount_total > 0`, no free subscription grants, idempotent ledger | You touch credits, Stripe or the wallet (**still current**) |
| 2026-10-17 | [REBUILD_CARRYOVER_MANIFEST.md](REBUILD_CARRYOVER_MANIFEST.md) | What was carried from the old `percfectstudios` repo into v2 and what was left out | You need to know whether a feature was meant to exist in v2 |
| 2026-10-27 | [2026-10-27_COMICS.md](2026-10-27_COMICS.md) | Percfect Comics pricing and flow ($20 per comic, 5th free) | You touch `/build/comics` |
| 2026-11-12 | [2026-11-12_ETERNAL_RIVALS_MASTER.md](2026-11-12_ETERNAL_RIVALS_MASTER.md) | Eternal Rivals / "Truman Show" consolidation and build stages | You touch Rivals / 3-D world agents |
| 2026-11-12 | [2026-11-12_RIVALS_SYSTEM_DESIGN.md](2026-11-12_RIVALS_SYSTEM_DESIGN.md) | Character-to-living-agent pipeline design (section 12 = build spec) | Same; proposal unless marked BUILT |
| 2026-11-12 | [2026-11-12_RIVALS_HANDOFF_NEXT_SESSION.md](2026-11-12_RIVALS_HANDOFF_NEXT_SESSION.md) | Rivals test run 1 hand-off (top correction says v2 is the working repo) | History of the Rivals work |
| 2026-11-12 | [2026-11-12_TRUMAN_DEMO_FOR_GEMINI.md](2026-11-12_TRUMAN_DEMO_FOR_GEMINI.md) | Brief for Gemini: the Three.js world only | 3-D stage work |
| 2026-11-13 | [2026-11-13_START_HERE.md](2026-11-13_START_HERE.md) | Rivals lead-session wrap-up: ground truth and next steps | History of the Rivals work |
| 2026-11-13 | [2026-11-13_HANDOFF_FOR_FABLE_5_2.md](2026-11-13_HANDOFF_FOR_FABLE_5_2.md) | Short brief for a new session; Nick's cost rules | History |
| 2026-12-02 | [2026-12-02_ARENA_SPICY.md](2026-12-02_ARENA_SPICY.md) | Arena Spicy generate — owner spec, **not built** | You build Spicy for Arena |

Still outside the archive because they are live references:

- [../../docs/cards_OFFICIAL_PROMPTS.md](../../docs/cards_OFFICIAL_PROMPTS.md) — official card prompts (Nick's wording; do not rewrite).
- [../../HANDOFFS/cards_official_catalog.json](../../HANDOFFS/cards_official_catalog.json) — card catalog data. It stays at that path because `card_stamp.py` points there.

## Adding a hand-off

New hand-offs are logbook entries first ([docs/AI_LOGBOOK.md](../../docs/AI_LOGBOOK.md)). Write a separate file only for a long spec or a session wrap-up: name it `YYYY-MM-DD_TOPIC.md`, put it in this folder, add a row above, and link it from your logbook entry.
