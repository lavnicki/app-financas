"""A-T3b: migração 0003 (papel `finapp_sync`, chaves e `finapp_sync_user_ids`)."""

from __future__ import annotations

import psycopg
import pytest


def test_papel_do_sync(conn: psycopg.Connection) -> None:
    row = conn.execute(
        "select rolcanlogin, rolbypassrls, rolsuper, rolcreaterole,"
        " pg_has_role('finapp_sync', 'finapp_app', 'usage')"
        " from pg_roles where rolname = 'finapp_sync'"
    ).fetchone()
    assert row == (True, False, False, False, True)


def test_funcao_da_lista_de_usuarios(conn: psycopg.Connection) -> None:
    row = conn.execute(
        "select pg_get_userbyid(p.proowner), p.prosecdef, p.proconfig, p.proretset,"
        " format_type(p.prorettype, null), pronargs"
        " from pg_proc p where p.oid = 'public.finapp_sync_user_ids()'::regprocedure"
    ).fetchone()
    assert row == (
        "finapp_migrator",
        True,
        ["search_path=pg_catalog, public, pg_temp"],
        True,
        "uuid",
        0,
    )


def test_so_o_sync_executa_a_funcao(conn: psycopg.Connection) -> None:
    # `execute` na ACL: só a dona e o sync; sem PUBLIC (grantee 0), `anon` nem `finapp_app`.
    concedidos = conn.execute(
        "select array_agg(distinct g order by g) from ("
        " select case when a.grantee = 0 then 'PUBLIC' else pg_get_userbyid(a.grantee) end g"
        " from pg_proc p, aclexplode(p.proacl) a"
        " where p.oid = 'public.finapp_sync_user_ids()'::regprocedure"
        " and a.privilege_type = 'EXECUTE') x"
    ).fetchone()
    assert concedidos == (["finapp_migrator", "finapp_sync"],)
    assert conn.execute(
        "select has_function_privilege('finapp_app', 'public.finapp_sync_user_ids()', 'execute')"
    ).fetchone() == (False,)


def test_chaves_novas(conn: psycopg.Connection) -> None:
    chaves = ["connections_user_item_key", "provider_category_map_key"]
    sql_ = "select count(*) from pg_constraint where conname = any(%s)"
    assert conn.execute(sql_, (chaves,)).fetchone() == (2,)
    colunas = "select count(*) from information_schema.columns where column_name = 'missing_since'"
    assert conn.execute(colunas + " and table_name in ('accounts', 'loans')").fetchone() == (2,)
    # `nulls not distinct`: nem as linhas globais (user_id nulo) duplicam.
    conn.execute("insert into provider_category_map values ('x', 'X', null)")
    with pytest.raises(psycopg.errors.UniqueViolation):
        conn.execute("insert into provider_category_map values ('x', 'Y', null)")


# Reaplicar sobre papéis que já existem, como administrador não superusuário: coberto pelo
# bootstrap de `test_roles.py`, que aplica todas as migrações (0003 inclusive) num banco novo.
