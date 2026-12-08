-- Spicy Characters: the vault's own character roster. Same shape as public.characters so every
-- Character feature (versions, packs, 360 spin, cards, 3D) works unchanged, but kept fully separate:
-- Spicy characters never touch public.characters, and nothing here is ever shown on percfectai.com.
-- Media lives in the PRIVATE bucket `private-library-media`; the *_url columns hold storage paths,
-- signed on read for the vault only.
create table if not exists public.spicy_characters (like public.characters including defaults including constraints);
create sequence if not exists public.spicy_characters_id_seq owned by public.spicy_characters.id;
alter table public.spicy_characters alter column id set default nextval('public.spicy_characters_id_seq');
alter table public.spicy_characters add primary key (id);
alter table public.spicy_characters add column if not exists photo_model text;   -- Spicy photo model used
alter table public.spicy_characters add column if not exists video_tier text;    -- Spicy video tier used
create index if not exists spicy_characters_user_idx on public.spicy_characters (user_id, created_at desc);
-- Server-only: row level security on, no policies, so only the service key (PercfectAI + vault backend) can read it.
alter table public.spicy_characters enable row level security;
