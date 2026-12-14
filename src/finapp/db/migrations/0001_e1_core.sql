-- 0001: usuários, conexões, contas e camada bruta, com RLS (ADR-02; design "Modelo de dados").
--
-- Tudo é criado como `finapp_migrator`, que fica dono das tabelas.
-- Isolamento (NF17, R19): toda tabela com `user_id` tem RLS habilitado e FORÇADO e a policy
-- `p_owner` (`nullif`: depois de um `SET LOCAL`, a conexão devolve '' e o cast falharia).
-- As referências entre tabelas de usuário são compostas (`(pai_id, user_id)`), para
-- uma linha nunca apontar para dado de outro usuário: a checagem de FK não passa pelo RLS.

set local role finapp_migrator;

create table users (
  id           uuid primary key default gen_random_uuid(),
  email        citext not null unique,
  display_name text,
  role         text not null default 'member' check (role in ('owner', 'member')),
  consent_at   timestamptz,
  created_at   timestamptz not null default now()
);

create table connections (
  id                  uuid primary key default gen_random_uuid(),
  user_id             uuid not null references users (id) on delete cascade,
  provider            text not null default 'pluggy' check (provider in ('pluggy')),
  -- Sensível: nunca vai para logs.
  provider_item_id    text not null,
  institution         text,
  status              text not null,
  provider_updated_at timestamptz,
  last_success_at     timestamptz,
  last_error          text,
  error_notified_at   timestamptz,
  unique (id, user_id)
);

create table accounts (
  id                  uuid primary key default gen_random_uuid(),
  user_id             uuid not null references users (id) on delete cascade,
  connection_id       uuid not null,
  provider_account_id text not null,
  kind                text not null check (kind in ('checking', 'credit_card', 'loan')),
  name                text,
  balance             numeric(14, 2),
  credit_limit        numeric(14, 2),
  balance_at          timestamptz,
  unique (connection_id, provider_account_id),
  unique (id, user_id),
  foreign key (connection_id, user_id) references connections (id, user_id) on delete cascade
);

-- Camada bruta (NF12): o dado original do provedor, separado das correções do usuário.
create table raw_records (
  id            uuid primary key default gen_random_uuid(),
  user_id       uuid not null references users (id) on delete cascade,
  connection_id uuid not null,
  entity        text not null check (entity in ('transaction', 'bill', 'loan', 'account')),
  provider_id   text not null,
  payload       jsonb not null,
  fetched_at    timestamptz not null default now(),
  unique (connection_id, entity, provider_id),
  foreign key (connection_id, user_id) references connections (id, user_id) on delete cascade
);

-- ---------------------------------------------------------------- RLS

do $$
declare
  t text;
begin
  foreach t in array array['connections', 'accounts', 'raw_records'] loop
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

alter table users enable row level security;
alter table users force row level security;
create policy p_owner on users for all
  using (id = nullif(current_setting('app.user_id', true), '')::uuid)
  with check (id = nullif(current_setting('app.user_id', true), '')::uuid);
-- Só o dono das tabelas lê `users` inteira, para a função de login abaixo: com o RLS forçado,
-- o dono também passa por ele.
create policy p_login_lookup on users for select to finapp_migrator
  using (true);

-- O login precisa achar o id pelo e-mail antes de existir `app.user_id`.
create function finapp_user_by_email(email citext) returns uuid
  language sql
  stable
  security definer
  set search_path = pg_catalog, public, pg_temp
as $$
  -- Sem depender do operador do citext (no Supabase ele fica no schema `extensions`).
  select u.id from public.users u
  where lower(u.email::text) = lower(finapp_user_by_email.email::text)
$$;
revoke all on function finapp_user_by_email(citext) from public;
grant execute on function finapp_user_by_email(citext) to finapp_app;

-- ---------------------------------------------------------------- grants

grant usage on schema public to finapp_app;
grant select, insert, update, delete on users, connections, accounts, raw_records to finapp_app;
