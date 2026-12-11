create table if not exists public.tenders (
  id text primary key,
  title text not null,
  department text,
  location text,
  published_at timestamptz,
  closing_at timestamptz,
  estimated_value text,
  category text,
  source_url text not null,
  status text default 'Open',
  match_reason text,
  first_seen_at timestamptz default now(),
  updated_at timestamptz default now()
);
create table if not exists public.push_subscriptions (
  id bigint generated always as identity primary key,
  endpoint text unique not null,
  subscription jsonb not null,
  created_at timestamptz default now()
);
create table if not exists public.source_runs (
  id bigint generated always as identity primary key,
  source_name text not null,
  checked_at timestamptz default now(),
  status text not null,
  detail text
);
alter table public.tenders enable row level security;
alter table public.push_subscriptions enable row level security;
alter table public.source_runs enable row level security;
-- The app reads through a server-side service role key. Never expose that key to the browser.
