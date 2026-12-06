# AI LOGBOOK — every agent logs every change here (newest at the top)

> Modeled on the old `AI_LOGBOOK.md` that kept the original site working. **If it is not logged, it did not happen.**

## Rules

1. **Read before you start.** Read [../AGENTS.md](../AGENTS.md), then at least the **latest 20 entries** below (and every entry for the lane you are touching). Also run `git log --oneline -15` — someone may have pushed since the last entry.
2. **Log every change.** One entry per change you push or open as a PR (code, config, Render env, Supabase SQL, docs). Add it in the same commit or PR as the change when you can.
3. **Newest at the top.** Add your entry directly under `## Entries`. Never edit or delete another agent's entry. To correct one, add a new entry that says what it corrects.
4. **Use the template** (below). Every entry has: date + time (ET), agent, lane, what changed and why, files, commit / PR, status, how it was tested.
5. **Status must be true:** `LIVE` (deployed and checked on percfectai.com), `MERGED` (on main, deploy not yet checked), `PR #n` (open, not deployed), `BRANCH` (pushed, no PR), `BLOCKED` (waiting on Nick or a key), `REVERTED`. Update by adding a new entry, not by editing the old one.
6. **Flag shared files loudly.** If you touched `app.py`, `credit_wallet.py`, `studio_task_handlers.py`, `studio_enqueue.py`, `templates/base.html` or `static/js/studio_jobs.js`, start the title with `⚠️ SHARED <file>`.
7. **Say what Nick must do.** Anything only Nick can do (set a Render env var, run SQL, approve a protected file) goes on a `Needs Nick:` line.
8. **No secrets, ever.** Env var names only, never values. No verification codes, tokens, passwords or user emails.
9. **Restores name their source.** When you bring code back from history, give the source commit (`git show <sha>^:file`) and list exactly which functions you copied.
10. **Long specs and session wrap-ups** go in `archive/handoffs/YYYY-MM-DD_TOPIC.md` (add it to that folder's index) and get a one-line entry here linking to them.

### Entry template

```markdown
### YYYY-MM-DD HH:MM ET · <agent name> · <lane> · <short title>
- What / why: …
- Files: `a.py`, `templates/b.html`
- Commit / PR: `abc1234` · PR #nn
- Status: LIVE | MERGED | PR #nn | BRANCH | BLOCKED | REVERTED
- Tested: <commands run, pages loaded, expected vs actual>
- Needs Nick: <only if something is on him>
```

Lanes: Auth · Credits/Stripe · Pics/Vids · Spicy · Characters · Arena · Cards · Posts · Comics · Productions · Library · Support/Settings · 3-D · Ops/Docs.

---

## Entries

### 2026-12-06 18:40 ET · Haru · Ops/Docs · Logbook, handoffs archive, agent rules from the old repo
- What / why: Nick liked the old repo's logbook, rules and handoff layout. Added this logbook (rules + reconstructed history), moved `HANDOFFS/*.md` into `archive/handoffs/` with an index, moved card prompts to `docs/cards_OFFICIAL_PROMPTS.md`, and folded the old repo's rules into `AGENTS.md` (log every change, never bulldoze a page, TESTED evidence, raw-dictation check, shared-file zones). `HANDOFFS/cards_official_catalog.json` stays (path used by `card_stamp.py`).
- Files: `docs/AI_LOGBOOK.md`, `AGENTS.md`, `README.md`, `docs/NAVIGATION.md`, `docs/ROUTES.md`, `archive/README.md`, `archive/handoffs/*`, `HANDOFFS/README.md`, `docs/cards_OFFICIAL_PROMPTS.md`
- Commit / PR: PR #41 (branch `repo-tidy`)
- Status: PR #41 (docs only, no code changes)
- Tested: `pytest -q tests`, import smoke test, `scripts/route_map.py`

### 2026-12-06 18:17 ET · fix worker · Arena/Cards · Arena rejects bad character ids; real Battle Cards template restored
- What / why: unknown or malformed character ids on Arena return 400 instead of crashing; `templates/battle_cards.html` restored from the old repo (the page stays Under Construction for now).
- Files: `arena.py`, `templates/battle_cards.html`
- Commit / PR: `c0f3642`
- Status: MERGED

### 2026-12-06 18:15 ET · fix worker · Arena · Restore the data-driven Arena stage template
- What / why: `templates/proto_arena_stage.html` replaced with the old data-driven stage (labels and moves from data), using the unified credits balance.
- Files: `templates/proto_arena_stage.html`, `arena.py`
- Commit / PR: `9f7a3bf`
- Status: MERGED

### 2026-12-06 17:59 ET · fix worker · Cards · Battle Cards parked
- What / why: `templates/battle_cards.html` is still an 11-line stub (the JS needs `#steps`, `#main`, `#grid`), so `/studios/battle-cards` shows Under Construction; admins can open it with `?preview=1`.
- Files: `card_studio.py` · Commit: `189ea9c` · Status: LIVE
- Needs Nick: the real Battle Cards template (old repo) before un-parking.

### 2026-12-06 17:56 ET · fix worker · 3-D · 3D page parked
- What / why: `/3d` needs `.fbx` animation files that are not in the repo, so it shows Under Construction.
- Files: `studios_hub.py` · Commit: `6a71194` · Status: LIVE

### 2026-12-06 17:52 ET · fix worker · Cards/3-D · Restore Battle Cards and 3D routes; The Dome no longer 500s
- What / why: routes deleted from `app.py` in `baf2462` (2026-12-03) restored into blueprints.
- Files: `card_studio.py`, `studios_hub.py`, `battle_agent.py` · Commit: `c1c1a3f` · Status: LIVE

### 2026-12-06 17:50 ET · fix worker · Posts/Comics · Gemini model fallback
- What / why: Render's `GEMINI_MODEL` names a retired Google model (404). Posts and Comics AI now fall back to a working model.
- Files: `percfect_posts_studio.py`, `percfect_comics.py` · Commit: `88bddab` · Status: LIVE

### 2026-12-06 17:49 ET · fix worker · Support · Restore support agent routes and session-info
- What / why: `/api/support/*`, `/studios/support/*`, `/percfectstudios/support/*`, `/api/session-info` were deleted in `665ab5e`; restored into `account_settings.py`.
- Files: `account_settings.py` · Commit: `bfd5e39` · Status: LIVE
- Needs Nick: support agent keys on Render (e.g. `XAI_USER_SUPPORT_API_KEY`).

### 2026-12-06 17:47 ET · fix worker · Arena/Characters · Restore Arena and Character studio routes
- What / why: `/studios/percfectcharacter*` and `/studios/percfectcharacter/arena*` were deleted in `8d2402c` (2026-12-03) → 404. Restored from history into `studios_hub.py` (character) and `arena.py` (arena).
- Files: `studios_hub.py`, `arena.py`, `character_helpers.py`, `templates/proto_arena_stage.html` · Commit: `87106a6` · Status: LIVE
- Needs Nick: xAI credits for Arena videos (no Spicy fallback for video yet).

### 2026-12-06 17:47 ET · fix worker · Cards/Comics/API · Resolve helpers that left app.py
- What / why: API Keys page, card studio and comics poses were calling helpers that no longer existed in `app.py`.
- Files: `percfect_api.py`, `card_studio.py`, `percfect_comics.py` · Commit: `b4fbb5c` · Status: LIVE

### 2026-12-06 17:30 ET · Haru · Ops/Docs · AGENTS.md, NAVIGATION.md, ROUTES.md
- What / why: single entry point for agents, code map, generated route index (`scripts/route_map.py`); found the routes deleted on 2026-12-03.
- Files: `AGENTS.md`, `CLAUDE.md`, `docs/NAVIGATION.md`, `docs/ROUTES.md`, `scripts/route_map.py`, skills READMEs · PR #41 · Status: PR #41

### 2026-12-06 14:00 ET · Haru · Ops/Docs · Tracking issues #42–#48 and repo tidy PR #41
- What / why: #42 Stripe webhook secret missing on Render · #43 `processed_payments` RLS vs server key · #44 xAI credits exhausted (Spicy fallback) · #45 Spicy `_release()` never refunds · #46 credits unification rollout · #47 CI red from `card_shop.py` undefined `supabase` · #48 branch cleanup list. PR #41: README rewrite, unreferenced files to `scripts/`, `archive/`, `migrations/`.
- Status: issues OPEN · PR #41
- Needs Nick: `STRIPE_WEBHOOK_SECRET` on Render; approve fixes in protected files (#45, #47); tick branches in #48.

### 2026-12-06 13:14 ET · GB-1 worker · Pics · Live Pics test passed
- Tested: cheapest Pics image on percfectai.com, balance 392 → 384 (8 credits, charged once), image made by SpicyAPI because xAI is out of credits; saved to the user's normal library.
- Status: LIVE

### 2026-12-06 13:06 ET · GB-1 worker · Pics · ⚠️ SHARED studio_task_handlers.py · Spicy fallback tolerates response shapes
- What / why: accept `state`/`status` and both result shapes from SpicyAPI; log the last state on timeout.
- Files: `studio_task_handlers.py` · Commit: `90ba44b` · Status: LIVE

### 2026-12-06 13:02 ET · GB-1 worker · Support · /support moved into account_settings
- What / why: `/support` had been added to `hub_pages.py`, which is not registered; moved into the `account_settings` blueprint.
- Files: `account_settings.py`, `hub_pages.py` · Commit: `a1a17ce` · Status: LIVE

### 2026-12-06 12:58 ET · GB-1 worker · Credits · ⚠️ SHARED app.py, studio_jobs.js · 402 out-of-credits → /buy-credits everywhere; /support page
- Files: `app.py`, `studios_hub.py`, `card_studio.py`, `percfect_comics.py`, `hub_pages.py`, `static/js/studio_jobs.js`, `templates/support_page.html` · Commit: `6743c59` · Status: LIVE

### 2026-12-06 12:41 ET · GB-1 worker · Pics · ⚠️ SHARED studio_task_handlers.py · SpicyAPI xAI fallback for Pics
- What / why: when xAI official fails, call SpicyAPI's xAI (Grok Imagine) model from our server: shuffle the `SPICY_API_KEYS` pool, one key per generation, poll status, save to the user's regular Supabase storage and library (same return path as xAI). Gemini is the last resort. Spicy handler files untouched.
- Files: `studio_task_handlers.py`, `arena.py`, `tests/test_pics_spicyapi_fallback.py` · Commit: `0caed01` · Status: LIVE

### 2026-12-06 12:30 ET · GB worker · Credits · ⚠️ SHARED credit_wallet.py, app.py, studio_task_handlers.py · One balance source everywhere
- What / why: **Credits rule:** the balance is `users.credits`. Reads use `credits` (fallback `picture_credits + video_credits` only when `credits` is null); writes set `credits` (and keep `picture_credits` equal, `video_credits = 0` until the old columns are dropped). Standard Pics image = 8 credits; promo `300` = +300 once per user.
- Files: `credit_wallet.py`, `app.py`, `stripe_credits.py`, `auth_routes.py`, `studio_task_handlers.py`, `studios_hub.py`, `studio_jobs_spicy.py` and 7 more · Commit: `6a6e970` · Status: LIVE
- Needs Nick: connect Supabase so the backfill/drop SQL can run, then merge `unify-credits` (#46).

### 2026-12-05 14:38 ET · signup worker · Auth/Credits · Signup sets credits; verify → /buy-credits; 402 redirect
- Commits: `416f1e6` (signup insert sets `credits`), `6761a7d` (after email verify go to `/buy-credits`), `eca994f` + `79c878f` (402 includes redirect to `/buy-credits`) · Status: LIVE

### 2026-12-05 14:35 ET · signup worker · Auth · Resend: real error logging + fallback sender
- What / why: log the real Resend failure; fall back to Resend's onboarding sender if the domain is unverified. Domain `percfectai.com` verified; test send returned 200.
- Files: `auth_routes.py` · Commit: `db4f16c` · Status: LIVE

### 2026-12-05 14:33 ET · signup worker · Auth · ⚠️ SHARED base.html · Signup codes stateless across gunicorn workers
- What / why: verification failed when the second gunicorn worker handled the code. The code HMAC, expiry and resend count now ride in the signed signup token.
- Files: `auth_routes.py`, `templates/base.html` · Commit: `1fee307` · Status: LIVE

---

## History (reconstructed 2026-12-06 from git log, issues and PRs)

Agent names were not recorded before this logbook; all commits are by the `Percfectai` account. Times ET.

**2026-12-05**
- 11:15 `cf513cb` Delete `percfect_characters.py`; row helpers moved to `character_helpers.py`.
- 11:02–11:13 `fd9fabd` `09d1227` `7a9f472` `c8db5a7` `9fd5971` `0b9b876` `381e214` `31d15c7` Resolve every undefined name with explicit imports (studios_hub, stripe_credits, arena, account_settings, auth_routes, promo_offers, card_helpers, app.py); `arena_helpers` recovered from `39f2dd9^`, `support_keys` from `665ab5e^`.
- 11:03–11:09 `fa00ca4` `75fcf2b` `e38af70` `d22d399` `307ec69` `759387d` `13683c8` Shop churn: unified `shop.py` added then removed; **`card_shop.py` is the clean one** (do not recreate `shop.py` / `character_shop.py`).
- 10:55 `8da2c38` Fix credits / promo / Pics NameErrors; harden login.
- 10:40–10:41 `dec24f3` `8f06dfa` `fdb849d` `fa7e350` buy-credits self-contained; promo grant via `credit_wallet.add_credits_update`.
- 09:01–09:19 `61de01f` `/credits` route · `a9790e1` login redirect to `/` · `12ae7c6`…`35eaae4` buy-credits 500 debugging and fix · `5b36e32` register `promo_offers` so `/redeem-promo` works.
- 07:24–07:31 `613b807` **Whole-file `app.py` restore** (later found to delete shared helpers — rule: never restore whole files) · `d15bd88` `d51aa53` `hub_pages` blueprint (later unregistered) · `be4366f` `9757b30` `percfect_pics` / `percfect_vids` blueprints · `77501ed` thin hubs stay in `app.py`.
- 05:21–05:27 `6609a39` `d1b1471` `_user_credits` / `_grant_credits` helpers · `ebb5bea` single credits column + 4× markup (reverted at 07:23 `a818c60`).
- 02:33–02:36 PR #32 `7c9fe3a` logged-out credit pages → create account · PR #40 `da6b703` `/credits` → buy-credits.
- 00:42–00:47 PR #39 `4a4065b` pass the picked aspect ratio through · `fb2a7f9` "auto" aspect follows the reference image.
- 00:16–00:18 `42fa111` `7e7f0e9` edits to `spicy_buttons_fix.js`, `studio_jobs_spicy.py`.

**2026-12-04**
- 22:38 `d8cbaaa` Spicy reference photos kept intact, URLs only.
- 21:45 PR #36 `eb68aef` Z-Image Spicy Pro for text-only Spicy images.
- 20:13 PR #35 `4508739` optional `EMAIL_REPLY_TO`; reset emails honour `EMAIL_FROM`.
- 20:09 PR #33 `6d500ce` signup email: random 5-digit code per send, resend max 5, change email.
- 19:50 PR #31 `bcac1a4` account created only after email verification; unified balance on login.
- 19:37 PR #30 `8df308e` fix `BuildError` 500s (namespaced `url_for`).
- 18:41–19:00 `2849a32` `e6a1315` `964fc89` Spicy image-to-video tiers · `129e964` `a171e8f` `e2e7ee6` **urgent restore of `studio_jobs_spicy.py`** after an accidental placeholder overwrite.
- 15:36 PR #29 `5cf3828` login/register 404 fixed (auth routes were never registered).
- 14:33 PR #28 `19d30f1` Spicy image-to-image on Seedream 4.5; rehost local references.
- 06:43 Issue #27 opened by the daily Site Health check (many pages 500/404).

**2026-12-03**
- 12:22–13:03 `61c0860` `2a02efd` `58a2521` stop importing `app` for credits · `936dccc` `3558c4c` missing `credit_wallet` imports · `582c71a` `_hold` writes the new balance · `51332a8` clear error messages with support codes.
- 11:56 `c2fce49`…`4e3122b` move routes to `@bp.route` with imports in 8 blueprint files.
- 10:49–11:40 `ae827e3` `240717a` `5706bbf` register `spicy_generate_route` (whole-file `app.py` restores) · `fb54781` boot despite broken `character_shop` import.
- 05:17–05:35 **The big extraction:** `b4a1ce7` Rivals blueprint · `0661333`…`022409b` auth_routes, card_shop, account_settings, studios_hub, promo_offers, stripe_credits extracted · `baf2462` **removed extracted sections from `app.py`** (also deleted Battle Cards, `/3d`, `/studios/3d`, which were never re-homed) · `665ab5e` `30fde9c` removed Rivals section (also deleted support chat API) · `6ce0947` `335dc93` character blueprints · `8d2402c` **removed character sections** (Character studio, Arena, Character Shop, Motion → 404 until 2026-12-06) · `98623b4` Kodi + Princess removed · `803525e` `a5afd3b` prompt engine → Arena blueprint · `3529a6d` delete `build_bridge.py` · `39f2dd9` Princess generator removed (also deleted shared helpers).
- 03:15–04:40 PR #25 `c17abe8` Spicy: 10 at once, saved where the vault reads · PR #26 `1416c1c` vault token derived from the Supabase service key · `b5f53cb` `184dbfd` `ef61ca9` `87664a4` `3b5234c` 10× provider-cost markup and `/api/price` · `41db972` moderation error suggests Spicy · `424d817` `f7a317c` Spicy task tracking and base64 refs · `fa0faab` `app.supabase` set.
- PR #23, #24 opened (Spicy webhook key name, key rotation) — still open.

**2026-12-02**
- 22:46–22:52 `bfc5594` `f60f4b6` Comics lettering studio, AI dialogue, PDF export, style-matched covers.
- 14:42–14:49 PR #22 `db0e9f3` `ffcd09f` Comics consistent pages, writer, $20 = 2,000 credits.
- 14:34 `2c7d887` Arena Spicy spec hand-off (not built) → `archive/handoffs/2026-12-02_ARENA_SPICY.md`.
- 14:31 `48a859f` hotfix: duplicate `resend_verification` endpoint crashed boot.
- 14:29 PR #21 `dbb626d` Productions CapCut-style editor.
- 14:11–14:23 `0e5b5c5` neon login / sign-up / reset / Settings · `201a287` brand blue · `1a9253e` one header everywhere · `3d1818a` Re-Up hub and API Keys = your own provider keys.
- 13:10–14:03 PR #20 `e7a72a7` `bed1702` neon Credits & Support pages, live wallet chip · `a5625c2` `spicy_tasks` tracking + launch migrations.
- 06:05–11:37 PR #19 `a95734b` broken links, crash bugs, login redirect, Posts page · `975c237` credits to cents (×10) · `b90eb1f` `7e72680` `5cbc796` `7b50016` `d085443` Spicy pipeline, 4× pricing, live button prices, 480p/720p · `f36b07e` Spicy key pool reads `spicy`…`spicy10`.
- Issues #7–#18 filed from a site audit (#7, #8, #9, #12, #13, #14, #18 closed; #10, #11, #15, #16, #17 open). PR #6 daily Site Health workflow.

**2026-12-01**
- 17:50–21:41 MEGA vault (PR #5, `7a40146`), Stripe packs $10/$20/$30/$50 (`e11f139` `4013b38`), Spicy image pricing, keep-alive ping every 14 min (`d523849`), Spicy callback wiring and 503 recovery (`9f02902` `73cfeb5`), separate Spicy buttons and handlers (`9d5e2db`…`65c4bca`), Spicy progress bars and model IDs (`8fc3e3b` `24280a1` `5c04637`). PR #3 spicy routes cleanup. PR #4 vault callback opened (still open).

**Earlier**
- 2026-11-15 PR #2 SpicyAPI media provider (image/video, standard + spicy).
- 2026-11-13 PR #1 Eternal Rivals pipeline groundwork → `archive/handoffs/2026-11-13_START_HERE.md`.
- 2026-11-12 Rivals master plan + system design → `archive/handoffs/2026-11-12_*`.
- 2026-10-27 Comics hand-off → `archive/handoffs/2026-10-27_COMICS.md`.
- 2026-10-25 `Percfectai/percfectai-site` split off as a GitHub Pages copy of the hub pages (live site stays this repo on Render).
- 2026-10-17 Carry-over manifest from the old `percfectstudios` repo → `archive/handoffs/REBUILD_CARRYOVER_MANIFEST.md`; first v2 commit `ae9e85c`; clean build `643077b`.
- 2026-09-24 Stripe money-safety hardening (carried over) → `archive/handoffs/2026-09-24_STRIPE_MONEY_SAFETY.md`.
- Before v2: the old repo's own `AI_LOGBOOK.md` (nickpelectrical/old-version-1) covers June–October 2026.
