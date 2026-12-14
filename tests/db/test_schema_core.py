"""A-T2c: migração 0001 (users, connections, accounts, raw_records) com RLS."""

from __future__ import annotations

import os
import uuid
from collections.abc import Callable

import psycopg
import pytest
from psycopg import sql
from psycopg.conninfo import conninfo_to_dict, make_conninfo

from finapp.db.migrate import MIGRATIONS_DIR, apply

AsApp = Callable[[uuid.UUID | None], None]
TABELAS = ["users", "connections", "accounts", "raw_records"]
COM_USER_ID = ["connections", "accounts", "raw_records"]


def _usuario(conn: psycopg.Connection, email: str) -> uuid.UUID:
    row = conn.execute(
        "insert into users (email, role) values (%s, 'owner') returning id", [email]
    ).fetchone()
    assert row is not None
    return uuid.UUID(str(row[0]))


def _conexao(conn: psycopg.Connection, dono: uuid.UUID) -> uuid.UUID:
    row = conn.execute(
        "insert into connections (user_id, provider_item_id, status)"
        " values (%s, 'item-ficticio', 'ok') returning id",
        [dono],
    ).fetchone()
    assert row is not None
    return uuid.UUID(str(row[0]))


def test_tabelas_criadas_e_donas_do_migrator(conn: psycopg.Connection) -> None:
    rows = conn.execute(
        "select tablename, tableowner from pg_tables where schemaname = 'public'"
        " and tablename = any(%s)",
        [TABELAS],
    ).fetchall()
    assert sorted(r[0] for r in rows) == sorted(TABELAS)
    assert {r[1] for r in rows} == {"finapp_migrator"}


@pytest.mark.parametrize("tabela", TABELAS)
def test_rls_habilitado_e_forcado(conn: psycopg.Connection, tabela: str) -> None:
    row = conn.execute(
        "select relrowsecurity, relforcerowsecurity from pg_class where oid = %s::regclass",
        [f"public.{tabela}"],
    ).fetchone()
    assert row == (True, True)


@pytest.mark.parametrize("tabela", COM_USER_ID)
def test_policy_p_owner(conn: psycopg.Connection, tabela: str) -> None:
    row = conn.execute(
        "select cmd, qual, with_check from pg_policies"
        " where schemaname = 'public' and tablename = %s and policyname = 'p_owner'",
        [tabela],
    ).fetchone()
    assert row is not None
    assert row[0] == "ALL"
    assert "current_setting('app.user_id'" in row[1]
    assert "current_setting('app.user_id'" in row[2]


def test_isolamento_entre_usuarios(conn: psycopg.Connection, as_app: AsApp) -> None:
    a = _usuario(conn, "a@exemplo.test")
    b = _usuario(conn, "b@exemplo.test")
    _conexao(conn, a)
    _conexao(conn, b)
    as_app(a)
    assert conn.execute("select count(*) from connections").fetchone() == (1,)
    assert conn.execute("select id from users").fetchall() == [(a,)]
    with pytest.raises(psycopg.errors.InsufficientPrivilege):
        _conexao(conn, b)


def test_sem_app_user_id_nao_ve_nada(conn: psycopg.Connection, as_app: AsApp) -> None:
    _conexao(conn, _usuario(conn, "c@exemplo.test"))
    as_app(None)
    assert conn.execute("select count(*) from connections").fetchone() == (0,)
    assert conn.execute("select count(*) from users").fetchone() == (0,)


def test_conta_nao_aponta_para_conexao_de_outro_usuario(conn: psycopg.Connection) -> None:
    a = _usuario(conn, "d@exemplo.test")
    da_b = _conexao(conn, _usuario(conn, "e@exemplo.test"))
    with pytest.raises(psycopg.errors.ForeignKeyViolation):
        conn.execute(
            "insert into accounts (user_id, connection_id, provider_account_id, kind)"
            " values (%s, %s, 'acc-1', 'checking')",
            [a, da_b],
        )


def test_conta_unica_por_conexao_e_id_do_provedor(conn: psycopg.Connection) -> None:
    a = _usuario(conn, "f@exemplo.test")
    cx = _conexao(conn, a)
    insere = (
        "insert into accounts (user_id, connection_id, provider_account_id, kind)"
        " values (%s, %s, 'acc', 'checking')"
    )
    conn.execute(insere, [a, cx])
    with pytest.raises(psycopg.errors.UniqueViolation):
        conn.execute(insere, [a, cx])


def test_raw_record_unico_por_conexao_entidade_e_id(conn: psycopg.Connection) -> None:
    a = _usuario(conn, "g@exemplo.test")
    cx = _conexao(conn, a)
    insere = (
        "insert into raw_records (user_id, connection_id, entity, provider_id, payload)"
        " values (%s, %s, 'transaction', 'tx-1', '{}')"
    )
    conn.execute(insere, [a, cx])
    with pytest.raises(psycopg.errors.UniqueViolation):
        conn.execute(insere, [a, cx])


def test_apagar_usuario_apaga_os_dados_dele(conn: psycopg.Connection) -> None:
    a = _usuario(conn, "h@exemplo.test")
    _conexao(conn, a)
    conn.execute("delete from users where id = %s", [a])
    assert conn.execute("select count(*) from connections where user_id = %s", [a]).fetchone() == (
        0,
    )


def test_finapp_user_by_email_antes_de_app_user_id(conn: psycopg.Connection, as_app: AsApp) -> None:
    a = _usuario(conn, "Gabi@Exemplo.test")
    as_app(None)
    assert conn.execute("select finapp_user_by_email('gabi@exemplo.TEST')").fetchone() == (a,)
    assert conn.execute("select finapp_user_by_email('x@exemplo.test')").fetchone() == (None,)


def test_finapp_user_by_email_nao_e_publica(conn: psycopg.Connection) -> None:
    rows = conn.execute(
        "select grantee from information_schema.routine_privileges"
        " where routine_name = 'finapp_user_by_email' and privilege_type = 'EXECUTE'"
    ).fetchall()
    assert {r[0] for r in rows} == {"finapp_app", "finapp_migrator"}


def test_transacao_seguinte_sem_app_user_id_ve_zero_linhas(
    conn: psycopg.Connection, as_app: AsApp
) -> None:
    """Depois de um `SET LOCAL`, a conexão devolve '' em `app.user_id`: a policy não quebra."""
    as_app(uuid.uuid4())
    conn.execute("select count(*) from connections")
    conn.commit()
    # Dados de verdade na 2ª transação: o zero abaixo prova o isolamento (rollback no fim).
    _conexao(conn, _usuario(conn, "segunda@exemplo.test"))
    as_app(None)
    assert conn.execute("select current_setting('app.user_id', true)").fetchone() == ("",)
    assert conn.execute("select count(*) from connections").fetchone() == (0,)
    assert conn.execute("select count(*) from users").fetchone() == (0,)


@pytest.mark.usefixtures("db_url")  # pula sem Postgres, como os outros testes de banco
def test_busca_por_email_com_citext_no_schema_extensions() -> None:
    """No Supabase o citext fica em `extensions`; a busca ignora a caixa mesmo assim."""
    admin = os.environ.get("FINAPP_DB_URL", "postgresql://finapp:finapp@localhost:5433/finapp")
    banco = f"finapp_ext_{uuid.uuid4().hex[:8]}"
    with psycopg.connect(admin, autocommit=True) as su:
        su.execute(sql.SQL("create database {}").format(sql.Identifier(banco)))
        try:
            url = make_conninfo(**(conninfo_to_dict(admin) | {"dbname": banco}))
            with psycopg.connect(url, autocommit=True) as c:
                c.execute("create schema extensions; create extension citext schema extensions")
                c.execute(
                    sql.SQL("alter database {} set search_path = public, extensions").format(
                        sql.Identifier(banco)
                    )
                )
            with psycopg.connect(url, autocommit=True) as c:
                apply(c, MIGRATIONS_DIR, {"app_password": None})
                ana = _usuario(c, "Ana@Exemplo.test")
                c.execute("set role finapp_app")
                busca = c.execute("select finapp_user_by_email('ana@exemplo.TEST')").fetchone()
            assert busca == (ana,)
        finally:
            su.execute(
                sql.SQL("drop database if exists {} with (force)").format(sql.Identifier(banco))
            )
