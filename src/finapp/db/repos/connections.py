"""Conexões com o provedor (R1, R5). `provider_item_id` é sensível: nunca vai para logs."""

from __future__ import annotations

from datetime import datetime
from typing import Any
from uuid import UUID

from psycopg import Connection
from psycopg.rows import class_row
from pydantic import BaseModel


class ProviderConnection(BaseModel):
    id: UUID
    user_id: UUID
    provider: str
    provider_item_id: str
    institution: str | None
    status: str
    provider_updated_at: datetime | None
    last_success_at: datetime | None
    last_error: str | None
    error_since: datetime | None
    error_notified_at: datetime | None


def upsert_connection(
    conn: Connection[Any],
    provider_item_id: str,
    institution: str | None,
    status: str,
    provider_updated_at: datetime | None,
) -> ProviderConnection:
    """Cria ou atualiza pela chave `(usuário, provider_item_id)`."""
    with conn.cursor(row_factory=class_row(ProviderConnection)) as cur:
        row = cur.execute(
            "insert into connections"
            " (user_id, provider_item_id, institution, status, provider_updated_at)"
            " values (nullif(current_setting('app.user_id', true), '')::uuid, %s, %s, %s, %s)"
            " on conflict (user_id, provider_item_id) do update set"
            " institution = excluded.institution, status = excluded.status,"
            " provider_updated_at = excluded.provider_updated_at"
            " returning *",
            (provider_item_id, institution, status, provider_updated_at),
        ).fetchone()
    assert row is not None
    return row


def list_connections(conn: Connection[Any]) -> list[ProviderConnection]:
    with conn.cursor(row_factory=class_row(ProviderConnection)) as cur:
        return cur.execute("select * from connections order by institution, id").fetchall()


def get_connection(conn: Connection[Any], id: UUID) -> ProviderConnection | None:
    with conn.cursor(row_factory=class_row(ProviderConnection)) as cur:
        return cur.execute("select * from connections where id = %s", (id,)).fetchone()


def mark_success(conn: Connection[Any], id: UUID, at: datetime) -> bool:
    """Fim do episódio de erro, se houver."""
    cur = conn.execute(
        "update connections set last_success_at = %s, last_error = null, error_since = null"
        " where id = %s",
        (at, id),
    )
    return cur.rowcount == 1


def mark_error(conn: Connection[Any], id: UUID, message: str, at: datetime) -> bool:
    """`error_since` só é preenchido na primeira falha do episódio (dedupe da A-T14)."""
    cur = conn.execute(
        "update connections set last_error = %s, error_since = coalesce(error_since, %s)"
        " where id = %s",
        (message, at, id),
    )
    return cur.rowcount == 1


def set_error_notified(conn: Connection[Any], id: UUID, at: datetime) -> bool:
    cur = conn.execute("update connections set error_notified_at = %s where id = %s", (at, id))
    return cur.rowcount == 1
