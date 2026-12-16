"""Regras de categoria aprendidas com as correções do usuário (R7)."""

from __future__ import annotations

from datetime import datetime
from typing import Any
from uuid import UUID

from psycopg import Connection
from psycopg.rows import class_row
from pydantic import BaseModel


class Rule(BaseModel):
    id: UUID
    user_id: UUID
    merchant_norm: str
    category_id: UUID
    source_tx_id: UUID | None
    created_at: datetime


def upsert_rule(
    conn: Connection[Any], merchant_norm: str, category_id: UUID, source_tx_id: UUID | None
) -> Rule:
    """Uma regra por estabelecimento: a correção mais recente vence."""
    with conn.cursor(row_factory=class_row(Rule)) as cur:
        row = cur.execute(
            "insert into category_rules (user_id, merchant_norm, category_id, source_tx_id)"
            " values (nullif(current_setting('app.user_id', true), '')::uuid, %s, %s, %s)"
            " on conflict (user_id, merchant_norm) do update set"
            " category_id = excluded.category_id, source_tx_id = excluded.source_tx_id"
            " returning *",
            (merchant_norm, category_id, source_tx_id),
        ).fetchone()
    assert row is not None
    return row


def list_rules(conn: Connection[Any]) -> list[Rule]:
    """Só as regras de categoria ativa (as de arquivada ficam guardadas, sem efeito)."""
    with conn.cursor(row_factory=class_row(Rule)) as cur:
        return cur.execute(
            "select r.* from category_rules r join categories c on c.id = r.category_id"
            " where c.archived_at is null order by r.merchant_norm"
        ).fetchall()
