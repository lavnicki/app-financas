"""A-T10: competência, chave da compra e projeção de parcelas (R9, R12, ADR-07)."""

from __future__ import annotations

from datetime import date
from decimal import Decimal

import pytest

from finapp.rules.installments import (
    InstallmentRef,
    competence_month,
    project_future,
    purchase_key,
)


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
