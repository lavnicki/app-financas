"""A-T3b: repositório de usuários, com o RLS ligado."""

from __future__ import annotations

import uuid
from collections.abc import Callable

import psycopg
import pytest

from finapp.db import close_pool, init_pool, system_session
from finapp.db.repos import users

A = uuid.UUID("00000000-0000-4000-8000-0000000000a1")
B = uuid.UUID("00000000-0000-4000-8000-0000000000b1")
C = uuid.UUID("00000000-0000-4000-8000-0000000000c1")
D = uuid.UUID("00000000-0000-4000-8000-0000000000d1")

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
