-- ============================================================================
-- PART 2 of 2 — DROP the old credit columns.   POINT OF NO RETURN FOR ROLLBACK.
-- RUN ONLY AFTER: (1) migrations/20261206_unify_credits.sql was run, (2) the
-- unify-credits code is merged and deployed, (3) login, promo, buy credits and
-- one image generation were verified on the live site.
-- Also make sure card_shop.py no longer selects the old columns (its balance read
-- falls back to 0 once they are gone).
-- ============================================================================

-- Pre-check (read-only). Run these first; every one should return 0 rows, or only
-- objects you are happy to rebuild. A view or function that mentions an old column makes
-- the drops below fail (views) or break at call time (functions).
--   select viewname  from pg_views where schemaname='public'
--     and (definition ilike '%picture_credits%' or definition ilike '%video_credits%'
--          or definition ilike '%image_credits%');
--   select proname   from pg_proc p join pg_namespace n on n.oid=p.pronamespace
--     where n.nspname='public' and (prosrc ilike '%picture_credits%' or prosrc ilike '%video_credits%'
--          or prosrc ilike '%image_credits%');

do $$
declare
  had_board boolean := to_regclass('public.admin_customer_board') is not null;
begin
  -- Safety: part 1 must have run and no user may be left without a balance.
  if not exists (select 1 from public.credits_unify_log) then
    raise exception 'Run part 1 (20261206_unify_credits.sql) first';
  end if;
  if exists (select 1 from public.users where credits is null) then
    raise exception 'users.credits has NULLs; re-check part 1';
  end if;

  -- The admin views were built on the old columns; drop, then rebuild on `credits`.
  drop view if exists public.admin_paying_customers;
  drop view if exists public.admin_customer_board;

  alter table public.users drop column if exists picture_credits;
  alter table public.users drop column if exists video_credits;
  alter table public.promo_codes drop column if exists image_credits;
  alter table public.promo_codes drop column if exists video_credits;
  if to_regclass('public.processed_payments') is not null then
    alter table public.processed_payments drop column if exists image_credits;
    alter table public.processed_payments drop column if exists video_credits;
  end if;

  if had_board then
    execute $v$
      create or replace view public.admin_customer_board as
      select
        u.id, u.username, u.email, u.display_name, u.is_admin, u.is_adult,
        u.stripe_customer_id, u.stripe_subscription_plan, u.has_purchased,
        coalesce(u.credits, 0) as credits_balance,
        u.created_at as signed_up_at,
        (select count(*) from generations g where g.user_id = u.id) as public_generations,
        (select count(*) from private_library_items p where p.user_id = u.id and p.status = 'ready') as spicy_generations,
        (select coalesce(sum(credits_charged), 0) from generation_cost_ledger l where l.user_id = u.id) as total_credits_spent,
        (select coalesce(sum(credit_value_usd), 0) from generation_cost_ledger l where l.user_id = u.id) as total_credit_value_usd,
        (select coalesce(sum(estimated_provider_cost_cents), 0) / 100.0 from generation_cost_ledger l where l.user_id = u.id) as estimated_provider_cost_usd,
        (select max(created_at) from generation_cost_ledger l where l.user_id = u.id) as last_generation_at
      from public.users u
    $v$;
    execute $v$
      create or replace view public.admin_paying_customers as
      select * from public.admin_customer_board
      where has_purchased = true or stripe_customer_id is not null
      order by total_credit_value_usd desc nulls last
    $v$;
  end if;
end $$;

-- Optional cleanup once everything is verified:
--   drop table if exists public.credits_unify_log;
