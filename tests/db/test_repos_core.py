"""A-T3b: repositórios de usuários, conexões e camada bruta, com o RLS ligado."""

from __future__ import annotations

import uuid
from collections.abc import Callable
from datetime import UTC, datetime, timedelta

import psycopg
import pytest

from finapp.db import close_pool, init_pool, system_session
from finapp.db.repos import connections, raw, users

A = uuid.UUID("00000000-0000-4000-8000-0000000000a1")
B = uuid.UUID("00000000-0000-4000-8000-0000000000b1")
C = uuid.UUID("00000000-0000-4000-8000-0000000000c1")
D = uuid.UUID("00000000-0000-4000-8000-0000000000d1")
T0 = datetime(2026, 12, 1, 23, 50, tzinfo=UTC)

AsApp = Callable[[uuid.UUID | None], None]


@pytest.fixture(autouse=True)
def dois_usuarios(conn: psycopg.Connection) -> None:
    conn.execute(
        "insert into users (id, email) values (%s, 'a@example.com'), (%s, 'b@example.com')", (A, B)
    )


def test_login_por_email_e_usuario_da_sessao(conn: psycopg.Connection, as_app: AsApp) -> None:
    as_app(None)  # antes de existir `app.user_id`
    assert users.id_by_email(conn, "A@Example.com") == A
    assert users.id_by_email(conn, "ninguem@example.com") is None
    assert users.get_current(conn) is None
    as_app(B)
    atual = users.get_current(conn)
    assert (atual.id, atual.email) == (B, "b@example.com")  # type: ignore[union-attr]


def test_lista_do_sync_em_system_session(db_url: str) -> None:
    """Pool como o do modo local (URL administrativa + `SET LOCAL ROLE`): só o sync lista, e
    exatamente os usuários gravados no banco."""
    with psycopg.connect(db_url, autocommit=True) as su:
        su.execute(
            "insert into users (id, email) values (%s, 'c@example.com'), (%s, 'd@example.com')",
            (C, D),
        )
    try:
        init_pool(db_url, local_role="finapp_sync", min_size=1, max_size=1)
        with system_session() as s:
            assert users.sync_user_ids(s) == [C, D]
        init_pool(db_url, local_role="finapp_app", min_size=1, max_size=1)
        with pytest.raises(psycopg.errors.InsufficientPrivilege), system_session() as s:
            users.sync_user_ids(s)
    finally:
        close_pool()
        with psycopg.connect(db_url, autocommit=True) as su:
            su.execute("delete from users where id in (%s, %s)", (C, D))


def test_upsert_da_conexao_nao_duplica(conn: psycopg.Connection, as_app: AsApp) -> None:
    as_app(A)
    c1 = connections.upsert_connection(conn, "item-1", "Banco X", "UPDATED")
    assert connections.mark_success(conn, c1.id, T0, T0)
    # Recadastrar não adianta a data importada (senão a próxima rodada pularia o item).
    c2 = connections.upsert_connection(conn, "item-1", "Banco Y", "OUTDATED")
    assert (c2.id, c2.provider_updated_at) == (c1.id, T0)
    assert (c2.user_id, c2.institution, c2.status) == (A, "Banco Y", "OUTDATED")
    assert [c.id for c in connections.list_connections(conn)] == [c1.id]
    # Outro usuário pode ter o mesmo item: a chave é (usuário, item).
    as_app(B)
    outra = connections.upsert_connection(conn, "item-1", "Banco X", "UPDATED")
    assert outra.id != c1.id
    assert outra.user_id == B


def test_conexao_de_outro_usuario_fica_invisivel(conn: psycopg.Connection, as_app: AsApp) -> None:
    as_app(A)
    da_a = connections.upsert_connection(conn, "item-a", None, "UPDATED")
    as_app(B)
    assert connections.get_connection(conn, da_a.id) is None
    assert connections.list_connections(conn) == []
    assert not connections.mark_success(conn, da_a.id, T0, None)
    assert not connections.mark_error(conn, da_a.id, "erro", T0)
    assert not connections.set_error_notified(conn, da_a.id, T0)
    as_app(A)
    intacta = connections.get_connection(conn, da_a.id)
    assert intacta is not None
    assert intacta.last_success_at is None
    assert intacta.last_error is None
    assert intacta.error_notified_at is None


def _estado(conn: psycopg.Connection, id: uuid.UUID) -> tuple[object, ...]:
    c = connections.get_connection(conn, id)
    assert c is not None
    return (c.last_error, c.error_since, c.last_success_at, c.error_notified_at)


def test_episodio_de_erro(conn: psycopg.Connection, as_app: AsApp) -> None:
    as_app(A)
    c = connections.upsert_connection(conn, "item-e", None, "LOGIN_ERROR")
    t1, t2, t3 = (T0 + timedelta(hours=h) for h in (1, 2, 3))
    # Falhas seguidas, atravessando a meia-noite: o episódio é o mesmo.
    assert connections.mark_error(conn, c.id, "falha de login", T0)
    assert connections.mark_error(conn, c.id, "falha de login", t1)
    assert _estado(conn, c.id) == ("falha de login", T0, None, None)
    # Sucesso encerra; a falha seguinte abre outro episódio, mesmo no mesmo dia.
    assert connections.mark_success(conn, c.id, t2, T0)
    assert _estado(conn, c.id) == (None, None, t2, None)
    connections.mark_error(conn, c.id, "outra", t3)
    connections.set_error_notified(conn, c.id, t3)
    assert _estado(conn, c.id) == ("outra", t3, t2, t3)


def test_upsert_da_camada_bruta(conn: psycopg.Connection, as_app: AsApp) -> None:
    as_app(A)
    c = connections.upsert_connection(conn, "item-r", None, "UPDATED")
    raw.upsert_raw(conn, c.id, "transaction", "tx-1", {"amount": "-10.00"})
    raw.upsert_raw(conn, c.id, "transaction", "tx-1", {"amount": "-12.00"})
    rows = conn.execute("select user_id, payload from raw_records").fetchall()
    assert rows == [(A, {"amount": "-12.00"})]
    as_app(B)
    assert conn.execute("select count(*) from raw_records").fetchone() == (0,)
    # B não grava na conexão de A (a FK composta exige o mesmo usuário).
    with pytest.raises(psycopg.errors.ForeignKeyViolation):
        raw.upsert_raw(conn, c.id, "transaction", "tx-2", {})
