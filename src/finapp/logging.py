"""Logs estruturados sem dados sensíveis (NF15; design, "Observabilidade").

Como usar: a mensagem é um texto fixo e o contexto vai em `extra`, com as chaves da allowlist.
O filtro reconhece dinheiro, e-mail e UUID em qualquer texto, mas não tem como reconhecer uma
descrição de transação interpolada na própria mensagem (f-string): não faça isso.
"""

from __future__ import annotations

import hashlib
import json
import logging
import math
import re
import sys
import traceback
from collections.abc import Mapping
from types import TracebackType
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
    """Só `int`/`bool` exatos: texto, float e subclasses (com `__str__` próprio) podem vazar."""
    return value if value is None or type(value) in (int, bool) else REDACTED


def _message(record: logging.LogRecord) -> str:
    if type(record.msg) is not str:  # subclasse de str pode redefinir `%` e `__str__`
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
    except Exception:  # TypeError, KeyError, OverflowError (%c), MemoryError...
        return f"{_redact(record.msg)} {REDACTED}"


def _extra_value(key: str, value: object) -> object:
    if value is None:
        return None
    try:  # `str()` chama o `__str__` do objeto, que pode lançar
        if key == "connection_ref":  # sempre o hash, mesmo que passem o id do provedor
            return hashlib.sha256(str(value).encode()).hexdigest()[:8]
        if key == "run_id":  # o nosso `sync_runs.id`: é UUID, mas não é do provedor
            return value if type(value) is int else str(UUID(str(value)))
    except Exception:
        return REDACTED
    if type(value) is int and key in ("count", "duration_ms", "status"):
        return value
    if key == "duration_ms" and type(value) is float and math.isfinite(value):
        return round(value)
    if key in ("event", "status") and type(value) is str and _TOKEN.fullmatch(value):
        return value if _redact(value) == value else REDACTED
    return REDACTED


def _frames(tb: TracebackType | None) -> str:
    # Só metadados do frame: nem o código-fonte (pode ter literais) nem o texto da exceção.
    return "".join(
        f'  File "{_redact(f.f_code.co_filename)}", line {lineno}, in {f.f_code.co_name}\n'
        for f, lineno in traceback.walk_tb(tb)
    )


def _scrub(record: logging.LogRecord) -> None:
    message = _message(record)
    exc = record.exc_info
    if isinstance(exc, tuple) and exc and isinstance(exc[0], type):
        message = f"{message}\n{_frames(exc[2])}{exc[0].__name__}: {REDACTED}"
    record.msg, record.args = message, None
    record.exc_info = record.exc_text = None
    if record.stack_info:
        # Só o título e as linhas "File ..."; o código-fonte vem recuado com 4 espaços.
        lines = str(record.stack_info).splitlines()
        record.stack_info = "\n".join(_redact(x) for x in lines if not x.startswith("    "))
    record.name = _redact(str(record.name))  # o modo texto imprime o nome do logger
    # A chave também é impressa: fora da allowlist (ou se não for texto), vira `[redacted]`.
    fields = record.__dict__
    extras = {k: v for k, v in fields.items() if k not in _STANDARD}
    for key in extras:
        del fields[key]
    for key, value in extras.items():
        if type(key) is str and key in _EXTRAS:
            fields[key] = _extra_value(key, value)
        else:
            fields[REDACTED] = REDACTED


def _scrub_all(record: logging.LogRecord) -> None:
    """Último recurso, se algo escapou de `_scrub`: nada do registro original sobra."""
    record.msg, record.args = REDACTED, None
    record.exc_info = record.exc_text = record.stack_info = None
    record.name = REDACTED
    for key in [k for k in record.__dict__ if k not in _STANDARD]:
        del record.__dict__[key]


class RedactingFilter(logging.Filter):
    """Reescreve o registro antes da formatação. Nunca descarta registros nem lança."""

    def filter(self, record: logging.LogRecord) -> bool:
        if record.__dict__.get("_redacted") is _DONE:
            return True
        try:
            _scrub(record)
        except Exception:
            _scrub_all(record)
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
