"""Saldo líquido: soma, dado desconhecido, ausência e desatualização (R14, A-T16)."""

from __future__ import annotations

from datetime import UTC, datetime, timedelta
from decimal import Decimal as D

from finapp.rules.networth import NetWorthItem, is_stale, net_worth

NOW = datetime(2026, 12, 17, 12, tzinfo=UTC)


def item(kind: str, amount: str | None, **kw: object) -> NetWorthItem:
    base: dict[str, object] = {"last_success_at": NOW - timedelta(hours=1), "error_since": None}
    return NetWorthItem(kind=kind, amount=None if amount is None else D(amount), **(base | kw))  # type: ignore[arg-type]


def test_soma_corrente_menos_cartao_e_emprestimo() -> None:
    nw = net_worth([item("checking", "1000"), item("credit_card", "300"), item("loan", "200")], NOW)
    assert nw.total == D(500)
    assert nw.by_kind == {"checking": D(1000), "credit_card": D(-300), "loan": D(-200)}
    assert (nw.stale, nw.partial, nw.missing) == (False, False, [])


def test_valor_desconhecido_nao_soma_e_marca_parcial() -> None:
    nw = net_worth([item("checking", "100"), item("loan", None, name="Casa")], NOW)
    assert (nw.total, nw.partial, nw.missing) == (D(100), True, ["Casa: valor não informado"])
    completo = net_worth([item("checking", "100"), item("loan", "40", name="Casa")], NOW)
    assert (completo.total, completo.partial) == (D(60), False)


def test_conta_ausente_sai_da_soma() -> None:
    em = datetime(2026, 12, 10, tzinfo=UTC)
    cartao = item("credit_card", "50", name="Cartão", missing_since=em)
    nw = net_worth([item("checking", "100"), cartao], NOW)
    assert (nw.total, nw.partial) == (D(100), True)
    assert nw.missing == ["Cartão: não listada desde 10/12/2026"]


def test_stale_36h_exatas_nao_36h1s_sim_falha_apos_sucesso_sim_recuperacao_limpa() -> None:
    assert not is_stale(NOW - timedelta(hours=36), None, NOW)
    assert is_stale(NOW - timedelta(hours=36, seconds=1), None, NOW)
    assert is_stale(None, None, NOW)
    # falha 5 h depois de um sucesso já é stale; a recuperação (mark_success) limpa
    sucesso = NOW - timedelta(hours=6)
    assert is_stale(sucesso, sucesso + timedelta(hours=5), NOW)
    assert net_worth([item("checking", "1", error_since=NOW)], NOW).stale
    assert not net_worth([item("checking", "1")], NOW).stale
