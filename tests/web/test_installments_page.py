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
FATURA, DEZEMBRO, PROVISORIA = (uuid.UUID(int=n) for n in (9, 10, 11))


def _novo(cls: Any, **campos: Any) -> Any:
    return cls.model_construct(**(dict.fromkeys(cls.model_fields) | campos))


def _tx(conta: uuid.UUID, loja: str, no: int, total: int, valor: str, bill: Any = None) -> Any:
    return _novo(
        transactions.Transaction, id=uuid.uuid4(), account_id=conta, merchant_norm=loja,
        date=date(2026, 12, 5), amount=D(valor), installment_no=no, installment_total=total,
        bill_id=bill,
    )  # fmt: skip


@pytest.fixture
def dados(monkeypatch: pytest.MonkeyPatch) -> Iterator[dict[str, list[Any]]]:
    d: dict[str, list[Any]] = {"txs": [], "contas": [], "pagos": []}
    d["faturas"] = [
        _novo(accounts.Bill, id=FATURA, account_id=AZUL, due_date=date(2027, 1, 10)),
        _novo(accounts.Bill, id=DEZEMBRO, account_id=VERDE, due_date=date(2026, 12, 28)),
        _novo(accounts.Bill, id=PROVISORIA, account_id=VERDE, due_date=None),
    ]
    for id, nome in ((AZUL, "Cartão Azul"), (VERDE, "Cartão Verde"), (SUMIU, "Cartão Antigo")):
        faltou = date(2026, 1, 1) if id == SUMIU else None
        campos = {"id": id, "name": nome, "kind": "credit_card", "missing_since": faltou}
        campos["provider_account_id"] = f"cartao-000{id.int}"
        d["contas"].append(_novo(accounts.AccountView, **campos))
    monkeypatch.setattr(accounts, "list_accounts", lambda c: d["contas"])
    monkeypatch.setattr(
        accounts, "list_bills", lambda c, a: [b for b in d["faturas"] if b.account_id == a]
    )
    monkeypatch.setattr(transactions, "list_installments", lambda c: d["txs"])
    monkeypatch.setattr(transactions, "list_active_from", lambda c, desde: d["pagos"])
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
        _tx(VERDE, "<b>TENIS</b>", 1, 4, "-50", DEZEMBRO),  # dezembro a março
        _tx(SUMIU, "SUMIU", 1, 9, "-999"),
    ]
    html = _html()
    assert '<p class="numero" id="total">R$ 600,00</p>' in html
    assert "até março de 2027" in html
    for mes, valor, cartoes in (
        ("dezembro de 2026", "50", "Cartão Verde: R$ 50,00"),
        ("janeiro de 2027", "250", "Cartão Azul: R$ 200,00 · Cartão Verde: R$ 50,00"),
        ("fevereiro de 2027", "250", "Cartão Azul: R$ 200,00 · Cartão Verde: R$ 50,00"),
        ("março de 2027", "50", "Cartão Verde: R$ 50,00"),
    ):
        inicio = html.index(f'<span>{mes}</span> <span class="valor">R$ {valor},00</span>')
        assert f"<small>{cartoes}</small>" in html[inicio : html.index("</div>", inicio)]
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


def test_cartoes_de_mesmo_nome_se_distinguem_no_mes_e_na_compra(
    dados: dict[str, list[Any]],
) -> None:
    dados["contas"][1].name = "Cartão Azul"
    dados["txs"] = [_tx(AZUL, "A", 1, 1, "-7", FATURA), _tx(VERDE, "B", 1, 2, "-50", DEZEMBRO)]
    html = _html()
    assert "<small>Cartão Azul (0002): R$ 50,00</small>" in html  # dezembro: só um deles
    assert "Cartão Azul (0001): R$ 7,00 · Cartão Azul (0002): R$ 50,00" in html
    assert "por mês · Cartão Azul (0001)" in html
    assert "por mês · Cartão Azul (0002)" in html
    dados["contas"][0].provider_account_id = "azul-1234"
    dados["contas"][1].provider_account_id = "verde-1234"  # mesmo final: mostra mais do id
    html = _html()
    assert "<small>Cartão Azul (e-1234): R$ 50,00</small>" in html
    assert "por mês · Cartão Azul (l-1234)" in html
    assert "por mês · Cartão Azul (e-1234)" in html


def test_fatura_provisoria_vale_como_sem_fatura_e_o_setimo_mes_recolhe(
    dados: dict[str, list[Any]],
) -> None:
    dados["txs"] = [_tx(VERDE, "B", 1, 8, "-50", PROVISORIA)]
    html = _html()
    assert "1 de 8 em janeiro" in html  # depois da fatura listada, de dezembro
    assert html.index("junho de 2027") < html.index("Meses seguintes (2)")
    assert html.index("Meses seguintes (2)") < html.index("<span>julho de 2027")
    dados["txs"] = [_tx(VERDE, "B", 1, 8, "-50")]
    assert _html() == html


def test_fatura_paga_nao_conta_mais(dados: dict[str, list[Any]]) -> None:
    dados["faturas"][0].total_amount, dados["faturas"][0].close_date = D(50), date(2026, 12, 20)
    dados["txs"] = [_tx(AZUL, "LOJA", 1, 3, "-50", FATURA)]
    assert "1 de 3 em janeiro" in _html()
    pago = {"account_id": AZUL, "date": date(2026, 12, 22), "amount": D(50), "status": "posted"}
    dados["pagos"] = [_novo(transactions.Transaction, internal_kind="bill_payment", **pago)]
    assert "2 de 3 em fevereiro" in _html()
