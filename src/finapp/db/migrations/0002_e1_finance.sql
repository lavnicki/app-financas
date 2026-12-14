-- 0002: faturas, empréstimos, categorias, transações, regras, alertas e sync, com RLS
-- (ADR-02; design "Modelo de dados"). Mesmas regras da 0001: dono `finapp_migrator`, RLS
-- forçado com `p_owner` (com `nullif`) e FKs compostas `(pai_id, user_id)`. `households`,
-- `household_members`, `shares`, `budgets` e `recurring` ficam para E2/E3.

set local role finapp_migrator;

create table bills (
  id               uuid primary key default gen_random_uuid(),
  user_id          uuid not null references users (id) on delete cascade,
  account_id       uuid not null,
  provider_bill_id text not null,
  close_date       date,
  due_date         date,
  total_amount     numeric(14, 2),
  -- Upsert por chave do provedor (ADR-04).
  unique (account_id, provider_bill_id),
  unique (id, user_id),
  foreign key (account_id, user_id) references accounts (id, user_id) on delete cascade
);

create table loans (
  id                 uuid primary key default gen_random_uuid(),
  user_id            uuid not null references users (id) on delete cascade,
  account_id         uuid not null,
  provider_loan_id   text not null,
  outstanding        numeric(14, 2),
  installment_amount numeric(14, 2),
  installments_paid  integer,
  installments_total integer,
  end_date           date,
  -- R15: campos que faltam no provedor e o usuário edita.
  manual_overrides   jsonb not null default '{}'::jsonb,
  unique (account_id, provider_loan_id),
  foreign key (account_id, user_id) references accounts (id, user_id) on delete cascade
);

create table categories (
  id          uuid primary key default gen_random_uuid(),
  user_id     uuid not null references users (id) on delete cascade,
  name        text not null,
  is_default  boolean not null default false,
  archived_at timestamptz,
  unique (id, user_id)
);
create unique index categories_user_name_key on categories (user_id, lower(name));

create table transactions (
  id                uuid primary key default gen_random_uuid(),
  user_id           uuid not null references users (id) on delete cascade,
  account_id        uuid not null,
  provider_tx_id    text not null,
  date              date not null,
  -- Negativo = saída.
  amount            numeric(14, 2) not null,
  description       text,
  merchant_norm     text,
  provider_category text,
  status            text not null check (status in ('pending', 'posted')),
  bill_id           uuid,
  competence_month  date,
  installment_no    integer,
  installment_total integer,
  purchase_key      text,
  category_id       uuid,
  category_source   text check (category_source in ('map', 'rule', 'user', 'default')),
  internal_kind     text check (internal_kind in ('bill_payment', 'transfer')),
  internal_source   text check (internal_source in ('auto', 'user')),
  internal_pair_id  uuid,
  removed_at        timestamptz,
  -- R4/NF8: zero transações duplicadas.
  unique (account_id, provider_tx_id),
  unique (id, user_id),
  foreign key (account_id, user_id) references accounts (id, user_id) on delete cascade,
  foreign key (bill_id, user_id) references bills (id, user_id) on delete set null (bill_id),
  foreign key (category_id, user_id) references categories (id, user_id)
    on delete set null (category_id),
  foreign key (internal_pair_id, user_id) references transactions (id, user_id)
    on delete set null (internal_pair_id)
);

-- `user_id` nulo = mapa padrão global: só leitura para o app. Com o RLS forçado, nem o dono grava
-- essas linhas sem uma policy própria; a E1 não as usa (o seed da A-T13 grava o mapa do usuário).
create table provider_category_map (
  provider_category text not null,
  category_name     text not null,
  user_id           uuid references users (id) on delete cascade
);

create table category_rules (
  id            uuid primary key default gen_random_uuid(),
  user_id       uuid not null references users (id) on delete cascade,
  merchant_norm text not null,
  category_id   uuid not null,
  source_tx_id  uuid,
  created_at    timestamptz not null default now(),
  unique (user_id, merchant_norm),
  foreign key (category_id, user_id) references categories (id, user_id) on delete cascade,
  foreign key (source_tx_id, user_id) references transactions (id, user_id)
    on delete set null (source_tx_id)
);

create table alert_log (
  id         uuid primary key default gen_random_uuid(),
  user_id    uuid not null references users (id) on delete cascade,
  kind       text not null check (kind in ('budget_80', 'budget_100', 'connection_error')),
  dedupe_key text not null,
  sent_at    timestamptz not null default now(),
  -- NF20: o mesmo alerta não sai duas vezes.
  unique (user_id, kind, dedupe_key)
);

-- Sem dado financeiro nem de usuário: só contagens. Sem RLS.
create table sync_runs (
  id          uuid primary key default gen_random_uuid(),
  started_at  timestamptz not null default now(),
  finished_at timestamptz,
  status      text not null,
  stats       jsonb not null default '{}'::jsonb
);

-- ---------------------------------------------------------------- RLS

do $$
declare
  t text;
begin
  foreach t in array array[
    'bills', 'loans', 'categories', 'transactions', 'provider_category_map',
    'category_rules', 'alert_log'
  ] loop
    execute format('alter table %I enable row level security', t);
    execute format('alter table %I force row level security', t);
    execute format(
      'create policy p_owner on %I for all'
      ' using (user_id = nullif(current_setting(''app.user_id'', true), '''')::uuid)'
      ' with check (user_id = nullif(current_setting(''app.user_id'', true), '''')::uuid)',
      t
    );
  end loop;
end
$$;

-- Linhas globais do mapa (user_id nulo): leitura para todos.
create policy p_global_read on provider_category_map for select
  using (user_id is null);

-- ---------------------------------------------------------------- grants

grant select, insert, update, delete on
  bills, loans, categories, transactions, provider_category_map, category_rules, alert_log
  to finapp_app;
grant select, insert, update on sync_runs to finapp_app;
