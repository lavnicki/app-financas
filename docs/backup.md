# Backup e restauração (RK3)

O job `finapp backup` roda `pg_dump --format=custom --schema=public --no-owner --no-privileges`
e grava `gs://<bucket>/AAAA-MM-DD.dump`. Como o dump cobre só o schema `public` e não leva
privilégios, a extensão `citext` e os grants **não** estão no arquivo.

## Restaurar

O dump só traz dados (sem donos, grants nem papéis) e a `schema_migrations` restaurada faria o
`finapp migrate` pular tudo. Por isso o schema nasce pelas migrações e o dump entra só com os dados.
Use um banco novo e vazio, e um papel administrativo com BYPASSRLS (o `postgres` do Supabase), porque
o RLS é forçado também para o dono das tabelas.

1. Crie o banco de destino vazio.
2. Rode `finapp migrate` com `FINAPP_DB_URL` apontando para o banco como administrador e com
   `FINAPP_APP_DB_PASSWORD` definida. Isso cria a `citext`, os papéis (`finapp_app`, `finapp_migrator`),
   o schema, o RLS e os grants.
3. Restaure só os dados, sem a tabela de controle das migrações. O `pg_restore` não tem
   `--exclude-table`, então filtre a lista do dump:
   `pg_restore --list <arquivo>.dump | grep -v schema_migrations > lista.txt` e
   `pg_restore --data-only --disable-triggers --no-owner --use-list lista.txt --dbname <banco> <arquivo>.dump`.
   No modo só-dados o `pg_restore` não ordena por chaves estrangeiras, por isso o
   `--disable-triggers`, que exige superusuário. O `postgres` do Supabase não é superusuário: lá,
   troque o `--disable-triggers` por `PGOPTIONS='-c session_replication_role=replica'` no mesmo
   comando (o Supabase permite esse parâmetro ao `postgres`; ele também desliga a checagem das
   chaves estrangeiras durante a carga). **Validar no bootstrap (A-T25)** com um dump de teste num
   projeto descartável; se o Supabase recusar, restaure num Postgres local da mesma versão e
   carregue as tabelas na ordem `users`, `connections`, demais.
   Um cliente mais novo que o servidor pode sair com código 1 por causa de `SET`s que o
   servidor não conhece (por exemplo `transaction_timeout`); qualquer outro erro é falha real.
4. Recrie o papel `finapp_backup` como está no `infra/README.md` (create role, grants de leitura e
   default privileges), já que papéis não vão no dump.
5. Confira as contagens de `users` e `connections` antes de apontar o app para o banco.

## Versão do pg_dump

A imagem instala `postgresql-client-17` do repositório PGDG (`ARG PG_MAJOR` no `Dockerfile`).
O job `container` do CI falha se o major do `pg_dump` for menor que 17: um cliente mais antigo
que o servidor se recusa a gerar o dump.

Se o Supabase mudar de major: ajuste `PG_MAJOR` no `Dockerfile` e o `17` do passo
"A imagem tem o pg_dump" em `.github/workflows/ci.yml`, e rode o teste de restauração
(`FINAPP_REQUIRE_DB=1 pytest tests/db/test_backup_restore.py -q`).
