"""Movimentações internas (A-T11; R8, NF9, ADR-06)."""

from __future__ import annotations

from datetime import date, timedelta
from decimal import Decimal
from typing import Literal
from uuid import UUID

import pytest

from finapp.rules.internal import (
    SELF_TRANSFER_CATEGORIES,
    BillView,
    InternalMark,
    TxView,
    detect,
)

CORRENTE, POUPANCA, CARTAO, OUTRO_CARTAO, EMPRESTIMO = (UUID(int=n) for n in range(100, 105))
VENCE = date(2026, 10, 10)
FATURA = BillView(UUID(int=900), CARTAO, VENCE, Decimal("422.15"))
Kind = Literal["checking", "credit_card", "loan"]


def _tx(
    n: int,
    conta: UUID,
    valor: str,
    dia: date,
    categoria: str | None = None,
    kind: Kind = "checking",
    source: Literal["auto", "user"] | None = None,
) -> TxView:
    return TxView(UUID(int=n), conta, kind, dia, Decimal(valor), categoria, None, source)


def _cartao(n: int, valor: str, dia: date, categoria: str | None = None) -> TxView:
    return _tx(n, CARTAO, valor, dia, categoria, kind="credit_card")


def _marcas(txs: list[TxView], bills: list[BillView] | None = None) -> set[InternalMark]:
    marcas = detect(txs, [FATURA] if bills is None else bills)
    assert len(marcas) == len({m.tx_id for m in marcas})  # no máximo uma marca por transação
    return set(marcas)


def _fatura(n: int) -> InternalMark:
    return InternalMark(UUID(int=n), "bill_payment", None)


def _par(a: int, b: int) -> set[InternalMark]:
    return {
        InternalMark(UUID(int=a), "transfer", str(UUID(int=b))),
        InternalMark(UUID(int=b), "transfer", str(UUID(int=a))),
    }


def test_pagamento_total_marca_conta_corrente_e_credito_no_cartao() -> None:
    txs = [_tx(1, CORRENTE, "-422.15", VENCE - timedelta(days=1)), _cartao(2, "422.15", VENCE)]
    assert _marcas(txs) == {_fatura(1), _fatura(2)}


@pytest.mark.parametrize(
    ("dias", "interna"),
    [(-10, True), (3, True), (-11, False), (4, False)],
)
def test_janela_do_vencimento_sem_categoria(dias: int, interna: bool) -> None:
    txs = [_tx(1, CORRENTE, "-422.15", VENCE + timedelta(days=dias))]
    assert _marcas(txs) == ({_fatura(1)} if interna else set())


def test_valor_diferente_do_total_sem_categoria_nao_e_fatura() -> None:
    assert _marcas([_tx(1, CORRENTE, "-422.14", VENCE)]) == set()


def test_pagamento_parcial_pela_categoria_do_provedor() -> None:
    longe = VENCE + timedelta(days=40)
    txs = [
        _tx(1, CORRENTE, "-100.00", longe, "Credit card payment"),
        _cartao(2, "100.00", longe, "Credit card payment"),
    ]
    assert _marcas(txs) == {_fatura(1), _fatura(2)}


def test_credito_no_cartao_so_casa_com_a_fatura_do_proprio_cartao() -> None:
    outra = BillView(UUID(int=901), OUTRO_CARTAO, VENCE, Decimal("422.15"))
    assert _marcas([_cartao(2, "422.15", VENCE)], [outra]) == set()
    assert _marcas([_cartao(2, "422.15", VENCE)], [outra, FATURA]) == {_fatura(2)}


@pytest.mark.parametrize(
    "tx",
    [
        _tx(1, CORRENTE, "422.15", VENCE),  # entrada na corrente não paga fatura
        _cartao(2, "-422.15", VENCE),  # compra no cartão não é "pagamento recebido"
        _tx(3, EMPRESTIMO, "-422.15", VENCE, "Credit card payment", kind="loan"),
        _tx(4, CORRENTE, "0", VENCE, "Credit card payment"),
    ],
)
def test_sinal_ou_conta_errados_nao_pagam_fatura(tx: TxView) -> None:
    assert _marcas([tx]) == set()


def test_fatura_sem_valor_nao_casa() -> None:
    zerada = BillView(UUID(int=902), CARTAO, VENCE, Decimal("0"))
    assert _marcas([_tx(1, CORRENTE, "0", VENCE), _cartao(2, "0", VENCE)], [zerada]) == set()


def test_fatura_tem_precedencia_sobre_transferencia() -> None:
    txs = [_tx(1, CORRENTE, "-422.15", VENCE), _cartao(2, "422.15", VENCE)]
    assert {m.kind for m in _marcas(txs)} == {"bill_payment"}


def test_transferencia_entre_contas_proprias_ate_3_dias() -> None:
    dia = date(2026, 9, 12)
    txs = [_tx(1, CORRENTE, "-300.00", dia), _tx(2, POUPANCA, "300.00", dia + timedelta(days=3))]
    assert _marcas(txs) == _par(1, 2)


def test_sem_par_nao_marca() -> None:
    dia = date(2026, 9, 12)
    txs = [
        _tx(1, CORRENTE, "-300.00", dia),
        _tx(2, POUPANCA, "300.00", dia + timedelta(days=4)),  # longe demais
        _tx(3, POUPANCA, "299.99", dia),  # valor diferente
        _tx(4, CORRENTE, "300.00", dia),  # mesma conta
    ]
    assert _marcas(txs) == set()


def test_duas_transferencias_de_mesmo_valor_no_mesmo_dia() -> None:
    dia = date(2026, 9, 12)
    txs = [
        _tx(12, POUPANCA, "50.00", dia),
        _tx(2, CORRENTE, "-50.00", dia),
        _tx(11, POUPANCA, "50.00", dia),
        _tx(1, CORRENTE, "-50.00", dia),
    ]
    # Empate na distância: o menor id de débito fica com o menor id de crédito.
    assert _marcas(txs) == _par(1, 11) | _par(2, 12)
    assert _marcas(list(reversed(txs))) == _par(1, 11) | _par(2, 12)


def test_par_de_menor_distancia_vence() -> None:
    dia = date(2026, 9, 12)
    txs = [
        _tx(1, CORRENTE, "-80.00", dia),
        _tx(2, POUPANCA, "80.00", dia + timedelta(days=2)),
        _tx(3, POUPANCA, "80.00", dia - timedelta(days=1)),
    ]
    assert _marcas(txs) == _par(1, 3)


def test_desfeita_pelo_usuario_nunca_e_marcada_nem_serve_de_par() -> None:
    dia = date(2026, 9, 12)
    txs = [
        _tx(1, CORRENTE, "-300.00", dia, source="user"),
        _tx(2, POUPANCA, "300.00", dia),
        _tx(3, CORRENTE, "-422.15", VENCE, "Credit card payment", source="user"),
        _cartao(4, "422.15", VENCE),
    ]
    assert _marcas(txs) == {_fatura(4)}


def test_marca_automatica_anterior_e_recalculada() -> None:
    dia = date(2026, 9, 12)
    antiga = TxView(
        UUID(int=1), CORRENTE, "checking", dia, Decimal("-300.00"), None, "transfer", "auto"
    )
    assert _marcas([antiga, _tx(2, POUPANCA, "300.00", dia)]) == _par(1, 2)
    assert _marcas([antiga]) == set()


@pytest.mark.parametrize("categoria", SELF_TRANSFER_CATEGORIES)
@pytest.mark.parametrize("valor", ["-300.00", "300.00"])
def test_transferencia_para_si_mesmo_sem_a_outra_conta(categoria: str, valor: str) -> None:
    dia = date(2026, 9, 12)
    marca = InternalMark(UUID(int=1), "transfer", None)
    assert _marcas([_tx(1, CORRENTE, valor, dia, categoria)]) == {marca}
    assert _marcas([_tx(1, CORRENTE, valor, dia, categoria, source="user")]) == set()
    assert _marcas([_cartao(1, valor, dia, categoria)]) == set()


def test_transferencia_para_si_mesmo_prefere_a_fatura_e_o_par() -> None:
    dia, propria = date(2026, 9, 12), "Same person transfer - PIX"
    txs = [
        _tx(1, CORRENTE, "-300.00", dia, propria),
        _tx(2, POUPANCA, "300.00", dia, propria),
        _tx(3, CORRENTE, "-422.15", VENCE, propria),
        _tx(4, CORRENTE, "-70.00", dia, "Transfer - PIX"),  # para outra pessoa: é gasto
    ]
    assert _marcas(txs) == _par(1, 2) | {_fatura(3)}


def test_entrada_vazia() -> None:
    assert detect([], []) == []
