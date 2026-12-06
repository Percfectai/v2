-- ============================================================================
-- PART 1 of 2 — unify every credit balance into ONE column: users.credits
-- RUN THIS BEFORE merging/deploying the unify-credits code.
-- Additive and idempotent: it only adds `credits` columns and copies balances
-- into them. Nothing is dropped here, so the currently live code keeps working.
-- ============================================================================
--
-- Old columns handled (each only if it exists):
--   public.users.picture_credits, public.users.video_credits
--   public.promo_codes.image_credits, public.promo_codes.video_credits
--   public.processed_payments.image_credits, public.processed_payments.video_credits
--
-- Accounts already touched by main 6a6e970 have credits = picture_credits.
-- The backfill never adds on top of an existing balance, it only fills accounts
-- whose `credits` is still empty, and it runs exactly once (guard table below),
-- so re-running this file after the new code is live cannot resurrect old numbers.

create table if not exists public.credits_unify_log (
  id      int primary key default 1 check (id = 1),
  done_at timestamptz default now()
);
alter table public.credits_unify_log enable row level security;

-- 1. users.credits (nullable first so "never set" is distinguishable from 0).
alter table public.users add column if not exists credits integer;

do $$
declare
  has_pic boolean;
  has_vid boolean;
  old_sum text;
begin
  if exists (select 1 from public.credits_unify_log) then
    raise notice 'credits already unified; skipping users backfill';
  else
    select exists (select 1 from information_schema.columns
                   where table_schema='public' and table_name='users' and column_name='picture_credits'),
           exists (select 1 from information_schema.columns
                   where table_schema='public' and table_name='users' and column_name='video_credits')
      into has_pic, has_vid;

    old_sum := case
      when has_pic and has_vid then 'coalesce(picture_credits,0) + coalesce(video_credits,0)'
      when has_pic             then 'coalesce(picture_credits,0)'
      when has_vid             then 'coalesce(video_credits,0)'
      else '0' end;

    -- credits NULL  -> old balances summed.
    -- credits 0 but old columns > 0 -> only possible for an account whose credits column was
    --   defaulted to 0 and never touched (touched accounts have picture_credits = credits).
    -- credits > 0   -> kept as is (never double counted).
    execute format(
      'update public.users set credits = %1$s where credits is null or (credits = 0 and (%1$s) > 0)',
      old_sum);
  end if;

  -- Lock the column down: not null, default 0.
  update public.users set credits = 0 where credits is null;
  alter table public.users alter column credits set default 0;
  alter table public.users alter column credits set not null;
end $$;

-- 2. promo_codes.credits
alter table public.promo_codes add column if not exists credits integer default 0;

do $$
declare
  has_img boolean;
  has_vid boolean;
  expr    text;
begin
  if exists (select 1 from public.credits_unify_log) then
    return;
  end if;
  select exists (select 1 from information_schema.columns
                 where table_schema='public' and table_name='promo_codes' and column_name='image_credits'),
         exists (select 1 from information_schema.columns
                 where table_schema='public' and table_name='promo_codes' and column_name='video_credits')
    into has_img, has_vid;
  expr := case
    when has_img and has_vid then 'coalesce(image_credits,0) + coalesce(video_credits,0)'
    when has_img             then 'coalesce(image_credits,0)'
    when has_vid             then 'coalesce(video_credits,0)'
    else null end;
  if expr is not null then
    execute format('update public.promo_codes set credits = %s where coalesce(credits,0) = 0', expr);
  end if;
end $$;

-- 3. processed_payments.credits (Stripe idempotency ledger), if the table exists
do $$
declare
  has_img boolean;
  has_vid boolean;
  expr    text;
begin
  if not exists (select 1 from information_schema.tables
                 where table_schema='public' and table_name='processed_payments') then
    return;
  end if;
  alter table public.processed_payments add column if not exists credits integer default 0;
  if exists (select 1 from public.credits_unify_log) then
    return;
  end if;
  select exists (select 1 from information_schema.columns
                 where table_schema='public' and table_name='processed_payments' and column_name='image_credits'),
         exists (select 1 from information_schema.columns
                 where table_schema='public' and table_name='processed_payments' and column_name='video_credits')
    into has_img, has_vid;
  expr := case
    when has_img and has_vid then 'coalesce(image_credits,0) + coalesce(video_credits,0)'
    when has_img             then 'coalesce(image_credits,0)'
    when has_vid             then 'coalesce(video_credits,0)'
    else null end;
  if expr is not null then
    execute format('update public.processed_payments set credits = %s where coalesce(credits,0) = 0', expr);
  end if;
end $$;

-- 4. Mark the backfill as done (keep this last).
insert into public.credits_unify_log (id) values (1) on conflict (id) do nothing;

-- Read-only check, run right after part 1: expect 0 users with a lower balance than before.
--   select count(*) from public.users
--   where credits < coalesce(picture_credits,0) and coalesce(video_credits,0) = 0;

-- ============================================================================
-- PART 2 of 2 — DROP THE OLD COLUMNS.  *** DO NOT RUN BEFORE THE DEPLOY. ***
-- Run it only after the unify-credits code is merged, deployed and verified
-- (login, promo, buy credits, one image). It is in its own file so a full-file run
-- of part 1 can never drop anything:
--     migrations/20261206_unify_credits_part2_drop.sql
-- ============================================================================
