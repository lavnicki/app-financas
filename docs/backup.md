# Backup and restore (RK3)

The `finapp backup` job runs `pg_dump --format=custom --schema=public --no-owner --no-privileges`
and writes `gs://<bucket>/YYYY-MM-DD.dump`. Since the dump covers only the `public` schema and does not
carry privileges, the `citext` extension and the grants are **not** in the file.

## Restore

The dump only brings data (no owners, grants or roles), and a restored `schema_migrations` would make
`finapp migrate` skip everything. So the schema is created by the migrations and the dump only brings the
data. Use a new, empty database and an administrative role with BYPASSRLS (Supabase's `postgres`), because
RLS is forced for the table owner too.

1. Create the empty target database.
2. Run `finapp migrate` with `FINAPP_DB_URL` pointing to the database as administrator and with
   `FINAPP_APP_DB_PASSWORD` set. This creates `citext`, the roles (`finapp_app`, `finapp_migrator`),
   the schema, the RLS and the grants.
3. Restore only the data, without the migration control table. `pg_restore` has no
   `--exclude-table`, so filter the dump's list:
   `pg_restore --list <file>.dump | grep -v schema_migrations > list.txt` and
   `pg_restore --data-only --disable-triggers --no-owner --use-list list.txt --dbname <database> <file>.dump`.
   In data-only mode `pg_restore` does not order by foreign keys, hence
   `--disable-triggers`, which requires a superuser. Supabase's `postgres` is not a superuser: there,
   replace `--disable-triggers` with `PGOPTIONS='-c session_replication_role=replica'` in the same
   command (Supabase allows `postgres` to set that parameter; it also turns off foreign key checks
   during the load). **Validate in the bootstrap (A-T25)** with a test dump in a
   disposable project; if Supabase refuses, restore into a local Postgres of the same version and
   load the tables in the order `users`, `connections`, the rest.
   A client newer than the server may exit with code 1 because of `SET`s the server
   does not know (for example `transaction_timeout`); any other error is a real failure.
4. Recreate the `finapp_backup` role as in `infra/README.md` (create role, read grants and
   default privileges), since roles do not go in the dump.
5. Check the counts of `users` and `connections` before pointing the app to the database.

## pg_dump version

The image installs `postgresql-client-17` from the PGDG repository (`ARG PG_MAJOR` in the `Dockerfile`).
The `container` job in CI fails if the major version of `pg_dump` is below 17: a client older
than the server refuses to generate the dump.

If Supabase changes its major version: adjust `PG_MAJOR` in the `Dockerfile` and the `17` in the step
"A imagem tem o pg_dump" in `.github/workflows/ci.yml`, and run the restore test
(`FINAPP_REQUIRE_DB=1 pytest tests/db/test_backup_restore.py -q`).
