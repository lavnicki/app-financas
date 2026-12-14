"""Fixtures de banco: um Postgres descartável por módulo de teste, no `docker compose`.

URL de administração: `FINAPP_DB_URL` (padrão: o banco do compose). Sem Postgres acessível os
testes de banco são pulados, a não ser que `FINAPP_REQUIRE_DB=1` (job de banco do CI, A-T4).
"""

from __future__ import annotations

import os
import uuid
from collections.abc import Callable, Iterator

import psycopg
import pytest
from psycopg import sql
from psycopg.conninfo import conninfo_to_dict, make_conninfo

from finapp.db.migrate import MIGRATIONS_DIR, apply

DEFAULT_URL = "postgresql://finapp:finapp@localhost:5433/finapp"


@pytest.fixture(scope="module")
def db_url() -> Iterator[str]:
    """Cria um banco vazio, devolve a URL dele e apaga no fim do módulo."""
    admin = os.environ.get("FINAPP_DB_URL", DEFAULT_URL)
    try:
        conn = psycopg.connect(admin, autocommit=True, connect_timeout=3)
    except psycopg.OperationalError as exc:
        if os.environ.get("FINAPP_REQUIRE_DB") == "1":
            raise
        pytest.skip(f"Postgres indisponível ({type(exc).__name__}): `docker compose up -d db`")
    nome = f"finapp_t_{uuid.uuid4().hex[:12]}"
    with conn:
        conn.execute(sql.SQL("create database {}").format(sql.Identifier(nome)))
    partes = conninfo_to_dict(admin)
    partes["dbname"] = nome
    try:
        yield make_conninfo(**partes)
    finally:
        with psycopg.connect(admin, autocommit=True) as c:
            c.execute(
                sql.SQL("drop database if exists {} with (force)").format(sql.Identifier(nome))
            )


@pytest.fixture(scope="module")
def migrated(db_url: str) -> list[str]:
    """Aplica todas as migrações do pacote no banco do módulo (ambiente `test`: sem senha)."""
    with psycopg.connect(db_url, autocommit=True) as conn:
        return apply(conn, MIGRATIONS_DIR, {"app_password": None})


@pytest.fixture
def conn(db_url: str, migrated: list[str]) -> Iterator[psycopg.Connection]:
    """Conexão de superusuário numa transação que é desfeita no fim do teste."""
    with psycopg.connect(db_url) as c:
        yield c
        c.rollback()


@pytest.fixture
def as_app(conn: psycopg.Connection) -> Callable[[uuid.UUID | None], None]:
    """Troca a transação para o papel `finapp_app`, com `app.user_id` opcional."""

    def _as_app(user_id: uuid.UUID | None) -> None:
        conn.execute("set local role finapp_app")
        if user_id is not None:
            conn.execute("select set_config('app.user_id', %s, true)", [str(user_id)])

    return _as_app
