"""A-T30: migração 0006 (`p_admin_insert`) e `finapp.db.admin` no banco descartável."""

from __future__ import annotations

import uuid

import psycopg
import pytest

from finapp import users
from finapp.db import admin


def _como(conn: psycopg.Connection, papel: str) -> None:
    conn.execute(f"set local role {papel}")


def test_policy_p_admin_insert_so_para_o_migrator(conn: psycopg.Connection) -> None:
    rows = conn.execute(
        "select policyname, cmd, roles::text[], with_check from pg_policies"
        " where schemaname = 'public' and tablename = 'users' order by policyname"
    ).fetchall()
    assert ("p_admin_insert", "INSERT", ["finapp_migrator"], "true") in rows
    # Sem UPDATE nem DELETE para o migrator: só o INSERT novo e o SELECT da 0001.
    assert {(r[0], r[1]) for r in rows if r[2] == ["finapp_migrator"]} == {
        ("p_admin_insert", "INSERT"),
        ("p_login_lookup", "SELECT"),
    }


def test_migrator_convida_e_lista(conn: psycopg.Connection) -> None:
    _como(conn, "finapp_migrator")
    u = admin.invite_user(conn, "dono@example.com", "Dono", "owner")
    assert (u.email, u.display_name, u.role, u.consent_at) == (
        "dono@example.com",
        "Dono",
        "owner",
        None,
    )
    assert u in admin.list_users(conn)


def test_convite_idempotente_e_sem_duplicar_por_caixa(conn: psycopg.Connection) -> None:
    _como(conn, "finapp_migrator")
    primeiro = admin.invite_user(conn, "pessoa@example.com", None, "member")
    de_novo = admin.invite_user(conn, "Pessoa@EXAMPLE.com", "Outro", "owner")
    assert de_novo == primeiro
    assert [u.id for u in admin.list_users(conn)].count(primeiro.id) == 1


def test_migrator_nao_altera_nem_apaga(conn: psycopg.Connection) -> None:
    _como(conn, "finapp_migrator")
    u = admin.invite_user(conn, "fixo@example.com", None, "member")
    assert conn.execute("update users set role = 'owner' where id = %s", [u.id]).rowcount == 0
    assert conn.execute("delete from users where id = %s", [u.id]).rowcount == 0


@pytest.mark.parametrize("papel", ["finapp_app", "finapp_sync"])
def test_app_e_sync_sem_user_id_nao_inserem(conn: psycopg.Connection, papel: str) -> None:
    _como(conn, papel)
    with pytest.raises(psycopg.errors.InsufficientPrivilege):
        admin.invite_user(conn, f"{papel}@example.com", None, "owner")


@pytest.mark.parametrize("papel", ["finapp_app", "finapp_sync"])
def test_app_e_sync_sem_user_id_nao_listam(conn: psycopg.Connection, papel: str) -> None:
    conn.execute("insert into users (email) values ('existe@example.com')")
    _como(conn, papel)
    assert admin.list_users(conn) == []


def test_admin_session_como_migrator(db_url: str, migrated: list[str]) -> None:
    """Pelo `finapp.users`, com commit: o convite fica gravado e a 2ª vez devolve o mesmo."""
    email = f"cli-{uuid.uuid4().hex[:8]}@example.com"
    criado = users.invite(db_url, email.upper(), "  ", owner=True)
    assert (criado.email, criado.display_name, criado.role) == (email, None, "owner")
    assert users.invite(db_url, email) == criado
    assert criado in users.list_all(db_url)
    with admin.admin_session(db_url) as c:
        assert c.execute("select current_user").fetchone() == ("finapp_migrator",)
        assert c.execute("select current_setting('app.user_id')").fetchone() == ("",)


@pytest.mark.parametrize("papel", ["finapp_app", "finapp_sync"])
def test_app_e_sync_nao_assumem_o_migrator(conn: psycopg.Connection, papel: str) -> None:
    """O `set local role finapp_migrator` do `admin_session` falha com a URL do app ou do sync."""
    row = conn.execute("select pg_has_role(%s, 'finapp_migrator', 'member')", [papel]).fetchone()
    assert row == (False,)
