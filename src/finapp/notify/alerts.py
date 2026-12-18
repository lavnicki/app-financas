"""Decide o que enviar e grava em `alert_log`, sem repetir (R5, NF20, ADR-09).

Cada alerta é reservado com `record_alert` e enviado dentro de um savepoint próprio: se o envio
falhar, só aquela reserva é desfeita e a próxima rodada tenta de novo só esse alerta.
"""

from __future__ import annotations

import logging
from collections.abc import Callable
from datetime import datetime
from pathlib import Path
from typing import Any

from pydantic import ValidationError

from finapp.config import get_settings
from finapp.db.repos import alerts, connections, users
from finapp.notify import resend

_log = logging.getLogger("finapp.notify.alerts")

# `sender(to, subject, text)`; levanta exceção se não enviou.
Sender = Callable[[str, str, str], None]

_TEMPLATES = Path(__file__).resolve().parents[1] / "templates" / "email"
SUBJECT_CONNECTION_ERROR = "Falha na conexão com sua instituição"


def log_sender(to: str, subject: str, text: str) -> None:
    """Fora de produção: não envia, só registra (sem destinatário nem texto)."""
    _log.info("e-mail simulado", extra={"event": "notify.log_sender"})


def default_sender() -> Sender:
    """Resend em `prod`; em qualquer outro ambiente, só o log local.

    A configuração é resolvida na hora do envio, dentro do savepoint do alerta: uma chave
    ausente só deixa o alerta pendente e nunca impede a rodada de sincronizar.
    """

    def _send(to: str, subject: str, text: str) -> None:
        try:
            settings = get_settings()
        except ValidationError:  # sem configuração (ex.: testes): não há como enviar
            return log_sender(to, subject, text)
        if settings.env != "prod":
            return log_sender(to, subject, text)
        if not settings.resend_api_key:
            raise RuntimeError("FINAPP_RESEND_API_KEY ausente")
        resend.send(settings.resend_api_key, to, subject, text)

    return _send


def _render(institution: str | None, since: datetime, reason: str | None) -> str:
    modelo = (_TEMPLATES / "connection_error.txt").read_text(encoding="utf-8")
    return modelo.format(
        institution=institution or "uma instituição",
        date=since.strftime("%d/%m/%Y"),
        reason=reason or "falha na sincronização",
    )


def connection_errors(conn: Any, user_id: Any, sender: Sender) -> int:
    """E-mail de cada conexão em erro ainda não avisada (um por episódio). Devolve os enviados.

    `user_id` é só informativo: a sessão (`app.user_id`) é quem isola os dados (RLS).
    """
    em_erro = [c for c in connections.list_connections(conn) if c.error_since is not None]
    if not em_erro:
        return 0
    user = users.get_current(conn)
    if user is None:
        return 0
    enviados = 0
    for c in em_erro:
        assert c.error_since is not None
        chave = f"{c.id}:{c.error_since.isoformat()}"
        try:
            with conn.transaction():  # savepoint: a falha desfaz só esta reserva
                if alerts.record_alert(conn, "connection_error", chave):
                    text = _render(c.institution, c.error_since, c.last_error)
                    sender(user.email, SUBJECT_CONNECTION_ERROR, text)
                    enviados += 1
        except Exception:
            _log.warning("alerta não enviado", extra={"event": "notify.error"})
    return enviados
