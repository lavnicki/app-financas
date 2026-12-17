"""Gastos por categoria e comparação entre meses (A-T17; R13)."""

from __future__ import annotations

from datetime import date, datetime
from decimal import Decimal
from uuid import uuid4

from finapp.rules.spending import (
    CategoryTotal,
    SpendTx,
    by_category,
    compare,
    is_internal_candidate,
)

MES = date(2026, 11, 1)
MERCADO, LAZER = uuid4(), uuid4()


def tx(valor: str, cat=MERCADO, dia=date(2026, 11, 10), comp=None, kind=None, removed=None):  # type: ignore[no-untyped-def]
    return SpendTx(cat, Decimal(valor), dia, comp, kind, removed)


def test_exclui_internas_estornos_removidas_e_outros_meses() -> None:
    txs = [
        tx("-100"),
        tx("-50.50"),
        tx("-999", kind="bill_payment"),
        tx("-999", kind="transfer"),
        tx("30"),  # estorno (valor positivo)
        tx("-70", removed=datetime(2026, 11, 11)),
        tx("-5", dia=date(2026, 10, 31)),
    ]
    assert by_category(txs, MES) == [CategoryTotal(MERCADO, Decimal("150.50"), 2)]


def test_mes_do_cartao_segue_competencia() -> None:
    compra_de_outubro_na_fatura_de_novembro = tx(
        "-80", dia=date(2026, 10, 28), comp=date(2026, 11, 1)
    )
    compra_de_novembro_na_fatura_de_dezembro = tx(
        "-60", dia=date(2026, 11, 28), comp=date(2026, 12, 1)
    )
    r = by_category(
        [compra_de_outubro_na_fatura_de_novembro, compra_de_novembro_na_fatura_de_dezembro], MES
    )
    assert [(c.total) for c in r] == [Decimal(80)]


def test_ordem_do_maior_para_o_menor() -> None:
    r = by_category([tx("-10"), tx("-20", cat=LAZER), tx("-5", cat=None)], MES)
    assert [c.total for c in r] == [20, 10, 5]


def test_compare_variacao_e_categoria_ausente() -> None:
    a = [CategoryTotal(MERCADO, Decimal(100), 1), CategoryTotal(LAZER, Decimal(40), 1)]
    b = [CategoryTotal(MERCADO, Decimal(150), 2)]
    d = {x.category_id: x for x in compare(a, b)}
    assert (d[MERCADO].change, d[MERCADO].pct) == (50, 50)
    assert (d[LAZER].b, d[LAZER].change) == (0, -40)
    novo = {x.category_id: x for x in compare([], b)}[MERCADO]
    assert novo.pct is None


def test_candidata_a_interna() -> None:
    assert is_internal_candidate("Credit card payment")
    assert is_internal_candidate("Transfer - PIX")
    assert is_internal_candidate("Same person transfer - TED")
    assert not is_internal_candidate("Third-party transfers")
    assert not is_internal_candidate("Groceries")
    assert not is_internal_candidate(None)
