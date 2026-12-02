-- Launch fixes (additive only; nothing existing is changed or dropped).

-- 1. Stripe idempotency ledger. app._grant_credits_once inserts here before
--    adding credits; the table never existed, so paid checkouts granted nothing.
create table if not exists public.processed_payments (
  session_id     text primary key,
  user_id        bigint references public.users(id) on delete set null,
  package        text,
  image_credits  int default 0,
  video_credits  int default 0,
  created_at     timestamptz default now()
);

-- 2. Spicy task tracking. SpicyAPI does not echo our metadata, so the callback
--    looks up the user and the held credits here by task_id.
create table if not exists public.spicy_tasks (
  task_id        text primary key,
  user_id        bigint references public.users(id) on delete cascade,
  kind           text not null,
  model_id       text,
  prompt         text,
  status         text not null default 'pending',
  charged        int not null default 0,
  error_message  text,
  mega_handle    text,
  content_type   text,
  created_at     timestamptz default now(),
  finished_at    timestamptz
);
create index if not exists spicy_tasks_user_idx on public.spicy_tasks(user_id, created_at desc);

-- 3. Columns the library code selects but the table never had.
alter table public.generations add column if not exists preview_url text;
alter table public.generations add column if not exists unlocked boolean default false;

-- Server-only tables: no public (anon) access.
alter table public.processed_payments enable row level security;
alter table public.spicy_tasks enable row level security;

-- 4. Forgot-password tokens (password_reset.py); the table never existed.
create table if not exists public.password_reset_tokens (
  id          bigserial primary key,
  user_id     bigint not null references public.users(id) on delete cascade,
  token_hash  text not null unique,
  expires_at  timestamptz not null,
  used_at     timestamptz,
  created_at  timestamptz default now()
);
alter table public.password_reset_tokens enable row level security;
-- Applied to project fyxofxprzffcdgbkdyax on 2026-12-02.
