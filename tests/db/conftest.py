"""Banco descartável por módulo no compose (`FINAPP_DB_URL`); sem Postgres, pula os testes.

Também cria os usuários A e B do teste de isolamento por tabela (A-T4).
"""

from __future__ import annotations

import os
import uuid
from collections.abc import Callable, Iterator
from dataclasses import dataclass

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
        conn.execute("reset role")  # `as_app` pode ser chamado de novo já como `finapp_app`
        conn.execute("set local lc_messages = 'C'")  # texto estável das mensagens de RLS
        conn.execute("set local role finapp_app")
        if user_id is not None:
            conn.execute("select set_config('app.user_id', %s, true)", [str(user_id)])

    return _as_app


@dataclass(frozen=True)
class DoisUsuarios:
    """Usuários A e B, cada um com 1 linha em cada tabela com `user_id` (chave = tabela)."""

    a: uuid.UUID
    b: uuid.UUID
    tabelas: frozenset[str]


# Uma linha por tabela com `user_id`, na ordem das FKs. `%(u)s` é o usuário e `%(n)s` um sufixo.
LINHAS_POR_TABELA: dict[str, str] = {
    "connections": "insert into connections (id, user_id, provider_item_id, status)"
    " values (%(c)s, %(u)s, 'item-' || %(n)s, 'ok')",
    "accounts": "insert into accounts (id, user_id, connection_id, provider_account_id, kind)"
    " values (%(a)s, %(u)s, %(c)s, 'acc-' || %(n)s, 'credit_card')",
    "bills": "insert into bills (id, user_id, account_id, provider_bill_id, due_date, total_amount)"
    " values (%(f)s, %(u)s, %(a)s, 'bill-' || %(n)s, '2026-01-10', 100.00)",
    "loans": "insert into loans (user_id, account_id, provider_loan_id)"
    " values (%(u)s, %(a)s, 'loan-' || %(n)s)",
    "categories": "insert into categories (id, user_id, name) values (%(k)s, %(u)s, 'Mercado')",
    "transactions": "insert into transactions"
    " (id, user_id, account_id, provider_tx_id, date, amount, status, bill_id, category_id)"
    " values (%(t)s, %(u)s, %(a)s, 'tx-' || %(n)s, '2026-01-05', -10.00, 'posted', %(f)s, %(k)s)",
    "category_rules": "insert into category_rules"
    " (user_id, merchant_norm, category_id, source_tx_id)"
    " values (%(u)s, 'MERCADO EXEMPLO', %(k)s, %(t)s)",
    "provider_category_map": "insert into provider_category_map"
    " (provider_category, user_id, category_id) values ('Groceries', %(u)s, %(k)s)",
    "raw_records": "insert into raw_records (user_id, connection_id, entity, provider_id, payload)"
    " values (%(u)s, %(c)s, 'transaction', 'tx-' || %(n)s, '{}'::jsonb)",
    "alert_log": "insert into alert_log (user_id, kind, dedupe_key)"
    " values (%(u)s, 'budget_80', 'k-' || %(n)s)",
}


@pytest.fixture
def dois_usuarios(conn: psycopg.Connection) -> DoisUsuarios:
    """Cria A e B (como superusuário, na transação do teste) e 1 linha de cada em cada tabela."""
    a, b = uuid.uuid4(), uuid.uuid4()
    for n, u in (("a", a), ("b", b)):
        conn.execute(
            "insert into users (id, email) values (%s, %s)", (u, f"{n}-{u.hex[:8]}@example.com")
        )
        ids = {k: uuid.uuid4() for k in ("c", "a", "f", "k", "t")}
        for comando in LINHAS_POR_TABELA.values():
            conn.execute(comando, {**ids, "u": u, "n": n})
    return DoisUsuarios(a=a, b=b, tabelas=frozenset(LINHAS_POR_TABELA))
