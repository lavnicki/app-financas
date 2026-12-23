"""Tela Parcelas (R12, A-T34a), com os repositórios trocados por dados fictícios."""

from __future__ import annotations

import uuid
from collections.abc import Iterator
from datetime import date
from decimal import Decimal as D
from typing import Any

import pytest
from fastapi.testclient import TestClient

import finapp.web.main as main
from finapp.db.repos import accounts, transactions
from finapp.web import deps
from finapp.web.routes import installments

AZUL, VERDE, SUMIU = (uuid.UUID(int=n) for n in (1, 2, 3))
FATURA = uuid.UUID(int=9)


def _novo(cls: Any, **campos: Any) -> Any:
    return cls.model_construct(**(dict.fromkeys(cls.model_fields) | campos))


def _tx(conta: uuid.UUID, loja: str, no: int, total: int, valor: str, bill: Any = None) -> Any:
    return _novo(
        transactions.Transaction, account_id=conta, merchant_norm=loja, date=date(2026, 12, 5),
        amount=D(valor), installment_no=no, installment_total=total, bill_id=bill,
    )  # fmt: skip


@pytest.fixture
def dados(monkeypatch: pytest.MonkeyPatch) -> Iterator[dict[str, list[Any]]]:
    d: dict[str, list[Any]] = {"txs": [], "contas": []}
    for id, nome in ((AZUL, "Cartão Azul"), (VERDE, "Cartão Verde"), (SUMIU, "Cartão Antigo")):
        faltou = date(2026, 1, 1) if id == SUMIU else None
        campos = {"id": id, "name": nome, "kind": "credit_card", "missing_since": faltou}
        d["contas"].append(_novo(accounts.AccountView, **campos))
    fatura = _novo(accounts.Bill, id=FATURA, due_date=date(2027, 1, 10), total_amount=D(1))
    monkeypatch.setattr(accounts, "list_accounts", lambda c: d["contas"])
    monkeypatch.setattr(accounts, "list_bills", lambda c, a: [fatura] if a == AZUL else [])
    monkeypatch.setattr(transactions, "list_installments", lambda c: d["txs"])
    ov = main.app.dependency_overrides
    ov[deps.current_user] = lambda: deps.CurrentUser(id=uuid.UUID(int=7))
    ov[deps.db_session] = lambda: object()
    ov[installments.hoje] = lambda: date(2026, 12, 23)
    yield d
    ov.clear()


def _html() -> str:
    r = TestClient(main.app).get("/parcelas")
    assert r.status_code == 200
    return " ".join(r.text.split())


def test_por_mes_por_cartao_e_por_compra(dados: dict[str, list[Any]]) -> None:
    dados["txs"] = [
        _tx(AZUL, "GELADEIRA", 9, 10, "-200", FATURA),  # janeiro e fevereiro
        _tx(VERDE, "<b>TENIS</b>", 1, 3, "-50"),  # janeiro a março
        _tx(SUMIU, "SUMIU", 1, 9, "-999"),
    ]
    html = _html()
    assert '<p class="numero" id="total">R$ 550,00</p>' in html
    assert "até março de 2027" in html
    assert '<span>janeiro de 2027</span> <span class="valor">R$ 250,00</span>' in html
    assert "Cartão Azul: R$ 200,00 · Cartão Verde: R$ 50,00" in html
    assert '<span>março de 2027</span> <span class="valor">R$ 50,00</span>' in html
    assert "9 de 10 em janeiro · R$ 200,00 por mês · Cartão Azul" in html
    assert '<span class="valor">R$ 400,00</span><small>termina em 02/2027</small>' in html
    assert html.index("TENIS") < html.index("GELADEIRA")  # a que mais demora primeiro
    assert "<b>TENIS" not in html
    assert "SUMIU" not in html
    assert 'href="/parcelas" aria-current="page"' in html


def test_um_cartao_so_nao_repete_o_nome_e_vazia(dados: dict[str, list[Any]]) -> None:
    assert "Nenhuma compra parcelada a pagar" in _html()
    dados["txs"] = [_tx(VERDE, "LOJA", 1, 2, "-50")]
    assert "Cartão Verde" not in _html()


def test_depois_de_seis_meses_fica_recolhido_e_cartoes_de_mesmo_nome(
    dados: dict[str, list[Any]],
) -> None:
    dados["contas"][1].name = "Cartão Azul"
    provisoria = uuid.UUID(int=99)  # sem vencimento: vale como lançamento sem fatura
    dados["txs"] = [_tx(AZUL, "A", 1, 1, "-7", FATURA), _tx(VERDE, "B", 1, 8, "-50", provisoria)]
    html = _html()
    assert "Cartão Azul: R$ 7,00 · Cartão Azul: R$ 50,00" in html
    assert html.index("junho de 2027") < html.index("Meses seguintes (2)")
    assert html.index("Meses seguintes (2)") < html.index("<span>julho de 2027")
