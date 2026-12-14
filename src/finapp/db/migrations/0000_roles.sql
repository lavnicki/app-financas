-- 0000: papéis e extensões (ADR-02). Roda com papel administrador (bootstrap, A-T25).
-- `:'app_password'` = senha do `finapp_app` (FINAPP_APP_DB_PASSWORD; em `test`, NULL).

create extension if not exists citext;

do $$
begin
  if not exists (select from pg_roles where rolname = 'finapp_migrator') then
    create role finapp_migrator nologin;
  end if;
  if not exists (select from pg_roles where rolname = 'finapp_app') then
    create role finapp_app login nobypassrls;
  end if;
end
$$;

-- Só a senha é ajustada aqui. Mexer em SUPERUSER/BYPASSRLS exige superusuário, que o Supabase
-- não dá; os atributos vêm do `create role` acima e o teste confere `rolbypassrls = false`.
alter role finapp_app password :'app_password';

-- O migrator é o dono do schema do app: precisa criar objetos em `public`.
grant usage, create on schema public to finapp_migrator;

-- Quem roda as migrações precisa poder assumir o papel do dono (`set local role` na 0001).
-- Se quem roda já é o próprio migrator, não há o que conceder.
do $$
begin
  if current_user <> 'finapp_migrator'
     and not pg_has_role(current_user, 'finapp_migrator', 'member') then
    execute format('grant finapp_migrator to %I', current_user);
  end if;
end
$$;

-- Depois do bootstrap, o job conecta como `finapp_migrator` e precisa ler/registrar versões.
alter table schema_migrations owner to finapp_migrator;

-- Supabase: `anon` e `authenticated` ficam sem nenhum grant (a Data API fica desligada).
do $$
declare
  papel text;
begin
  foreach papel in array array['anon', 'authenticated'] loop
    if exists (select from pg_roles where rolname = papel) then
      execute format('revoke all on all tables in schema public from %I', papel);
      execute format('revoke all on all sequences in schema public from %I', papel);
      execute format('revoke all on all functions in schema public from %I', papel);
      execute format('revoke all on schema public from %I', papel);
    end if;
  end loop;
end
$$;
