"""Logs estruturados sem dados sensíveis (NF15; design, "Observabilidade").

Como usar: a mensagem é um texto fixo e o contexto vai em `extra`, com as chaves da allowlist.
O filtro reconhece dinheiro, e-mail e UUID em qualquer texto, mas não tem como reconhecer uma
descrição de transação interpolada na própria mensagem (f-string): não faça isso.
"""

from __future__ import annotations

import hashlib
import json
import logging
import re
import sys
import traceback
from collections.abc import Mapping
from uuid import UUID

REDACTED = "[redacted]"

_SENSITIVE = tuple(
    re.compile(p)
    for p in (
        r"[0-9a-fA-F]{8}(?:-[0-9a-fA-F]{4}){3}-[0-9a-fA-F]{12}",  # UUID
        r"[\w.+-]+(?:@|%40)[\w-]+(?:\.[\w-]+)+",  # e-mail
        r"R\$\s*-?\d(?:[\d.,]*\d)?",  # valor com R$
        r"-?\d+(?:[.,]\d{3})*[.,]\d{2}(?!\d)",  # decimal com 2 casas
    )
)
_TOKEN = re.compile(r"[A-Za-z][A-Za-z0-9_.-]{0,63}")
_DONE = object()  # marca de registro já tratado, comparada por identidade
_EXTRAS = ("event", "run_id", "count", "duration_ms", "status", "connection_ref")
# Atributos que todo LogRecord tem; o que sobrar no registro veio de `extra`.
_STANDARD = frozenset(vars(logging.makeLogRecord({}))) | {"message", "asctime", "taskName"}


def _redact(text: str) -> str:
    for pattern in _SENSITIVE:
        text = pattern.sub(REDACTED, text)
    return text


def _safe_arg(value: object) -> object:
    """Só inteiros passam: texto livre pode ser descrição, e float/Decimal pode ser dinheiro."""
    return value if value is None or isinstance(value, int) else REDACTED


def _message(record: logging.LogRecord) -> str:
    if not isinstance(record.msg, str):
        return REDACTED
    args: object = record.args
    if not args:
        return _redact(record.msg)
    safe: object
    if isinstance(args, Mapping):
        safe = {key: _safe_arg(value) for key, value in args.items()}
    else:
        safe = tuple(_safe_arg(value) for value in record.args or ())
    try:
        return _redact(record.msg % safe)
    except (TypeError, ValueError, KeyError):
        return f"{_redact(record.msg)} {REDACTED}"


def _extra_value(key: str, value: object) -> object:
    if value is None:
        return None
    if key == "connection_ref":  # sempre o hash, mesmo que passem o id do provedor
        return hashlib.sha256(str(value).encode()).hexdigest()[:8]
    if key == "run_id":  # o nosso `sync_runs.id`: é UUID, mas não é do provedor
        try:
            return value if type(value) is int else str(UUID(str(value)))
        except ValueError:
            return REDACTED
    if key == "count":
        return value if type(value) is int else REDACTED
    if key == "duration_ms":
        return round(value) if isinstance(value, int | float) else REDACTED
    if key == "status" and type(value) is int:
        return value
    if isinstance(value, str) and _TOKEN.fullmatch(value) and _redact(value) == value:
        return value
    return REDACTED


class RedactingFilter(logging.Filter):
    """Reescreve o registro antes da formatação. Nunca descarta registros."""

    def filter(self, record: logging.LogRecord) -> bool:
        if getattr(record, "_redacted", None) is _DONE:
            return True
        message = _message(record)
        # O texto da exceção pode citar valores e dados de linhas: ficam só o tipo e os frames.
        if record.exc_info and record.exc_info[0]:
            kind, _, tb = record.exc_info
            # Sem `format_tb`: ele copia as linhas de código, que podem ter literais.
            frames = "".join(
                f'  File "{f.filename}", line {f.lineno}, in {f.name}\n'
                for f in traceback.extract_tb(tb)
            )
            message = f"{message}\n{frames}{kind.__name__}: {REDACTED}"
        record.msg, record.args = message, None
        record.exc_info = record.exc_text = None
        if record.stack_info:
            # Só o título e as linhas "File ..."; o código-fonte vem recuado com 4 espaços.
            lines = record.stack_info.splitlines()
            record.stack_info = "\n".join(x for x in lines if not x.startswith("    "))
        for key in set(vars(record)) - _STANDARD:
            value = getattr(record, key)
            setattr(record, key, _extra_value(key, value) if key in _EXTRAS else REDACTED)
        record._redacted = _DONE
        return True


def _extras(record: logging.LogRecord) -> dict[str, object]:
    return {k: v for k, v in vars(record).items() if k not in _STANDARD and k != "_redacted"}


class _JsonFormatter(logging.Formatter):
    def format(self, record: logging.LogRecord) -> str:
        message = record.getMessage()
        if record.stack_info:
            message = f"{message}\n{record.stack_info}"
        payload: dict[str, object] = {"event": None, "run_id": None, **_extras(record)}
        payload |= {"severity": record.levelname, "message": message}
        return json.dumps(payload, ensure_ascii=False)


class _TextFormatter(logging.Formatter):
    def format(self, record: logging.LogRecord) -> str:
        fields = "".join(f" {k}={v}" for k, v in _extras(record).items())
        return super().format(record) + fields


def configure(env: str) -> None:
    """Envia todos os logs para stdout, filtrados: texto em `dev`/`test`, JSON no resto.

    Chame uma vez, no início de cada processo (web, sync e jobs). No web, rode o uvicorn com
    `log_config=None`, senão ele volta a instalar os próprios handlers, sem o filtro.
    """
    handler = logging.StreamHandler(sys.stdout)
    handler.addFilter(RedactingFilter())
    handler.setFormatter(
        _TextFormatter("%(asctime)s %(levelname)s %(name)s %(message)s")
        if env in ("dev", "test")
        else _JsonFormatter()
    )
    root = logging.getLogger()
    root.handlers = [handler]
    root.setLevel(logging.INFO)
    for name in ("uvicorn", "uvicorn.error", "uvicorn.access"):
        logger = logging.getLogger(name)
        logger.handlers, logger.propagate = [], True
