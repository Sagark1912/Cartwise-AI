-- CartWise AI tables for Supabase (PostgreSQL).
-- The backend also creates these automatically on start-up (SQLAlchemy create_all),
-- so running this file in the Supabase SQL editor is optional.

create table if not exists products (
  id          bigserial primary key,
  title       text not null,
  title_norm  text not null,
  brand       varchar(120),
  model       varchar(120),
  category    varchar(60) not null default 'general',
  created_at  timestamptz not null default now()
);
create index if not exists products_category_idx on products (category);

create table if not exists listings (
  id             bigserial primary key,
  product_id     bigint not null references products (id),
  store          varchar(60) not null,
  url            varchar(1000) not null unique,
  title          text not null,
  price          double precision,
  currency       varchar(8) not null default 'INR',
  delivery_fee   double precision not null default 0,
  delivery_days  integer,
  seller         varchar(200),
  seller_rating  double precision,
  rating         double precision,
  rating_count   integer,
  image          varchar(1000),
  updated_at     timestamptz not null default now()
);
create index if not exists listings_product_idx on listings (product_id);

create table if not exists price_snapshots (
  id           bigserial primary key,
  listing_id   bigint not null references listings (id) on delete cascade,
  price        double precision not null,
  captured_at  timestamptz not null default now(),
  source       varchar(30) not null default 'page'   -- page | job | demo
);
create index if not exists price_snapshots_listing_idx on price_snapshots (listing_id, captured_at);

create table if not exists reviews (
  id           bigserial primary key,
  listing_id   bigint not null references listings (id) on delete cascade,
  rating       integer,
  text         text not null default '',
  review_date  varchar(10),
  helpful      integer not null default 0,
  author       varchar(120)
);
create index if not exists reviews_listing_idx on reviews (listing_id);

create table if not exists sessions (
  id          bigserial primary key,
  product_id  bigint not null references products (id),
  answers     json not null,
  result      json not null,
  created_at  timestamptz not null default now()
);

-- Supabase exposes tables in "public" through its Data API. Enabling row level security with
-- no policies blocks that public access; the backend connects as the database owner and is
-- not affected. (The backend also runs these on start-up.)
alter table products        enable row level security;
alter table listings        enable row level security;
alter table price_snapshots enable row level security;
alter table reviews         enable row level security;
alter table sessions        enable row level security;
