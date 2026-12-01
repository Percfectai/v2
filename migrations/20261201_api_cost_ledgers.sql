-- Admin cost ledgers: SpicyAPI and Grok (xAI) balances, per-generation deductions,
-- and a flag + alert when a balance drop is not matched to a known generation.

-- One row per provider account / key we track
create table if not exists api_provider_balances (
  id                bigserial primary key,
  provider          text not null,          -- 'spicy' | 'grok'
  account_label     text not null,          -- human name or key prefix
  balance_usd       numeric(12,4) default 0,
  last_balance_usd  numeric(12,4),
  last_checked_at   timestamptz,
  notes             text,
  unique(provider, account_label)
);

-- Every generation that spent credits or provider dollars
create table if not exists generation_cost_ledger (
  id                          bigserial primary key,
  user_id                     bigint references users(id) on delete set null,
  generation_id               bigint,                       -- generations.id or private_library_items.id
  task_id                     text,
  provider                    text not null,                -- 'spicy' | 'grok'
  account_label               text,
  kind                        text,                         -- image | video | extend | ...
  model_id                    text,
  credits_charged             int default 0,
  credit_value_usd            numeric(10,4) default 0,      -- 10 credits = $1
  estimated_provider_cost_cents numeric(10,2) default 0,
  actual_provider_cost_usd    numeric(10,4),                -- if Spicy/xAI returns exact cost
  noted                       boolean default true,         -- true = we recorded it as part of a known job
  flagged_unnoted             boolean default false,        -- true = balance dropped with no matching row
  created_at                  timestamptz default now()
);

create index if not exists generation_cost_ledger_user_idx on generation_cost_ledger(user_id);
create index if not exists generation_cost_ledger_task_idx on generation_cost_ledger(task_id);
create index if not exists generation_cost_ledger_flag_idx on generation_cost_ledger(flagged_unnoted) where flagged_unnoted = true;

-- Snapshot of what's left across accounts (admin view)
create table if not exists billing_account_snapshot (
  id                bigserial primary key,
  provider          text not null,
  account_label     text not null,
  balance_usd       numeric(12,4),
  deducted_usd      numeric(12,4) default 0,   -- total deducted since last snapshot
  generations_count int default 0,
  unnoted_count     int default 0,
  snapshot_at       timestamptz default now()
);
