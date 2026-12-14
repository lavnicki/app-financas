-- 0000: papéis e extensões (ADR-02; design "Modelo de dados" → Papéis).
-- Roda uma vez no bootstrap (A-T25), com o papel administrador (no Supabase, `postgres`, que
-- não é superusuário). A senha do `finapp_app` entra como parâmetro em um único ponto, abaixo.

create extension if not exists citext;

do $$
begin
  if not exists (select from pg_roles where rolname = 'finapp_migrator') then
    create role finapp_migrator login;
  end if;
  if not exists (select from pg_roles where rolname = 'finapp_app') then
    create role finapp_app login nobypassrls;
  end if;
end
$$;
-- Instalação antiga: o migrator precisa de LOGIN para o job `finapp-migrate` conectar.
alter role finapp_migrator login;

-- Senha do `finapp_app`. NULL (ambiente `test`) não altera a senha que o papel já tem.
select set_config('finapp.app_password', coalesce(:'app_password', ''), true);
do $$
declare
  senha text := current_setting('finapp.app_password', true);
begin
  if senha <> '' then
    execute format('alter role finapp_app password %L', senha);
  end if;
end
$$;
select set_config('finapp.app_password', '', true);

-- O migrator é o dono do schema do app: precisa criar objetos em `public`.
grant usage, create on schema public to finapp_migrator;

-- No Supabase o citext fica no schema `extensions`: os papéis precisam enxergar o tipo.
do $$
declare
  esquema text;
begin
  select n.nspname into esquema
    from pg_extension e join pg_namespace n on n.oid = e.extnamespace
   where e.extname = 'citext';
  if esquema <> 'public' then
    execute format('grant usage on schema %I to finapp_migrator, finapp_app', esquema);
  end if;
end
$$;

-- Quem roda o bootstrap precisa assumir o migrator (`set local role` nas migrações seguintes e
-- a troca de dono abaixo). No Postgres 16+, o criador não superusuário ganha só ADMIN.
do $$
begin
  if current_user <> 'finapp_migrator'
     and not (select rolsuper from pg_roles where rolname = current_user) then
    if current_setting('server_version_num')::int >= 160000 then
      execute format('grant finapp_migrator to %I with inherit true, set true', current_user);
    else
      execute format('grant finapp_migrator to %I', current_user);
    end if;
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
