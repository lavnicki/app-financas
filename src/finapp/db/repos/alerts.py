"""Registro de alertas enviados (NF20): o mesmo alerta não sai duas vezes."""

from __future__ import annotations

from typing import Any, Literal

from psycopg import Connection

AlertKind = Literal["budget_80", "budget_100", "connection_error"]


def record_alert(conn: Connection[Any], kind: AlertKind, dedupe_key: str) -> bool:
    """Reserva o alerta **antes** do envio (A-T14). `True` só na primeira vez."""
    row = conn.execute(
        "insert into alert_log (user_id, kind, dedupe_key)"
        " values (nullif(current_setting('app.user_id', true), '')::uuid, %s, %s)"
        " on conflict (user_id, kind, dedupe_key) do nothing returning id",
        (kind, dedupe_key),
    ).fetchone()
    return row is not None
