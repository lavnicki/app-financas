"""A-T28: logs estruturados sem dados sensíveis (NF15). Todos os dados aqui são fictícios."""

from __future__ import annotations

import hashlib
import json
import logging
from collections.abc import Callable, Iterator, Mapping
from decimal import Decimal
from typing import Any
from uuid import UUID

import pytest

from finapp.logging import REDACTED, RedactingFilter, configure

PROVIDER_ID = "3f2b8c1e-9a47-4d2b-8e11-5c7a0d9f1234"
RUN_ID = UUID("11111111-2222-4333-8444-555555555555")
EMAIL = "fulana@example.com"
DESC = "PADARIA FICTICIA LTDA"
CHAVE = "teste@example.invalid"
SEGREDOS = ("fulana", "teste@", "example.", "PADARIA", PROVIDER_ID, "literal")
R = REDACTED
log = logging.getLogger("finapp.teste")


@pytest.fixture(autouse=True)
def _restaura_logging() -> Iterator[None]:
    nomes = ("", "uvicorn", "uvicorn.error", "uvicorn.access")
    loggers = [logging.getLogger(n) for n in nomes]
    antes = [(lg.handlers[:], lg.level, lg.propagate) for lg in loggers]
    yield
    for lg, (handlers, level, propagate) in zip(loggers, antes, strict=True):
        lg.handlers, lg.propagate = handlers, propagate
        lg.setLevel(level)


def _linha(capsys: pytest.CaptureFixture[str], env: str, emitir: Callable[[], None]) -> str:
    """Configura dentro do teste (numa fixture, o handler pegaria o stdout do setup)."""
    configure(env)
    emitir()
    saida = capsys.readouterr()
    assert saida.err == ""  # erro dentro do logging vai para o stderr ("--- Logging error ---")
    (linha,) = saida.out.splitlines()
    for segredo in SEGREDOS:
        assert segredo not in linha
    return linha


def _json(capsys: pytest.CaptureFixture[str], emitir: Callable[[], None]) -> dict[str, Any]:
    saida: dict[str, Any] = json.loads(_linha(capsys, "prod", emitir))
    return saida


class _IntComTexto(int):
    def __str__(self) -> str:
        return DESC

    __repr__ = __str__


class _TextoMalicioso(str):
    def __mod__(self, _: object) -> str:
        return DESC


class _Explode:
    def __str__(self) -> str:
        raise RuntimeError(DESC)

    __repr__ = __str__


class _MapaQueLanca(Mapping[str, object]):
    def __getitem__(self, key: str) -> object:
        raise RuntimeError(DESC)

    def __len__(self) -> int:
        return 1

    def __iter__(self) -> Iterator[str]:
        raise RuntimeError(DESC)


def test_campos_do_json(capsys: pytest.CaptureFixture[str]) -> None:
    extra = {"event": "sync.end", "run_id": RUN_ID, "count": 3}
    assert _json(capsys, lambda: log.warning("sync terminou", extra=extra)) == {
        "severity": "WARNING",
        "message": "sync terminou",
        **extra,
        "run_id": str(RUN_ID),
    }


SENSIVEIS = ["R$ 1.234,56", "R$50", "-89,90", "1234.56", "1,234.56", EMAIL, "fulana%40example.com"]


@pytest.mark.parametrize("sensivel", [*SENSIVEIS, PROVIDER_ID])
def test_texto_sensivel_na_mensagem(capsys: pytest.CaptureFixture[str], sensivel: str) -> None:
    saida = _json(capsys, lambda: log.info(f"falhou em {sensivel} agora"))
    assert saida["message"] == f"falhou em {R} agora"


@pytest.mark.parametrize(
    ("msg", "args", "esperado"),
    [
        *[("t %s de %d", (v, 7), f"t {R} de 7") for v in (DESC, EMAIL, 12.5, Decimal("10"))],
        *[("t %s de %d", (v, 7), f"t {R} de 7") for v in (ValueError(DESC), [DESC])],
        ("v %s %r %s %s", (_IntComTexto(5), _IntComTexto(6), True, None), f"v {R} '{R}' True None"),
        ("%(a)s %(b)d", ({"a": {"x": EMAIL}, "b": 3},), f"{R} 3"),
        ("x %s", (_Explode(),), f"x {R}"),
        *[(f, (10**30, 1), f"{f} {R}") for f in ("total %.2f", "c %c", "c %*d", "c %(k)s")],
        (ValueError(DESC), (), R),
        (_TextoMalicioso("ok %s"), (1,), R),
        ("%(a)s", (_MapaQueLanca(),), R),  # falha inesperada: o registro inteiro sai redigido
    ],
)
def test_mensagem_e_argumentos(
    capsys: pytest.CaptureFixture[str], msg: object, args: tuple[object, ...], esperado: str
) -> None:
    extra = {"description": DESC}
    assert _json(capsys, lambda: log.info(msg, *args, extra=extra))["message"] == esperado


@pytest.mark.parametrize(
    "extra",
    [
        {"description": DESC, "amount": 1234, "severity": "segredo", "_redacted": True},
        {CHAVE: 1, DESC: 2, PROVIDER_ID: 3},
        {1: DESC},
        {("tupla", EMAIL): DESC, None: DESC},
    ],
)
def test_chave_fora_da_allowlist_some_com_o_valor(
    capsys: pytest.CaptureFixture[str], extra: dict[Any, object]
) -> None:
    saida = _json(capsys, lambda: log.info("x", extra=extra))
    assert saida == {"severity": "INFO", "message": "x", "event": None, "run_id": None, R: R}
    linha = _linha(capsys, "dev", lambda: log.info("x", extra={"event": "e", **extra}))
    assert linha.endswith(f" INFO finapp.teste x event=e {R}={R}")


UUID_LETRA = "abcdef12-9a47-4d2b-8e11-5c7a0d9f1234"  # `run_id` aceita UUID: é o nosso
RUINS = [DESC, "total12.34", UUID_LETRA, {"x": EMAIL}, [EMAIL], _IntComTexto(5), _Explode()]
RUINS += [_TextoMalicioso("ok"), float("nan"), float("inf"), True, "12", Decimal("1.5")]
CAMPOS = ["event", "run_id", "count", "duration_ms", "status"]


@pytest.mark.parametrize(
    ("campo", "valor"),
    [(c, v) for c in CAMPOS for v in RUINS if (c, v) != ("run_id", UUID_LETRA)],
)
def test_allowlist_tambem_valida_os_valores(
    capsys: pytest.CaptureFixture[str], campo: str, valor: object
) -> None:
    assert _json(capsys, lambda: log.info("x", extra={campo: valor}))[campo] == R
    assert _linha(capsys, "dev", lambda: log.info("x", extra={campo: valor})).endswith(f"={R}")


def test_valores_validos_da_allowlist_passam(capsys: pytest.CaptureFixture[str]) -> None:
    extra = {"duration_ms": 12.34, "status": "ok", "run_id": str(RUN_ID), "event": None}
    saida = _json(capsys, lambda: log.info("x", extra=extra))
    assert (saida["duration_ms"], saida["status"], saida["run_id"]) == (12, "ok", str(RUN_ID))
    extra = {"duration_ms": 7, "status": 200, "count": 0, "run_id": 5}
    saida = _json(capsys, lambda: log.info("x", extra=extra))
    assert {k: saida[k] for k in extra} == extra
    assert saida["event"] is None


@pytest.mark.parametrize("valor", [PROVIDER_ID, _Explode()])
def test_connection_ref_vira_hash_curto(capsys: pytest.CaptureFixture[str], valor: object) -> None:
    esperado = hashlib.sha256(PROVIDER_ID.encode()).hexdigest()[:8] if valor == PROVIDER_ID else R
    saida = _json(capsys, lambda: log.info("x", extra={"connection_ref": valor}))
    assert saida["connection_ref"] == esperado


def test_traceback_e_stack_sem_texto_causa_nem_codigo(capsys: pytest.CaptureFixture[str]) -> None:
    def emitir() -> None:
        try:
            try:
                raise ValueError(EMAIL)
            except ValueError as causa:
                raise KeyError(f"{DESC} {EMAIL}") from causa  # literal@example.com
        except KeyError:
            log.exception("sync falhou", stack_info=True)  # literal@example.com PADARIA

    mensagem = str(_json(capsys, emitir)["message"])
    assert mensagem.startswith("sync falhou\n")
    assert mensagem.count("emitir") == 2
    assert f"KeyError: {R}\nStack (most recent call last):" in mensagem
    assert not any(t in mensagem for t in ("ValueError", "raise ", "log.exception"))


def test_uvicorn_passa_pelo_filtro(capsys: pytest.CaptureFixture[str]) -> None:
    uvicorn = logging.getLogger("uvicorn.access")
    uvicorn.addHandler(logging.StreamHandler())
    uvicorn.propagate = False
    saida = _json(capsys, lambda: uvicorn.warning("GET %s %d", f"/x?email={EMAIL}", 200))
    assert saida["message"] == f"GET {R} 200"


def test_dev_e_texto_redigido_e_configure_nao_duplica(capsys: pytest.CaptureFixture[str]) -> None:
    configure("dev")
    linha = _linha(capsys, "dev", lambda: log.info("oi %s", EMAIL, extra={"event": "teste"}))
    assert linha.endswith(f" INFO finapp.teste oi {R} event=teste")
    linha = _linha(capsys, "dev", lambda: logging.getLogger(f"finapp.{EMAIL}").info("x"))
    assert linha.endswith(f" INFO {R} x")  # o nome do logger também é impresso


def test_registro_ja_filtrado_nao_e_reprocessado() -> None:
    registro = log.makeRecord(log.name, logging.INFO, "f", 1, "oi %s", (EMAIL,), None)
    filtro = RedactingFilter()
    assert filtro.filter(registro)
    assert registro.getMessage() == f"oi {R}"
    registro.msg = "mudou"
    assert filtro.filter(registro)
    assert registro.getMessage() == "mudou"
