-- 0003: papel do sync, chaves para os upserts e a lista de usuários da rodada (ADR-02, ADR-04).
--
-- Papel: administrador no bootstrap (A-T25), como a 0000; o resto como `finapp_migrator`.

-- ---------------------------------------------------------------- papel do sync (administrador)

do $$
begin
  if not exists (select from pg_roles where rolname = 'finapp_sync') then
    -- Sem senha: o dono define na A-T25, como a do migrator.
    create role finapp_sync login nobypassrls;
  elsif exists (select from pg_roles where rolname = 'finapp_sync'
                and (not rolcanlogin or rolbypassrls or rolsuper)) then
    -- Papel que já existia com atributos incompatíveis: o sync escaparia do RLS (R19, NF17).
    raise exception 'finapp_sync já existe sem LOGIN ou com BYPASSRLS/SUPERUSER';
  end if;
  -- Herda o DML do app. No PG16, repetir o grant exigiria ADMIN sobre `finapp_app`, que o
  -- administrador do bootstrap pode não ter: só concede se a herança ainda não existir. No
  -- PG16+, `with inherit true` vale mesmo com o papel NOINHERIT ou a associação sem herança.
  if not pg_has_role('finapp_sync', 'finapp_app', 'usage') then
    if current_setting('server_version_num')::int >= 160000 then
      execute 'grant finapp_app to finapp_sync with inherit true';
    else
      grant finapp_app to finapp_sync;
    end if;
    if not pg_has_role('finapp_sync', 'finapp_app', 'usage') then
      raise exception 'finapp_sync não herda os privilégios de finapp_app';
    end if;
  end if;
end
$$;

set local role finapp_migrator;

-- ---------------------------------------------------------------- chaves e colunas

-- `error_since`: início do episódio de erro atual; igual entre falhas seguidas, zera no sucesso.
alter table connections add column error_since timestamptz,
  add constraint connections_user_item_key unique (user_id, provider_item_id);

-- `missing_since`: deixou de vir na listagem completa da conexão; linha e histórico ficam.
alter table accounts add column missing_since timestamptz;
alter table loans add column missing_since timestamptz;

-- `nulls not distinct`: também não duplica as linhas globais (user_id nulo).
alter table provider_category_map
  add constraint provider_category_map_key unique nulls not distinct (user_id, provider_category);

-- `installment`: categoria herdada de outra parcela da compra (protegida, fora do M1).
alter table transactions drop constraint transactions_category_source_check,
  add constraint transactions_category_source_check check (
    category_source in ('map', 'rule', 'user', 'default', 'installment'));

-- ---------------------------------------------------------------- lista de usuários do sync

-- A rodada lista os usuários antes de `app.user_id`; dona `finapp_migrator` (lê `users` pela
-- `p_login_lookup` da 0001). Só o `finapp_sync` executa: a sessão web não enumera.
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

-- Privilégios padrão podem dar EXECUTE a outros papéis (no Supabase, `anon` e `authenticated`):
-- tira de todos os da ACL, menos da dona e do sync.
do $$
declare
  papel text;
begin
  for papel in
    select distinct pg_get_userbyid(a.grantee)
    from pg_proc p, aclexplode(p.proacl) a
    where p.oid = 'public.finapp_sync_user_ids()'::regprocedure
      and a.grantee not in (0, p.proowner, 'finapp_sync'::regrole)
  loop
    execute format('revoke all on function public.finapp_sync_user_ids() from %I', papel);
  end loop;
end
$$;
