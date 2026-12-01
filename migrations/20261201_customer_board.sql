-- Admin customer board — one view that joins users, credits, purchases, and generation spend.
-- Visible only in the Supabase dashboard (service role / SQL editor). Never exposed to the site.

create or replace view admin_customer_board as
select
  u.id,
  u.username,
  u.email,
  u.display_name,
  u.is_admin,
  u.is_adult,
  u.stripe_customer_id,
  u.stripe_subscription_plan,
  u.has_purchased,
  coalesce(u.credits, u.picture_credits + u.video_credits, 0) as credits_balance,
  u.created_at as signed_up_at,
  -- generation counts
  (select count(*) from generations g where g.user_id = u.id) as public_generations,
  (select count(*) from private_library_items p where p.user_id = u.id and p.status = 'ready') as spicy_generations,
  -- spend
  (select coalesce(sum(credits_charged), 0) from generation_cost_ledger l where l.user_id = u.id) as total_credits_spent,
  (select coalesce(sum(credit_value_usd), 0) from generation_cost_ledger l where l.user_id = u.id) as total_credit_value_usd,
  (select coalesce(sum(estimated_provider_cost_cents), 0) / 100.0 from generation_cost_ledger l where l.user_id = u.id) as estimated_provider_cost_usd,
  -- last activity
  (select max(created_at) from generation_cost_ledger l where l.user_id = u.id) as last_generation_at
from users u;

-- Quick filter for paying customers
create or replace view admin_paying_customers as
select * from admin_customer_board
where has_purchased = true or stripe_customer_id is not null
order by total_credit_value_usd desc nulls last;

-- Shared auth note: pornvault.si authenticates against this same users table
-- via the Supabase edge function (loginWithPercfectAI). Same username + password.
