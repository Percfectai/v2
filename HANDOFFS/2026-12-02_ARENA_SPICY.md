# Arena Spicy Generate (planned, owner spec 2026-12-02)

Status: not built. Today every Arena button calls the regular (xAI) video path.
Build this after Create / Build / Arena regular generate all work end to end.

## What the owner wants
- Arena gets a **Spicy Generate** button next to the regular Generate.
- The two characters the user picked in the Arena are sent **automatically as
  photo references** (front shots from their roster cards).
- The prompt is either what the user typed in the prompt box, or a **preset
  prompt** the owner writes for each preset button (e.g. "First base").
- Every preset button has one written prompt **per duration**. The Arena offers
  three durations (6 / 10 / 15 s). So a preset is up to 3 stored tasks.
- Clicking e.g. "First base" + 10 s loads the stored task for that button and
  length from Supabase, fills in the two character references, and sends it to
  SpicyAPI. The result goes to the private MEGA vault and appears on the
  mature site (pornvault.si), exactly like Spicy videos from the Videos page,
  with the same "succeeded, find it here" callback flow.
- Owner writes every preset prompt personally. Prompts are never shown to users
  and never edited by agents.

## Data (proposed table, Supabase project fyxofxprzffcdgbkdyax)
```sql
create table public.arena_spicy_presets (
  id            bigserial primary key,
  button_key    text not null,          -- e.g. 'first_base'
  label         text not null,          -- button text shown to users
  duration_s    int  not null check (duration_s in (6,10,15)),
  prompt        text not null,          -- owner-written; may use {char1} {char2}
  model_id      text,                   -- override; default = multi-ref route
  active        boolean default true,
  unique (button_key, duration_s)
);
alter table public.arena_spicy_presets enable row level security;  -- server key only
```

## Model
Needs a **multi-image (reference-to-video)** model so both characters stay
recognisable. Today's Spicy router (`studio_jobs_spicy.video_model_for`) sends
2+ references to `minimax/h3-lite/reference-to-video` (≤15 s, policy
"unrestricted", not mature-flagged) or `minimax/h3/reference-to-video` (≤30 s).
No mature-flagged model takes 2+ references (checked 2026-12-02); re-check the
catalog when building.

## Flow
1. `POST /studios/arena/generate-spicy` {char1_id, char2_id, preset_key | prompt, duration}
2. Server loads both roster front images (public URLs), loads the preset row if
   a preset was chosen, builds input {prompt, reference_image_urls:[c1,c2], duration_seconds, resolution}.
3. Price = 4x provider cost (same as `studio_jobs_spicy.video_quote`); hold credits.
4. `spicy_media.create_task_with_callback` → row in `spicy_tasks` (kind='video').
5. `spicy_callback` (already handles this) → MEGA → `private_library_items` → mature site.
6. Arena UI polls `/api/spicy/task-status/<id>` like the Videos page and shows
   "Done — ready in your vault".

## Not to do
- Don't show provider names or prompts to users.
- Don't put Spicy results in the public `generations` table or Library.
