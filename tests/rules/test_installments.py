"""A-T10: competência, chave da compra e projeção de parcelas (R9, R12, ADR-07)."""

from __future__ import annotations

import itertools
from datetime import date
from decimal import Decimal
from uuid import UUID

import pytest

from finapp.rules.commitments import Parcel
from finapp.rules.installments import (
    InstallmentRef,
    competence_month,
    expected_due,
    project_future,
    purchase_key,
    spending_dates,
)


def _dias(*parcelas: tuple[int, date]) -> list[date]:
    """Counted dates of a single purchase, in the order given."""
    lista = [Parcel("LOJA", d, Decimal(10), no, 12, None, UUID(int=no)) for no, d in parcelas]
    dias = spending_dates(lista)
    return [dias[UUID(int=no)] for no, _ in parcelas]


@pytest.mark.parametrize(
    ("parcelas", "esperadas"),
    [
        # The 2nd dated in the month of the 1st, and a pending one that skips a month.
        (
            [(1, date(2026, 10, 5)), (2, date(2026, 10, 28)), (3, date(2026, 12, 28))],
            [date(2026, 10, 5), date(2026, 11, 5), date(2026, 12, 5)],
        ),
        # The bank repeats the purchase date; the order of the list does not matter.
        (
            [(3, date(2026, 11, 9)), (1, date(2026, 11, 9)), (2, date(2026, 11, 9))],
            [date(2027, 1, 9), date(2026, 11, 9), date(2026, 12, 9)],
        ),
        # Day 31: the short month does not move the following ones.
        (
            [(1, date(2027, 1, 31)), (2, date(2027, 2, 28)), (3, date(2027, 3, 28))],
            [date(2027, 1, 31), date(2027, 2, 28), date(2027, 3, 31)],
        ),
        # Without the 1st in the history: counts from the first one that is.
        (
            [(7, date(2026, 12, 20)), (8, date(2027, 1, 22))],
            [date(2026, 12, 20), date(2027, 1, 20)],
        ),
    ],
)
def test_spending_dates_uma_por_mes(
    parcelas: list[tuple[int, date]], esperadas: list[date]
) -> None:
    assert _dias(*parcelas) == esperadas


def test_spending_dates_de_compras_iguais_no_mesmo_dia() -> None:
    dia = date(2026, 10, 5)
    lista = [
        Parcel("LOJA", dia, Decimal(10), no, 2, None, UUID(int=n))
        for n, no in enumerate((1, 1, 2, 2))
    ]
    assert sorted(spending_dates(lista).values()) == [dia, dia, *[date(2026, 11, 5)] * 2]


@pytest.mark.parametrize(
    ("kind", "tx_date", "bill_due", "close_day", "esperado"),
    [
        # conta corrente: mês da transação, ignorando fatura e fechamento
        ("checking", date(2026, 3, 31), date(2026, 5, 10), 5, date(2026, 3, 1)),
        # cartão com fatura: mês do vencimento
        ("credit_card", date(2026, 3, 28), date(2026, 4, 10), 25, date(2026, 4, 1)),
        # virada de ano pela fatura
        ("credit_card", date(2026, 12, 20), date(2027, 1, 8), None, date(2027, 1, 1)),
        # sem fatura: antes do fechamento → fecha no mês, vence no seguinte
        ("credit_card", date(2026, 3, 10), None, 25, date(2026, 4, 1)),
        # compra no dia do fechamento fica na fatura que fecha
        ("credit_card", date(2026, 3, 25), None, 25, date(2026, 4, 1)),
        # depois do fechamento → fatura do mês seguinte, vence dois meses depois
        ("credit_card", date(2026, 3, 26), None, 25, date(2026, 5, 1)),
        # virada de ano pela estimativa
        ("credit_card", date(2026, 12, 28), None, 25, date(2027, 2, 1)),
        ("credit_card", date(2026, 11, 28), None, 25, date(2027, 1, 1)),
        # fechamento 31 em fevereiro vale como o último dia do mês
        ("credit_card", date(2026, 2, 28), None, 31, date(2026, 3, 1)),
        ("credit_card", date(2028, 2, 29), None, 30, date(2028, 3, 1)),
        # sem fatura e sem dia de fechamento: mês da compra
        ("credit_card", date(2026, 7, 15), None, None, date(2026, 7, 1)),
    ],
)
def test_competence_month(
    kind: str, tx_date: date, bill_due: date | None, close_day: int | None, esperado: date
) -> None:
    assert competence_month(kind, tx_date, bill_due, close_day) == esperado  # type: ignore[arg-type]


@pytest.mark.parametrize("close_day", [0, 32])
def test_competence_month_rejeita_dia_de_fechamento_invalido(close_day: int) -> None:
    with pytest.raises(ValueError, match="fechamento"):
        competence_month("credit_card", date(2026, 3, 1), None, close_day)


def test_competence_month_rejeita_tipo_desconhecido() -> None:
    with pytest.raises(ValueError, match="tipo"):
        competence_month("loan", date(2026, 3, 1), None, None)  # type: ignore[arg-type]


def _chave(no: int, tx_date: date, total: int = 12, valor: str = "-100.00") -> str:
    return purchase_key("acc-1", "LOJA EXEMPLO", Decimal(valor), total, no, tx_date)


def test_purchase_key_agrupa_parcelas_da_mesma_compra() -> None:
    k3 = _chave(3, date(2026, 3, 15))
    assert k3 == _chave(4, date(2026, 4, 15))
    assert k3 == _chave(1, date(2026, 1, 15))
    assert k3 == _chave(12, date(2026, 12, 15))
    assert len(k3) == 32
    int(k3, 16)


def test_purchase_key_virada_de_ano() -> None:
    assert _chave(2, date(2027, 1, 5)) == _chave(1, date(2026, 12, 5))


def test_purchase_key_a_vista() -> None:
    assert _chave(1, date(2026, 5, 2), total=1) != _chave(1, date(2026, 5, 2), total=2)


def test_purchase_key_normaliza_o_valor() -> None:
    assert _chave(1, date(2026, 1, 1), valor="-100") == _chave(1, date(2026, 1, 1), valor="-100.00")


@pytest.mark.parametrize(
    "outra",
    [
        purchase_key("acc-2", "LOJA EXEMPLO", Decimal("-100.00"), 12, 3, date(2026, 3, 15)),
        purchase_key("acc-1", "OUTRA LOJA", Decimal("-100.00"), 12, 3, date(2026, 3, 15)),
        purchase_key("acc-1", "LOJA EXEMPLO", Decimal("-100.01"), 12, 3, date(2026, 3, 15)),
        purchase_key("acc-1", "LOJA EXEMPLO", Decimal("-100.00"), 10, 3, date(2026, 3, 15)),
        purchase_key("acc-1", "LOJA EXEMPLO", Decimal("-100.00"), 12, 3, date(2026, 3, 16)),
    ],
)
def test_purchase_key_separa_compras_diferentes(outra: str) -> None:
    assert _chave(3, date(2026, 3, 15)) != outra


@pytest.mark.parametrize(("no", "total"), [(0, 12), (13, 12), (1, 0)])
def test_purchase_key_rejeita_parcela_invalida(no: int, total: int) -> None:
    with pytest.raises(ValueError, match="parcela"):
        purchase_key("acc-1", "LOJA", Decimal("-1"), total, no, date(2026, 1, 1))


def _ref(key: str, mes: date, no: int, total: int, valor: str = "-100") -> InstallmentRef:
    return InstallmentRef(key, mes, Decimal(valor), no, total)


def test_project_future_soma_as_parcelas_restantes_por_mes() -> None:
    refs = [
        _ref("a", date(2026, 4, 1), 3, 12),  # faltam 4..12: mai/26 a jan/27
        _ref("b", date(2026, 4, 1), 1, 3, "-50"),  # faltam 2..3: mai e jun/26
    ]
    proj = project_future(refs, date(2026, 5, 1), 3)
    assert proj == {
        date(2026, 5, 1): Decimal("-150"),
        date(2026, 6, 1): Decimal("-150"),
        date(2026, 7, 1): Decimal("-100"),
    }


def test_project_future_virada_de_ano_e_fim_da_compra() -> None:
    proj = project_future([_ref("a", date(2026, 4, 1), 3, 12)], date(2026, 12, 1), 4)
    assert proj == {
        date(2026, 12, 1): Decimal("-100"),
        date(2027, 1, 1): Decimal("-100"),  # parcela 12/12
        date(2027, 2, 1): Decimal("0"),
        date(2027, 3, 1): Decimal("0"),
    }


def test_project_future_ultima_parcela_e_a_vista_nao_projetam() -> None:
    refs = [_ref("a", date(2026, 4, 1), 12, 12), _ref("b", date(2026, 4, 1), 1, 1)]
    assert project_future(refs, date(2026, 4, 1), 3) == {
        date(2026, 4, 1): Decimal("0"),
        date(2026, 5, 1): Decimal("0"),
        date(2026, 6, 1): Decimal("0"),
    }


def test_project_future_usa_so_a_ultima_parcela_de_cada_compra() -> None:
    refs = [_ref("a", date(2026, 4, 1), 4, 6), _ref("a", date(2026, 3, 1), 3, 6)]
    assert project_future(refs, date(2026, 5, 1), 3) == {
        date(2026, 5, 1): Decimal("-100"),
        date(2026, 6, 1): Decimal("-100"),
        date(2026, 7, 1): Decimal("0"),
    }


def test_project_future_ignora_meses_antes_da_janela() -> None:
    proj = project_future([_ref("a", date(2026, 1, 1), 1, 4)], date(2026, 3, 1), 2)
    assert proj == {date(2026, 3, 1): Decimal("-100"), date(2026, 4, 1): Decimal("-100")}


def test_project_future_janela_vazia() -> None:
    assert project_future([_ref("a", date(2026, 1, 1), 1, 4)], date(2026, 3, 1), 0) == {}


def test_project_future_valida_entrada() -> None:
    with pytest.raises(ValueError, match="dia 1"):
        project_future([], date(2026, 3, 2), 1)
    with pytest.raises(ValueError, match="negativo"):
        project_future([], date(2026, 3, 1), -1)
    with pytest.raises(ValueError, match="parcela"):
        project_future([_ref("a", date(2026, 1, 1), 5, 4)], date(2026, 3, 1), 1)


def test_purchase_key_fim_de_mes_curto_fica_na_mesma_chave() -> None:
    k1 = _chave(1, date(2026, 1, 31), total=3)
    assert k1 == _chave(2, date(2026, 2, 28), total=3)
    assert k1 == _chave(3, date(2026, 3, 31), total=3)
    assert k1 == _chave(1, date(2026, 1, 28), total=3)  # dias 28..31 do mesmo mês: chave ambígua
    assert k1 != _chave(1, date(2026, 1, 27), total=3)


def test_fim_de_mes_projeta_uma_so_parcela_em_marco() -> None:
    refs = []
    for no, d in ((1, date(2026, 1, 31)), (2, date(2026, 2, 28))):
        chave = _chave(no, d, total=3)
        refs.append(_ref(chave, competence_month("checking", d, None, None), no, 3))
    assert project_future(refs, date(2026, 3, 1), 2) == {
        date(2026, 3, 1): Decimal("-100"),
        date(2026, 4, 1): Decimal("0"),
    }


def _todas_as_ordens(refs: list[InstallmentRef]) -> list[list[InstallmentRef]]:
    return [list(p) for p in itertools.permutations(refs)]


def test_project_future_duas_compras_iguais_na_mesma_chave() -> None:
    refs = [
        _ref("x", date(2026, 1, 1), 1, 3),
        _ref("x", date(2026, 2, 1), 2, 3),
        _ref("x", date(2026, 1, 1), 1, 3),
        _ref("x", date(2026, 2, 1), 2, 3),
    ]
    for ordem in _todas_as_ordens(refs):
        assert project_future(ordem, date(2026, 3, 1), 2) == {
            date(2026, 3, 1): Decimal("-200"),
            date(2026, 4, 1): Decimal("0"),
        }


def _fim_de_mes(no: int) -> InstallmentRef:
    """Sem fatura, fechamento dia 28: 1/3 em 31/01 e 2/3 em 28/02 têm competência em março."""
    d = date(2026, 1, 31) if no == 1 else date(2026, 2, 28)
    return _ref(_chave(no, d, total=3), competence_month("credit_card", d, None, 28), no, 3)


def test_project_future_fim_de_mes_com_competencia_igual() -> None:
    assert _fim_de_mes(1).competence_month == _fim_de_mes(2).competence_month == date(2026, 3, 1)
    for ordem in _todas_as_ordens([_fim_de_mes(1), _fim_de_mes(2)]):
        assert project_future(ordem, date(2026, 4, 1), 2) == {
            date(2026, 4, 1): Decimal("-100"),
            date(2026, 5, 1): Decimal("0"),
        }


def test_project_future_duas_compras_iguais_no_fim_de_mes() -> None:
    refs = [_fim_de_mes(1), _fim_de_mes(2), _fim_de_mes(1), _fim_de_mes(2)]
    for ordem in _todas_as_ordens(refs):
        assert project_future(ordem, date(2026, 4, 1), 2) == {
            date(2026, 4, 1): Decimal("-200"),
            date(2026, 5, 1): Decimal("0"),
        }


def test_project_future_chave_ambigua_com_competencias_diferentes() -> None:
    refs = [
        _ref("x", date(2026, 2, 1), 1, 3),
        _ref("x", date(2026, 3, 1), 2, 3),
        _ref("x", date(2026, 3, 1), 1, 3),
    ]
    for ordem in _todas_as_ordens(refs):
        assert project_future(ordem, date(2026, 4, 1), 2) == {
            date(2026, 4, 1): Decimal("-200"),
            date(2026, 5, 1): Decimal("0"),
        }


def test_project_future_desempata_pela_maior_competencia_de_n() -> None:
    """Duas 2/3 da mesma chave em março e abril: a base é abril, então 0 em abril e 200 em maio."""
    refs = [_ref("x", date(2026, 3, 1), 2, 3), _ref("x", date(2026, 4, 1), 2, 3)]
    for ordem in _todas_as_ordens(refs):
        assert project_future(ordem, date(2026, 4, 1), 2) == {
            date(2026, 4, 1): Decimal("0"),
            date(2026, 5, 1): Decimal("-200"),
        }


NOV10, NOV3 = date(2026, 11, 10), date(2026, 11, 3)


@pytest.mark.parametrize(
    ("tx_date", "due", "close", "expected"),
    [
        (date(2026, 11, 2), NOV10, NOV3, NOV10),
        (NOV3, NOV10, NOV3, NOV10),  # on the closing day: the bill that closes
        (date(2026, 11, 4), NOV10, NOV3, date(2026, 12, 10)),
        (date(2026, 12, 4), NOV10, NOV3, date(2027, 1, 10)),  # year change
        (date(2026, 9, 20), NOV10, NOV3, date(2026, 10, 10)),  # reference newer than the purchase
        (date(2027, 3, 20), NOV10, NOV3, date(2027, 4, 10)),  # reference much older
        (date(2026, 10, 25), date(2026, 11, 5), date(2026, 10, 25), date(2026, 11, 5)),
        (date(2026, 10, 26), date(2026, 11, 5), date(2026, 10, 25), date(2026, 12, 5)),
        (date(2027, 2, 10), date(2027, 1, 31), date(2027, 1, 21), date(2027, 2, 28)),
        (date(2026, 11, 15), date(2026, 11, 25), None, date(2026, 11, 25)),  # 10 days before
        (date(2026, 11, 16), date(2026, 11, 25), None, date(2026, 12, 25)),
        (date(2026, 11, 16), date(2026, 11, 25), date(2026, 11, 26), date(2026, 12, 25)),
    ],
)
def test_expected_due(tx_date: date, due: date, close: date | None, expected: date) -> None:
    assert expected_due(tx_date, due, close) == expected
