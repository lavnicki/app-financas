# Backup e restauração (RK3)

O job `finapp backup` roda `pg_dump --format=custom --schema=public --no-owner --no-privileges`
e grava `gs://<bucket>/AAAA-MM-DD.dump`. Como o dump cobre só o schema `public` e não leva
privilégios, a extensão `citext` e os grants **não** estão no arquivo.

## Restaurar

1. Crie o banco de destino vazio e a extensão: `create extension if not exists citext;`.
2. Restaure sem donos: `pg_restore --no-owner --dbname <banco> <arquivo>.dump`.
   Um `pg_restore` mais novo que o servidor pode sair com código 1 por causa de `SET`s que o
   servidor não conhece (por exemplo `transaction_timeout`); qualquer outro erro é falha real.
3. Recrie os papéis e reaplique os grants pelas migrações (`finapp migrate`, em
   `src/finapp/db/migrations/`), que também devolvem as permissões de `finapp_app`,
   `finapp_migrator` e `finapp_backup`.
4. Confira as contagens de `users` e `connections` antes de apontar o app para o banco.

## Versão do pg_dump

A imagem instala `postgresql-client-17` do repositório PGDG (`ARG PG_MAJOR` no `Dockerfile`).
O job `container` do CI falha se o major do `pg_dump` for menor que 17: um cliente mais antigo
que o servidor se recusa a gerar o dump.

Se o Supabase mudar de major: ajuste `PG_MAJOR` no `Dockerfile` e o `17` do passo
"A imagem tem o pg_dump" em `.github/workflows/ci.yml`, e rode o teste de restauração
(`FINAPP_REQUIRE_DB=1 pytest tests/db/test_backup_restore.py -q`).
