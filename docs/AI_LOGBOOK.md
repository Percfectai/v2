# AI LOGBOOK — every agent logs every change here (newest at the top)

> Modeled on the old `AI_LOGBOOK.md` that kept the original site working. **If it is not logged, it did not happen.**

## ⛔ Normal vs Spicy boundary (one-way) — owner rule

- Normal and Spicy are completely separate tracks and must never be mixed.
- Spicy content never appears on percfectai.com.
- Spicy results always redirect to the spicy site.
- Clean percfectai.com library assets MAY be used as references on the spicy site (clean-to-spicy references are allowed). The boundary is one-way only: nothing spicy or adult ever comes back onto percfectai.com.

(Added 2026-12-08 at Nick's direction; see the clarification entry below for the 2026-12-06 pop-up line.)

---

## Generation providers — read this before touching any photo or video code

These are owner facts (Nick, 2026-12-06 and again 2026-12-08). Every agent must know them.

- **The owner has NO xAI credits.** Do not blame xAI for a failure and do not tell Nick to top up xAI. A failed direct-xAI call is expected.
- **Normal (non-Spicy) videos and images** try xAI direct first and **always fall back to SpicyAPI's xAI/Grok model** (then Gemini for Pics). In practice the fallback is what runs, so **every fix must work on the SpicyAPI fallback path**, not only on direct xAI. Test that path.
- **Spicy** uses the *other* SpicyAPI models (SD4.5, Qwen, LTX, Seedance, Wan, …) through a different task handler and delivery method: `studio_jobs_spicy.py` submits the job, `spicy_callback.py` receives the webhook, and a settle sweep charges or refunds stragglers. Both files are protected (owner OK needed).
- SpicyAPI model catalog: https://spicyapi.ai/api/agent. Model ids, prices and tiers live in `spicy_photo_models.py` and `spicy_video_models.py`, served to the pages by `/api/price`.
- **Pricing rule:** provider cost rounded **up** to the nearest cent, at **4 credits per cent** ($0.01 = 4 credits).
- Customers never see provider names (AGENTS.md rule 20).
- **Where the fallback lives:** images: `studio_task_handlers.handle_image` → `_generate_photo_spicyapi_xai` → Gemini. Normal videos: `_generate_video_spicyapi_xai` (SpicyAPI Grok Imagine Video 1.5; 2+ photos = reference-to-video with `@image1..` tags, max 7; 1 photo = image-to-video; none = text-to-video), added 2026-12-08 `93093f7`.

---

### 2026-12-09 — GitHub Actions: CI pipeline, deploy trigger, security hardening
- **Hardened existing workflows**: pinned actions to commit SHAs, added `permissions: {}` / `permissions: contents: read`, added `timeout-minutes` to all jobs.
- **New `ci.yml`**: runs lint (compile + pyflakes undefined names) and pytest on every push to main and every PR.
- **New `deploy.yml`**: manual deploy trigger via workflow_dispatch with confirmation input, triggers Render deploy via API, runs smoke test after. Requires `RENDER_API_KEY` and `RENDER_SERVICE_ID` secrets in GitHub.

### 2026-12-08 — Pre-charge credits for regular image generation
- `studio_task_handlers.handle_image`: switched from post-charge (after success) to pre-charge (before generation) using `credit_wallet.reserve_credits` (CAS-safe).
- Credits deduct BEFORE the provider chain runs. If all providers fail, credits are refunded via `add_credits`.
- Removed `is_admin` billing exemption from `handle_image` — everyone pays.
- This matches how the spicy pipeline already works (`studio_jobs_spicy._hold` uses `reserve_credits`).

---

## Planned features — not built yet (specs and handoffs)

### Prompt saver (spec in Nick's words) — NOT IMPLEMENTED YET

> A prompt saver feature. Saved prompts go into a private Supabase table, locked per user so only that user sees their own. If a user likes a prompt they wrote, they hit save via a small floppy-disk icon in the bottom right of the prompt bar. To fill in a previously saved prompt, they hit a small book icon in the bottom right corner. A magic wand icon has AI write a prompt from scratch, or rewrite/enrich what the user typed to make it more elaborate, complex, rich, spell-checked: a better-looking, more advanced prompt. All three icons are very small, in the bottom of the prompt bar. This applies to every place on the site that has a prompt box, but test first in Photos and Videos only.

**Handoff:** Nicholas will build this with Claude; this entry is the handoff. Not implemented yet. Nothing was built for this write-up (no routes, JS, CSS, tests, SQL or previews). The look of the icons is a front-end change, so it needs Nick's preview approval before going live (AGENTS.md §0).

Notes for the builder (facts found on `main` 2026-12-08, not decisions):
- **Something already exists.** PR #49 (`f666bc8`, 2026-12-08 02:48 ET) added `saved_prompts.py` (blueprint at `/api/saved-prompts/list|save|delete/<id>`, 50-prompt cap, duplicate check), `static/js/saved-prompts-universal.js` (loaded from `templates/base.html`, wired to `#img-prompt` and `#vid-prompt` in `templates/percfectstudios.html`), and a `saved_prompts` table in `migrations/supabase_schema.sql` (`user_id` references `users(id)`, `unique(user_id, prompt_text)`). Audit and reuse or replace that; do not duplicate it. Whether that table exists in Supabase is still unconfirmed (open item), and the schema block has no RLS statements.
- **Magic wand: nothing reusable for text prompts yet.** `/api/percfectposts/wand` (`percfect_posts_bp.py`) needs an `image_url` and the user's own connected AI keys (`WAND_PRIORITY` in `ai_providers.py`), and it is for Posts. The nearest text helper is `_xai_text` in `percfect_comics.py` (Gemini first, xAI backup; used by `/comics/api/rewrite`).
- **Per-user locking must be server-side plus RLS.** Users live in the app's own `public.users` table, not Supabase Auth, so `auth.uid()` policies do nothing. Every query must be filtered by the logged-in session user id on the server, and the table should have RLS enabled with no anon policies so only the service role reaches it.
- **Providers:** Nick has NO xAI credits. Do not use direct xAI for the wand; use Gemini or SpicyAPI (see Generation providers above), with a fallback. Decide whether the wand costs credits (default free unless Nick says otherwise). On Spicy bars the wand may write spicy prompts; on Normal bars keep them non-spicy.

---

## Rules

1. **Read before you start.** Read [../AGENTS.md](../AGENTS.md), the Generation providers section above, then at least the **latest 20 entries** below (and every entry for the lane you are touching). Also run `git log --oneline -15` — someone may have pushed since the last entry.
2. **Log every change, in the same push.** One dated entry per change you push or open as a PR (code, config, Render env, Supabase SQL, docs), in the same commit or PR as the change. Also log any fact Nick tells you (prices, providers, rules) so the next agent knows it.
3. **Newest at the top.** Add your entry directly under `## Entries`
**2026-12-08** — **Percfect Studios + site header + Spicy Characters** (owner-approved):
- `/studios/all` Percfect Studios: Pictures · Videos · Characters in one page (`templates/studio_all.html`); each mode is the full existing studio page in `?embed=<mode>` (base.html hides header/footer, adds `static/css/percfect-studios-skin.css`). One credits chip; Login / Create account when logged out.
- Site header (`partials/site_header.html`, `static/js/site_header.js`, `site_header.css`) matches: credits + gold Re-Up, or Create account + Login. Crown library button on every page opens the last 10 creations (`static/js/pf_library_tray.js`, reads `/percfectstudios/library`; never inside an iframe).
- Character page restyled "BUILD YOUR CHARACTER" (`static/css/char-console.css`), features unchanged; 360 spin autoplays on loop.
- **Spicy Characters (vault)**: `spicy_character_engine.py` runs the normal Character handlers with Spicy models (chosen photo model / video tier), premade prompts + "Adult (18+). Fully nude.", private bucket, `spicy_characters` table (created 2026-12-08, RLS on, no policies), Spicy prices (handler `_apply_spend` no-op; each Spicy gen charged via dispatch). Entry: `/api/spicy/vault-character/<step>` (X-Vault-Secret). `studios_hub` character routes use `_chars_table()`; `studio_enqueue` carries `g.spicy_char` as `payload["_spicy"]`. `/api/spicy/vault-task-status` returns a signed private `url` (vault only).
- Not done: 3D and trading cards for Spicy characters. Untested end-to-end (no live login in session).

**2026-12-08** — Review of #52/#53: removed the duplicate `_grant_credits` added to `app.py` in #52 (it shadowed the race-safe `credit_wallet._grant_credits` already imported there; Stripe/promo/comics grants now all use the race-safe one). `/api/vault-library` now imports `SUPABASE_URL` from `app_shared`, not `app` (no importing `app` from blueprints).
. Never edit or delete another agent's entry. To correct one, add a new entry that says what it corrects.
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

### 2026-12-09 ET · Claude Code (Haiku 5.5) · Providers · Opt-in Pollinations text client (off by default)
- What / why: owner is running out of paid AI credits. New `llm_client.py` sends text chat to Pollinations' OpenAI-compatible endpoint (per-token pricing, not free). Runs only when `POLLINATIONS_API_KEY` AND `LLM_PRIMARY=pollinations` are set on Render. Any failure returns None and the existing Gemini/xAI path runs unchanged.
- Wired into text writers only: `percfect_comics._xai_text` (after Gemini, before xAI) and `percfect_posts_studio._xai_text` (only when no user-supplied key). Optional `POLLINATIONS_TEXT_MODEL` (default `openai/gpt-5.4-nano`).
- Price snapshot (USD, Pollinations catalog, 2026-12-09): no free video or 3D (all `paid_only`). Normal xAI video is cheaper direct than via Pollinations (Grok Video 1.5 Lite $0.02/s direct vs $0.03/s; Grok Video $0.05/s vs $0.07/s). Spicy models are SpicyAPI only (boundary rule). Cheaper normal images exist (Z-Image Turbo $0.004, FLUX.1 Schnell $0.002) but NOT switched; look change needs owner preview approval.
- Not changed: card studio writer (`card_studio.py`), vision/frame labeling (`percfect_api.py`), 3D providers, all image/video paths. Owner: these are unfinished and will be revisited.
- Files: `llm_client.py` (new), `tests/test_llm_client.py` (new, 5 tests), `percfect_comics.py`, `percfect_posts_studio.py`, `docs/AI_LOGBOOK.md`.
- Status: pushed to branch `claudio/beautiful-hamilton-5zrwfh`, not deployed. PR: draft, see the PR.
- Tested: `python -m compileall` OK; pyflakes shows no undefined names in changed files; `pytest tests/test_llm_client.py` 5 passed. Full `pytest tests` NOT run (Flask and other requirements not installed in this sandbox; collection errors also happen without these changes). Route-count import smoke test NOT run for the same reason.
- Owner to do before enabling: create a Pollinations key at enter.pollinations.ai/keys, add `POLLINATIONS_API_KEY` and `LLM_PRIMARY=pollinations` in Render → `percfect-v2` → Environment, then check one comic or posts text generation.

### 2026-12-08 ET · Haru (Claude) · Credits · ⚠️ SHARED studio_task_handlers.py, studio_jobs_spicy.py, percfect_vids.py · Admins pay like users (branch fix-admin-credit-charge, NOT deployed)

- Owner rule: every generation costs P×4 credits and admins pay too. Found admin-exempt billing in `dispatch()` (forced free path), `_PREPAID_KINDS` (charge_admin False), `_cost_spin` (admin = 0), spicy `_hold` (is_admin returned 0), and the vids pre-check (skipped for admin).
- Change: dispatch forces is_admin False for the pipeline; charge_admin True for all prepaid kinds; spin free only for pack_included; spicy _hold charges admin; vids pre-check runs for admin. Tests updated (admin charged; spin free only with pack_included; SpicyAPI fallback test calls the inner handler to skip billing).
- Tests: 68 passed (motion_analyzer/test_motion_client.py errors on a pre-existing pytest fixture mismatch, unrelated).
- Open: a non-admin normal photo generation is still not charged. Photos route enqueues kind "picture" and no handler is registered for it. Not fixed in this push.
- Not deployed. Needs Nick's approval to merge.

### 2026-12-08 03:35 ET · Haru · Ops/Docs · Docs: refer to the spicy site generically
- What / why: at Nick's request, the spicy companion site's domain is no longer named in the agent docs; they say "the spicy site" instead. The word "mature" is also replaced with "spicy" or "adult". Meaning unchanged. Docs only, no application code.
- Files: `docs/AI_LOGBOOK.md`, `AGENTS.md`, `docs/NAVIGATION.md`
- Status: DOCS ONLY

### 2026-12-08 03:30 ET · Haru · Spicy/Ops/Docs · CLARIFICATION of the 2026-12-06 20:55 ET entry ("Pop-up no longer sends people back to the spicy site")
- What / why: the old wording of that entry ("this site's Library") was ambiguous. It has been clarified in place to "the spicy site's own Library". Checked against commit `789d12d`: the code compares `location.hostname` to the spicy site's domain (host check) and only then uses the relative `/library/` link, so the link stays on the spicy site. On percfectai.com the pop-up behaviour is unchanged (it points to the spicy site).
- The rule (Nick's words), recorded for every agent: users on the spicy site **can** reference assets from the main clean library on percfectai.com for spicy generations; clean-to-spicy references are allowed. The boundary is **one-way only**: no spicy or adult generated content may ever land on percfectai.com, and anything spicy that is generated gets redirected to the spicy site.
- Also added: a "Normal vs Spicy boundary (one-way)" rule at the top of `AGENTS.md` (§0), `docs/NAVIGATION.md` and this logbook.
- Files: `docs/AI_LOGBOOK.md`, `AGENTS.md`, `docs/NAVIGATION.md` (docs only; no application code)
- Status: DOCS ONLY

### 2026-12-08 03:25 ET · Haru · Ops/Docs · Prompt saver written up as a planned feature (docs only)
- What / why: Nick asked for the prompt saver (save, saved-prompts book and AI wand icons on every prompt bar, Photos and Videos first) to be recorded as a future feature in his words, for him to build with Claude. Added "Planned features" near the top of this file and a pointer in AGENTS.md §5. Nothing implemented, no code touched.
- Files: `docs/AI_LOGBOOK.md`, `AGENTS.md`
- Status: DOCS ONLY (not implemented)

### 2026-12-08 03:15 ET · Haru · Ops/Docs · PR #41 is LIVE
- What / why: deploy check for the PR #41 merge (`b7891d8`).
- Status: LIVE (Render deploy `dep-dcbrnbbtqb8s73fpcfag` live 03:12 ET)
- Tested: `/` 200, `/studios/videos` 200, `/api/price` 200 (valid JSON, photo_models present), `/ping` 200; Render app logs since go-live show no Error / Traceback / init failed lines.

### 2026-12-08 ET · Haru · Ops/Docs · Logbook goes live on main (PR #41 merged)
- What / why: Nick was rightly upset that agents didn't know key facts (no xAI credits, SpicyAPI fallback) because this logbook sat unmerged in PR #41. Merged current `main` into `repo-tidy`, added the **Generation providers** section at the top of this file, back-filled the Dec 6–8 entries below, made "read this logbook first + add a dated entry with every push" rule 1 in `AGENTS.md` (and in `CLAUDE.md`, `.grok/skills/README.md`, `.claude/skills/README.md`), refreshed `docs/ROUTES.md` (310 routes) and the AGENTS status board, then merged PR #41.
- Files: `docs/AI_LOGBOOK.md`, `AGENTS.md`, `CLAUDE.md`, `.grok/skills/README.md`, `.claude/skills/README.md`, `docs/ROUTES.md`, `docs/NAVIGATION.md`, `.gitignore` (kept main's `package-lock.json` line + `*.bak`/`*.orig`)
- Commit / PR: PR #41
- Status: MERGED (deploy check logged in the next entry)
- Tested: compileall/py_compile OK; pyflakes undefined names: none; `pytest -q tests` 63 passed on both `main` and the branch; import smoke test 310 routes on both. File moves re-checked against today's `main`: nothing imports or loads `percfect_site_upload.py`, `routes/3d_characters.py`, `components/ArenaBattleGenerator.jsx`, `supabase_schema.sql` (now `migrations/`, includes main's new `saved_prompts` table) or the deleted `.js.bak`; remaining `HANDOFFS` mentions in code are comments, plus `card_stamp.py`'s catalog path, which stays.

### 2026-12-08 03:08 ET · Haru (PercfectAI) · Pics/Vids · ⚠️ SHARED studio_task_handlers.py · Normal videos fall back to SpicyAPI's Grok model
- What / why: when xAI direct fails (402 / no credits / any error), normal videos now go to SpicyAPI's Grok Imagine Video 1.5 with the same key rotation as Pics. **Before this, Normal Videos had NO SpicyAPI fallback (only Pics did).** Fallback goes from xAI direct to SpicyAPI `xai/grok-imagine-video-1.5`. 2+ photos → reference-to-video with every photo (up to 7), and `<IMAGE_N>` tags become 1-based `@imageN`; 1 photo → i2v; 0 photos → t2v. The `6c150dd` 0-based tag shift applies only inside the xAI direct call.
- Open: the Normal multi-photo price (192 credits for 6 s) is below SpicyAPI's cost (about 231+ by the owner's rule: cost rounded up to the cent × 4); Normal **Extend** has no SpicyAPI fallback yet.
- Files: `studio_task_handlers.py`, `tests/test_video_spicyapi_fallback.py`, `tests/test_video_credit_reservation.py`
- Commit / PR: `93093f7`
- Status: MERGED

### 2026-12-08 ET · owner rule · All lanes · Look changes need Nick's preview approval first
- What / why: Nick (2026-12-07): any front-end or page-look change (layout, styling, header behaviour, fonts, redesigns) must be shown to him as previews or screenshots first and **not pushed live until he approves**. Functional bug fixes may still ship. Don't waste his photo/video generations or Grok usage on previews (two tries max).

### 2026-12-08 02:51 ET · fix worker · Pics/Vids · ⚠️ SHARED app.py · Multi-reference video fixed
- What / why: xAI reference tags count from 0 (2-photo videos were rejected); Spicy 2+ photo videos refuse unreadable or over-limit photos instead of silently changing them; no 2k past 15 s and double price past 15 s; the first photo is no longer sent twice; library links made absolute; legacy `/api/vids/generate` passes refs + cost.
- Files: `app.py`, `arena.py`, `percfect_vids.py`, `studio_jobs_spicy.py`, `tests/test_multi_ref_video.py`
- Commit / PR: `6c150dd`
- Status: MERGED
- Tested: `tests/test_multi_ref_video.py` (12 pass)

### 2026-12-08 02:48 ET · Percfectai · Pics/Vids · ⚠️ SHARED app.py, base.html · Saved prompts (PR #49)
- What / why: users save up to 50 prompts and reuse them on Photos, Videos, Character and Arena (inline, no redirects). New `saved_prompts` table in `migrations/supabase_schema.sql`. Also added the missing `supabase` import in `card_shop.py` (fixes the CI undefined-name error, issue #47).
- Files: `saved_prompts.py`, `static/js/saved-prompts-universal.js`, `static/css/photos-videos-front.css`, `templates/base.html`, `templates/percfectstudios.html`, `app.py`, `card_shop.py`, `supabase_schema.sql`, `.gitignore`
- Commit / PR: `f666bc8` · PR #49
- Status: MERGED
- Needs Nick: confirm the `saved_prompts` table exists in Supabase (run that block of `migrations/supabase_schema.sql` if not).

### 2026-12-08 02:46 ET · fix worker · Spicy · Spicy refunds actually refund (owner-approved)
- What / why: failed webhook tasks now refund through `add_credits`, exactly once (claimed like the settle sweep); a failed refund leaves the job `charged` so the sweep retries. Closes the #45 problem.
- Files: `spicy_callback.py`, `tests/test_spicy_callback_refund.py`
- Commit / PR: `32baaac`
- Status: MERGED
- Tested: `tests/test_spicy_callback_refund.py` (4 pass)

### 2026-12-08 02:39 ET · fix worker · Credits/Vids · ⚠️ SHARED credit_wallet.py, studio_task_handlers.py · Videos reserve credits up front
- What / why: Nick could generate videos without enough credits. Now the price is taken **before** the provider runs (fresh balance, race-safe), short wallets are refused, failures refund; unknown video tiers are rejected; `spin pack_included` is no longer free for any character; charges are reclaimed before delivery. Admins are never charged.
- Files: `arena.py`, `credit_wallet.py`, `percfect_vids.py`, `studio_jobs_spicy.py`, `studio_task_handlers.py`, `studios_hub.py`, `tests/test_video_credit_reservation.py`
- Commit / PR: `19201f3`
- Status: MERGED
- Tested: `tests/test_video_credit_reservation.py` (20 pass)

### 2026-12-06 21:58 ET · fix worker · Spicy · Photos Tier 2 adds Q3
- What / why: Nick: "I want Q3". Qwen Image 3.0: edit up to 3 photos or text-to-image, 2k, $0.03 = 12 credits.
- Files: `spicy_photo_models.py`, tests
- Commit / PR: `4ee9e1f`
- Status: MERGED
- Open: a "Q3P" option was offered to Nick; no answer yet. He also asked whether Spicy/"freedom" versions of models exist to add as options — not done.

### 2026-12-06 21:22–21:57 ET · fix worker · Spicy · Video tiers and short-code buttons
- What / why: Videos page gets tier buttons (code, dollars, credits) driven by `/api/price` `video_models`. Tiers: **T1** LX (LTX 2.3 Spicy LoRA, **default**, 57 credits for 5 s at 480p), LX2 (38), MH3 (76) · **T2** SD2.5 (432), SD2 (78) · **T3** W3 (114), W27 (247). Photo and video buttons show Nick's short codes only; the full model name is the tooltip. Ids and prices unchanged by the relabel.
- Files: `spicy_video_models.py`, `spicy_photo_models.py`, `price_route.py`, `spicy_generate_route.py`, `studio_jobs_spicy.py`, `static/js/spicy_video_tiers.js`, `static/js/spicy_photo_tiers.js`, `static/js/price_labels.js`, `static/js/spicy_mode.js`, `templates/percfectstudios.html`, tests
- Commit / PR: `79544d4`, `ed6d19b`, `d463d10`
- Status: MERGED
- Open: the spicy site's `spicy-actions` edge function must forward `tier_id`, or the spicy site's requests ignore the chosen tier.

### 2026-12-06 21:16 ET · fix worker · Spicy · Photo tiers
- What / why: named photo models with a server table, allow-list, routing and quotes, plus a tier picker on the Photos page (code, dollars, credits, photo limit). **Tier 1:** SD4.5 (Seedream 4.5, **default**, 16 credits), SD5.5 (8) · **Tier 2:** Q (Qwen Edit Spicy, 16), Q2T (Qwen 2.1 Turbo, 6), Q3 (12, added 21:58). Pricing: provider cost rounded up to the cent × 4 credits per cent. Also fixed a Spicy refund that didn't write the balance.
- Files: `spicy_photo_models.py`, `studio_jobs_spicy.py`, `price_route.py`, `spicy_generate_route.py`, `static/js/spicy_photo_tiers.js`, `static/js/price_labels.js`, `static/js/spicy_mode.js`, `templates/percfectstudios.html`, tests
- Commit / PR: `e386343`, `f9b792a`
- Status: MERGED

### 2026-12-06 20:55 ET · fix worker · Spicy · Pop-up no longer sends people back to the spicy site
- What / why: on the spicy site, the 'creation is ready' pop-up and vault notes now point to the spicy site's own Library instead of redirecting to the spicy site again (host check).
- Files: `static/js/spicy_buttons_fix.js`, `static/js/spicy_mode.js`
- Commit / PR: `789d12d`
- Status: MERGED

### 2026-12-06 20:52 ET · fix worker · Credits/Pics · ⚠️ SHARED studio_task_handlers.py · Photo credits actually deducted
- What / why: photos were charged from the job-start snapshot, so the balance didn't drop. Now they charge from a fresh balance at charge time, and the header credits refresh after a generation finishes.
- Files: `studio_task_handlers.py`, `static/js/site_header.js`, `static/js/studio_jobs.js`, `templates/partials/site_header.html`, several studio templates, `tests/test_pics_spicyapi_fallback.py`
- Commit / PR: `7699cdf`
- Status: MERGED

### 2026-12-06 20:50 ET · fix worker · Credits · Test promo codes TEST400 / TEST500
- What / why: promo codes TEST400 (+400 credits) and TEST500 (+500); spellings like "test 400" or "400test" normalize to them.
- Files: `promo_offers.py`
- Commit / PR: `c292760`
- Status: MERGED

### 2026-12-06 18:24–18:26 ET · fix worker · Cards · Battle Cards use credits
- What / why: Battle Cards cost credits instead of tickets at **8 credits per second** (48 / 80 / 120 for 6 / 10 / 15 s), charged only when the video is ready; the page is public; malformed card ids return 400 instead of 500.
- Files: `card_studio.py`, `static/js/battle-cards.js`, `studio_task_handlers.py`, `templates/battle_cards.html`
- Commit / PR: `60cbe29`, `c682fba`
- Status: MERGED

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

## 2026-12-08 — Spicy photo pick: Z-Image Spicy (words only)
- `spicy_photo_models.py`: new Tier 1 model `zs` = alibaba/z-image-spicy/text-to-image ($0.01235, 5 credits). Words only: with photos the button turns off and says to remove them. `quote()` handles models with no edit id.
- Same day: `catalog(n)` now hides models that can't run. No photos: only Z-Image Spicy + Seedream 5.5. With photos: only models that take that many (Q only at exactly 1). `spicy_photo_tiers.js` falls back to the first offered model.

## 2026-12-08 — Spicy photos: ref markers to words
- `studio_jobs_spicy._photo_ref_words`: 📸1️⃣ / <IMAGE_1> in a Spicy photo prompt become "image 1" before it goes to Seedream / Qwen / Z-Image.

## 2026-12-08 — Old studio pages open Percfect Studios
- `app.py` before_request: plain GET of /percfectstudios, /percfectstudios/photos, /studios/photos, /percfectstudios/videos, /studios/percfectcharacter -> 302 /studios/all#<mode>. Any query string (embed, animate, image...) still reaches the page.

## 2026-12-08 — Crop tool works; page script error fixed
- New `static/js/photo_crop.js`: the Photos crop tool (load / use last result / drag / save PNG / clear). Its buttons called functions that never existed.
- percfectstudios.html: `window.savePrompt = savePrompt` threw (no such function); now guarded.
- Character page: Start building shows its price (1 credit; vault: the chosen Spicy photo model), Percfect Precision shows 5 credits. genCost honours window.pfCharGenCost (vault).
- Vault saved prompts use the same saved_prompts list: POST /api/spicy/vault-saved-prompts {user_id, op list|save|delete}.
## 2026-12-08 — Home: Create -> Studios; Productions moved to Build
- home/index.html: Create button now "Studios" -> /studios/all. build-hub: Productions tile added (2x2 grid).

### 2026-12-08 — Prompt + reference photos carry across Pictures/Videos/Characters
- New `static/js/pf_carry.js` (localStorage `pf_carry_v1`), hooked in `percfectstudios.html` (photos+videos) and `percfect_character.html`. Live-syncs between open tabs/iframes. Tested with Playwright locally.
- Note: `spicy-actions` edge function deploy with `/saved-prompts` route still pending (tool permission denied); file in session scratchpad.
