"""Logs estruturados sem dados sensíveis (NF15; design, "Observabilidade"), por allowlist.

Chamadores: mensagem em texto fixo (sem f-string, `format` ou concatenação com dado), logger
estático (`finapp.<módulo>`), número e contexto só em `extra` (chaves de `_EXTRAS`), sem
argumentos. O filtro não reconhece formatos nem interpreta marcadores: a mensagem só passa se
tiver apenas letras, espaço e `.,:;!?()'-/`; senão vira `[redacted]`.
Limite do filtro: uma descrição só com letras, embutida no texto fixo, passa; o mesmo vale para
`event` e `status` em texto. São constantes do código: é proibido ao chamador passar dado neles.
Logs de terceiros (`uvicorn`, `httpx` etc.) saem com o nome e, em geral, a mensagem
`[redacted]`, por desenho: o diagnóstico vem dos logs `finapp.*` e de `extra`.
"""

from __future__ import annotations

import decimal
import hashlib
import json
import logging
import math
import re
import sys
import traceback
import unicodedata
from types import TracebackType
from uuid import UUID

REDACTED = "[redacted]"

_SIGNS = frozenset(" .,:;!?()'-/")
_NAME = re.compile(r"finapp(\.[a-z][a-z0-9_]*)*")
_EVENT = re.compile(r"[a-z][a-z_.]{0,63}")
_FRAME = re.compile(r"[A-Za-z0-9_.<>]+")
_TYPE = re.compile(r"[A-Za-z_][A-Za-z0-9_]*")
_SEP = re.compile(r"[\\/]")
_STATUS = frozenset({"ok", "error", "partial", "running", "skipped"})
_EXTRAS = frozenset({"event", "status", "count", "duration_ms", "run_id", "connection_ref"})
_DONE = object()  # marca de registro já tratado, comparada por identidade
# Atributos que todo LogRecord tem; o que sobrar no registro veio de `extra`.
_STANDARD = frozenset(vars(logging.makeLogRecord({}))) | {"message", "asctime", "taskName"}


def _message(msg: object, args: object) -> str:
    if type(msg) is not str or args:  # subclasse de str pode redefinir `%` e `__str__`
        return REDACTED
    ok = all(c in _SIGNS or unicodedata.category(c) in ("Lu", "Ll") for c in msg)
    return msg if ok else REDACTED


def _extra_value(key: str, value: object) -> object:
    if key == "connection_ref":  # sempre o hash, mesmo que passem o id do provedor
        try:  # `str()` chama o `__str__` do objeto, que pode lançar
            return hashlib.sha256(str(value).encode("utf-8")).hexdigest()[:8]
        except Exception:
            return REDACTED
    if type(value) is int:  # tipo exato: nem `bool` nem subclasse (com `__str__` próprio)
        ok = 100 <= value <= 599 if key == "status" else key != "event" and value >= 0
        return value if ok else REDACTED
    if type(value) is float and key == "duration_ms" and math.isfinite(value) and value >= 0:
        return round(value)
    if type(value) is str and key == "event":
        return value if _EVENT.fullmatch(value) else REDACTED
    if type(value) is str and key == "status":
        return value if value in _STATUS else REDACTED
    if (type(value) is str or type(value) is UUID) and key == "run_id":
        try:
            return str(UUID(str(value)))
        except ValueError:
            return REDACTED
    return REDACTED


def _safe(pattern: re.Pattern[str], text: object) -> str:
    return text if type(text) is str and pattern.fullmatch(text) else REDACTED


def _exception(exc: BaseException, tb: TracebackType | None) -> str:
    """Só tipo, arquivo, linha e função da exceção de topo; nunca o texto nem o código-fonte."""
    lines = [
        f"  em {_safe(_FRAME, _SEP.split(f.f_code.co_filename)[-1])}:{lineno}"
        f" em {_safe(_FRAME, f.f_code.co_name)}"
        for f, lineno in traceback.walk_tb(tb)
    ]
    return "\n".join([*lines, f"{_safe(_TYPE, type(exc).__name__)}: {REDACTED}"])


def _scrub(record: logging.LogRecord) -> None:
    message = _message(record.msg, record.args)
    exc = record.exc_info
    if isinstance(exc, tuple) and len(exc) == 3 and isinstance(exc[1], BaseException):
        tb = exc[2] if isinstance(exc[2], TracebackType) else None
        message = f"{message}\n{_exception(exc[1], tb)}"
    record.msg, record.args = message, None
    record.exc_info = record.exc_text = record.stack_info = None
    record.name = _safe(_NAME, record.name)
    # Chave fora da lista some com o valor; no lugar, um único `"[redacted]": "[redacted]"`.
    fields = record.__dict__
    extras = {k: v for k, v in fields.items() if k not in _STANDARD}
    for key in extras:
        del fields[key]
    for key, value in extras.items():
        if type(key) is str and key in _EXTRAS:
            fields[key] = _extra_value(key, value)
        else:
            fields[REDACTED] = REDACTED


class RedactingFilter(logging.Filter):
    """Reescreve o registro antes da formatação. Nunca descarta registros nem lança."""

    def filter(self, record: logging.LogRecord) -> bool:
        if record.__dict__.get("_redacted") is _DONE:
            return True
        try:
            _scrub(record)
        except Exception:  # último recurso: mensagem e nome `[redacted]`, sem extra nem exceção
            for key in [k for k in vars(record) if k not in _STANDARD]:
                del record.__dict__[key]
            record.msg, record.args, record.name = REDACTED, None, REDACTED
            record.exc_info = record.exc_text = record.stack_info = None
        record._redacted = _DONE
        return True


def _extras(record: logging.LogRecord) -> dict[str, object]:  # na ordem de inserção
    return {k: v for k, v in vars(record).items() if k not in _STANDARD and k != "_redacted"}


def _str(value: object) -> str:  # `str(int)` lança acima de 4300 dígitos; `Decimal` não
    return str(decimal.Decimal(value)) if type(value) is int else str(value)


class _JsonFormatter(logging.Formatter):
    def format(self, record: logging.LogRecord) -> str:
        payload: dict[str, object] = {"event": None, "run_id": None, **_extras(record)}
        payload |= {"severity": record.levelname, "message": record.getMessage()}
        enc = json.JSONEncoder(ensure_ascii=False).encode  # `str(int)` falharia em inteiro grande
        items = [f"{enc(k)}: {_str(v) if type(v) is int else enc(v)}" for k, v in payload.items()]
        return "{" + ", ".join(items) + "}"


class _TextFormatter(logging.Formatter):
    def format(self, record: logging.LogRecord) -> str:
        fields = "".join(f" {k}={_str(v)}" for k, v in _extras(record).items())
        return super().format(record) + fields


def configure(env: str) -> None:
    """Logs filtrados no stdout: texto em `dev` e `test`, JSON em qualquer outro. Uma vez por
    processo; no web, rode o uvicorn com `log_config=None` (senão ele reinstala handlers)."""
    handler = logging.StreamHandler(sys.stdout)
    handler.addFilter(RedactingFilter())
    text = _TextFormatter("%(asctime)s %(levelname)s %(name)s %(message)s")
    handler.setFormatter(text if env in ("dev", "test") else _JsonFormatter())
    root = logging.getLogger()
    root.handlers = [handler]
    root.setLevel(logging.INFO)
    for name in ("uvicorn", "uvicorn.error", "uvicorn.access"):
        logger = logging.getLogger(name)
        logger.handlers, logger.propagate = [], True
