-- Single-use password reset tokens. Shared users table stays the source of truth.
create table if not exists password_reset_tokens (
  id          bigserial primary key,
  user_id     bigint not null references users(id) on delete cascade,
  token_hash  text not null unique,
  expires_at  timestamptz not null,
  used_at     timestamptz,
  created_at  timestamptz default now()
);

create index if not exists password_reset_tokens_user_idx on password_reset_tokens(user_id);
