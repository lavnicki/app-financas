"""A-T28b: logs estruturados sem dados sensíveis (NF15). Todos os dados aqui são fictícios."""

from __future__ import annotations

import hashlib
import json
import logging
import re
from collections.abc import Callable, Iterator
from decimal import Decimal
from typing import Any
from uuid import UUID

import pytest

from finapp.logging import REDACTED, RedactingFilter, configure

PROVIDER_ID = "3f2b8c1e-9a47-4d2b-8e11-5c7a0d9f1234"
RUN_ID = UUID("11111111-2222-4333-8444-555555555555")
EMAIL = "fulana@exemplo.test"
DESC = "PADARIA FICTICIA"
SEGREDOS = ("fulana", "compras", "ficticia", "PADARIA", PROVIDER_ID, RUN_ID.hex, "1200", "1.234")
R = REDACTED
ENVS = ["prod", "dev"]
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


def _saida(capsys: pytest.CaptureFixture[str], env: str, emitir: Callable[[], None]) -> str:
    configure(env)  # dentro do teste: numa fixture, o handler pegaria o stdout do setup
    emitir()
    saida = capsys.readouterr()
    assert saida.err == ""  # erro dentro do logging vai para o stderr ("--- Logging error ---")
    for segredo in SEGREDOS:
        assert segredo not in saida.out
    return saida.out.rstrip("\n")


def _confere(capsys: Any, env: str, emitir: Callable[[], None], mensagem: str, campos: Any) -> None:
    """Compara a linha inteira: mensagem e campos de `extra`, em JSON (`prod`) ou texto (`dev`)."""
    linha = _saida(capsys, env, emitir)
    if env == "prod":
        base = {"severity": "INFO", "message": mensagem, "event": None, "run_id": None}
        assert json.loads(linha) == base | campos
    else:  # "<data> <hora> INFO finapp.teste <mensagem> k=v ..."
        texto = "".join(f" {k}={v}" for k, v in campos.items())
        assert linha.split(" ", 2)[2] == f"INFO finapp.teste {mensagem}{texto}"


class _Int(int):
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


MENSAGENS: list[tuple[object, tuple[object, ...], str]] = [
    ("saldo %d", (120000,), f"saldo {R}"),
    ("saldo %d reais", ("x",), f"saldo {R} reais"),
    ("dados %s", ({DESC: 1},), f"dados {R}"),
    ("dados %r", ({DESC: 1},), f"dados {R}"),
    ("antes %(ausente)s depois", ({"outro": 1},), f"antes {R} depois"),
    ("antes %(loja)s depois", ({"loja": DESC},), f"antes {R} depois"),
    ("antes %(ausente)s depois", ({},), f"antes {R} depois"),  # mapa vazio fica numa tupla
    ("%(PADARIA FICTICIA)d", ({DESC: "x"},), R),
    ("a %s b %s", (1,), R), ("c %*d", (4, 7), f"c {R}"), ("c %*d", (7,), R),
    ("c %-*.*f fim", (9, 2, 1200), f"c {R} fim"),
    ("100%% de %s", (EMAIL,), f"100% de {R}"),
    ("t %s, %s, %s, %d", (EMAIL, DESC, Decimal("12.34"), _Int(5)), f"t {R}, {R}, {R}, {R}"),
    ("x %(a)s %s", ({"a": 1},), R),  # nomeado misturado com posicional
    ("x %(a)s", (1, 2), R),  # nomeado sem um único Mapping
    ("x %(a)*d", ({"a": 1},), R),
    ("x %y %s", (1,), R), ("x %s %", (1,), R), ("x %5% %s", (1,), R),  # marcador inválido
    ("antes %(a(b))s depois", ({"a(b)": 1},), f"antes {R} depois"),  # parênteses balanceados
    *[(f, ({"a": 1},), R) for f in ("antes %(a(b)s depois", "x %(a)", "x %(")],
    ("a %-08.3f %#x % d %+d %ld %.*f %%", (1, 2, 3, 4, 5, 6, 7), f"a {' '.join([R] * 6)} %"),
    ("%(a)s %% %(b)r", ({},), f"{R} % {R}"),
    ("sem marcador", (EMAIL,), R), (ValueError(DESC), (), R), (_TextoMalicioso("ok %s"), (1,), R),
    ("fixo %s %d", (), "fixo %s %d"),  # sem argumentos o logging não interpola
]  # fmt: skip
LOCAIS = ['"loja ficticia"', '"a\\"b c"', "compras%loja", "fulana.da.silva", "a!#$&'*+/=?^`{|}~-"]
DOMINIOS = [f"{s}{d}" for s in ("@", "%40") for d in ("sub-x.exemplo.test", "[192.0.2.1]")]
SENSIVEIS = [
    "R$ - 1200", "R$ 1.234,56", "R$50", "-R$ 5", "- R$5", "R$-5", "+ R$ 5", "R$+5",
    "-89,90", "- 89,90", "+1234.56", "1,234.56", "1.234,56", "1234,56",
    *[local + dominio for local in LOCAIS for dominio in DOMINIOS],
    PROVIDER_ID, PROVIDER_ID.upper(), RUN_ID.hex, RUN_ID.hex.upper(),
]  # fmt: skip
MENSAGENS += [(f"pagou {s} na loja", (), f"pagou {R} na loja") for s in SENSIVEIS]
COLADOS = [  # o texto colado antes e depois fica intacto
    *[(f"x{v}fim", f"x{R}fim") for v in ("R$-5", "12.34", PROVIDER_ID, RUN_ID.hex)],
    (f"id {RUN_ID.hex.upper()}fim", f"id {R}fim"), (f"fatura{RUN_ID.hex} fim", f"fatura{R} fim"),
    (f"a({EMAIL})b", f"a({R})b"), ('antes"loja"%40exemplo.test.', f"antes{R}."),
    (f"x 0{RUN_ID.hex} y", f"x {R} y"),  # solto dos dois lados, sem saber qual dígito sobra
]  # fmt: skip
MENSAGENS += [(t, (), e) for t, e in COLADOS]


@pytest.mark.parametrize("env", ENVS)
@pytest.mark.parametrize(("msg", "args", "esperado"), MENSAGENS)
def test_mensagem_completa(capsys: Any, env: str, msg: Any, args: Any, esperado: str) -> None:
    emitir = lambda: log.info(msg, *args, extra={"count": 3})  # noqa: E731
    _confere(capsys, env, emitir, esperado, {"count": 3})


def _hash(valor: str) -> str:
    return hashlib.sha256(valor.encode("utf-8")).hexdigest()[:8]


EXTRAS: list[tuple[str, object, object]] = [
    ("event", "sync.run.done", "sync.run.done"),
    *[("event", v, R) for v in ("total12.34", DESC, "Sync.x", "a" * 65, "x-y", None, 1)],
    *[("status", v, v) for v in (100, 200, 599, "ok", "error", "partial", "running", "skipped")],
    *[("status", v, R) for v in (DESC, "OK", 99, 600, True, _Int(200), 200.0)],
    *[("count", v, v) for v in (0, 3)],
    *[("count", v, R) for v in (-1, True, _Int(5), 1.5, "3", None)],
    *[("duration_ms", v, e) for v, e in ((7, 7), (2.5, 2), (12.6, 13), (0.0, 0))],
    *[("duration_ms", v, R) for v in (-1, -0.5, True, _Int(5), float("nan"), Decimal("1.5"))],
    ("run_id", 5, 5),
    *[("run_id", v, str(RUN_ID)) for v in (RUN_ID, str(RUN_ID).upper(), RUN_ID.hex)],
    *[("run_id", v, R) for v in (True, _Int(5), -1, 1.5, DESC, EMAIL, None)],
    *[("connection_ref", v, _hash(str(v))) for v in (PROVIDER_ID, 42, None)],
    ("connection_ref", _Explode(), R),
]


@pytest.mark.parametrize("env", ENVS)
@pytest.mark.parametrize(("campo", "valor", "esperado"), EXTRAS)
def test_extra(capsys: Any, env: str, campo: str, valor: Any, esperado: Any) -> None:
    emitir = lambda: log.info("x", extra={campo: valor})  # noqa: E731
    _confere(capsys, env, emitir, "x", {campo: esperado})


@pytest.mark.parametrize("env", ENVS)
@pytest.mark.parametrize("extra", [{"description": DESC}, {"amount": 1200}, {EMAIL: 1}, {"x": 1}])
def test_chave_fora_da_lista_some_com_o_valor(capsys: Any, env: str, extra: Any) -> None:
    emitir = lambda: log.info("x", extra={"event": "e", **extra})  # noqa: E731
    _confere(capsys, env, emitir, "x", {"event": "e", R: R})


@pytest.mark.parametrize("env", ENVS)
def test_excecao_e_stack_so_com_tipo_arquivo_linha_e_funcao(capsys: Any, env: str) -> None:
    def emitir() -> None:
        try:
            try:
                raise ValueError(EMAIL)
            except ValueError as causa:
                raise KeyError(f"{DESC} {EMAIL}") from causa  # fulana PADARIA
        except KeyError:
            log.exception("sync falhou", stack_info=True)  # fulana PADARIA

    saida = _saida(capsys, env, emitir)
    mensagem = json.loads(saida)["message"] if env == "prod" else saida.split(" ", 4)[4]
    frame = r'\n  File "[^"\n]+", line \d+, in [^\n]+'
    esperado = rf"sync falhou{frame}\nKeyError: {re.escape(R)}\nStack \(most recent call last\):"
    assert re.fullmatch(f"{esperado}({frame})+", mensagem)
    assert mensagem.count("in emitir") == 2


@pytest.mark.parametrize("email", [EMAIL, "compras%loja@exemplo.test"])
def test_nome_do_logger_e_redigido(capsys: pytest.CaptureFixture[str], email: str) -> None:
    linha = _saida(capsys, "dev", lambda: logging.getLogger(f"finapp.{email}").info("x"))
    assert linha.split(" ", 2)[2] == f"INFO {R} x"  # o ponto entra na parte local


def test_uvicorn_passa_pelo_filtro(capsys: pytest.CaptureFixture[str]) -> None:
    uvicorn = logging.getLogger("uvicorn.access")
    uvicorn.addHandler(logging.StreamHandler())
    uvicorn.propagate = False
    saida = _saida(capsys, "prod", lambda: uvicorn.warning("GET %s %d", f"/x?e={EMAIL}", 200))
    assert json.loads(saida)["message"] == f"GET {R} {R}"


def test_registro_ja_filtrado_nao_e_reprocessado() -> None:
    registro = log.makeRecord(log.name, logging.INFO, "f", 1, "oi %s", (EMAIL,), None)
    filtro = RedactingFilter()
    assert filtro.filter(registro)
    assert registro.getMessage() == f"oi {R}"
    registro.msg = "mudou"
    assert filtro.filter(registro)
    assert registro.getMessage() == "mudou"
