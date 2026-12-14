"""Usuários: login por e-mail, lista do sync e o usuário da sessão."""

from __future__ import annotations

from datetime import datetime
from typing import Any
from uuid import UUID

from psycopg import Connection
from psycopg.rows import class_row
from pydantic import BaseModel


class User(BaseModel):
    id: UUID
    email: str
    display_name: str | None
    role: str
    consent_at: datetime | None
    created_at: datetime


def id_by_email(conn: Connection[Any], email: str) -> UUID | None:
    """Login (A-T15): roda em `system_session`, antes de existir `app.user_id`."""
    row = conn.execute("select finapp_user_by_email(%s)", (email,)).fetchone()
    return row[0] if row else None


def sync_user_ids(conn: Connection[Any]) -> list[UUID]:
    """Ids de todos os usuários. Só o papel `finapp_sync` pode executar (0003)."""
    return [r[0] for r in conn.execute("select finapp_sync_user_ids()").fetchall()]


def get_current(conn: Connection[Any]) -> User | None:
    """O usuário da sessão (o RLS de `users` só deixa ver a própria linha)."""
    with conn.cursor(row_factory=class_row(User)) as cur:
        return cur.execute(
            "select id, email::text as email, display_name, role, consent_at, created_at"
            " from users where id = nullif(current_setting('app.user_id', true), '')::uuid"
        ).fetchone()
