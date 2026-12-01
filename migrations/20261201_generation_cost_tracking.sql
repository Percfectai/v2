-- Admin-only cost tracking on generations and private vault items.
-- 10 credits = $1.00 to the user.
-- estimated_provider_cost_cents is what it roughly costs us (1-2 cents for images).

alter table generations add column if not exists credits_charged int default 0;
alter table generations add column if not exists credit_value_usd numeric(10,4) default 0;
alter table generations add column if not exists estimated_provider_cost_cents numeric(10,2) default 0;

-- Private spicy vault
create table if not exists private_library_items (
  id            bigserial primary key,
  user_id       bigint references users(id) on delete cascade,
  task_id       text unique,
  type          text,
  model_id      text,
  prompt        text,
  status        text default 'pending',
  error_message text,
  mega_handle   text,
  content_type  text,
  charged       int default 0,
  credits_charged int default 0,
  credit_value_usd numeric(10,4) default 0,
  estimated_provider_cost_cents numeric(10,2) default 0,
  mature_site_url text,
  created_at    timestamptz default now()
);

alter table private_library_items add column if not exists credits_charged int default 0;
alter table private_library_items add column if not exists credit_value_usd numeric(10,4) default 0;
alter table private_library_items add column if not exists estimated_provider_cost_cents numeric(10,2) default 0;

create index if not exists private_library_items_user_idx on private_library_items(user_id);
create index if not exists private_library_items_task_idx on private_library_items(task_id);
