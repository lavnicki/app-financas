"""Único acesso ao banco (ADR-02). Fora de `finapp.db`, ninguém importa `psycopg`."""

from __future__ import annotations

from psycopg import Error as DatabaseError

from finapp.db.session import close_pool, init_pool, system_session, user_session

__all__ = ["DatabaseError", "close_pool", "init_pool", "system_session", "user_session"]
