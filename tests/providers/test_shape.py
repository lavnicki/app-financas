"""`shape` não deixa passar nenhum valor (A-T8, RK2)."""

from __future__ import annotations

import datetime as dt
import json
from collections.abc import Iterator
from pathlib import Path
from typing import Any

import pytest

from finapp.providers.fake import FakeProvider
from finapp.providers.shape import CHAVE_OMITIDA, collect, shape

FIXTURES = Path(__file__).resolve().parents[1] / "fixtures" / "pluggy"
TIPOS = {
    "bool",
    "int",
    "float",
    "null",
    "ausente",
    "outro",
    "str",
    "str:data",
    "str:instante com fuso",
    "str:instante sem fuso",
}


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
        {"valor": 1, "cartao": None},
        {"valor": 1.5, "cartao": {"parcela": 2}, "extra": "x"},
    ]
    assert shape(registros) == [
        {
            "valor": "float|int",
            "cartao": {"<um de>": [{"parcela": "int"}, "null"]},
            "extra": "ausente|str",
        }
    ]
    assert shape([]) == []
    assert shape([[1], ["x"], []]) == [["int|str"]]


@pytest.mark.parametrize("chave", ["pessoa@exemplo.test", "123.456", "0f8a-22", "Nome Exemplo"])
def test_chave_com_cara_de_dado_e_omitida(chave: str) -> None:
    assert shape({chave: 1, "id": "x"}) == {CHAVE_OMITIDA: "int", "id": "str"}


def test_collect_separa_cartao_e_conta_corrente() -> None:
    item = json.loads((FIXTURES / "item.json").read_text(encoding="utf-8"))["id"]
    brutos = collect(FakeProvider(FIXTURES), [item], dt.date(2000, 1, 1))
    for nome, registros in brutos.items():
        esperado = json.loads((FIXTURES / f"{nome}.json").read_text(encoding="utf-8"))["results"]
        assert sorted(r["id"] for r in registros) == sorted(r["id"] for r in esperado)
