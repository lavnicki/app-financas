"""A-T3b: repositórios de usuários, conexões e camada bruta, com o RLS ligado."""

from __future__ import annotations

import uuid
from collections.abc import Callable
from datetime import UTC, datetime, timedelta

import psycopg
import pytest

from finapp.db.repos import connections, raw, users

A = uuid.UUID("00000000-0000-4000-8000-0000000000a1")
B = uuid.UUID("00000000-0000-4000-8000-0000000000b1")
T0 = datetime(2026, 12, 1, 23, 50, tzinfo=UTC)

AsApp = Callable[[uuid.UUID | None], None]


@pytest.fixture(autouse=True)
def dois_usuarios(conn: psycopg.Connection) -> None:
    conn.execute(
        "insert into users (id, email) values (%s, 'a@example.com'), (%s, 'b@example.com')", (A, B)
    )


def test_login_por_email_sem_sessao_de_usuario(conn: psycopg.Connection, as_app: AsApp) -> None:
    as_app(None)
    assert users.id_by_email(conn, "A@Example.com") == A
    assert users.id_by_email(conn, "ninguem@example.com") is None


def test_usuario_da_sessao(conn: psycopg.Connection, as_app: AsApp) -> None:
    as_app(None)
    assert users.get_current(conn) is None
    as_app(B)
    atual = users.get_current(conn)
    assert atual is not None
    assert (atual.id, atual.email) == (B, "b@example.com")


def test_lista_do_sync_so_para_o_finapp_sync(conn: psycopg.Connection) -> None:
    conn.execute("savepoint s")
    conn.execute("set local role finapp_sync")
    assert set(users.sync_user_ids(conn)) >= {A, B}
    conn.execute("rollback to savepoint s")
    conn.execute("set local role finapp_app")
    with pytest.raises(psycopg.errors.InsufficientPrivilege):
        users.sync_user_ids(conn)


def test_upsert_da_conexao_nao_duplica(conn: psycopg.Connection, as_app: AsApp) -> None:
    as_app(A)
    c1 = connections.upsert_connection(conn, "item-1", "Banco X", "UPDATED", T0)
    c2 = connections.upsert_connection(conn, "item-1", "Banco Y", "OUTDATED", None)
    assert c2.id == c1.id
    assert (c2.user_id, c2.institution, c2.status) == (A, "Banco Y", "OUTDATED")
    assert [c.id for c in connections.list_connections(conn)] == [c1.id]
    # Outro usuário pode ter o mesmo item: a chave é (usuário, item).
    as_app(B)
    outra = connections.upsert_connection(conn, "item-1", "Banco X", "UPDATED", None)
    assert outra.id != c1.id
    assert outra.user_id == B


def test_conexao_de_outro_usuario_fica_invisivel(conn: psycopg.Connection, as_app: AsApp) -> None:
    as_app(A)
    da_a = connections.upsert_connection(conn, "item-a", None, "UPDATED", None)
    as_app(B)
    assert connections.get_connection(conn, da_a.id) is None
    assert connections.list_connections(conn) == []
    assert not connections.mark_success(conn, da_a.id, T0)
    assert not connections.mark_error(conn, da_a.id, "erro", T0)
    assert not connections.set_error_notified(conn, da_a.id, T0)
    as_app(A)
    intacta = connections.get_connection(conn, da_a.id)
    assert intacta is not None
    assert intacta.last_success_at is intacta.last_error is intacta.error_notified_at is None


def test_episodio_de_erro(conn: psycopg.Connection, as_app: AsApp) -> None:
    as_app(A)
    c = connections.upsert_connection(conn, "item-e", None, "LOGIN_ERROR", None)
    # Falhas seguidas, atravessando a meia-noite: o episódio é o mesmo.
    assert connections.mark_error(conn, c.id, "falha de login", T0)
    assert connections.mark_error(conn, c.id, "falha de login", T0 + timedelta(hours=1))
    lida = connections.get_connection(conn, c.id)
    assert lida is not None
    assert (lida.last_error, lida.error_since) == ("falha de login", T0)
    # Sucesso encerra; a falha seguinte abre outro episódio, mesmo no mesmo dia.
    assert connections.mark_success(conn, c.id, T0 + timedelta(hours=2))
    lida = connections.get_connection(conn, c.id)
    assert lida is not None
    assert (lida.last_error, lida.error_since) == (None, None)
    assert lida.last_success_at == T0 + timedelta(hours=2)
    connections.mark_error(conn, c.id, "outra", T0 + timedelta(hours=3))
    connections.set_error_notified(conn, c.id, T0 + timedelta(hours=3))
    lida = connections.get_connection(conn, c.id)
    assert lida is not None
    assert lida.error_since == T0 + timedelta(hours=3)
    assert lida.error_notified_at == T0 + timedelta(hours=3)


def test_upsert_da_camada_bruta(conn: psycopg.Connection, as_app: AsApp) -> None:
    as_app(A)
    c = connections.upsert_connection(conn, "item-r", None, "UPDATED", None)
    raw.upsert_raw(conn, c.id, "transaction", "tx-1", {"amount": "-10.00"})
    raw.upsert_raw(conn, c.id, "transaction", "tx-1", {"amount": "-12.00"})
    rows = conn.execute("select user_id, payload from raw_records").fetchall()
    assert rows == [(A, {"amount": "-12.00"})]
    as_app(B)
    assert conn.execute("select count(*) from raw_records").fetchone() == (0,)
    # B não grava na conexão de A (a FK composta exige o mesmo usuário).
    with pytest.raises(psycopg.errors.ForeignKeyViolation):
        raw.upsert_raw(conn, c.id, "transaction", "tx-2", {})
