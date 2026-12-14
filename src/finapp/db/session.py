"""Sessões do banco (ADR-02): todo acesso passa por `user_session` ou `system_session`.

O app conecta como `finapp_app` (sem BYPASSRLS). Em `user_session`, a transação ganha
`app.user_id` com `set_config(..., true)` (igual a `SET LOCAL`): vale só até o fim da
transação, então não vaza para o próximo uso da conexão do pool.
"""

from __future__ import annotations

from collections.abc import Iterator
from contextlib import contextmanager
from typing import Any
from uuid import UUID

from psycopg import Connection
from psycopg_pool import ConnectionPool

_pool: ConnectionPool[Connection[Any]] | None = None


def init_pool(db_url: str, *, min_size: int = 1, max_size: int = 4) -> None:
    """Abre o pool. Chamar de novo troca o pool (o antigo é fechado)."""
    global _pool
    close_pool()
    # Pooler do Supabase em modo transaction: sem prepared statements no servidor.
    _pool = ConnectionPool(
        db_url,
        min_size=min_size,
        max_size=max_size,
        kwargs={"prepare_threshold": None},
        open=True,
    )


def close_pool() -> None:
    global _pool
    if _pool is not None:
        _pool.close()
        _pool = None


def _get_pool() -> ConnectionPool[Connection[Any]]:
    if _pool is None:
        raise RuntimeError("pool do banco não iniciado: chame init_pool()")
    return _pool


@contextmanager
def user_session(user_id: UUID) -> Iterator[Connection[Any]]:
    """Transação com `app.user_id`: o RLS só deixa ver e gravar as linhas desse usuário.

    Commit no sucesso, rollback no erro.
    """
    if not isinstance(user_id, UUID):
        raise TypeError("user_session exige um uuid.UUID")
    with _get_pool().connection() as conn, conn.transaction():
        conn.execute("select set_config('app.user_id', %s, true)", (str(user_id),))
        yield conn


@contextmanager
def system_session() -> Iterator[Connection[Any]]:
    """Transação sem `app.user_id` (o RLS não deixa ver linha de usuário nenhum).

    Só para `sync_runs`, `finapp_user_by_email`, `finapp_sync_user_ids` (pool do sync) e o
    `SELECT 1` do `/readyz`.
    """
    with _get_pool().connection() as conn, conn.transaction():
        conn.execute("select set_config('app.user_id', '', true)")
        yield conn
