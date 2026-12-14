"""Rodadas de sincronização (NF6). Só em `system_session`; só contagens, sem dado de usuário."""

from __future__ import annotations

from typing import Any
from uuid import UUID

from psycopg import Connection
from psycopg.types.json import Jsonb


def start_run(conn: Connection[Any]) -> UUID:
    row = conn.execute("insert into sync_runs (status) values ('running') returning id").fetchone()
    assert row is not None
    run_id: UUID = row[0]
    return run_id


def finish_run(conn: Connection[Any], id: UUID, status: str, stats: dict[str, int]) -> None:
    # `bool` é subclasse de `int`, mas não é contagem.
    if any(type(v) is not int for v in stats.values()):
        raise TypeError("stats só aceita contagens inteiras")
    conn.execute(
        "update sync_runs set finished_at = now(), status = %s, stats = %s where id = %s",
        (status, Jsonb(stats), id),
    )
