"""Camada bruta (NF12): o dado original do provedor, antes da normalização."""

from __future__ import annotations

from typing import Any, Literal
from uuid import UUID

from psycopg import Connection
from psycopg.types.json import Jsonb

Entity = Literal["transaction", "bill", "loan", "account"]


def upsert_raw(
    conn: Connection[Any],
    connection_id: UUID,
    entity: Entity,
    provider_id: str,
    payload: dict[str, Any],
) -> None:
    conn.execute(
        "insert into raw_records (user_id, connection_id, entity, provider_id, payload)"
        " values (nullif(current_setting('app.user_id', true), '')::uuid, %s, %s, %s, %s)"
        " on conflict (connection_id, entity, provider_id)"
        " do update set payload = excluded.payload, fetched_at = now()",
        (connection_id, entity, provider_id, Jsonb(payload)),
    )
