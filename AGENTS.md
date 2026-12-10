# AGENTS.md — start here

This is the single entry point for every AI agent (Claude, Grok, Cursor, Codex, …) working on **Percfectai/v2**, the code behind https://percfectai.com. `CLAUDE.md` and the skill folders point here; do not copy these rules elsewhere.

Read in this order (every session, no exceptions):

1. **This file** (rules, test, deploy).
2. **[docs/AI_LOGBOOK.md](docs/AI_LOGBOOK.md): the Generation providers section at the top, then the latest 20 entries** (and every entry for your lane). Then `git log --oneline -15`. Others push to `main` daily; the logbook is how you stay current.
3. **[docs/SPICY_SITES.md](docs/SPICY_SITES.md)** before touching anything Spicy, credits, or pornvault.si: how percfectai.com and pornvault.si split the work and share one credit balance.
4. [docs/NAVIGATION.md](docs/NAVIGATION.md): where each feature lives (files, routes, templates, JS, tables, env vars) and the known landmines.
5. [docs/ROUTES.md](docs/ROUTES.md): every URL → file:line, generated from the live app.
6. [README.md](README.md): the human overview (stack, setup, env var names).
7. Only the files for the lane you were asked to change. [archive/handoffs/](archive/handoffs/README.md) only for history and long specs.

**When you finish, add an entry at the top of [docs/AI_LOGBOOK.md](docs/AI_LOGBOOK.md)** (template and rules are at the top of that file): date/time ET, agent, lane, what and why, files, commit/PR, status, how you tested, and anything Nick must do. If it is not logged, it did not happen.

## 0. Generation providers (owner facts — never forget these)

### ⛔ Normal vs Spicy boundary (one-way) — owner rule, 2026-12-08

- Normal and Spicy are completely separate tracks and must never be mixed.
- Spicy content never appears on percfectai.com.
- Spicy results always redirect to the spicy site.
- Clean percfectai.com library assets MAY be used as references on the spicy site (clean-to-spicy references are allowed). The boundary is one-way only: nothing spicy or adult ever comes back onto percfectai.com.

- **Nick has NO xAI credits.** Never blame xAI for a failure or ask him to top it up.
- **Normal videos and images** try xAI direct, then **always fall back to SpicyAPI's xAI/Grok model** (Pics then Gemini). The fallback is what actually runs, so every fix must work on that path.
- **Spicy** uses the other SpicyAPI models via `studio_jobs_spicy.py` (submit) + `spicy_callback.py` (webhook) + a settle sweep. Catalog: https://spicyapi.ai/api/agent. Tiers/prices: `spicy_photo_models.py`, `spicy_video_models.py`, served by `/api/price`.
- **Price rule:** provider cost rounded up to the cent, 4 credits per cent.
- **Look changes need Nick's preview approval** (screenshots/previews) before going live. Functional bug fixes may ship.

Details and history: [docs/AI_LOGBOOK.md](docs/AI_LOGBOOK.md).

## 1. House rules

| # | Rule |
|---|---|
| 1 | **Read [docs/AI_LOGBOOK.md](docs/AI_LOGBOOK.md) first, and add a dated entry with every push.** Before any work, read the Generation providers section and the latest entries. Every change you push (or PR) gets a dated entry at the top of the logbook **in the same push**; facts Nick tells you get logged too. Also load the `percfectai-v2-backend` skill if your platform has it, and pass all of this to every helper you start. |
| 2 | **`main` auto-deploys to production** (Render service `percfectai-v2`). Work on a branch, open a PR, run the checks in §2. Never push untested code to `main`. Others push to `main` too: `git pull --rebase` before you push. |
| 3 | **Keep `app.py` thin.** It creates the Flask app and registers modules. New routes go in the **existing blueprint file for that feature** (see NAVIGATION). Create a new blueprint only for a new feature, and register it explicitly (§4). |
| 4 | **Never overwrite or "restore" a whole file** (especially `app.py`) from an old copy or another branch. Commits 39f2dd9 and 613b807 did this and deleted shared helpers; 8d2402c and baf2462 removed whole route groups (most restored 2026-12-06; see the logbook and NAVIGATION → Landmines). Edit surgically. |
| 5 | **Shared helpers live in their own modules and are imported by name** (`credit_wallet`, `image_ref_tags`, `app_shared`, …). Don't rely on late global binding. `grep -rn` every function you call to confirm it is defined. |
| 6 | **Do not edit without the owner's explicit OK:** `card_shop.py`, `studio_jobs_spicy.py`, `spicy_callback.py` (and treat the rest of `spicy_*.py` with care). Do not recreate `shop.py` or `character_shop.py`. Do not touch the `unify-credits` branch. |
| 7 | **Never commit secrets.** The repo is public. No keys, tokens, passwords, `.env` files, or verification codes in code, commits, issues, PRs or chat. Env var *names* are fine; values live only in Render → `percfectai-v2` → Environment. |
| 8 | **Prompts belong to Nick.** Don't reword them. `CHARACTER_SPIN_PROMPT` in `app.py` is locked. |
| 9 | **Credits are one number:** the `credits` column on `public.users`. Read/write it only through `credit_wallet.py` helpers (`credit_balance`, `deduct_update`, `add_credits_update`, `_grant_credits`). Never add new code that reads or writes `picture_credits` / `video_credits`. Rollout status: §5. |
| 10 | Register every new blueprint and make sure every `url_for(...)` endpoint exists (missing endpoints have caused `BuildError` 500s). |
| 11 | Users are the app's own `public.users` table, **not** Supabase Auth (`auth.users` is empty by design). |
| 12 | Don't create Render services, don't sync `render.yaml` as a Blueprint (it would create a second service), and don't add a production deploy workflow unless Nick asks. |
| 13 | Don't add a folder named `build/`, `dist/` or `out/` for source files — `.gitignore` drops them. |
| 14 | **Log every change** in `docs/AI_LOGBOOK.md`, newest at the top, never editing another agent's entry. Read the latest entries before you start. |
| 15 | **Add, never bulldoze.** Never delete or replace an existing page or route to make room for new work, and never delete routes while "extracting" a file unless the same paths are live in the new file (check with `scripts/route_map.py`). The 2026-12-03 extraction broke Character, Arena, Battle Cards, 3-D and Support this way. |
| 16 | **No evidence, no merge.** Every PR has a **TESTED** section: what you ran (commands, pages, parameters), expected vs actual. "It should work" is not testing. A change is DONE only when verified on the live site after deploy. Nick should never be the first tester. |
| 17 | **Don't act on raw dictation.** Nick is often voice-first and speech-to-text garbles names ("Percfect" arrives as "perfect", "PoYo" as "Pollo", "Supabase" as "super bass", "repo" as "reaper"). If a name or instruction looks garbled, confirm the spelling instead of building it literally. |
| 18 | **Stay in your lane.** Edit only the feature you were asked to change. In `studio_task_handlers.py` touch only your `handle_*`; in `app.py` only your section. No drive-by refactors. If another agent is in the same file (check the logbook and open PRs), stop and ask. If you break production, revert your own commit; don't pile more changes on top. |
| 19 | **Batch pushes.** Every push to `main` restarts the live app. One tested push per change set, not six in a row. Don't commit unrelated files. |
| 20 | **Customers never see provider names.** Errors and UI say PercfectAI, not xAI/SpicyAPI/Gemini/Tripo. Don't write "free" anywhere unless it is literally true. |

### Shared-file danger zones

| File | Rule |
|---|---|
| `app.py` | Thin factory only. Add a registration line, nothing else. Flag `⚠️ SHARED app.py` in the logbook. |
| `credit_wallet.py` | Credits lane only; others call its helpers. |
| `studio_task_handlers.py` | Each lane edits only its own `handle_*` / helpers. |
| `studio_enqueue.py` | Don't add new `_wire_*` hooks. |
| `xai_keys.py`, `spicy_keys.py` | Key pools; never borrow image keys for chat/voice. |
| `templates/base.html`, `static/js/studio_jobs.js` | Used by every studio page; bump cache-bust versions and test Pics + Vids. |
| `card_shop.py`, `studio_jobs_spicy.py`, `spicy_callback.py` | Protected: owner OK required. |

## 2. Test before every push

From the repo root, in a Python 3.11 venv with `pip install -r requirements.txt pytest pyflakes`:

```bash
# 1. Syntax (same as CI)
python -m compileall -q -x '(node_modules|percfect-posts-app|perfect-comics-app)' .

# 2. Undefined names (same as CI). Must print nothing.
python -m pyflakes $(git ls-files '*.py') | grep "undefined name"

# 3. Unit tests
python -m pytest -q tests

# 4. Import smoke test: the app must import and register its routes.
SUPABASE_URL=https://placeholder.supabase.co SUPABASE_KEY=placeholder \
  python -c "import app; print(len(app.app.url_map._rules), 'routes')"

# 5. If you added/moved routes, refresh the route index and check for duplicates
python scripts/route_map.py > docs/ROUTES.md
```

The route count should not drop unexpectedly (310 on 2026-12-08). `motion_analyzer/` has its own tests that need `opencv`; run them only if you touch that folder.

## 3. Deploy and verify

1. PR into `main` → CI **Site Health / code-check** (compile + pyflakes) runs.
2. Merge (owner decides). Render builds the `Dockerfile` and deploys automatically (gunicorn `app:app`, port 10000, 2 gthread workers).
3. Watch the deploy in Render until **live**, then read the logs for `NameError`, `ImportError`, `BuildError`, 500s, and `init failed` warnings (blueprint wiring swallows errors — see NAVIGATION → Landmines).
4. `curl -fsS https://percfectai.com/ping` → 200.
5. End-to-end check (report PASS/FAIL per step):
   1. Register → 2. verify email (5-digit code / link) → 3. log in →
   4. `/re-up` buttons: Credits (→ `/buy-credits`), Tickets, API Keys, Library, Support, Settings →
   5. redeem promo `300` (+300 credits, once per user) →
   6. generate the cheapest Pics image →
   7. balance drops by exactly 8.
6. If something breaks, revert the PR (a revert commit), don't hand-restore files.
7. Log the result in `docs/AI_LOGBOOK.md` with status `LIVE` (or `REVERTED`) and what you checked.

## 4. Adding a route or blueprint

- Find the feature in [docs/NAVIGATION.md](docs/NAVIGATION.md) and add the route to that blueprint file.
- New feature module: define `bp = Blueprint("name", __name__)` and `def init_app(app): app.register_blueprint(bp)` (guard against double registration), then add one `try: import x; x.init_app(app) except Exception: app.logger.exception(...)` block in `app.py` next to the others. Do not add new `_wire_*` hooks in `studio_enqueue.py`.
- Run §2, including `scripts/route_map.py`, and make sure your path is not already served by another file (the "Duplicate routes" table).

## 5. Status board (update when it changes; details in the logbook)

| Topic | State | Tracking |
|---|---|---|
| Credits unification | Live code reads `credits` (falls back to `picture_credits + video_credits` when `credits` is null) and writes `credits`. Branch `unify-credits` + Supabase backfill/drop SQL pending owner sign-off. | #46 |
| Stripe webhook | `STRIPE_WEBHOOK_SECRET` missing on Render → `/webhook` refuses events. | #42, #43 |
| Providers | No xAI credits. Normal Pics/Vids fall back to SpicyAPI's xAI model (Pics then Gemini); Spicy uses SpicyAPI models. See §0. | #44 |
| Spicy refunds | Fixed 2026-12-08: failed webhook tasks refund exactly once (`32baaac`). | #45 |
| CI | `card_shop.py` now imports `supabase` (`f666bc8`); pyflakes reports no undefined names. | #47 |
| Restored pages | Character studio, Arena, Support chat, API Keys restored 2026-12-06. Battle Cards and 3-D routes exist but show Under Construction (stub template / missing `.fbx`). Character Shop, Motion API and premade characters still missing. Motion and Tickets parked on purpose. | Logbook 2026-12-06, NAVIGATION → Landmines |
| Branch cleanup | Merged/stale branches listed for owner approval. Don't delete branches yourself. | #48 |
| Video credits | Reserved up front, race-safe, refunded on failure; admins never charged (`19201f3`). | Logbook 2026-12-08 |
| Open items | Normal multi-photo video priced below SpicyAPI cost (192 vs ~231+ credits for 6 s); Normal Extend has no SpicyAPI fallback; `unify-credits` (GB-2) needs Supabase SQL; the spicy site's `spicy-actions` edge function must forward `tier_id`; Q3P offered, no answer; confirm `saved_prompts` table exists. | Logbook 2026-12-08 |
| Planned features | Prompt saver (floppy-disk save, book of saved prompts, AI wand on every prompt bar; test in Photos and Videos first). Spec and builder notes written, **not implemented**. Part of it (`saved_prompts.py`, PR #49) already exists. | Logbook → Planned features |
| Gemini | Render's `GEMINI_MODEL` names a retired model; Posts/Comics fall back automatically. Update the env var when convenient. | Logbook 2026-12-06 |

## 6. Where things are hosted

| | Use | Not |
|---|---|---|
| Code | GitHub `Percfectai/v2`, branch `main` | `PercfectAiV2`, `nickpelectrical/percfectstudios` |
| Hosting | Render workspace `tea-db9rs1jrjlhs73fusplg`, service `percfectai-v2` (`srv-dbcilajrjlhs73dk9skg`) | `percfectstudios.onrender.com` (retired); `perfectNDA` / `nda` workspaces |
| Database | Supabase project `fyxofxprzffcdgbkdyax` | `biofeygmxomcpaxqkgfe` (deleted) |
| Email | Resend, domain `percfectai.com` | — |
| Payments | Stripe "PercfectAi", live mode | — |

## 7. GitHub / Actions skills

Generic `gh` and GitHub Actions how-tos live in `.grok/skills/` and `.claude/skills/` (identical copies). Use them for mechanics only; the rules above win.
