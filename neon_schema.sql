-- TL-DR CN: Neon Postgres subscriber table schema
-- Applied automatically via DATABASE_URL_UNPOOLED (direct connection)
-- or manually in Neon Console -> SQL Editor.

create extension if not exists pgcrypto;

create table if not exists public.subscribers (
    id uuid primary key default gen_random_uuid(),
    email text not null unique,
    name text not null default '',
    editions jsonb not null default '["ai","cybersecurity","crypto","chips","tech","carney_economy","carney_policy"]'::jsonb,
    active boolean not null default true,
    unsubscribe_token text not null unique default encode(gen_random_bytes(24), 'hex'),
    created_at timestamptz not null default now(),
    updated_at timestamptz not null default now()
);

create index if not exists idx_subscribers_active on public.subscribers (active);
create index if not exists idx_subscribers_email on public.subscribers (lower(email));
