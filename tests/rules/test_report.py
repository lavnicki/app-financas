"""Relatório do mês: M1, M2 e conciliação das faturas (A-T21; R7, R13, NF10)."""

from __future__ import annotations

from dataclasses import replace
from datetime import date, datetime
from decimal import Decimal
from uuid import UUID, uuid4

from finapp.rules import internal
from finapp.rules.report import MonthReport, ReportBill, ReportTx, month_report, payment_ids

MES = date(2026, 11, 1)
VENC = date(2026, 11, 10)
CARTAO, CORRENTE = uuid4(), uuid4()
CAT = "Credit card payment"


def tx(
    valor: str, dia: date = date(2026, 11, 5), kind: str = "credit_card", **kw: object
) -> ReportTx:
    base: dict[str, object] = {
        "id": uuid4(), "account_kind": kind, "bill_id": None, "amount": Decimal(valor),
        "date": dia, "competence_month": MES if kind == "credit_card" else None,
        "provider_category": None, "category_source": "map", "internal_kind": None,
        "removed_at": None,
    }  # fmt: skip
    return ReportTx(**(base | kw))  # type: ignore[arg-type]


def debito(valor: str, dia: date = VENC, **kw: object) -> ReportTx:
    return tx(valor, dia, kind="checking", **kw)


def fatura(total: str, due: date = VENC) -> ReportBill:
    return ReportBill(uuid4(), due, Decimal(total))


def marcar(txs: list[ReportTx], bills: list[ReportBill]) -> list[ReportTx]:
    """Aplica as marcas de `internal.detect`, como o sync faz."""
    contas = {t.id: (CARTAO if t.account_kind == "credit_card" else CORRENTE) for t in txs}
    views = [
        internal.TxView(
            t.id, contas[t.id], t.account_kind, t.date, t.amount, t.provider_category, None, None
        )
        for t in txs
    ]
    bviews = [
        internal.BillView(b.id, CARTAO, b.due_date, b.total_amount)
        for b in bills
        if b.due_date and b.total_amount
    ]
    marcas = {m.tx_id: m.kind for m in internal.detect(views, bviews)}
    return [replace(t, internal_kind=marcas.get(t.id)) for t in txs]


def rel(txs: list[ReportTx], bills: list[ReportBill]) -> MonthReport:
    r = month_report(MES, txs, bills)
    assert r.m2.app_side == r.total_spent
    return r


def test_fatura_que_concilia_tem_diff_zero() -> None:
    b = fatura("150")
    linhas = [tx("-100", bill_id=b.id), tx("-50", bill_id=b.id)]
    c = rel(linhas, [b]).reconciliation
    assert [(x.total, x.sum_lines, x.diff) for x in c] == [(Decimal(150), Decimal(150), Decimal(0))]


def test_linha_a_menos_da_diferenca_igual_a_linha() -> None:
    b = fatura("150")
    c = rel([tx("-100", bill_id=b.id)], [b]).reconciliation
    assert c[0].diff == Decimal(50)


def test_fatura_de_outro_mes_nao_entra() -> None:
    assert rel([], [fatura("10", date(2026, 12, 10))]).reconciliation == []


def _taxa(txs: list[ReportTx]) -> Decimal | None:
    return rel(txs, []).correction_rate


def test_taxa_de_correcao_direta_e_herdada() -> None:
    direta = [tx("-10", category_source="user")] + [tx("-10") for _ in range(4)]
    herdada = [tx("-10", category_source="installment")] + [tx("-10") for _ in range(4)]
    assert _taxa(direta) == Decimal("0.2")
    assert _taxa(herdada) == Decimal(0)


def test_taxa_de_correcao_so_conta_o_mes_pedido() -> None:
    dez = date(2026, 12, 1)
    nov = [tx("-10", category_source="user")] + [tx("-10") for _ in range(4)]
    outro = [tx("-10", date(2026, 12, 5), competence_month=dez) for _ in range(5)]
    txs = nov + outro  # as dez juntas: cada mês só olha as suas cinco
    assert month_report(MES, txs, []).correction_rate == Decimal("0.2")
    assert month_report(dez, txs, []).correction_rate == Decimal(0)


def test_debito_do_mes_anterior_nao_entra_no_extrato() -> None:
    b = fatura("100")
    txs = [tx("-100", bill_id=b.id), debito("-70", date(2026, 10, 31))]
    assert rel(txs, [b]).m2.statement_side == Decimal(100)


def test_correcao_em_transacao_que_virou_interna_nao_conta() -> None:
    txs = [tx("-10", category_source="user", internal_kind="transfer")]
    txs += [tx("-10") for _ in range(5)]
    assert _taxa(txs) == 0


def test_sem_elegiveis_a_taxa_e_none() -> None:
    assert _taxa([]) is None
    assert _taxa([tx("-10", internal_kind="transfer")]) is None


def test_m2_zera_com_pagamento_marcado() -> None:
    b = fatura("100")
    txs = [tx("-60", bill_id=b.id), tx("-40", bill_id=b.id), debito("-30", date(2026, 11, 3))]
    txs.append(debito("-100", provider_category=CAT, internal_kind="bill_payment"))
    r = rel(txs, [b])
    assert (r.m2.app_side, r.m2.statement_side, r.m2.diff) == (
        Decimal(130),
        Decimal(130),
        Decimal(0),
    )


def test_m2_com_marca_desfeita_mostra_a_contagem_dupla() -> None:
    b = fatura("100")
    txs = [tx("-100", bill_id=b.id), debito("-100", provider_category=CAT)]
    r = rel(txs, [b])
    assert (r.total_spent, r.m2.diff) == (Decimal(200), Decimal(100))


def test_m2_pagamento_sem_categoria_e_sem_marca() -> None:
    b = fatura("100")
    r = rel([tx("-100", bill_id=b.id), debito("-100")], [b])
    assert (r.total_spent, r.m2.statement_side, r.m2.diff) == (
        Decimal(200),
        Decimal(100),
        Decimal(100),
    )


def test_m2_compra_comum_marcada_pelo_detect_expoe_a_diferenca() -> None:
    b = fatura("100")
    txs = marcar(
        [tx("-100", bill_id=b.id), debito("-100", provider_category=CAT), debito("-100")], [b]
    )
    assert [t.internal_kind for t in txs[1:]] == ["bill_payment", "bill_payment"]
    r = rel(txs, [b])
    assert (r.m2.statement_side, r.total_spent, r.m2.app_side, r.m2.diff) == (
        Decimal(200),
        Decimal(100),
        Decimal(100),
        Decimal(-100),
    )


def test_m2_categoria_fecha_a_fatura_certa_e_o_outro_debito_paga_a_outra() -> None:
    a, b = fatura("100"), fatura("200")
    txs = [
        tx("-100", bill_id=a.id), tx("-200", bill_id=b.id),
        debito("-100", provider_category=CAT, internal_kind="bill_payment"), debito("-200"),
    ]  # fmt: skip
    r = rel(txs, [a, b])
    assert (r.m2.statement_side, r.m2.diff) == (Decimal(300), Decimal(200))


def test_categoria_prefere_a_fatura_de_valor_igual_mesmo_com_id_maior() -> None:
    menor = ReportBill(UUID(int=1), VENC, Decimal(100))  # ganharia o desempate só pelo id
    igual = ReportBill(UUID(int=2), VENC, Decimal(200))
    cat, comum = debito("-200", provider_category=CAT), debito("-100")
    # a categoria fecha a fatura de 200; a de 100 fica livre e o débito de 100 a paga
    assert payment_ids([cat, comum], [menor, igual]) == {cat.id, comum.id}


def test_um_debito_paga_so_uma_fatura() -> None:
    a, b = fatura("100"), fatura("100")
    d = debito("-100")
    assert payment_ids([d], [a, b]) == {d.id}
    # e a outra fatura continua sem pagamento: um segundo débito ainda acha par
    d2 = debito("-100")
    assert payment_ids([d, d2], [a, b]) == {d.id, d2.id}


def test_pagamento_parcial_com_categoria_nao_recebe_debito_extra() -> None:
    b = fatura("100")
    parciais = [debito("-60", provider_category=CAT), debito("-40", provider_category=CAT)]
    igual = debito("-100")  # compra comum de valor igual ao total: não é pagamento
    assert payment_ids([*parciais, igual], [b]) == {p.id for p in parciais}


def test_pagamento_com_categoria_sem_fatura_na_janela_continua_pagamento() -> None:
    d = debito("-70", provider_category=CAT)
    assert payment_ids([d], []) == {d.id}


def test_desempate_do_debito_pela_data_mais_proxima_do_vencimento() -> None:
    b = fatura("100")
    longe, perto = debito("-100", date(2026, 11, 1)), debito("-100", date(2026, 11, 9))
    assert payment_ids([longe, perto], [b]) == {perto.id}


def test_debito_fora_da_janela_nao_paga() -> None:
    assert payment_ids([debito("-100", date(2026, 10, 20))], [fatura("100")]) == set()


def test_removida_e_transferencia_ficam_fora_do_extrato() -> None:
    txs = [debito("-50", removed_at=datetime(2026, 11, 6)), debito("-70", internal_kind="transfer")]
    assert rel(txs, []).m2.statement_side == Decimal(0)


def test_debito_marcado_como_transfer_ainda_paga_a_fatura() -> None:
    b = fatura("100")
    x = debito("-100", VENC, internal_kind="transfer")
    y = debito("-100", date(2026, 11, 5))
    assert payment_ids([x, y], [b]) == {x.id}
    r = rel([tx("-100", bill_id=b.id), x, y], [b])
    assert (r.m2.statement_side, r.m2.diff) == (Decimal(200), Decimal(0))


def test_duas_faturas_e_um_unico_debito_so_uma_e_paga() -> None:
    a, b = fatura("100"), fatura("100")
    txs = [tx("-100", bill_id=a.id), tx("-100", bill_id=b.id), debito("-100")]
    r = rel(txs, [a, b])
    assert r.m2.statement_side == Decimal(200)
