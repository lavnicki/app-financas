"""Geometria dos gráficos e partes da tela Início que não precisam do banco (A-T32b)."""

from __future__ import annotations

from datetime import UTC, datetime
from decimal import Decimal as D
from typing import Any

import pytest

from finapp.rules.networth import NetWorthItem, net_worth
from finapp.web import graficos
from finapp.web.routes.home import tem_e_deve

NOW = datetime(2026, 12, 23, tzinfo=UTC)


@pytest.mark.parametrize(
    ("valor", "total", "esperado"), [("25", "100", 25.0), ("1", "3", 33.3), ("0", "0", 0.0)]
)
def test_parte(valor: str, total: str, esperado: float) -> None:
    assert graficos.parte(D(valor), D(total)) == esperado


def test_barras_proporcionais_dentro_da_area_e_com_o_dia_de_hoje() -> None:
    bs = graficos.barras([D(0), D(50), D(100)], hoje=2)
    assert [b.altura for b in bs] == [graficos.MINIMO, 40.0, 80.0]
    assert [b.hoje for b in bs] == [False, True, False]
    assert all(b.y + b.altura == pytest.approx(graficos.ALTURA) for b in bs)
    assert bs[-1].x + bs[-1].largura <= graficos.LARGURA


def test_barras_de_mes_sem_gasto_e_de_lista_vazia() -> None:
    assert {b.altura for b in graficos.barras([D(0)] * 31)} == {graficos.MINIMO}
    assert graficos.barras([]) == []


def test_tem_menos_deve_e_o_saldo_liquido() -> None:
    def item(kind: Any, amount: str | None, missing: datetime | None = None) -> NetWorthItem:
        return NetWorthItem(
            kind=kind,
            amount=None if amount is None else D(amount),
            last_success_at=NOW,
            error_since=None,
            missing_since=missing,
        )

    itens = [
        item("checking", "1000"),
        item("checking", "-50"),  # cheque especial é dívida
        item("credit_card", "300"),
        item("credit_card", "-20"),  # cartão com crédito a favor
        item("loan", "400"),
        item("loan", None),
        item("checking", "999", NOW),
    ]
    tem, deve = tem_e_deve(itens)
    assert (tem, deve) == (D(1020), D(750))
    assert tem - deve == net_worth(itens, NOW).total


def test_curvas_na_mesma_escala_e_com_eixo_de_31_dias() -> None:
    a, b = graficos.curvas([D(50), D(50)], [D(0)] * 30 + [D(200)])
    assert a.split() == ["2.0,59.0", "12.2,40.0"]
    assert (b.split()[0], b.split()[-1]) == ("2.0,78.0", "308.0,2.0")
    assert graficos.curvas([], [D(0)]) == ["", "2.0,78.0"]
