"""Tela Gastos em `finapp.web.main:app` (A-T17; R13, R8, R9)."""

from __future__ import annotations

from collections.abc import Iterator
from datetime import UTC, date, datetime
from decimal import Decimal
from typing import Any
from uuid import UUID, uuid4

import pytest
from fastapi.testclient import TestClient

import finapp.web.main as main
from finapp.config import Settings
from finapp.db.repos import accounts
from finapp.db.repos.categories import Category
from finapp.db.repos.transactions import Transaction
from finapp.web import deps
from finapp.web import format as fmt
from finapp.web.deps import CurrentUser, app_settings, current_user
from finapp.web.routes import spending

USER, MERCADO, LAZER = uuid4(), uuid4(), uuid4()


def _tx(valor: str, dia: date, **kw: Any) -> Transaction:
    base: dict[str, Any] = {
        "provider_tx_id": str(uuid4()), "date": dia, "amount": Decimal(valor),
        "description": "COMPRA", "provider_category": None, "status": "posted",
        "id": uuid4(), "user_id": USER, "account_id": uuid4(), "merchant_norm": None,
        "competence_month": None, "purchase_key": None, "category_id": MERCADO,
        "category_source": "map", "internal_kind": None, "internal_source": None,
        "internal_pair_id": None, "removed_at": None,
    }  # fmt: skip
    return Transaction(**(base | kw))


def _cat(cat_id: UUID, nome: str) -> Category:
    return Category(
        id=cat_id, user_id=USER, name=nome, is_default=False, default_key=None, merged_into=None,
        archived_at=None,
    )  # fmt: skip


NOV, DEZ, OUT = date(2026, 11, 1), date(2026, 12, 1), date(2026, 10, 1)
A, B = uuid4(), uuid4()  # as duas pontas da transferência já pareada
DADOS = [
    _tx("-100", date(2026, 11, 3)),
    _tx("-50", date(2026, 11, 4), description="TV 3/12", installment_no=3, installment_total=12,
        competence_month=NOV, category_id=LAZER, merchant_norm="tv"),
    _tx("20", date(2026, 11, 5)),  # estorno
    _tx("-900", date(2026, 11, 6), internal_kind="bill_payment", internal_source="auto"),
    _tx("-200", date(2026, 12, 2), category_id=LAZER),
    _tx("-30", date(2026, 12, 3)),
    _tx("-10", date(2026, 11, 7), description="PIX CAND NOV", provider_category="Transfer - PIX"),
    _tx("-11", date(2026, 12, 7), description="PIX CAND DEZ", provider_category="Transfer - PIX"),
    _tx("-300", date(2026, 11, 8), id=A, internal_kind="transfer", internal_source="auto",
        internal_pair_id=B, provider_category="Transfer - PIX", description="PAR SAIDA"),
    _tx("300", date(2026, 11, 8), id=B, internal_kind="transfer", internal_source="auto",
        internal_pair_id=A, provider_category="Transfer - PIX", description="PAR ENTRADA"),
    _tx("-12", date(2026, 11, 9), description="PIX JA PAREADO", provider_category="Transfer - PIX",
        internal_pair_id=uuid4()),
    # outubro: um caso para cada filtro dos candidatos e das marcações automáticas
    _tx("-1", date(2026, 10, 1), description="PIX CAND OUT", provider_category="Transfer - PIX"),
    _tx("-2", date(2026, 10, 2), description="PIX DESCARTADO", provider_category="Transfer - PIX",
        internal_source="user"),
    _tx("-3", date(2026, 10, 3), description="PIX REMOVIDO", provider_category="Transfer - PIX",
        removed_at=datetime(2026, 10, 4, tzinfo=UTC)),
    _tx("-4", date(2026, 10, 5), description="PIX JA MARCADO", provider_category="Transfer - PIX",
        internal_kind="transfer", internal_source="auto"),
    _tx("-5", date(2026, 10, 6), description="AUTO REMOVIDA", internal_kind="transfer",
        internal_source="auto", removed_at=datetime(2026, 10, 7, tzinfo=UTC)),
]  # fmt: skip


def _troca(monkeypatch: pytest.MonkeyPatch, dados: list[Transaction]) -> None:
    """The repositories answer with `dados`; read again on each request."""
    monkeypatch.setattr(
        spending.transactions,
        "list_by_date",
        lambda conn, m: [t for t in dados if t.date.replace(day=1) == m],
    )
    monkeypatch.setattr(
        spending.transactions,
        "list_installments",
        lambda conn: [t for t in dados if t.installment_no and t.amount < 0],
    )


@pytest.fixture
def client(monkeypatch: pytest.MonkeyPatch) -> Iterator[TestClient]:
    _troca(monkeypatch, DADOS)
    monkeypatch.setattr(accounts, "list_bills", lambda conn, conta: [])
    monkeypatch.setattr(
        spending.categories,
        "list_categories",
        lambda conn, include_archived=False: [_cat(MERCADO, "Mercado"), _cat(LAZER, "Lazer")],
    )
    main.app.dependency_overrides[app_settings] = lambda: Settings(env="prod", db_url="x")
    main.app.dependency_overrides[current_user] = lambda: CurrentUser(id=USER)
    main.app.dependency_overrides[deps.db_session] = lambda: "conn"
    yield TestClient(main.app)
    main.app.dependency_overrides.clear()


def test_total_exclui_internas_e_estornos(client: TestClient) -> None:
    r = client.get("/gastos?mes=2026-11")
    assert r.status_code == 200
    # 100+50+10+12; sem a fatura (900), o par (300) e o estorno
    assert 'id="total">R$ 172,00<' in r.text
    assert "R$ 900,00" not in r.text
    assert "Mercado" in r.text
    assert "Lazer" in r.text
    assert "chart" not in r.text.lower()  # gráficos em SVG do servidor (A-T32c)
    assert "hx-get=" in r.text


def test_lista_expansivel_da_categoria_com_parcela_e_descricao(client: TestClient) -> None:
    r = client.get(f"/gastos/transacoes?mes=2026-11&categoria={LAZER}")
    assert r.status_code == 200
    assert "TV 3/12" in r.text
    assert "parcela 3 de 12" in r.text
    assert "COMPRA" not in r.text  # outra categoria


def test_comparar_mostra_variacao_da_categoria(client: TestClient) -> None:
    sem = client.get("/gastos?mes=2026-12")
    assert 'id="comparacao"' not in sem.text
    r = client.get("/gastos?mes=2026-12&comparar=2026-11")
    assert 'id="comparacao"' in r.text
    linha = next(x for x in r.text.split("<tr>") if "Lazer" in x and "R$ 150,00" in x)
    # Lazer: 50 em novembro, 200 em dezembro → +150 (300%)
    assert "R$ 50,00" in linha
    assert "R$ 200,00" in linha
    assert "+R$ 150,00 (300%)" in linha
    queda = client.get("/gastos?mes=2026-11&comparar=2026-12").text
    assert "-R$ 150,00 (-75%)" in next(
        x for x in queda.split('id="comparacao"')[1].split("<tr>") if "Lazer" in x
    )


def test_revisar_internas_lista_so_o_mes(client: TestClient) -> None:
    r = client.get("/gastos?revisar=internas&mes=2026-11")
    cand, auto = r.text.split('id="automaticas"')
    assert "PIX CAND NOV" in cand
    assert "PIX CAND DEZ" not in r.text
    assert "PIX JA PAREADO" not in r.text
    assert "PAR SAIDA" not in cand
    assert "PAR SAIDA" in auto
    assert "PAR ENTRADA" in auto


def test_revisar_aplica_os_filtros_de_candidatas_e_automaticas(client: TestClient) -> None:
    r = client.get("/gastos?revisar=internas&mes=2026-10")
    cand, auto = r.text.split('id="automaticas"')
    assert "PIX CAND OUT" in cand
    for fora in ("PIX DESCARTADO", "PIX REMOVIDO", "PIX JA MARCADO", "AUTO REMOVIDA"):
        assert fora not in cand  # decisão do usuário, removida ou já marcada
    assert "PIX JA MARCADO" in auto
    assert "AUTO REMOVIDA" not in auto  # automática removida não se desfaz


def test_lista_da_categoria_mostra_gasto_positivo_como_a_tabela(client: TestClient) -> None:
    r = client.get(f"/gastos/transacoes?mes=2026-11&categoria={LAZER}")
    assert "R$ 50,00" in r.text
    assert "-R$ 50,00" not in r.text
    assert "R$ -50,00" not in r.text


def test_mes_padrao_e_o_de_sao_paulo(client: TestClient, monkeypatch: pytest.MonkeyPatch) -> None:
    # 01/12 01:00 UTC ainda é 30/11 em Brasília
    monkeypatch.setattr(fmt, "agora", lambda: datetime(2026, 12, 1, 1, 0, tzinfo=UTC))
    assert "Gastos de 11/2026" in client.get("/gastos").text


def test_parametro_invalido_422(client: TestClient) -> None:
    assert client.get("/gastos?mes=2026-13").status_code == 422
    assert client.get("/gastos?revisar=outra").status_code == 422
    for extremo in ("0000-01", "0001-01", "9999-12"):  # as setas sairiam do calendário
        assert client.get(f"/gastos?mes={extremo}").status_code == 422


def test_mes_e_o_da_compra_e_nao_o_da_fatura(
    client: TestClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    dados = [
        _tx("-70", date(2026, 11, 20), description="NA FATURA", competence_month=DEZ),
        _tx("-8", date(2026, 12, 2), description="SEM FATURA"),  # cartão, fatura ainda aberta
        _tx("-5", date(2026, 12, 28), description="PARCELA ADIANTE"),
    ]
    _troca(monkeypatch, dados)
    monkeypatch.setattr(fmt, "agora", lambda: datetime(2026, 12, 23, 15, 0, tzinfo=UTC))
    dez = client.get("/gastos?mes=2026-12&comparar=2026-11").text
    assert 'id="total">R$ 13,00<' in dez  # antes: 83, com a fatura de novembro junto
    assert "dezembro até o dia 23 <b>R$ 8,00</b>" in dez
    assert "Mais R$ 5,00 com data depois de hoje." in dez  # 13 = 8 + 5
    assert "R$ 70,00 → R$ 13,00" in dez
    nov = client.get("/gastos?mes=2026-11").text
    assert 'id="total">R$ 70,00<' in nov
    assert "depois de hoje" not in nov
    dados.append(_tx("-100", date(2026, 11, 28), installment_no=2, installment_total=12,
        competence_month=DEZ))  # fmt: skip
    dados.append(_tx("-3", date(2027, 1, 5)))
    assert 'id="total">R$ 170,00<' in client.get("/gastos?mes=2026-11").text  # só a parcela
    jan = client.get("/gastos?mes=2027-01").text  # mês futuro: total sem gráfico nem nota
    assert 'id="total">R$ 3,00<' in jan
    assert 'id="acumulado"' not in jan
    assert "depois de hoje" not in jan
    assert "vencimento da fatura" not in dez + nov + jan
    url = f"/gastos/transacoes?categoria={MERCADO}&mes="
    assert "NA FATURA" in client.get(url + "2026-11").text
    assert "NA FATURA" not in client.get(url + "2026-12").text


def test_parcelas_contam_uma_por_mes_a_partir_da_compra(
    client: TestClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    conta = uuid4()

    def parcela(no: int, dia: date) -> Transaction:
        return _tx("-10", dia, description=f"TV {no}/3", installment_no=no, installment_total=3,
                   category_id=LAZER, account_id=conta, merchant_norm="tv")  # fmt: skip

    # The bank dates the 2nd in the month of the purchase and skips a month before the 3rd.
    dados = [parcela(1, date(2026, 11, 5)), parcela(2, date(2026, 11, 28))]
    dados += [parcela(3, date(2027, 1, 28)), _tx("-100", date(2026, 11, 20))]
    _troca(monkeypatch, dados)
    monkeypatch.setattr(fmt, "agora", lambda: datetime(2026, 12, 23, 15, 0, tzinfo=UTC))
    for mes, total, no in (("2026-11", "110", 1), ("2026-12", "10", 2), ("2027-01", "10", 3)):
        assert f'id="total">R$ {total},00<' in client.get(f"/gastos?mes={mes}").text
        lista = client.get(f"/gastos/transacoes?mes={mes}&categoria={LAZER}").text
        assert [n for n in (1, 2, 3) if f"TV {n}/3" in lista] == [no]
    assert "28/11/2026" in client.get(f"/gastos/transacoes?mes=2026-12&categoria={LAZER}").text
    dez = client.get("/gastos?mes=2026-12&comparar=2026-11").text
    assert "R$ 10,00 → R$ 10,00" in dez  # one in each month, not two and none
    assert "dezembro até o dia 23 <b>R$ 10,00</b>" in dez  # counts on the 5th
    assert "novembro até o dia 23 <b>R$ 110,00</b>" in dez
    assert "depois de hoje" not in dez


def test_setas_de_mes_viram_o_ano_e_mantem_a_revisao(client: TestClient) -> None:
    r = client.get("/gastos?mes=2026-12").text
    assert 'href="/gastos?mes=2026-11"' in r
    assert 'href="/gastos?mes=2027-01"' in r
    assert 'href="/gastos?mes=2025-12"' in client.get("/gastos?mes=2026-01").text
    rev = client.get("/gastos?revisar=internas&mes=2026-12").text
    assert 'href="/gastos?mes=2026-11&amp;revisar=internas"' in rev


def test_setas_param_nos_limites_do_calendario(client: TestClient) -> None:
    for mes, vizinho, fora in (("1900-01", "1900-02", "1899-12"), ("2099-12", "2099-11", "2100-")):
        r = client.get(f"/gastos?mes={mes}")
        assert r.status_code == 200
        assert f'href="/gastos?mes={vizinho}"' in r.text
        campo = 'name="comparar" required min="1900-01" max="2099-12"'
        assert f'<input type="month" {campo} value="{vizinho}"' in r.text
        assert fora not in r.text


def test_acumulado_para_em_hoje_e_some_no_mes_futuro(
    client: TestClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(fmt, "agora", lambda: datetime(2026, 12, 3, 15, 0, tzinfo=UTC))
    r = client.get("/gastos?mes=2026-12").text
    # dezembro: 200 + 30; novembro até o dia 3: só os 100 do dia 3 (a de 07/12 é futura)
    assert "dezembro até o dia 3 <b>R$ 230,00</b>" in r
    assert "novembro até o dia 3 <b>R$ 100,00</b>" in r
    for serie in ("agora", "antes"):  # as duas linhas param no mesmo dia
        assert len(r.split(f'class="{serie}" points="')[1].split('"')[0].split()) == 3
    passado = client.get("/gastos?mes=2026-11").text
    assert "novembro <b>R$ 172,00</b>" in passado  # mês fechado: soma inteira
    assert 'id="acumulado"' not in client.get("/gastos?mes=2027-01").text


def test_cada_serie_mostra_o_seu_ultimo_dia(
    client: TestClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(fmt, "agora", lambda: datetime(2027, 3, 31, 15, 0, tzinfo=UTC))
    r = client.get("/gastos?mes=2027-03").text
    assert "março até o dia 31 <b>" in r
    assert "fevereiro até o dia 28 <b>" in r
