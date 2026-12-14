-- 0003: papel do sync, chaves para os upserts e a lista de usuários da rodada (ADR-02, ADR-04).
--
-- Cria papel: roda com o administrador no bootstrap (A-T25), como a 0000. O resto roda como
-- `finapp_migrator`, dono das tabelas e da função.

-- ---------------------------------------------------------------- papel do sync (administrador)

do $$
begin
  if not exists (select from pg_roles where rolname = 'finapp_sync') then
    -- Sem senha: o dono define na A-T25, como a do migrator.
    create role finapp_sync login nobypassrls;
  end if;
  -- Herda o DML do app. No PG16, repetir o grant exigiria ADMIN sobre `finapp_app`, que o
  -- administrador do bootstrap pode não ter: só concede se a herança ainda não existir.
  if not pg_has_role('finapp_sync', 'finapp_app', 'usage') then
    grant finapp_app to finapp_sync;
  end if;
end
$$;

set local role finapp_migrator;

-- ---------------------------------------------------------------- chaves e colunas

-- `error_since`: início do episódio de erro atual; igual entre falhas seguidas, zera no sucesso.
alter table connections add column error_since timestamptz,
  add constraint connections_user_item_key unique (user_id, provider_item_id);

-- `nulls not distinct`: também não duplica as linhas globais (user_id nulo).
alter table provider_category_map
  add constraint provider_category_map_key unique nulls not distinct (user_id, provider_category);

-- `installment`: categoria herdada de outra parcela da compra (protegida, fora do M1).
-- `user_category_seq`: ordem crescente das edições diretas, mesmo numa transação (R9).
create sequence transactions_user_category_seq;
grant usage on sequence transactions_user_category_seq to finapp_app;
alter table transactions add column user_category_seq bigint,
  drop constraint transactions_category_source_check,
  add constraint transactions_category_source_check check (
    category_source in ('map', 'rule', 'user', 'default', 'installment'));

-- ---------------------------------------------------------------- lista de usuários do sync

-- A rodada percorre os usuários antes de existir `app.user_id`. Dona `finapp_migrator`, que lê
-- `users` pela `p_login_lookup` da 0001. Só o `finapp_sync` executa: a sessão web não enumera.
create function finapp_sync_user_ids() returns setof uuid
  language sql
  stable
  security definer
  set search_path = pg_catalog, public, pg_temp
as $$
  select u.id from public.users u order by u.id
$$;
revoke all on function finapp_sync_user_ids() from public;
grant execute on function finapp_sync_user_ids() to finapp_sync;

-- Supabase: privilégios padrão podem dar EXECUTE a `anon`/`authenticated`; tira explicitamente.
do $$
declare
  papel text;
begin
  foreach papel in array array['anon', 'authenticated', 'finapp_app'] loop
    if exists (select from pg_roles where rolname = papel) then
      execute format('revoke all on function finapp_sync_user_ids() from %I', papel);
    end if;
  end loop;
end
$$;
