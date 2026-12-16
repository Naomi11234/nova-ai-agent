create table if not exists rooms (
  code text primary key,
  state jsonb not null,
  updated_at timestamptz not null default now()
);
-- Only the server (service_role key) touches this table; browsers never talk to Supabase directly.
alter table rooms enable row level security;
