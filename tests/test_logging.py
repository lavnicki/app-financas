"""A-T28: logs estruturados sem dados sensíveis (NF15). Todos os dados aqui são fictícios."""

from __future__ import annotations

import hashlib
import json
import logging
from collections.abc import Callable, Iterator
from decimal import Decimal
from uuid import UUID

import pytest

from finapp.logging import REDACTED, configure

PROVIDER_ID = "3f2b8c1e-9a47-4d2b-8e11-5c7a0d9f1234"
RUN_ID = UUID("11111111-2222-4333-8444-555555555555")
EMAIL = "fulana@example.com"
DESC = "PADARIA FICTICIA LTDA"

Emit = Callable[[], list[str]]


@pytest.fixture(autouse=True)
def _restaura_logging() -> Iterator[None]:
    nomes = ("", "uvicorn", "uvicorn.error", "uvicorn.access")
    loggers = [logging.getLogger(n) for n in nomes]
    antes = [(lg.handlers[:], lg.level, lg.propagate) for lg in loggers]
    yield
    for lg, (handlers, level, propagate) in zip(loggers, antes, strict=True):
        lg.handlers, lg.propagate = handlers, propagate
        lg.setLevel(level)


def _prod(capsys: pytest.CaptureFixture[str]) -> Emit:
    """Chamada dentro do teste: numa fixture, o handler pegaria o stdout da fase de setup."""
    configure("prod")
    return lambda: capsys.readouterr().out.splitlines()


log = logging.getLogger("finapp.teste")


def _um(emit: Emit) -> dict[str, object]:
    (linha,) = emit()
    saida: dict[str, object] = json.loads(linha)
    return saida


def test_campos_do_json(capsys: pytest.CaptureFixture[str]) -> None:
    prod = _prod(capsys)
    log.warning("sync terminou", extra={"event": "sync.end", "run_id": RUN_ID, "count": 3})
    assert _um(prod) == {
        "severity": "WARNING",
        "message": "sync terminou",
        "event": "sync.end",
        "run_id": str(RUN_ID),
        "count": 3,
    }


@pytest.mark.parametrize(
    "sensivel",
    [
        "R$ 1.234,56",
        "R$50",
        "-89,90",
        "1234.56",
        "1,234.56",
        EMAIL,
        "fulana%40example.com",
        PROVIDER_ID,
    ],
)
def test_texto_sensivel_na_mensagem_sai_redigido(
    capsys: pytest.CaptureFixture[str], sensivel: str
) -> None:
    prod = _prod(capsys)
    log.info(f"falhou em {sensivel} agora")
    assert _um(prod)["message"] == f"falhou em {REDACTED} agora"


@pytest.mark.parametrize("valor", [DESC, EMAIL, 12.5, Decimal("10"), ValueError(DESC), [DESC]])
def test_argumentos_nao_inteiros_saem_redigidos(
    capsys: pytest.CaptureFixture[str], valor: object
) -> None:
    prod = _prod(capsys)
    log.info("transacao %s de %d", valor, 7)
    assert _um(prod)["message"] == f"transacao {REDACTED} de 7"


def test_formato_que_nao_aceita_redigido_nao_vaza(capsys: pytest.CaptureFixture[str]) -> None:
    prod = _prod(capsys)
    log.info("total %.2f", 98765.4)
    assert _um(prod)["message"] == f"total %.2f {REDACTED}"


def test_mensagem_que_nao_e_texto_sai_redigida(capsys: pytest.CaptureFixture[str]) -> None:
    prod = _prod(capsys)
    log.error(ValueError(DESC))
    assert _um(prod)["message"] == REDACTED


def test_extra_fora_da_allowlist_sai_redigido(capsys: pytest.CaptureFixture[str]) -> None:
    prod = _prod(capsys)
    log.info("x", extra={"description": DESC, "amount": 1234, "severity": "segredo"})
    saida = _um(prod)
    assert saida["description"] == saida["amount"] == REDACTED
    assert saida["severity"] == "INFO"


def test_allowlist_tambem_valida_os_valores(capsys: pytest.CaptureFixture[str]) -> None:
    prod = _prod(capsys)
    campos = ("event", "run_id", "count", "duration_ms", "status")
    log.info("x", extra=dict.fromkeys(campos, DESC))
    saida = _um(prod)
    assert [saida[c] for c in campos] == [REDACTED] * len(campos)


def test_valores_validos_da_allowlist_passam(capsys: pytest.CaptureFixture[str]) -> None:
    prod = _prod(capsys)
    log.info("x", extra={"duration_ms": 12.34, "status": "ok", "run_id": str(RUN_ID)})
    saida = _um(prod)
    assert (saida["duration_ms"], saida["status"], saida["run_id"]) == (12, "ok", str(RUN_ID))


def test_connection_ref_vira_hash_curto(capsys: pytest.CaptureFixture[str]) -> None:
    prod = _prod(capsys)
    log.info("x", extra={"connection_ref": PROVIDER_ID})
    esperado = hashlib.sha256(PROVIDER_ID.encode()).hexdigest()[:8]
    assert _um(prod)["connection_ref"] == esperado


def test_traceback_sem_o_texto_da_excecao(capsys: pytest.CaptureFixture[str]) -> None:
    prod = _prod(capsys)
    try:
        raise KeyError(f"{DESC} {EMAIL}")
    except KeyError:
        log.exception("sync falhou")
    mensagem = str(_um(prod)["message"])
    assert mensagem.startswith("sync falhou\n")
    assert "test_traceback_sem_o_texto_da_excecao" in mensagem
    assert mensagem.endswith(f"KeyError: {REDACTED}")
    assert EMAIL not in mensagem


def test_uvicorn_passa_pelo_filtro(capsys: pytest.CaptureFixture[str]) -> None:
    uvicorn = logging.getLogger("uvicorn.access")
    uvicorn.addHandler(logging.StreamHandler())
    uvicorn.propagate = False
    configure("prod")
    uvicorn.warning("GET %s %d", f"/x?email={EMAIL}", 200)
    saida = capsys.readouterr()
    assert json.loads(saida.out)["message"] == f"GET {REDACTED} 200"
    assert saida.err == ""


def test_dev_e_texto_redigido_e_configure_nao_duplica(
    capsys: pytest.CaptureFixture[str],
) -> None:
    configure("dev")
    configure("dev")
    log.info("oi %s", EMAIL, extra={"event": "teste", "description": DESC})
    (linha,) = capsys.readouterr().out.splitlines()
    assert f"INFO finapp.teste oi {REDACTED}" in linha
    assert "event=teste" in linha
    assert f"description={REDACTED}" in linha
    assert EMAIL not in linha
    assert DESC not in linha


def test_extra_com_a_chave_do_marcador_nao_desliga_o_filtro(
    capsys: pytest.CaptureFixture[str],
) -> None:
    prod = _prod(capsys)
    log.info("x", extra={"_redacted": True, "description": DESC})
    saida = _um(prod)
    assert saida["description"] == REDACTED
    assert "_redacted" not in saida


@pytest.mark.parametrize("campo", ["event", "status"])
@pytest.mark.parametrize("valor", ["abcdef12-9a47-4d2b-8e11-5c7a0d9f1234", "total12.34"])
def test_token_com_padrao_sensivel_sai_redigido(
    capsys: pytest.CaptureFixture[str], campo: str, valor: str
) -> None:
    prod = _prod(capsys)
    log.info("x", extra={campo: valor})
    assert _um(prod)[campo] == REDACTED


def test_traceback_e_stack_sem_codigo_fonte(capsys: pytest.CaptureFixture[str]) -> None:
    prod = _prod(capsys)
    try:
        raise ValueError("literal@example.com")
    except ValueError:
        log.exception("falhou", stack_info=True)  # literal@example.com PADARIA
    mensagem = str(_um(prod)["message"])
    assert "test_traceback_e_stack_sem_codigo_fonte" in mensagem
    assert "Stack (most recent call last):" in mensagem
    for trecho in ("literal", "PADARIA", "raise ", "log.exception"):
        assert trecho not in mensagem
