-- 0000: papéis do Postgres e extensões (ADR-02, design "Modelo de dados" → Papéis).
--
-- Roda com um papel administrador (no compose, o superusuário `finapp`; no Supabase, `postgres`).
-- Parâmetro `:'app_password'`: senha de login do `finapp_app`. `finapp migrate` lê de
-- FINAPP_APP_DB_PASSWORD; no ambiente `test` pode faltar, e então o papel fica sem senha (NULL).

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
