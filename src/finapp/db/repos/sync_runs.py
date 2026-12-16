"""Rodadas de sincronização (NF6). Só em `system_session`; só contagens, sem dado de usuário."""

from __future__ import annotations

from typing import Any
from uuid import UUID

from psycopg import Connection
from psycopg.types.json import Jsonb


def _so_sistema(conn: Connection[Any]) -> None:
    """A tabela não tem RLS: uma sessão com `app.user_id` (a do usuário) não grava rodadas."""
    row = conn.execute("select nullif(current_setting('app.user_id', true), '') is null").fetchone()
    if row is None or not row[0]:
        raise PermissionError("rodadas só em system_session")


def start_run(conn: Connection[Any]) -> UUID:
    _so_sistema(conn)
    row = conn.execute("insert into sync_runs (status) values ('running') returning id").fetchone()
    assert row is not None
    run_id: UUID = row[0]
    return run_id


def finish_run(conn: Connection[Any], id: UUID, status: str, stats: dict[str, int]) -> None:
    # `bool` é subclasse de `int`, mas não é contagem.
    if any(type(v) is not int for v in stats.values()):
        raise TypeError("stats só aceita contagens inteiras")
    if any(v < 0 for v in stats.values()):
        raise ValueError("contagem negativa")
    _so_sistema(conn)
    conn.execute(
        "update sync_runs set finished_at = now(), status = %s, stats = %s where id = %s",
        (status, Jsonb(stats), id),
    )
