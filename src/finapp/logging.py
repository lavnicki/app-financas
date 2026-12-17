"""Logs estruturados sem dados sensíveis (NF15; design, "Observabilidade").

Chamadores: mensagem em texto fixo (sem f-string, `format` ou concatenação), logger estático
(`finapp.<módulo>`), número e contexto só em `extra` (chaves de `_EXTRAS`). Nenhum argumento
é interpolado: cada marcador `%...` vira `[redacted]`. Limite do filtro: no texto fixo ele só
reconhece UUID, e-mail, valor com `R$` e número com 2 casas; uma descrição embutida no texto
não é reconhecida, por isso é proibida aos chamadores.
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

_SIGN = r"(?:[-+]\s*)?"
_SENSITIVE = tuple(
    re.compile(p)
    for p in (
        r"[\w.!#$%&'*+/=?^`{|}~-]+(?:@|%40)[\w-]+(?:\.[\w-]+)+",  # (b) e-mail, parte local RFC
        r"[0-9a-fA-F]{8}(?:-[0-9a-fA-F]{4}){3}-[0-9a-fA-F]{12}|[0-9a-fA-F]{32,}",  # (a) UUID
        _SIGN + r"R\$\s*" + _SIGN + r"\d(?:[\d.,]*\d)?",  # (c) valor com R$
        _SIGN + r"\d+(?:[.,]\d{3})*[.,]\d{2}(?!\d)",  # (d) número com 2 casas
    )
)
# Marcador completo: %[(nome)][flags][largura][.precisão][hlL]tipo
_MARKER = re.compile(
    r"%(?:\((?P<key>[^)]*)\))?[#0 +-]*(?P<w>\*|\d+)?(?:\.(?P<p>\*|\d*))?[hlL]?"
    r"(?P<t>[diouxXeEfFgGcrsa%])"
)
_EVENT = re.compile(r"[a-z][a-z0-9_.]{0,63}")
_STATUS = frozenset({"ok", "error", "partial", "running", "skipped"})
_EXTRAS = frozenset({"event", "status", "count", "duration_ms", "run_id", "connection_ref"})
_DONE = object()  # marca de registro já tratado, comparada por identidade
# Atributos que todo LogRecord tem; o que sobrar no registro veio de `extra`.
_STANDARD = frozenset(vars(logging.makeLogRecord({}))) | {"message", "asctime", "taskName"}


def _redact(text: str) -> str:
    for pattern in _SENSITIVE:
        text = pattern.sub(REDACTED, text)
    return text


def _message(msg: object, args: object) -> str:
    """Troca cada marcador por `[redacted]`, sem nunca interpolar nem consultar os argumentos."""
    if type(msg) is not str:  # subclasse de str pode redefinir `%` e `__str__`
        return REDACTED
    if not args:  # sem argumentos o logging não interpola: o texto sai como está
        return _redact(msg)
    parts, start, used, named = [], 0, 0, False
    while (i := msg.find("%", start)) >= 0:
        m = _MARKER.match(msg, i)
        stars = 0 if m is None else (m["w"] == "*") + (m["p"] == "*")  # `*` consome +1 argumento
        if m is None or (m["t"] == "%" and m.end() - i != 2) or (m["key"] is not None and stars):
            return REDACTED  # marcador inválido (`*` só existe no modo posicional)
        parts += [msg[start:i], "%" if m["t"] == "%" else REDACTED]
        if m["t"] != "%":
            named, used = (True, used) if m["key"] is not None else (named, used + 1 + stars)
        start = m.end()
    if type(args) is tuple and len(args) == 1 and isinstance(args[0], Mapping):
        args = args[0]  # mapa vazio: o logging não o desembrulha, mas é o mesmo caso
    if isinstance(args, Mapping):  # o logging desembrulha um único Mapping
        fits = (named and not used) or (not named and used == 1)
    else:
        fits = type(args) is tuple and not named and used == len(args)
    return _redact("".join([*parts, msg[start:]])) if fits else REDACTED


def _extra_value(key: str, value: object) -> object:
    if key == "connection_ref":  # sempre o hash, mesmo que passem o id do provedor
        try:  # `str()` chama o `__str__` do objeto, que pode lançar
            return hashlib.sha256(str(value).encode("utf-8")).hexdigest()[:8]
        except Exception:
            return REDACTED
    if type(value) is int:  # tipo exato: nem `bool` nem subclasse (com `__str__` próprio)
        ok = 100 <= value < 600 if key == "status" else key != "event" and value >= 0
        return value if ok else REDACTED
    if type(value) is float and key == "duration_ms" and math.isfinite(value) and value >= 0:
        return round(value)
    if type(value) is str and key == "event" and _EVENT.fullmatch(value):
        return value if _redact(value) == value else REDACTED  # formatos sensíveis vencem
    if type(value) is str and key == "status":
        return value if value in _STATUS else REDACTED
    if (type(value) is str or type(value) is UUID) and key == "run_id":
        try:
            return str(UUID(str(value)))
        except ValueError:
            return REDACTED
    return REDACTED


def _frames(tb: TracebackType | None) -> str:
    # Só metadados do frame: nem o código-fonte (pode ter literais) nem o texto da exceção.
    return "".join(
        f'  File "{_redact(f.f_code.co_filename)}", line {lineno}, in {f.f_code.co_name}\n'
        for f, lineno in traceback.walk_tb(tb)
    )


def _scrub(record: logging.LogRecord) -> None:
    message = _message(record.msg, record.args)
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
    # A chave também é impressa: fora da lista (ou se não for texto), vira `[redacted]`.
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
        except Exception:  # último recurso: nada do registro original sobra
            for key in [k for k in vars(record) if k not in _STANDARD]:
                del record.__dict__[key]
            record.msg, record.args, record.name = REDACTED, None, REDACTED
            record.exc_info = record.exc_text = record.stack_info = None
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
    """Logs filtrados no stdout: texto em `dev`/`test`, JSON no resto. Uma vez por processo;
    no web, rode o uvicorn com `log_config=None` (senão ele reinstala handlers sem o filtro)."""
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
