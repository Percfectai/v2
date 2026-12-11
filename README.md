# Percfectai/v2 — percfectai.com

The live PercfectAI site: a Flask app where users sign up, buy or redeem credits, and generate images (Pics), video, trading cards, characters, comics, posts and 3-D models.

> ## ⚠️ Read first
>
- **`main` auto-deploys to production.** Every push to `main` ships to https://percfectai.com within minutes. Work on a branch and open a pull request.
- **This repo is public.** Never commit a key, token, password or `.env` file. Live keys live only in Render → service `percfectai-v2` → Environment.
- **AI agents: start at [AGENTS.md](AGENTS.md)** (rules, tests, deploy), read the latest entries in [docs/AI_LOGBOOK.md](docs/AI_LOGBOOK.md), then [docs/NAVIGATION.md](docs/NAVIGATION.md) (where every feature lives) and [docs/ROUTES.md](docs/ROUTES.md) (every URL → file). **Log every change in the logbook.**

## Where everything lives

| | **Use this** | **Not this (old / other)** |
|---|---|---|
| **Site** | https://percfectai.com, https://www.percfectai.com | — |
| **Render** | Workspace **PercfectAi.com V2** (`tea-db9rs1jrjlhs73fusplg`) → service **`percfectai-v2`** (`srv-dbcilajrjlhs73dk9skg`), Docker, Oregon → https://percfectai-v2.onrender.com | `percfectstudios.onrender.com` (retired). The `perfectNDA` and `nda` workspaces are other projects. |
| **Supabase** | Project `fyxofxprzffcdgbkdyax` | `biofeygmxomcpaxqkgfe` (deleted) |
| **GitHub** | `Percfectai/v2`, branch `main` | `nickpelectrical/percfectstudios` (retired) |
| **Stripe** | Account "PercfectAi", live mode | — |
| **Email** | Resend, sending domain `percfectai.com` | — |

`/ping` returns 200 and is used by the keep-alive and health workflows.

## Stack

| Layer | What |
|---|---|
| Web | Python 3.11, Flask 3, gunicorn (`app:app`, 2 gthread workers) |
| Structure | `app.py` creates the app and registers feature modules (blueprints / `init_app(app)` modules). New routes go in a feature module, **not** in `app.py`. |
| Data | Supabase (Postgres + Storage). Users are the app's own `public.users` table, not Supabase Auth. |
| Email | Resend (signup verification codes, password reset) |
| Payments | Stripe Checkout + webhook → credit grants |
| Generation | xAI direct (no credits on the account, so it usually fails), SpicyAPI's xAI/Grok model (the real fallback) and SpicyAPI's other models (Spicy vault), Tripo / PoYo / Replicate (3-D), Gemini (agent brain) |
| Hosting | Render Docker web service, auto-deploy from `main` |

## Repository layout

```
app.py                  App factory: creates Flask app, wires modules. Keep it thin.
auth_routes.py          Register, verify email, login (Resend)
password_reset.py       Password reset flow
account_settings.py     Settings + /support
credit_wallet.py        Credit helpers (_user_credits, _grant_credits, pricing)
stripe_credits.py       /buy-credits, /api/user-credits, Stripe checkout + webhook
promo_offers.py         Promo codes (e.g. 300)
studios_hub.py          Pics hub, POST /percfectstudios/generate-image
studio_*.py             Generation job queue, workers and task handlers
spicy_*.py, studio_jobs_spicy.py   SpicyAPI integration (do not edit casually)
xai_keys.py, spicy_keys.py         Key-pool rotation
card_*.py               Trading cards
character_*.py, battle_agent.py, arena*.py, rivals_blueprint.py   Characters / Arena
percfect_*.py           Pics, Vids, Comics, Posts, Productions, public API, 3-D
three_d_character_gen.py, tripo_pipeline.py, motion_*.py          3-D + motion
templates/              Jinja templates
static/                 CSS/JS/images/models (static/uploads/ is gitignored)
percfect-posts-app/, perfect-comics-app/   Front-end sources for Posts and Comics
migrations/             SQL for Supabase (run by hand in the SQL editor), incl. supabase_schema.sql
tests/                  pytest tests
scripts/                Stand-alone tools (route_map.py regenerates docs/ROUTES.md), not part of the app
archive/                Reference-only code and notes, not imported or served
docs/                   AI_LOGBOOK.md (change record), NAVIGATION.md (code map), ROUTES.md (generated route index), card prompts
archive/handoffs/       Past hand-off notes, with an index
HANDOFFS/               Only cards_official_catalog.json (path used by card_stamp.py)
.github/workflows/      Keep Alive (pings /ping) and Site Health (compile + pyflakes, daily live check)
AGENTS.md, CLAUDE.md    Agent entry point (CLAUDE.md just points to AGENTS.md)
.grok/skills/, .claude/skills/     Generic gh / GitHub Actions skills (identical copies)
Dockerfile, Procfile, render.yaml  Deploy config
```

## Known problems (Dec 2026)

- Routes deleted from `app.py` on 2026-12-03 were partly restored on 2026-12-06 (Character studio, Arena, Support chat, API Keys, Battle Cards, 3-D). Battle Cards and 3-D still show Under Construction; Character Shop and premade characters are still missing. Details: [docs/NAVIGATION.md → Landmines](docs/NAVIGATION.md#4-landmines) and [docs/AI_LOGBOOK.md](docs/AI_LOGBOOK.md).
- The Posts classic template is a stub (issue #10); `/percfectposts` serves the Posts app instead. Posts/Comics AI falls back when Render's `GEMINI_MODEL` names a retired model.
- Open issues: Stripe webhook secret (#42), payments ledger permissions (#43), xAI credits (#44, no credits: SpicyAPI fallback), Spicy refunds (#45, fixed `32baaac`), credits unification (#46), CI from `card_shop.py` (#47, fixed `f666bc8`), branch cleanup (#48).

## Credits

- One balance: the `credits` column on `public.users` (the old `picture_credits` / `video_credits` columns are being retired — see the credits-unification issue).
- A standard Pics image costs 8 credits. Promo `300` grants 300 credits once per user.
- Purchases: `/buy-credits` → Stripe Checkout → `/webhook` → `_grant_credits_once` (idempotent via `processed_payments`). Requires `STRIPE_WEBHOOK_SECRET`.
- Out of credits: generation endpoints return 402 and the UI redirects to `/buy-credits`.

## Local setup

```bash
git clone https://github.com/Percfectai/v2.git && cd v2
python3.11 -m venv .venv && source .venv/bin/activate
pip install -r requirements.txt pytest pyflakes
cp .env.example .env          # fill in your own test values; .env is gitignored
flask --app app run --port 5000   # or: gunicorn app:app --bind 0.0.0.0:5000
```

Checks to run before every push (the same checks CI runs):

```bash
python -m compileall -q -x '(node_modules|percfect-posts-app|perfect-comics-app)' .
python -m pyflakes $(git ls-files '*.py') | grep "undefined name"   # must print nothing
python -m pytest -q tests
SUPABASE_URL=https://placeholder.supabase.co SUPABASE_KEY=placeholder python -c "import app"   # import smoke test
python scripts/route_map.py > docs/ROUTES.md   # after adding or moving routes
```

## Environment variables

Names only. Values are set in Render → `percfectai-v2` → Environment (a save there redeploys). See `.env.example` for placeholders.

| Group | Names |
|---|---|
| Core | `FLASK_SECRET_KEY`, `SECRET_KEY`, `SITE_URL`, `PUBLIC_BASE_URL`, `PORT` |
| Supabase | `SUPABASE_URL`, `SUPABASE_KEY`, `SUPABASE_SERVICE_ROLE_KEY` |
| Email | `RESEND_API_KEY`, optional `EMAIL_FROM`, `EMAIL_REPLY_TO` |
| Stripe | `STRIPE_SECRET_KEY`, `STRIPE_PUBLISHABLE_KEY`, `STRIPE_WEBHOOK_SECRET`, `STRIPE_PRICE_STARTER`, `STRIPE_PRICE_CREATOR`, `STRIPE_PRICE_PRO` |
| Credits | optional `SIGNUP_BONUS_CREDITS`, `TRIAL_CODE` |
| xAI | `XAI_API_KEYS` (comma-separated image/video pool, used by the task handlers), `XAI_API_KEY` (single key for non-image code), optional model overrides `XAI_IMAGE_MODEL`, `XAI_VIDEO_MODEL`, … |
| SpicyAPI | `SPICY_API_KEYS`, `SPICY_API_KEY`, `SPICY_WEBHOOK_SECRET`, `SPICY_CALLBACK_BASE` |
| Vault | `VAULT_SHARED_SECRET`, `MEGA_EMAIL`, `MEGA_PASSWORD` |
| 3-D / media | `PERCFECT_3D_PROVIDER`, `TRIPO_API_KEY`, `REPLICATE_API_TOKEN`, `FAL_KEY` |
| Agents / search | `GEMINI_API_KEY`, `GEMINI_MODEL`, `GOOGLE_MAPS_API_KEY`, `SERPAPI_KEY` |
| Job queue | `STUDIO_QUEUE_BACKEND`, `STUDIO_INLINE_WORKERS`, `STUDIO_MAX_CONCURRENT_JOBS` |

## Deploy

1. Open a PR into `main`; wait for **Site Health / code-check** to pass.
2. Merge. Render builds the Dockerfile and deploys automatically.
3. Watch the deploy in Render until it is live, then check the logs for `NameError`, `BuildError` or 500s.
4. Run the end-to-end check: register → verify email → log in → /re-up buttons → promo 300 → cheapest Pics image → balance drops by 8.

`render.yaml` is a Blueprint template (its service name differs from the live service). Do not sync it as a Blueprint; it would create a second service.

## How we work

- Every change gets an entry in [docs/AI_LOGBOOK.md](docs/AI_LOGBOOK.md) (newest at the top). Long specs go in `archive/handoffs/`.
- Every PR has a TESTED section; a change is done when it is verified on the live site.
- Add, never bulldoze: don't delete a page or route to make room for new work.

## Rules

- Never overwrite or "restore" a whole file (especially `app.py`) from an old copy; it has deleted shared helpers before.
- Shared helpers live in their own modules and are imported by name.
- Register every new blueprint; make sure every `url_for` endpoint exists.
- Nick is the only person who edits prompts. `CHARACTER_SPIN_PROMPT` in `app.py` is locked.
- Image keys never run chat or voice.
- The Build hub page is `static/layouts/percfect-site/build-hub/index.html`; a folder named `build/` is gitignored.

## Lane map

Short version below; the full map (routes, templates, JS, tables, env vars per feature) is [docs/NAVIGATION.md](docs/NAVIGATION.md).

| Lane | Start here |
|---|---|
| Photos and videos | `templates/percfectstudios.html`, `static/js/studio_jobs.js`, `studio_task_handlers.py` |
| Characters | `studios_hub.py` (routes), `character_helpers.py`, `character_agents.py`, `templates/percfect_character.html`, `CHARACTER_SPIN_PROMPT` in `app.py` |
| Arena | `arena.py`, `rivals_blueprint.py`, `world_chat_api.py`, `templates/proto_arena_stage.html` |
| 3-D | `percfect_3d_providers.py`, `percfect_api_3d.py`, `three_d_character_gen.py` |
| Cards | `card_studio.py`, `templates/trading_cards.html`, `static/js/trading-cards.js`, `docs/cards_OFFICIAL_PROMPTS.md` |
| Posts | `percfect_posts_bp.py`, `percfect_posts_studio.py`, `percfect-posts-app/src/` → built to `static/percfectposts/` |
| Productions | `percfect_productions_bp.py` (parked) |
| Credits, auth, Stripe | `credit_wallet.py`, `stripe_credits.py`, `auth_routes.py`, `archive/handoffs/2026-09-24_STRIPE_MONEY_SAFETY.md` |
| Comics | `percfect_comics.py`, `perfect-comics-app/src/studio.tsx` → built to `static/comics/`, live at `/build/comics` |
| GitHub and Actions | `.grok/skills/` and `.claude/skills/` |

`Percfectai/percfectai-site` is a GitHub Pages copy of `static/layouts/percfect-site/`. The live site is this repo on Render; change the hub here.

---

## Spicy Video & Photo Model System (Dec 2026)

**Source of truth:** `studio_jobs_spicy.py` → `VIDEO_MODELS` and `VIDEO_TIER_MODELS`. The same table the server charges with. `spicy_video_models.py` only adds display names and tier order for the buttons; the page reads `video_models` from `/api/price`.

| File | Role |
|---|---|
| `studio_jobs_spicy.py` | Model ids, prices, lengths, resolutions, routing by reference count |
| `spicy_video_models.py` | Button catalog for the Videos page (Tier 1/2/3) |
| `spicy_photo_models.py` | Photo model tiers + pricing |
| `spicy_generate_route.py` | Validates model/duration/refs, charges credits |
| `spicy_media.py` | Submits to SpicyAPI with callback URL |
| `spicy_callback.py` | Webhook: charges or refunds |
| `spicy_keys.py` | Round-robin key pool |
| `price_route.py` | Serves live catalogs + quotes to both sites |
| `credit_wallet.py` | `usd_to_credits`: cost rounded up to cent, **4 credits per cent** |
| `video_chains.py` | Writes spicy gens to `private_library_items` |

**Pricing rule (owner, 2026-12-06):** provider cost → round up to nearest cent → × 4. 1 credit = 1 cent. The generate button must show **dollars** (the 4× price) before the click, not raw credit counts.

**Tests (no network, no Supabase):** `python tests/test_spicy_video_models.py`

### Known bugs — full list in pornvaultsi-site/AUDIT_RULES.md

1. Tier pricing inverted (`VIDEO_TIER_MODELS`: Tier 1 high = 76 credits < Tier 1 low = 115).
2. Seedance 2.2 listed at 800 credits — does not match the 4× formula.
3. No prompt isolation between character sessions (shared prompt box carries over).
4. No starting credits on signup; Vault has no top-up button.
5. All spicy generators must route through pornvault.si only — zero through percfectai.com.
6. Shared Supabase auth tables mean one login across both sites; schema changes must not break percfectai.com.

## License

See [LICENSE](LICENSE).
