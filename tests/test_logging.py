"""A-T28c: logs estruturados sem dados sensíveis (NF15). Todos os dados aqui são fictícios."""

from __future__ import annotations

import hashlib
import json
import logging
import time
from collections.abc import Callable, Iterator
from types import TracebackType
from typing import Any
from uuid import UUID, uuid4

import pytest

from finapp.logging import RedactingFilter, configure

PROVIDER_ID = "3f2b8c1e-9a47-4d2b-8e11-5c7a0d9f1234"
RUN_ID = UUID("11111111-2222-4333-8444-555555555555")
EMAIL = "fulana@exemplo.test"
DESC = "PADARIA FICTICIA"
SEGREDOS = ("fulana", "FICTICIA", PROVIDER_ID, RUN_ID.hex, "1200", "12,34")
R = "[redacted]"  # literal da especificação, não a constante do módulo
ENVS = ["prod", "dev"]
log = logging.getLogger("finapp.teste")


@pytest.fixture(autouse=True)
def _restaura_logging() -> Iterator[None]:
    loggers = [logging.getLogger(n) for n in ("", "uvicorn", "uvicorn.error", "uvicorn.access")]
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
    # em `dev`, o `asctime` (ex.: "12:00:12,345") pode conter um segredo por acaso: só o resto conta
    corpo = saida.out if saida.out.startswith("{") else saida.out.split(" ", 2)[-1]
    for segredo in SEGREDOS:
        assert segredo not in corpo
    return saida.out.removesuffix("\n")


def _confere(
    capsys: Any, env: str, emitir: Callable[[], None], mensagem: str, campos: Any = None,
    nome: str = "finapp.teste", nivel: str = "INFO",
) -> None:  # fmt: skip
    """Compara a saída inteira: em `prod`, o JSON; em `dev`, a linha sem o `asctime`."""
    saida = _saida(capsys, env, emitir)
    if env == "prod":
        base = {"severity": nivel, "message": mensagem, "event": None, "run_id": None}
        esperado = base | (campos or {})
        lido = json.loads(saida)
        assert lido == esperado
        # `2.0 == 2` e `False == 0`: confere também o tipo exato de cada valor
        assert {k: type(v) for k, v in lido.items()} == {k: type(v) for k, v in esperado.items()}
    else:  # "<data> <hora> INFO finapp.teste <mensagem> k=v ..."
        texto = "".join(f" {k}={v}" for k, v in (campos or {}).items())
        assert saida.split(" ", 2)[2] == f"{nivel} {nome} {mensagem}{texto}"


# Subclasses com conteúdo válido: o tipo exato é exigido, então todas são redigidas.
_Int, _Float = type("_Int", (int,), {}), type("_Float", (float,), {})
_Str, _UUID = type("_Str", (str,), {}), type("_UUID", (UUID,), {})


class _Explode:
    def __str__(self) -> str:
        raise RuntimeError(DESC)

    __bool__ = __len__ = __str__


SINAIS = "Ok. a, b: c; d! e? (f) g'h - i/j É"
FORA = [*'7٣@%$#_=+*"`\\{}[]\t\xa0\n']  # um caractere por caso
U = uuid4().hex
MENSAGENS: list[tuple[object, tuple[object, ...], str]] = [
    ("sincronização concluída", (), "sincronização concluída"), (SINAIS, (), SINAIS),
    *[(m, (), R) for m in ("antes R$ - 1200 depois", "pagou 12,34", "contato loja@exemplo.test")],
    *[(m, (), R) for m in ("x [redacted] y", "a %s b", "quantia 一二三", "antes " + U + U + "fim")],
    ("saldo %d reais", (120000,), R), ("texto", ({"a": 1},), R), ("texto", ({},), R),
    (42, (), R), (_Str("texto"), (), R), (ValueError(DESC), (), R),
    *[(f"a{c}b", (), R) for c in FORA],
]  # fmt: skip


@pytest.mark.parametrize("env", ENVS)
@pytest.mark.parametrize(("msg", "args", "esperado"), MENSAGENS)
def test_mensagem(capsys: Any, env: str, msg: Any, args: Any, esperado: str) -> None:
    emitir = lambda: log.info(msg, *args, extra={"count": 3})  # noqa: E731
    _confere(capsys, env, emitir, esperado, {"count": 3})


NOMES = [(n, n) for n in ("finapp", "finapp.sync", "finapp.sync_runner.x2")]
NOMES += [(n, R) for n in ("finapp.sync\n", "uvicorn", "finapp.Sync", "finapp.2x", "finappx")]
NOMES += [(f"finapp.{EMAIL}", R), ("finapp.padaria ficticia", R)]


@pytest.mark.parametrize("env", ENVS)
@pytest.mark.parametrize(("nome", "esperado"), NOMES)
def test_nome_do_logger(capsys: Any, env: str, nome: str, esperado: str) -> None:
    _confere(capsys, env, lambda: logging.getLogger(nome).info("x"), "x", nome=esperado)


def test_carimbo_de_hora_nao_conta_como_segredo(
    capsys: Any, monkeypatch: pytest.MonkeyPatch
) -> None:
    # 1699999992 s ≡ 12 (mod 60) e 345 ms: o `asctime` sai "…:12,345", que contém "12,34"
    monkeypatch.setattr(time, "time_ns", lambda: 1_699_999_992_345_000_000)  # 3.13+
    monkeypatch.setattr(time, "time", lambda: 1_699_999_992.345)  # 3.12
    _confere(capsys, "dev", lambda: log.info("ok"), "ok")


def _hash(valor: str) -> str:
    return hashlib.sha256(valor.encode("utf-8")).hexdigest()[:8]


EXTRAS: list[tuple[str, object, object]] = [
    ("event", "sync.run.done", "sync.run.done"),
    *[("event", v, R) for v in ("total12.34", "sync.done\n", DESC, "a" * 65, "x-y", None, 1)],
    *[("status", v, v) for v in (100, 200, 599, "ok", "error", "partial", "running", "skipped")],
    *[("status", v, R) for v in (DESC, "OK", 99, 600, True, 200.0)],
    *[("count", v, v) for v in (0, 3)],
    *[("count", v, R) for v in (-1, True, 1.5, "3", None)],
    *[("duration_ms", v, e) for v, e in ((7, 7), (2.5, 2), (2.6, 3), (0.0, 0))],
    *[("duration_ms", v, R) for v in (-1, -0.5, True, float("nan"), float("inf"), "7")],
    ("run_id", 5, 5),
    *[("run_id", v, str(RUN_ID)) for v in (RUN_ID, str(RUN_ID).upper(), RUN_ID.hex)],
    *[("run_id", v, R) for v in (True, -1, 1.5, "5", DESC, EMAIL, None)],
    *[("connection_ref", v, _hash(str(v))) for v in (PROVIDER_ID, 42, None)],
    ("connection_ref", _Explode(), R),
    # subclasses com conteúdo válido, em cada chave em que o tipo exato seria aceito
    *[(k, _Int(200), R) for k in ("status", "count", "duration_ms", "run_id")],
    *[(k, _Str(v), R) for k, v in (("event", "e"), ("status", "ok"), ("run_id", str(RUN_ID)))],
    ("duration_ms", _Float(2.0), R), ("run_id", _UUID(str(RUN_ID)), R),
]  # fmt: skip


@pytest.mark.parametrize("env", ENVS)
@pytest.mark.parametrize(("campo", "valor", "esperado"), EXTRAS)
def test_extra(capsys: Any, env: str, campo: str, valor: Any, esperado: Any) -> None:
    emitir = lambda: log.info("x", extra={campo: valor})  # noqa: E731
    _confere(capsys, env, emitir, "x", {campo: esperado})


@pytest.mark.parametrize("env", ENVS)
@pytest.mark.parametrize("campo", ["count", "duration_ms", "run_id"])
@pytest.mark.parametrize("digitos", [4300, 4301, 10000])  # `str(int)` lança acima de 4300
def test_inteiro_grande(capsys: Any, env: str, campo: str, digitos: int) -> None:
    saida = _saida(capsys, env, lambda: log.info("x", extra={campo: 10 ** (digitos - 1)}))
    numero = "1" + "0" * (digitos - 1)  # no JSON, número sem aspas: `parse_int` só recebe números
    ok = env == "prod" and json.loads(saida, parse_int=lambda s: ("i", s))[campo] == ("i", numero)
    assert ok or (env == "dev" and saida.endswith(f" x {campo}={numero}"))


FORA_DA_LISTA = [{"description": DESC}, {"amount": 1200}, {EMAIL: 1}, {7: DESC}]
FORA_DA_LISTA += [{"description": DESC, "amount": 1200, EMAIL: 1}]


@pytest.mark.parametrize("env", ENVS)
@pytest.mark.parametrize("extra", FORA_DA_LISTA)
def test_chave_fora_da_lista_some_com_o_valor(capsys: Any, env: str, extra: Any) -> None:
    emitir = lambda: log.info("x", extra={"event": "e", **extra, "count": 3})  # noqa: E731
    _confere(capsys, env, emitir, "x", {"event": "e", R: R, "count": 3})  # ordem de inserção


PluggyError = type("PluggyError", (Exception,), {})


def _exc_info(
    erro: BaseException, causa: Any = None, arquivo: str = "C:\\app\\runner.py", funcao: str = "run"
) -> tuple[type[BaseException], BaseException, TracebackType | None]:
    """Dois frames fictícios: `<arquivo>:10 em <funcao>` chama `pluggy.py:20 em _enviar`."""
    ns: dict[str, Any] = {}
    exec(compile("\n" * 19 + "def _enviar(e, c): raise e from c", "/srv/pluggy.py", "exec"), ns)
    exec(compile("\n" * 9 + "def run(e, c): _enviar(e, c)", arquivo, "exec"), ns)
    ns["run"].__code__ = ns["run"].__code__.replace(co_name=funcao)
    try:
        ns["run"](erro, causa)
    except BaseException as e:
        tb = e.__traceback__
        return type(e), e, tb.tb_next if tb else None  # sem o frame deste helper
    raise AssertionError


FRAMES = "\n  em runner.py:10 em run\n  em pluggy.py:20 em _enviar\n"  # o exemplo literal
ERRO_EXOTICO = type("ErroÇ", (Exception,), {})
EXCECOES: list[tuple[Callable[[], Any], str]] = [
    (lambda: _exc_info(PluggyError(f"{DESC} {EMAIL}")), f"{FRAMES}PluggyError: {R}"),
    (lambda: _exc_info(PluggyError(DESC), KeyError(EMAIL)), f"{FRAMES}PluggyError: {R}"),
    (lambda: _exc_info(ExceptionGroup(EMAIL, [ValueError(DESC)])), f"{FRAMES}ExceptionGroup: {R}"),
    (
        lambda: _exc_info(ERRO_EXOTICO(DESC), None, "/srv/fulana@exemplo.test", "fulana silva"),
        f"\n  em {R}:10 em {R}\n  em pluggy.py:20 em _enviar\n{R}: {R}",
    ),
]  # fmt: skip


@pytest.mark.parametrize("env", ENVS)
@pytest.mark.parametrize(("exc_info", "esperado"), EXCECOES)
def test_excecao_so_com_tipo_arquivo_linha_e_funcao(
    capsys: Any, env: str, exc_info: Any, esperado: str
) -> None:
    emitir = lambda: log.error("falha na rodada", exc_info=exc_info())  # noqa: E731
    _confere(capsys, env, emitir, "falha na rodada" + esperado.removesuffix("\n"), nivel="ERROR")


@pytest.mark.parametrize("env", ENVS)
def test_stack_info_e_descartado(capsys: Any, env: str) -> None:
    _confere(capsys, env, lambda: log.info("x", stack_info=True), "x")


@pytest.mark.parametrize("env", ENVS)
def test_sem_excecao_a_mensagem_nao_muda(capsys: Any, env: str) -> None:
    _confere(capsys, env, lambda: log.exception("x"), "x", nivel="ERROR")  # fora de um `except`


@pytest.mark.parametrize("env", ENVS)
def test_falha_do_filtro_cai_no_ultimo_recurso(capsys: Any, env: str) -> None:
    def emitir() -> None:
        registro = log.makeRecord(log.name, logging.ERROR, "f", 1, "x", (),
                                  _exc_info(PluggyError(EMAIL)), extra={"event": "e"})  # fmt: skip
        registro.args = _Explode()  # type: ignore[assignment]  # avaliar os args lança
        registro.stack_info = DESC
        log.handle(registro)

    _confere(capsys, env, emitir, R, nome=R, nivel="ERROR")


@pytest.mark.parametrize(("env", "texto"), [("dev", 1), ("test", 1), ("prod", 0), ("staging", 0)])
def test_formato_por_ambiente(capsys: Any, env: str, texto: int) -> None:
    saida = _saida(capsys, env, lambda: log.info("x"))
    assert saida.startswith("{") != texto


def test_uvicorn_passa_pelo_filtro(capsys: pytest.CaptureFixture[str]) -> None:
    uvicorn = logging.getLogger("uvicorn.access")
    uvicorn.addHandler(logging.StreamHandler())
    uvicorn.propagate = False
    saida = _saida(capsys, "dev", lambda: uvicorn.warning("GET %s %d", f"/x?e={EMAIL}", 200))
    assert saida.split(" ", 2)[2] == f"WARNING {R} {R}"


def test_registro_ja_filtrado_nao_e_reprocessado() -> None:
    registro = log.makeRecord(log.name, logging.INFO, "f", 1, "oi", (), None,
                              extra={"connection_ref": PROVIDER_ID})  # fmt: skip
    filtro = RedactingFilter()
    assert filtro.filter(registro)
    assert filtro.filter(registro)
    assert registro.getMessage() == "oi"
    assert registro.__dict__["connection_ref"] == _hash(PROVIDER_ID)
