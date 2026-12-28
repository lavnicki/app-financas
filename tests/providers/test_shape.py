"""`shape` não deixa passar nenhum valor (A-T8, RK2)."""

from __future__ import annotations

import json
import re
from collections.abc import Iterator
from pathlib import Path
from typing import Any

import httpx
import pytest
import respx

from finapp.cli import main
from finapp.providers.shape import CHAVE_OMITIDA, shape

FIXTURES = Path(__file__).resolve().parents[1] / "fixtures" / "pluggy"
SEGREDO = "Nome Exemplo 42"
DATAS = {"str:data", "str:instante com fuso", "str:instante sem fuso"}
TIPOS = {"bool", "int", "float", "null", "ausente", "outro", "str"} | DATAS
ENDPOINTS = {"accounts", "transactions_checking", "transactions_card", "bills", "loans"}


def _folhas(obj: Any) -> Iterator[Any]:
    if isinstance(obj, dict):
        for valor in obj.values():
            yield from _folhas(valor)
    elif isinstance(obj, list):
        for item in obj:
            yield from _folhas(item)
    else:
        yield obj


@pytest.mark.parametrize("arquivo", sorted(FIXTURES.glob("*.json")), ids=lambda p: p.stem)
def test_nenhum_valor_das_fixtures_sobrevive(arquivo: Path) -> None:
    forma = shape(json.loads(arquivo.read_text(encoding="utf-8")))
    folhas = list(_folhas(forma))
    assert folhas
    assert {tipo for folha in folhas for tipo in folha.split("|")} <= TIPOS


@pytest.mark.parametrize(
    ("valor", "tipo"),
    [
        ("Mercado Exemplo", "str"),
        ("", "str"),
        ("12345678901", "str"),
        ("2026-12-01", "str:data"),
        ("2026-12-01T03:00:00.000Z", "str:instante com fuso"),
        ("2026-12-01T03:00:00-03:00", "str:instante com fuso"),
        ("2026-12-01T03:00:00", "str:instante sem fuso"),
        ("2026-12-01 Mercado Exemplo", "str"),
        (True, "bool"),
        (7, "int"),
        (7.5, "float"),
        (None, "null"),
        (b"x", "outro"),
    ],
)
def test_folha_vira_o_nome_do_tipo(valor: object, tipo: str) -> None:
    assert shape(valor) == tipo


def test_lista_vira_um_elemento_com_a_uniao_dos_itens() -> None:
    registros = [
        {"amount": 1, "creditCardMetadata": None},
        {"amount": 1.5, "creditCardMetadata": {"installmentNumber": 2}, "merchant": "x"},
    ]
    assert shape(registros) == [
        {
            "amount": "float|int",
            "creditCardMetadata": {"<um de>": [{"installmentNumber": "int"}, "null"]},
            "merchant": "ausente|str",
        }
    ]
    assert shape([]) == []
    assert shape([[None, {"id": 1}], [{"id": "x"}]]) == [[{"<um de>": [{"id": "int|str"}, "null"]}]]


@pytest.mark.parametrize("nome", sorted(ENDPOINTS))
def test_todo_campo_das_fixtures_esta_na_lista(nome: str) -> None:
    corpo = json.loads((FIXTURES / f"{nome}.json").read_text(encoding="utf-8"))
    assert CHAVE_OMITIDA not in json.dumps(shape(corpo["results"]), ensure_ascii=False)


@pytest.fixture
def pluggy() -> Iterator[respx.MockRouter]:
    """A Pluggy com as fixtures, uma conta de tipo desconhecido e dados que o mapeamento recusa."""

    def ler(nome: str) -> Any:
        return json.loads((FIXTURES / f"{nome}.json").read_text(encoding="utf-8"))

    contas, cartao = ler("accounts"), ler("transactions_card")
    contas["results"] = [
        *(c for c in contas["results"] if c["type"] in ("BANK", "CREDIT")),
        {"id": "conta-outra", "type": "TIPO_NOVO", "name": SEGREDO},
    ]
    cartao["results"].append(
        {"id": 7, "date": "31/12/2026", "merchant": {SEGREDO: {"ClienteExemplo42": SEGREDO}}}
    )
    corrente = ler("transactions_checking")

    def transacoes(request: httpx.Request) -> httpx.Response:
        conta = request.url.params["accountId"]
        tipo = next(c["type"] for c in contas["results"] if c["id"] == conta)
        assert tipo != "TIPO_NOVO"
        corpo = cartao if tipo == "CREDIT" else corrente
        return httpx.Response(200, json={"results": corpo["results"], "next": None})

    with respx.mock(base_url="https://api.pluggy.ai") as router:
        router.post("/auth").respond(json={"apiKey": "chave-1"})
        router.get("/accounts").respond(json=contas)
        router.get("/v2/transactions").mock(side_effect=transacoes)
        router.get("/bills").respond(json=ler("bills"))
        router.get("/loans").respond(json=ler("loans"))
        yield router


def test_comando_grava_so_a_forma_mesmo_fora_do_mapeamento(
    pluggy: respx.MockRouter,
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    monkeypatch.setenv("FINAPP_PLUGGY_CLIENT_ID", "cid")
    monkeypatch.setenv("FINAPP_PLUGGY_CLIENT_SECRET", "csecret")
    monkeypatch.delenv("FINAPP_DB_URL", raising=False)  # the command does without the database
    saida = tmp_path / "saida"
    assert main(["dump-shape", "--item", "item-exemplo-1", "--out", str(saida)]) == 0
    textos = {p.stem: p.read_text(encoding="utf-8") for p in saida.iterdir()}
    assert set(textos) == ENDPOINTS
    assert all(json.loads(t) for t in textos.values())  # every reading was made
    tela = capsys.readouterr()
    for texto in (*textos.values(), tela.out, tela.err):
        assert not re.search("exemplo|cid|csecret|conta-outra", texto, re.IGNORECASE)
    cartao = json.loads(textos["transactions_card"])[0]
    assert cartao["id"] == "int|str"
    assert cartao["date"] == "str|str:instante com fuso"
    assert CHAVE_OMITIDA in textos["transactions_card"]


def test_erro_diz_qual_leitura_falhou_sem_o_id(
    pluggy: respx.MockRouter,
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    monkeypatch.setenv("FINAPP_PLUGGY_CLIENT_ID", "cid")
    monkeypatch.setenv("FINAPP_PLUGGY_CLIENT_SECRET", "csecret")
    pluggy.get("/loans").respond(status_code=500)
    argv = ["dump-shape", "--item", "item-exemplo-1", "--out", str(tmp_path / "saida")]
    assert main(argv) == 1
    erro = capsys.readouterr().err
    assert "(loans)" in erro
    assert "exemplo" not in erro
    assert not (tmp_path / "saida").exists()
