"""Gastos por categoria e comparação entre meses (A-T17; R13)."""

from __future__ import annotations

from datetime import date, datetime
from decimal import Decimal as D
from typing import Any
from uuid import uuid4

import pytest

from finapp.rules.spending import (
    CategoryTotal,
    SpendTx,
    by_category,
    by_day,
    compare,
    is_internal_candidate,
)

MES = date(2026, 11, 1)
MERCADO, LAZER = uuid4(), uuid4()


def tx(valor: str, cat: Any = MERCADO, dia: date = date(2026, 11, 10), **kw: Any) -> SpendTx:
    campos = {"competence_month": None, "internal_kind": None, "removed_at": None} | kw
    return SpendTx(cat, D(valor), dia, **campos)


def test_exclui_internas_estornos_removidas_e_outros_meses() -> None:
    txs = [tx("-100"), tx("-50.50"), tx("-999", internal_kind="bill_payment"), tx("30")]
    txs += [tx("-999", internal_kind="transfer"), tx("-5", dia=date(2026, 10, 31))]
    txs += [tx("-70", removed_at=datetime(2026, 11, 11))]
    assert by_category(txs, MES) == [CategoryTotal(MERCADO, D("150.50"), 2)]


def test_mes_do_cartao_segue_competencia_e_ordena_por_gasto() -> None:
    na_fatura_de_novembro = tx("-80", dia=date(2026, 10, 28), competence_month=MES)
    na_fatura_de_dezembro = tx("-60", competence_month=date(2026, 12, 1))
    assert [c.total for c in by_category([na_fatura_de_novembro, na_fatura_de_dezembro], MES)] == [
        80
    ]
    r = by_category([tx("-10"), tx("-20", cat=LAZER), tx("-5", cat=None)], MES)
    assert [c.total for c in r] == [20, 10, 5]


def test_by_day_usa_a_data_da_compra_e_nao_a_competencia() -> None:
    dezembro = date(2026, 12, 1)
    txs = [
        tx("-80", dia=date(2026, 11, 1), competence_month=dezembro),  # cartão: vence em dezembro
        tx("-20", dia=date(2026, 11, 30)),
        tx("-5", dia=date(2026, 11, 30)),
        tx("-60", dia=date(2026, 10, 28), competence_month=MES),  # compra de outubro
        tx("-1", dia=date(2026, 11, 2), internal_kind="transfer"),
        tx("9", dia=date(2026, 11, 2)),
        tx("-1", dia=date(2026, 11, 2), removed_at=datetime(2026, 11, 3)),
    ]
    dias = by_day(txs, date(2026, 11, 15))
    assert (len(dias), dias[0], dias[29], sum(dias)) == (30, 80, 25, 105)


@pytest.mark.parametrize(("mes", "n"), [(date(2027, 2, 1), 28), (date(2028, 2, 1), 29), (MES, 30)])
def test_by_day_tem_um_valor_por_dia_do_mes(mes: date, n: int) -> None:
    assert by_day([], mes) == [D(0)] * n


def test_by_day_cobre_o_dia_31() -> None:
    dias = by_day([tx("-7", dia=date(2026, 12, 31))], date(2026, 12, 1))
    assert (len(dias), dias[30], sum(dias)) == (31, 7, 7)
    cartao = [tx("-9", dia=date(2027, 1, 31), competence_month=date(2027, 2, 1))]
    assert by_day(cartao, date(2027, 1, 1))[30] == 9
    assert sum(by_day(cartao, date(2027, 2, 1))) == 0


def test_compare_variacao_e_categoria_ausente() -> None:
    a = [CategoryTotal(MERCADO, D(100), 1), CategoryTotal(LAZER, D(40), 1)]
    b = [CategoryTotal(MERCADO, D(150), 2)]
    d = {x.category_id: x for x in compare(a, b)}
    assert (d[MERCADO].change, d[MERCADO].pct) == (50, 50)
    assert (d[LAZER].b, d[LAZER].change) == (0, -40)
    assert compare([], b)[0].pct is None


@pytest.mark.parametrize(
    ("categoria", "esperado"),
    [("Credit card payment", True), ("Transfer - PIX", True), ("Same person transfer - TED", True),
     ("Third-party transfers", False), ("Groceries", False), (None, False)],
)  # fmt: skip
def test_candidata_a_interna(categoria: str | None, esperado: bool) -> None:
    assert is_internal_candidate(categoria) is esperado
