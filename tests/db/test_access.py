"""A-T3b: migração 0003 (papel `finapp_sync`, chaves e `finapp_sync_user_ids`).

Os papéis são da instância: os testes que os alteram rodam na transação desfeita do teste."""

from __future__ import annotations

import psycopg
import pytest
from psycopg import sql

from finapp.db.migrate import MIGRATIONS_DIR


def _trecho(inicio: str, fim: str | None = None) -> str:
    texto = (MIGRATIONS_DIR / "0003_e1_access.sql").read_text(encoding="utf-8")
    return texto[texto.index(inicio) : texto.index(fim) if fim else None]


PAPEL = _trecho("do $$", "set local role finapp_migrator;")  # roda como administrador


def _sim(conn: psycopg.Connection, consulta: str, *args: str) -> bool:
    row = conn.execute(consulta, args).fetchone()
    return bool(row and row[0])


def _herda(conn: psycopg.Connection) -> bool:
    return _sim(conn, "select pg_has_role('finapp_sync', 'finapp_app', 'usage')")


def _executa(conn: psycopg.Connection, papel: str) -> bool:
    return _sim(
        conn, "select has_function_privilege(%s, 'finapp_sync_user_ids()', 'execute')", papel
    )


def test_papel_do_sync(conn: psycopg.Connection) -> None:
    row = conn.execute(
        "select rolcanlogin, rolbypassrls, rolsuper, rolcreaterole"
        " from pg_roles where rolname = 'finapp_sync'"
    ).fetchone()
    assert row == (True, False, False, False)
    assert _herda(conn)


@pytest.mark.parametrize("atributo", ["bypassrls", "superuser", "nologin"])
def test_papel_existente_incompativel_aborta(conn: psycopg.Connection, atributo: str) -> None:
    conn.execute(sql.SQL("alter role finapp_sync {}").format(sql.SQL(atributo)))
    with pytest.raises(psycopg.errors.RaiseException, match="finapp_sync"):
        conn.execute(PAPEL)


def test_reaplicar_da_heranca_ao_papel_noinherit(conn: psycopg.Connection) -> None:
    if conn.info.server_version < 160000:
        pytest.skip("herança por associação é do Postgres 16+")
    conn.execute("revoke finapp_app from finapp_sync; alter role finapp_sync noinherit")
    assert not _herda(conn)
    conn.execute(PAPEL)
    conn.execute(PAPEL)  # reaplicar com o papel válido não falha
    assert _herda(conn)


def test_funcao_da_lista_de_usuarios(conn: psycopg.Connection) -> None:
    row = conn.execute(
        "select pg_get_userbyid(p.proowner), p.prosecdef, p.proconfig, p.proretset,"
        " format_type(p.prorettype, null), pronargs"
        " from pg_proc p where p.oid = 'finapp_sync_user_ids()'::regprocedure"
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
    publico = "select count(*) from pg_proc p, aclexplode(p.proacl) a where a.grantee = 0"
    assert conn.execute(publico + " and p.proname = 'finapp_sync_user_ids'").fetchone() == (0,)
    assert _executa(conn, "finapp_sync")
    assert not _executa(conn, "finapp_app")


def test_revoga_execute_de_qualquer_outro_papel(conn: psycopg.Connection) -> None:
    """Privilégio padrão do migrator dá EXECUTE a outros papéis (no Supabase, `anon` e
    `authenticated`): depois da 0003, só a dona e o sync executam."""
    papeis = ["anon", "authenticated", "finapp_t_extra"]
    for papel in papeis:
        if not _sim(conn, "select exists (select from pg_roles where rolname = %s)", papel):
            conn.execute(sql.SQL("create role {}").format(sql.Identifier(papel)))
    conn.execute(
        sql.SQL(
            "alter default privileges for role finapp_migrator grant execute on functions to {}"
        ).format(sql.SQL(", ").join(map(sql.Identifier, papeis)))
    )
    conn.execute("drop function finapp_sync_user_ids(); set local role finapp_migrator")
    conn.execute(_trecho("create function finapp_sync_user_ids"))
    assert [p for p in papeis if _executa(conn, p)] == []
    assert _executa(conn, "finapp_sync")


def test_chaves_novas(conn: psycopg.Connection) -> None:
    chaves = ["connections_user_item_key", "provider_category_map_key"]
    sql_ = "select count(*) from pg_constraint where conname = any(%s)"
    assert conn.execute(sql_, (chaves,)).fetchone() == (2,)
    colunas = "select count(*) from information_schema.columns where column_name = 'missing_since'"
    assert conn.execute(colunas + " and table_name in ('accounts', 'loans')").fetchone() == (2,)
    tipo = "select data_type from information_schema.columns where column_name = 'error_since'"
    assert conn.execute(tipo + " and table_name = 'connections'").fetchone() == (
        "timestamp with time zone",
    )
    # `category_source` aceita `installment` e recusa origem desconhecida (só o CHECK: as FKs
    # ficam desligadas pelo `session_replication_role`, na transação desfeita do teste).
    conn.execute("set local session_replication_role = replica")
    tx = (
        "insert into transactions (user_id, account_id, provider_tx_id, date, amount, status,"
        " category_source) values (gen_random_uuid(), gen_random_uuid(), %s, '2026-12-01', 1,"
        " 'posted', %s)"
    )
    conn.execute(tx, ("t1", "installment"))
    with pytest.raises(psycopg.errors.CheckViolation), conn.transaction():
        conn.execute(tx, ("t2", "outra"))
    # `nulls not distinct`: nem as linhas globais (user_id nulo) duplicam.
    conn.execute("insert into provider_category_map values ('x', 'X', null)")
    with pytest.raises(psycopg.errors.UniqueViolation):
        conn.execute("insert into provider_category_map values ('x', 'Y', null)")


# Reaplicar a 0003 inteira como administrador não superusuário: coberto pelo
# bootstrap de `test_roles.py`, que aplica todas as migrações (0003 inclusive) num banco novo.
