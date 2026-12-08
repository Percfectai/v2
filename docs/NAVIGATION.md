# NAVIGATION — where everything is in Percfectai/v2

Built by reading the code and the live `app.url_map` on branch `repo-tidy` (based on `main` c0f3642, 2026-12-06 18:17 ET). Rules are in [../AGENTS.md](../AGENTS.md); what changed recently is in [AI_LOGBOOK.md](AI_LOGBOOK.md). Every URL with file:line is in [ROUTES.md](ROUTES.md) (regenerate with `python scripts/route_map.py > docs/ROUTES.md`).

## ⛔ Normal vs Spicy boundary (one-way) — read first

- Normal and Spicy are completely separate tracks and must never be mixed.
- Spicy content never appears on percfectai.com.
- Spicy results always redirect to the spicy site.
- Clean percfectai.com library assets MAY be used as references on the spicy site (clean-to-spicy references are allowed). The boundary is one-way only: nothing spicy or adult ever comes back onto percfectai.com.

## 0. How a request reaches code

```
gunicorn app:app
 └─ app.py
     ├─ creates Flask app, LoginManager, Supabase client (app.supabase, SUPABASE_URL/SUPABASE_KEY)
     ├─ before_request _under_construction()  → UNDER_CONSTRUCTION paths render under_construction.html
     ├─ from studio_enqueue import …          → studio_enqueue.py runs _wire_*() at import and registers
     │                                           ~15 blueprints (errors swallowed with `except: pass`)
     ├─ explicit init_app(app) blocks         → three_d_character_gen, character_agents, spicy_generate_route,
     │                                           auth_routes, percfect_pics/vids/comics, arena, studios_hub,
     │                                           stripe_credits, promo_offers, card_shop, card_studio
     ├─ app.register_blueprint(...)           → percfect_posts_bp, percfect_productions_bp, percfect_api (api_bp)
     └─ ~47 legacy routes still defined inline in app.py (310 routes total) (hubs, chatroom, picturepercfect, media, admin migration)
```

All blueprints use **no `url_prefix`**: every path is written out in full in `@bp.route(...)`. Search by path, not by prefix.

Generation work runs as background jobs: route → `studio_enqueue.enqueue(...)` → `studio_jobs.StudioJobRunner` (table `generation_jobs`, inline worker threads, `STUDIO_QUEUE_BACKEND=postgres`, `STUDIO_INLINE_WORKERS=1`) → a `handle_*` function in `studio_task_handlers.py` → result saved to Supabase Storage + `generations` table → the browser polls `/percfectstudios/generation-job/<job_id>`.

## 1. Feature map

Columns: **Code** = Python file(s) · **Wired by** = where it is registered · **Paths** = main URL groups · **UI** = templates / static · **DB** = Supabase tables (Storage buckets in *italics*) · **Env** = env var names.

### Hubs and navigation (home, create, build, play, re-up)
- **Code:** `app.py` (`index`, `create_hub_page`, `build_hub_page`, `play_hub_page`, `reup_hub_page`, `credits_page`), helper `_layout_page_html()`.
- **Paths:** `/`, `/create`, `/build`, `/play`, `/re-up` (`/reup`, `/studios/re-up`), `/credits` → `/buy-credits`.
- **UI:** `static/layouts/percfect-site/{home,create,build-hub,play,reup}/index.html`; `templates/reup.html`; shared header `templates/partials/site_header.html` + `static/js/site_header.js`; music `templates/partials/site_music.html` + `static/js/percfect_playlist.js`.
- **Note:** `hub_pages.py` is an **unregistered duplicate** of these routes. Do not register it next to the `app.py` versions.

### Auth: signup, email verification, login, password reset
- **Code:** `auth_routes.py` (register, `/auth/verify-code`, `/verify-signup/<token>`, `_do_login`, Resend email), `password_reset.py`.
- **Wired by:** `auth_routes.init_app(app)` in `app.py` (bare endpoint names `login`, `register`); `password_reset` via `studio_enqueue._wire_password_reset`.
- **Paths:** `/register`, `/auth/register`, `/auth/verify-code`, `/verify-signup/<token>`, `/verify-email/<token>`, `/login`, `/auth/login`, `/logout`, `/settings/resend-verification`, `/forgot-password`, `/reset-password/<token>`, `/about` `/terms` `/privacy` (legal), `/unsubscribe/<token>`.
- **UI:** `templates/register.html`, `login.html`, `legal.html`, `forgot_password.html`, `reset_password.html`; `static/js/password_rules.js`.
- **DB:** `users` (own table, not Supabase Auth), `email_leads`, `password_reset_tokens`.
- **Env:** `RESEND_API_KEY`, `EMAIL_FROM`, `EMAIL_REPLY_TO`, `SITE_URL`, `PUBLIC_BASE_URL`, `SIGNUP_BONUS_CREDITS`, `FLASK_SECRET_KEY`.
- **Flow:** the signed signup token carries the code HMAC, expiry and resend count (stateless, works across gunicorn workers); the `users` row is created only after verification. Login lockout is in-memory (8 fails / 10 min).

### Credits, Stripe, promo codes
- **Code:** `credit_wallet.py` (prices + balance helpers: `credit_balance`, `deduct_update`, `add_credits_update`, `_grant_credits`, `_user_credits`, `photo_generate_cost`, `video_cost`, …), `stripe_credits.py` (checkout + webhook), `promo_offers.py` (`_CANONICAL_PROMO_CODES`, `/redeem-promo`), `credits_migration.py` (+ `/admin/credits-migration` in `app.py`).
- **Wired by:** `_stripe_credits.init_app`, `_promo.init_app` in `app.py` (also `_wire_stripe_credits` / `_wire_promo_offers`).
- **Paths:** `/buy-credits`, `/pricing`, `/create-checkout-session`, `/create-embedded-checkout-session`, `/create-subscription-checkout`, `/payment-success`, `/webhook`, `/api/user-credits`, `/redeem-promo`, `/studios/redeem-promo`, `/settings/billing-portal`.
- **UI:** `templates/buy_credits.html`, `templates/partials/credit_pay_modal.html`, `static/js/price_labels.js`.
- **DB:** `users.credits`, `processed_payments` (idempotency ledger used by `_grant_credits_once`), `promo_codes`, `promo_redemptions`.
- **Env:** `STRIPE_SECRET_KEY`, `STRIPE_PUBLISHABLE_KEY`, `STRIPE_WEBHOOK_SECRET`, `STRIPE_PRICE_STARTER`, `STRIPE_PRICE_CREATOR`, `STRIPE_PRICE_PRO`, `STRIPE_USE_DASHBOARD_PRICE_IDS`, `TRIAL_CODE`.
- **Note:** a second, older Stripe API lives in `percfect_posts_studio.py` (`/api/stripe/config`, `/api/stripe/create-checkout-session`, `/api/stripe/create-portal-session`) for the Posts SPA. A standard Pics image = 8 credits; promo `300` = +300 once.

### Pics and Vids (studio generation)
- **Code:** `studios_hub.py` (pages + `POST /percfectstudios/generate-image|generate-video|generate-batch|extend-video|trim-video|merge-videos|video-frame`, job polling, library), `percfect_pics.py` and `percfect_vids.py` (thin page blueprints + `/api/pics/*`), `studio_enqueue.py`, `studio_jobs.py`, **`studio_task_handlers.py`** (`handle_image`, `handle_video`, `handle_api_image`, `handle_api_video`, character/spin/motion handlers), `video_chains.py`, `replicate_wan.py`, `media_store.py`, `image_ref_tags.py`, `xai_keys.py` (key pool rotation).
- **Provider order for videos** (`handle_video`): xAI official → SpicyAPI Grok Imagine Video 1.5 (`_generate_video_spicyapi_xai`). **Provider order for images** (`handle_image`): **xAI official** (`_generate_photo_xai`, key from `xai_keys.next_key()`) → **SpicyAPI's xAI model** (`_generate_photo_spicyapi_xai`, one shuffled key from `SPICY_API_KEYS` per generation) → **Gemini** last resort. Results go to Storage *previews* / *originals* and the `generations` table.
- **Paths:** `/studios/photos` (`/percfectphotos`, `/percfectstudios/photos`, …), `/studios/videos`, `/percfectstudios/generate-*`, `/percfectstudios/generation-job/<job_id>`, `/api/pics/cost|generate|status/<job_id>`, `/media/previews/<path>`, `/media/download/<gen_id>`.
- **UI:** `templates/percfectstudios.html` (+ `photos_live.html`, `videos_live.html` mocks); `static/js/studio_jobs.js`, `price_labels.js`, `paste_drop.js`, `extend_byo.js`, `video_extend.js`, `spicy_mode.js`, `spicy_buttons_fix.js`, `static/css/spicy_mode.css`.
- **DB:** `generations`, `generation_jobs`, `users`, `characters`; buckets *previews*, *originals*.
- **Env:** `XAI_API_KEYS` (image/video pool), `XAI_API_KEY`, `XAI_IMAGE_API_KEYS`, `XAI_IMAGE_MODEL`, `XAI_IMAGE_MODEL_QUALITY`, `XAI_VIDEO_MODEL`, `XAI_VIDEO_MODEL_REF`, `SPICY_API_KEYS`, `SPICY_API_KEY`, `GEMINI_API_KEY`, `FAL_KEY`, `REPLICATE_API_TOKEN`, `STUDIO_QUEUE_BACKEND`, `STUDIO_INLINE_WORKERS`, `STUDIO_MAX_CONCURRENT_JOBS`, `STUDIO_WORKER_IDLE_SEC`.

### SpicyAPI jobs and private vault (owner-protected)
- **Code:** `spicy_generate_route.py` (routes), `studio_jobs_spicy.py` (pricing, credit hold `_hold` / `_release`, submit — **protected**), `spicy_callback.py` (webhook — **protected**), `spicy_keys.py`, `spicy_media.py`.
- **Wired by:** `spicy_generate_route.init_app(app)`; `spicy_callback` via `_wire_spicy_callback`.
- **Paths:** `/api/spicy/*` (consent, quote, upload-ref, task-status, vault-*), `/api/spicy/callback`, `/api/price`, `/admin/spicy-keys`.
- **UI:** `templates/partials/spicy_model_picker.html`, `static/js/spicy_mode.js`.
- **DB:** `spicy_tasks`, `spicy_consents`, `private_library_items`; bucket *private-library-media*.
- **Env:** `SPICY_API_KEYS`, `SPICY_API_KEY`, `SPICY_WEBHOOK_SECRET`, `SPICY_CALLBACK_BASE`, `VAULT_SHARED_SECRET`, `MEGA_EMAIL`, `MEGA_PASSWORD`.

### Characters (PercfectCharacter)
- **Code:** `studios_hub.py` (page + actions, restored 2026-12-06 from `8d2402c^:app.py`: `/studios/percfectcharacter`, `-legacy`, `/characters`, `/generate-one`, `/precision-seed`, `/pack`, `/finalize`, `/refine`, `/restyle`, `/split-version`, `/set-version`, `/generate-spin`, `/edit`, `/delete`, `/download/<id>`), `character_helpers.py`, `character_agents.py` (persona/brain API), `character_brain.py` (lazy), handlers in `studio_task_handlers.py`, `CHARACTER_SPIN_PROMPT` in `app.py` (locked), `percfect_api_3d.py` (`/studios/percfectcharacter/make-3d`).
- **Still missing:** `/studios/percfectcharacter/trading-card`, `/trading-cards/generate-all`, `-mock`.
- **UI:** `templates/percfect_character.html`, `templates/partials/char_profile_modal.html`, `static/js/character_profile.js`.
- **DB:** `characters`, `rivals_personas`. **Env:** `GEMINI_API_KEY`, `GEMINI_MODEL`, `AGENT_BRAIN_PROVIDER`, `AGENT_BRAIN_MIN_INTERVAL_S`, `RIVALS_WORLD_ID`, `XAI_API_KEYS`.

### Arena / Rivals / The Dome / chatroom
- **Code:** `arena.py` (restored 2026-12-06: `/studios/percfectcharacter/arena`, `/arena/generate`, `/arena/street-picker|street-search|street-preview|street-capture`, `/studios/take-it-to-the-streets`; plus style presets and spend helpers), `arena_helpers.py`, `rivals_blueprint.py` (`/studios/3d/rivals`, `/studios/3d/board`, `/studios/3d/agent/command(s)`), `world_chat_api.py` (`/api/3d/world-chat/*`), `battle_agent.py`, `studios_hub.py` (`/studios/arena`, `/studios/the-arena` → redirect to the arena page; `/the-dome`), chatroom routes inline in `app.py` (`/studios/chatroom*`).
- **UI:** `templates/proto_arena_stage.html` (data-driven stage, restored from the old repo in `9f7a3bf`), `arena_street_picker.html`, `the_dome.html`, `chatroom.html`; `static/js/rivals/`, `percfect_stage_3d.js`, `percfect_stage_overlay.js`, `world_group_chat.js`, `world_chat_boards_boot.js`. Older/unused: `percfect_arena.html`, `take_it_to_the_streets.html`.
- **DB:** `generations`, `users`, `characters`, `chat_messages`, `chat_reports`, `battle_log`, `rivals_personas`. **Env:** `GEMINI_API_KEY`, `XAI_API_KEYS`, `XAI_VIDEO_MODEL_REF`, `FAL_KEY`, `THE_DOME_URL`, `DOME_APP_URL`.
- **Note:** Nick has no xAI credits. Normal videos fall back to SpicyAPI's Grok Imagine Video 1.5 (`_generate_video_spicyapi_xai` in `studio_task_handlers.py`, added `93093f7`); check whether Arena's own xAI video calls go through that path before assuming they do.

### Posts (Percfect Posts / feed)
- **Code:** `percfect_posts_bp.py` (blueprint `percfect_posts`, page + `/api/percfectposts/*`), `percfect_posts_studio.py` (`register_studio_routes`, `serve_spa`, `/api/ai/*`, `/api/gemini/*`, `/api/percfectai/*`, `/api/stripe/*`), `ai_providers.py`, `ai_key_crypto.py`.
- **Wired by:** `app.register_blueprint(percfect_posts_bp)` in `app.py`.
- **Paths:** `/percfectposts` (typo aliases `/perfectposts`, `/percfectpost`, … redirect), `/percfectposts/<file>`, `/api/percfectposts/upload-media|history|mark|site-profile|ai-keys|wand`.
- **UI:** `/percfectposts` serves the built SPA in `static/percfectposts/` (source: `percfect-posts-app/src/`). `templates/percfect_posts.html` + `static/js/percfect_posts.js` are a **stub**: the JS crashes on it (`#filter is null`, issue #10), so the route serves the SPA instead.
- **DB:** `post_history`, `ai_provider_keys`, `generations`, `users`; bucket *generations*. **Env:** `GEMINI_API_KEY`, `GEMINI_MODEL`, `GEMINI_FLASH_MODEL`, `GEMINI_PRO_MODEL`, `XAI_POSTS_MODEL`, `XAI_BRIDGE_API_KEY`, `XAI_DIRECTOR_API_KEY`, `XAI_CHARACTER_CHAT_API_KEY`, `PERCFECT_AI_API_KEY`, `PERCFECT_AI_ENDPOINT`, `AI_KEY_ENCRYPTION_SECRET`, `STRIPE_*`.

### Comics
- **Code:** `percfect_comics.py` (blueprint `percfect_comics`).
- **Paths:** `/build/comics` (also `/comics`, `/studios/comics`), `/comics/<file>`, `/comics/api/{rewrite,dialogue,ink,plan,sheet,cast-sheet,turnaround,unlock,save-character}` (mirrored under `/studios/comics/api/*`).
- **UI:** built SPA in `static/comics/` (source: `perfect-comics-app/src/`, main file `studio.tsx`).
- **DB:** `characters`, `users`. **Env:** `GEMINI_API_KEY`, `GEMINI_MODEL`, `COMIC_WRITER_GEMINI_MODEL`, `XAI_COMIC_WRITER_MODEL`.

### Trading cards, battle cards, card shop
- **Code:** `card_studio.py` (blueprint `card_studio`: `/studios/trading-cards/{cutout,from-upload,scene-shot,finish,pose-sheet,report,pose-pick,forge,save,skills,describe,roster}`, and `/studios/battle-cards`, `/buy-tickets`, `/generate` restored 2026-12-06), `card_studio_compose.py`, `card_helpers.py`, `card_progress.py`, `card_stamp.py` (not imported; reads `HANDOFFS/cards_official_catalog.json`, which therefore stays in `HANDOFFS/`), `card_shop.py` (**protected**; `/shop/cards`, `/studios/card-shop`, `/api/card-shop`, `/api/card-shop/buy`), page `/studios/trading-cards` inline in `app.py`.
- **Battle Cards** shows Under Construction (admins `?preview=1`); its real template was restored in `c0f3642`. **Still missing:** `/studios/cards*`, `/studios/hero-cards`, `/studios/character-shop*`, `/api/character-shop*`, `/studios/premade-characters` (issues #11, #15).
- **UI:** `templates/trading_cards.html`, `battle_cards.html` + `static/js/battle-cards.js`, `static/js/trading-cards.js`, `static/css/trading-cards.css`; orphaned: `card_shop.html`, `card_shop_proto.html`, `proto_trading_cards.html`, `proto_card_lab.html`. Prompts: [cards_OFFICIAL_PROMPTS.md](cards_OFFICIAL_PROMPTS.md) (Nick's wording).
- **DB:** `characters`, `card_reports`, `users` (`card_deck`). **Env:** `GEMINI_API_KEY`, `GEMINI_MODEL`, `XAI_CARD_WRITER_MODEL`.

### Library
- **Code:** `studios_hub.py`.
- **Paths:** `/library` (`/studios/library`), `/percfectstudios/library`, `/api/my-library`, `/api/my-library/download`, `/percfectstudios/recent`, `/percfectstudios/save-image`, `/percfectstudios/delete-generation`.
- **UI:** `templates/library_page.html`, `templates/partials/user_library_sidebar.html`, `library_picker_standalone.html`, `static/js/user_library_sidebar.js`, `user_library_glb_drop.js`.
- **DB:** `generations`, `characters`; buckets *previews*, *originals*.

### Support and settings
- **Code:** `account_settings.py` (blueprint `account_settings`: `/settings`, `/settings/billing-portal`, `/support`, `/studios/support`; support agent API restored 2026-12-06: `/api/support/{chat,stt,tts,escalations}` and the `/studios/support/*`, `/percfectstudios/support/*` mirrors, `/api/session-info`, `/studios/admin/agent-reports`), `support_keys.py`. Not imported: `support_escalations.py` (lazy from `card_studio`), `support_encoding.py`, `sal_site_knowledge.py`.
- **Needs:** support agent keys on Render (e.g. `XAI_USER_SUPPORT_API_KEY`).
- **UI:** `templates/settings.html`, `support_page.html` (live); `support.html` (older). **DB:** `users`.

### Public API and API keys
- **Code:** `percfect_api.py` (blueprint `percfect_api` = `api_bp`: `/api/v1/me`, `/api/v1/characters*`, `/account/api-keys`), `percfect_api_store.py`, `percfect_api_3d.py` (adds `/api/v1/3d*` to `api_bp` — must be imported before `api_bp` registers, see `app.py` ~line 2198).
- **Paths:** `/re-up/api-keys` (page in `app.py`, `templates/api_keys.html`).

### 3-D characters and motion
- **Code:** `three_d_character_gen.py` (`/api/3d/generate-character*`, `/api/3d/characters`, `/api/3d/library-characters`, `/api/3d/upload-character`), `percfect_3d_providers.py`, `percfect_api_3d.py`, `tripo_pipeline.py` (not imported), `percfect_spin_renderer.py` / `motion_retarget.py` (lazy from task handlers), `motion_analyzer/` (separate service, own tests), `motion_analyze_poyo.py` (not imported).
- **Pages:** `/3d`, `/studios/3d`, `/play/3d`, `/studios/play/3d`, `/studios/3d-games` restored in `studios_hub.py` but show Under Construction (the `.fbx` animations are not in the repo). Still missing: `/studios/3d/field`, `/studios/3d/crew`, `/api/analyze-motion*`, `/api/motion-*`. `/studios/percfectmotion` is parked by `UNDER_CONSTRUCTION` in `app.py`.
- **UI:** `templates/percfect_3d.html`, `templates/partials/stage_3d.html`, `static/*.glb`, `static/motion-lab/`, `static/user_glb_characters/`.
- **DB:** `characters`. **Env:** `PERCFECT_3D_PROVIDER`, `PERCFECT_3D_ENABLED`, `PERCFECT_3D_CREDITS`, `TRIPO_API_KEY`, `TRIPO_API_BASE`, `TRIPO_ALLOWED_IMAGE_HOSTS`, `REPLICATE_API_TOKEN`, `REPLICATE_3D_MODEL`, `POYO_MESHY_MOCK`, `POSE_MODEL_PATH`, `ADMIN_EMAIL(S)`.

### Productions (parked)
- **Code:** `percfect_productions_bp.py` (`/percfectproductions`, `/percfectproductions/classic`, `/percfectproductions/<file>`).
- **UI:** built SPA in `static/percfectproductions/`; `templates/productions.html` + `static/js/productions_editor.js`, `static/css/productions_editor.css`.

### Admin
- `/admin/credits-migration` (`app.py`, uses `credits_migration.py`), `/admin/spicy-keys` (`spicy_generate_route.py`), `/percfectstudios/task-handlers` (`studios_hub.py`). Admin = `users.is_admin`; `?preview=1` lets admins open parked pages.

### Health and ops
- `/ping` (`app.py`), `keep_alive.py` blueprint; `.github/workflows/keep-alive.yml` (pings every 14 min), `.github/workflows/site-health.yml` (compile + pyflakes on push/PR; daily live check that opens/updates issue #27).
- Deploy: `Dockerfile` (python 3.11-slim, ffmpeg, playwright chromium, gunicorn `app:app` on 10000), `Procfile`, `render.yaml` (template only).

## 2. Supabase

- Tables used in code: `users`, `characters`, `generations`, `generation_jobs`, `promo_codes`, `promo_redemptions`, `processed_payments`, `chat_messages`, `chat_reports`, `spicy_tasks`, `spicy_consents`, `private_library_items`, `ai_provider_keys`, `post_history`, `password_reset_tokens`, `email_leads`, `rivals_personas`, `ticket_ledger`, `card_reports`, `battle_log`.
- Storage buckets: `previews`, `originals`, `generations`, `private-library-media`.
- SQL: `migrations/` (run by hand in the Supabase SQL editor; base schema in `migrations/supabase_schema.sql`). There is no migration runner.
- Clients: `app.supabase` (from `SUPABASE_KEY`); some modules build a service-role client from `SUPABASE_SERVICE_ROLE_KEY` (`character_agents.py`, `spicy_callback.py`).

## 3. Other folders

| Path | What |
|---|---|
| `templates/` | Jinja templates (`partials/` = shared fragments). Several are orphaned (listed above). |
| `static/` | JS, CSS, images, audio, `.glb` models, built SPAs (`percfectposts/`, `comics/`, `percfectproductions/`), hub layouts (`layouts/percfect-site/`). `static/uploads/` is gitignored. |
| `percfect-posts-app/`, `perfect-comics-app/` | Front-end sources for the Posts and Comics SPAs (built output is committed under `static/`). |
| `tests/` | pytest (`test_pics_spicyapi_fallback.py`). |
| `scripts/` | Stand-alone tools: `route_map.py` (route index), `percfect_site_upload.py`. |
| `archive/` | Reference-only code, never imported. |
| `archive/handoffs/` | Past hand-off notes with an [index](../archive/handoffs/README.md). |
| `HANDOFFS/` | Only `cards_official_catalog.json` (path used by `card_stamp.py`). |
| `docs/AI_LOGBOOK.md` | Running change record. Read the latest entries first; add one for every change. |
| `docs/` | This file, `AI_LOGBOOK.md`, `ROUTES.md`, `cards_OFFICIAL_PROMPTS.md`, `mixamo-guide.md`. |
| `.grok/skills/`, `.claude/skills/` | Identical generic GitHub skills. |

## 4. Landmines

1. **Routes deleted during the 2026-12-03 extraction.** Commits **8d2402c** ("Remove character sections"), **baf2462** ("Remove extracted sections") and **665ab5e** (Rivals) deleted inline routes from `app.py` without moving all of them. Restored on 2026-12-06 (see the logbook): Character studio, Arena, Battle Cards, 3-D pages, support agent API, session-info. **Still missing:** `/studios/character-shop*`, `/api/character-shop*`, `/studios/premade-characters`, `/studios/cards*`, `/studios/hero-cards`, `/studios/percfectcharacter/trading-card*`, `/api/analyze-motion*`, `/api/motion-*`, `/studios/percfectmotion/*` actions, `/api/generate/{image,video}`, `/api/gallery`, `/studios/3d/field`, `/studios/3d/crew`. To restore one: copy **only that function** from `git show 8d2402c^:app.py` (or `baf2462^`) into the matching blueprint, fix its imports explicitly, run the checks, and log the source commit. Never restore the whole file.
2. **Pages that are reachable but parked in code** (not via `UNDER_CONSTRUCTION`): `/studios/battle-cards` (`card_studio.py`) and `/3d` (`studios_hub.py`) render `under_construction.html` unless an admin adds `?preview=1`.
3. **Parked on purpose** (`UNDER_CONSTRUCTION` in `app.py`): `/studios/percfectmotion`, `/studios/motion`, `/re-up/tickets`, `/re-up/settings-hub`. Remove a line to un-park.
4. **Two registration mechanisms.** `studio_enqueue.py` registers blueprints at import time through `_wire_*()` functions that `except: pass`. If a module fails to import, its routes silently disappear. Check Render logs and `scripts/route_map.py` after changes.
5. **Unregistered or unimported modules:** `hub_pages.py` (duplicate hubs), `card_stamp.py`, `picture_percfect.py` (the `/studios/picturepercfect` routes are in `app.py`), `studio_legacy_helpers.py`, `studio_worker.py` (stand-alone worker entry point, not used on Render), `tripo_pipeline.py`, `sal_site_knowledge.py`, `support_encoding.py`, `motion_analyze_poyo.py`. Lazy-imported only: `battle_agent.py` (from `card_studio.py`), `character_brain.py`, `replicate_wan.py`, `video_chains.py`, `motion_retarget.py`, `percfect_spin_renderer.py`, `percfect_3d_providers.py`, `support_escalations.py`.
6. **Duplicate routes** (same path in two files; see the table at the end of ROUTES.md): `/api/price` (`spicy_generate_route.py` and `price_route.py`), `/studios/photos` and `/studios/videos` and their aliases (`studios_hub.py` and `percfect_pics.py` / `percfect_vids.py`). Edit the one that is registered first, or remove the duplicate.
7. **`arena.py` holds prompt text.** Besides the restored Arena routes it contains `STYLE_PRESETS` / `STUDIO_BASE_BOOST` (the hidden prompt engine). Prompts are Nick's; don't reword them while fixing routes.
8. **Loose top-level modules.** ~80 `.py` files sit at the repo root and import each other by bare name (`import credit_wallet`). Moving any of them into a package breaks imports, the `studio_task_handlers.py` lazy-import list (~line 34) and gunicorn's `app:app`. Don't move Python files without updating every importer and running the smoke test.
9. **Duplicate skills.** `.grok/skills/` and `.claude/skills/` are copies; keep them identical.
10. **CI was red** from `card_shop.py` undefined `supabase` (issue #47); fixed by `f666bc8` on 2026-12-08. New undefined names still fail CI.
11. **Credits columns.** `picture_credits` / `video_credits` still exist in Supabase and in `card_shop.py` / `studio_jobs_spicy.py` selects; new code uses `credits` only (issue #46).
12. **`render.yaml`** names a service `percfect-studios-v2` that is not the live one. Don't apply it.
13. **Old paths in archived notes.** Files in `archive/handoffs/` say `HANDOFFS/…`, `~/percfectstudios`, `percfectstudios.onrender.com` or the deleted Supabase project. They are history; never copy those hosts or project refs into code. The same applies to anything taken from the old repo (`nickpelectrical/old-version-1`): copy logic only, keep current Supabase/Render settings.
14. **`HANDOFFS/cards_official_catalog.json`** must stay at that path (hard-coded in `card_stamp.py`).
