"""Tela Início em `finapp.web.main:app`, com Postgres e RLS (R14, A-T16)."""

from __future__ import annotations

import os
import uuid
from collections.abc import Callable, Iterator
from datetime import UTC, date, datetime, timedelta
from decimal import Decimal as D
from typing import Any

import psycopg
import pytest
from fastapi.testclient import TestClient
from psycopg import sql
from psycopg.conninfo import conninfo_to_dict, make_conninfo

import finapp.web.main as main
from finapp.config import Settings
from finapp.db import close_pool, init_pool, system_session, user_session
from finapp.db.migrate import MIGRATIONS_DIR, apply
from finapp.db.repos import accounts, connections, users
from finapp.rules.networth import net_worth
from finapp.web import deps
from finapp.web import format as fmt
from finapp.web.routes import home
from finapp.web.routes.installments import por_cartao

NOW = datetime(2026, 12, 17, 12, tzinfo=UTC)
ADMIN = os.environ.get("FINAPP_DB_URL", "postgresql://finapp:finapp@localhost:5433/finapp")


@pytest.fixture(scope="module")
def db_url() -> Iterator[str]:
    try:
        admin = psycopg.connect(ADMIN, autocommit=True, connect_timeout=3)
    except psycopg.OperationalError as exc:
        if os.environ.get("FINAPP_REQUIRE_DB") == "1":
            raise
        pytest.skip(f"Postgres indisponível ({type(exc).__name__})")
    banco = f"finapp_t_{uuid.uuid4().hex[:12]}"
    nome = sql.Identifier(banco)
    with admin:
        admin.execute(sql.SQL("create database {}").format(nome))
    url = make_conninfo(**{**conninfo_to_dict(ADMIN), "dbname": banco})
    with psycopg.connect(url, autocommit=True) as c:
        apply(c, MIGRATIONS_DIR, {"app_password": None})
    init_pool(url, local_role="finapp_app")
    try:
        yield url
    finally:
        close_pool()
        with psycopg.connect(ADMIN, autocommit=True) as c:
            c.execute(sql.SQL("drop database if exists {} with (force)").format(nome))


class Mundo:
    """Um usuário novo por teste (com uma conexão saudável `self.c`); semeia pelos repositórios."""

    def __init__(self, url: str, mp: pytest.MonkeyPatch) -> None:
        self.user = uuid.uuid4()
        with psycopg.connect(url, autocommit=True) as c:
            c.execute(
                "insert into users (id, email) values (%s, %s)",
                (self.user, f"{self.user}@example.com"),
            )
        main.app.dependency_overrides[deps.app_settings] = lambda: Settings(env="test", db_url=url)  # type: ignore[arg-type]
        main.app.dependency_overrides[deps.current_user] = lambda: deps.CurrentUser(id=self.user)
        mp.setattr(home, "_now", lambda: NOW)
        self.client = TestClient(main.app)
        self.c = self.conexao()
        self.conta("cc", "checking", "Corrente", "1000.00")  # padrão de todo teste

    def db(self, fn: Callable[[Any], Any]) -> Any:
        with user_session(self.user) as c:
            return fn(c)

    def conexao(self, nome: str = "Banco Exemplo", erro: bool = False) -> uuid.UUID:
        def _f(conn: Any) -> uuid.UUID:
            c = connections.upsert_connection(conn, f"item-{uuid.uuid4()}", nome, "UPDATED")
            if erro:  # falhou já na 1ª sincronização: `last_success_at` nulo
                connections.mark_error(conn, c.id, "falhou", NOW - timedelta(days=1))
            else:
                connections.mark_success(conn, c.id, NOW - timedelta(hours=1), None)
            return c.id

        return self.db(_f)  # type: ignore[no-any-return]

    def conta(self, pid: str, kind: Any, nome: str | None, saldo: str | None) -> uuid.UUID:
        up = accounts.upsert_account
        valor = D(saldo) if saldo else None
        return self.db(lambda c: up(c, self.c, pid, kind, nome, valor, None, NOW).id)  # type: ignore[no-any-return]

    def emprestimo(self, aid: uuid.UUID, pid: str, outstanding: str | None) -> None:
        loan = (None,) * 4
        self.db(
            lambda c: accounts.upsert_loan(
                c, self.c, aid, pid, (D(outstanding) if outstanding else None), *loan
            )
        )

    def ver(self, *ha: str, nao: tuple[str, ...] = ()) -> str:
        r = self.client.get("/inicio")
        assert r.status_code == 200
        assert all(t in r.text for t in ha)
        assert not any(t in r.text for t in nao)
        return r.text


PARCIAL = "Total parcial"


@pytest.fixture
def mundo(db_url: str, monkeypatch: pytest.MonkeyPatch) -> Iterator[Mundo]:
    yield Mundo(db_url, monkeypatch)
    main.app.dependency_overrides.clear()


def test_dados_desde_diferente_por_conta(mundo: Mundo) -> None:
    a = mundo.conta("cc", "checking", "Corrente A", "100.00")
    b = mundo.conta("cc2", "checking", "Corrente B", "50.00")
    mundo.conta("cc3", "checking", "Corrente C", "0.00")
    ins = "insert into transactions (user_id, account_id, provider_tx_id, date, amount, status)"
    ins += " values (%s, %s, 'tx', %s, -1, 'posted')"
    for conta, dia in ((a, "2026-01-05"), (b, "2026-08-20")):
        mundo.db(lambda c, k=conta, d=dia: c.execute(ins, (mundo.user, k, d)))
    mundo.ver("R$ 150,00", "dados desde 05/01/2026", "dados desde 20/08/2026", "sem lançamentos")
    mundo.ver(nao=("desatualizado",))


def test_aviso_de_conexao_que_falhou_na_primeira_sincronizacao(mundo: Mundo) -> None:
    ruim = mundo.conexao("Banco Ruim", erro=True)
    assert mundo.db(lambda c: connections.list_connections(c))[-1].last_success_at is None
    mundo.ver("Banco Ruim", "16/12/2026", 'href="/conexoes"', "inclui dado desatualizado")
    mundo.db(lambda conn: connections.mark_success(conn, ruim, NOW, None))
    mundo.ver(nao=("Banco Ruim", "desatualizado"))


def test_cartao_desconta_o_balance_e_pagamento_antecipado_nao_duplica(mundo: Mundo) -> None:
    cartao = mundo.conta("cartao", "credit_card", "Cartão", "300.00")
    bill = (date(2026, 12, 1), date(2026, 12, 25), D("500.00"))
    mundo.db(lambda c: accounts.upsert_bill(c, cartao, "f1", *bill))
    mundo.ver("R$ 700,00", "próxima fatura: vence em 25/12/2026, R$ 500,00")  # balance, não fatura
    mundo.conta("cc", "checking", "Corrente", "800.00")  # pagamento antecipado de 200
    mundo.conta("cartao", "credit_card", "Cartão", "100.00")
    mundo.ver("R$ 700,00", "próxima fatura", nao=("em aberto",))


def _resumo(mundo: Mundo) -> str:
    html = " ".join(mundo.ver().split())
    return html[
        html.index('<section class="destaque saldo">') : html.index('<div class="colunas">')
    ]


def _parcelas(mundo: Mundo, conta: uuid.UUID, valor: int, **campos: Any) -> None:
    dados = {"date": date(2026, 12, 5), "status": "pending", "merchant_norm": "LOJA"} | campos
    ins = "insert into transactions (user_id, account_id, provider_tx_id, amount, {}) values ({})"
    cols = sql.SQL(", ").join(map(sql.Identifier, dados))
    marcas = sql.SQL(", ").join([sql.Placeholder()] * (len(dados) + 4))
    args = (mundo.user, conta, uuid.uuid4().hex, valor, *dados.values())
    mundo.db(lambda c: c.execute(sql.SQL(ins).format(cols, marcas), args))


def test_sobra_depois_da_fatura_listada_e_o_que_fica_para_depois(mundo: Mundo) -> None:
    mundo.conta("cc", "checking", "Corrente", "5000.00")
    cartao = mundo.conta("cartao", "credit_card", "Cartão", "14000.00")
    bill = (date(2026, 12, 28), date(2027, 1, 10), D("3200.00"))
    mundo.db(lambda c: accounts.upsert_bill(c, cartao, "f1", *bill))
    html = _resumo(mundo)
    assert '<h2>Sobra depois da fatura</h2> <p class="numero">R$ 1.800,00</p>' in html
    assert "Fatura Cartão<small>vence 10/01</small>" in html
    assert "estimada" not in html
    for valor in ("R$ 5.000,00", "-R$ 3.200,00", "-R$ 10.800,00", "R$ -9.000,00"):
        assert f">{valor}</dd>" in html
    assert 'href="/parcelas"' in html


def test_fatura_estimada_desconta_as_parcelas_seguintes(mundo: Mundo) -> None:
    cartao = mundo.conta("cartao", "credit_card", "Cartão", "1000.00")
    _parcelas(mundo, cartao, -100, installment_no=1, installment_total=7)
    html = _resumo(mundo)
    assert '<p class="numero">R$ 600,00</p>' in html  # 1.000 na conta - 400 da fatura
    assert "Fatura Cartão<small>estimada</small>" in html
    assert ">-R$ 600,00</dd>" in html  # seis parcelas depois da próxima


def test_gasto_do_mes_conta_a_parcela_da_vez_como_em_gastos(
    mundo: Mundo, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(fmt, "agora", lambda: NOW)
    cartao = mundo.conta("cartao", "credit_card", "Cartão", "100.00")
    for no, dia in ((1, date(2026, 11, 5)), (2, date(2026, 11, 28)), (3, date(2027, 1, 28))):
        _parcelas(mundo, cartao, -100, installment_no=no, installment_total=3, date=dia)
    _parcelas(mundo, cartao, -7)
    # A card the bank stopped listing still has its spending.
    mundo.db(lambda conn: accounts.mark_missing_accounts(conn, mundo.c, {"cc"}))
    mundo.ver("R$ 107,00")
    assert 'id="total">R$ 107,00<' in mundo.client.get("/gastos?mes=2026-12").text


def test_fatura_paga_no_cartao_sai_e_o_debito_na_conta_nao_basta(mundo: Mundo) -> None:
    cartao = mundo.conta("cartao", "credit_card", "Cartão", "500.00")
    outro = mundo.conta("cartao2", "credit_card", "Outro", "500.00")
    bill = (date(2026, 12, 5), date(2026, 12, 20), D("300.00"))
    for c in (cartao, outro):
        mundo.db(lambda conn, c=c: accounts.upsert_bill(conn, c, f"f-{c}", *bill))
    corrente = mundo.conta("cc", "checking", "Corrente", "1000.00")
    pago = {"internal_kind": "bill_payment", "internal_source": "auto", "date": date(2026, 12, 15)}
    _parcelas(mundo, corrente, -300, **pago, status="posted")
    _parcelas(mundo, cartao, 300, **pago)  # no cartão, ainda pendente
    assert _resumo(mundo).count("<small>vence 20/12</small>") == 2
    mundo.db(lambda c: c.execute("update transactions set status = 'posted'"))
    html = _resumo(mundo)  # a seguinte leva o que resta: 500, estimada
    assert '<p class="numero">R$ 200,00</p>' in html
    assert "Fatura Cartão<small>estimada</small>" in html
    assert "Fatura Outro<small>vence 20/12</small>" in html


def test_pagamento_antigo_da_vencida_nao_se_perde(mundo: Mundo) -> None:
    cartao = mundo.conta("cartao", "credit_card", "Cartão", "500.00")
    for f, due in (("f1", date(2026, 9, 5)), ("f2", date(2026, 12, 20))):  # sem out e nov
        bill = (None, due, D("300.00"))
        mundo.db(lambda c, f=f, b=bill: accounts.upsert_bill(c, cartao, f, *b))
    pago = {"internal_kind": "bill_payment", "internal_source": "auto", "status": "posted"}
    _parcelas(mundo, cartao, 300, **pago, date=date(2026, 9, 4))
    assert "Fatura Cartão<small>vence 20/12</small>" in _resumo(mundo)
    _parcelas(mundo, cartao, 300, **pago, date=date(2026, 12, 17))
    assert "Fatura Cartão<small>estimada</small>" in _resumo(mundo)


def test_linhas_de_valor_zero_nao_aparecem(mundo: Mundo) -> None:
    mundo.conta("cartao", "credit_card", "Cartão", "300.00")
    html = _resumo(mundo)  # toda a dívida na próxima fatura: o saldo líquido continua à vista
    assert "Saldo líquido<small>com toda a dívida</small></dt><dd>R$ 700,00</dd>" in html
    assert "Faturas seguintes" not in html
    mundo.conta("cc", "checking", "Corrente", "300.00")
    assert "Saldo líquido" not in _resumo(mundo)
    mundo.conta("cc", "checking", "Corrente", "0.00")
    html = _resumo(mundo)
    assert '<p class="numero">R$ -300,00</p>' in html
    assert "Tenho nas contas" not in html


def test_sem_divida_em_cartao_o_destaque_e_o_que_tenho(mundo: Mundo) -> None:
    mundo.conta("cc", "checking", "Corrente", "0.00")
    mundo.conta("cartao", "credit_card", "Cartão", "-100.00")  # saldo credor
    html = _resumo(mundo)
    assert '<h2>Tenho nas contas</h2> <p class="numero">R$ 100,00</p>' in html
    assert "Saldo líquido" not in html
    assert "Fatura" not in html
    casa = mundo.conta("fin", "loan", "Casa", None)
    mundo.emprestimo(casa, "L1", "400.00")
    assert ">-R$ 400,00</dd>" in _resumo(mundo)


def test_bloco_vazio_some_e_o_aviso_so_cita_o_que_esta_na_tela(mundo: Mundo) -> None:
    mundo.conta("cc", "checking", "Corrente", "100.00")
    mundo.conexao("Banco Ruim", erro=True)
    mundo.ver("o total inclui dado desatualizado", nao=("saldo líquido inclui",))
    a = mundo.conta("cartao", "credit_card", "Cartão", "100.00")
    bill = (date(2026, 12, 28), date(2027, 1, 10), D("100.00"))
    mundo.db(lambda c: accounts.upsert_bill(c, a, "f1", *bill))
    # The bill takes everything: nothing for later and a net balance of zero.
    mundo.ver("Sobra depois da fatura", "o total inclui", nao=("resumo depois",))
    mundo.conta("cc", "checking", "Corrente", "150.00")
    mundo.ver("resumo depois", "o saldo líquido inclui dado desatualizado")


def test_sobra_menos_o_resto_e_sempre_o_saldo_liquido(mundo: Mundo) -> None:
    mundo.conta("cc", "checking", "Corrente", "-50.00")
    mundo.emprestimo(mundo.conta("fin", "loan", "Casa", None), "L1", "400.00")
    a = mundo.conta("c0", "credit_card", "Cartão", "900.00")
    for pid, v in (("c1", "-20.00"), ("c2", None), ("c3", "300.00")):
        mundo.conta(pid, "credit_card", pid, v)
    bill = (date(2026, 12, 28), date(2027, 1, 10), D("250.00"))
    mundo.db(lambda c: accounts.upsert_bill(c, a, "f1", *bill))
    contas, loans = mundo.db(accounts.list_accounts), mundo.db(accounts.list_loans)
    nw = net_worth(home.build_items(contas, loans)[0], NOW)
    r = home.resumo(contas, mundo.db(lambda c: por_cartao(c, NOW.date())), nw)
    assert (r["tenho"], r["sobra"], r["seguintes"]) == (D(-30), D(-580), D(650))
    assert r["sobra"] - r["seguintes"] - r["financiamentos"] == nw.total == D(-1630)


def test_cartao_com_balance_nulo_e_parcial_ate_o_saldo_chegar(mundo: Mundo) -> None:
    mundo.conta("cartao", "credit_card", "Cartão Roxo", None)
    mundo.ver(PARCIAL, "Cartão Roxo: valor não informado")
    mundo.conta("cartao", "credit_card", "Cartão Roxo", "30.00")
    mundo.ver("R$ 970,00", nao=(PARCIAL,))


def test_emprestimo_em_conta_sintetica_conta_uma_vez(mundo: Mundo) -> None:
    sint = mundo.conta("loan:L1", "loan", "Consignado", None)
    mundo.emprestimo(sint, "L1", None)
    mundo.ver(PARCIAL, "Consignado: valor não informado")
    mundo.emprestimo(sint, "L1", "400.00")
    assert mundo.ver("R$ 600,00", nao=(PARCIAL,)).count("Consignado") == 1  # sem duplicar


def test_emprestimo_zerado_fica_recolhido_e_sem_nome_nao_mostra_o_id(mundo: Mundo) -> None:
    pid = "loan:34ce7dc0-ba1e-4f62-8e06-6961718c061f"
    sint = mundo.conta(pid, "loan", None, None)
    mundo.emprestimo(sint, "L1", "0.00")
    html = mundo.ver("Financiamentos zerados (1)", "Financiamento final 061f", nao=(pid, PARCIAL))
    assert html.index("Corrente") < html.index('class="zerados"') < html.index("final 061f")
    mundo.emprestimo(sint, "L1", "400.00")
    mundo.ver("Financiamento final 061f", "-R$ 400,00", nao=("zerados", pid))
    mundo.emprestimo(sint, "L1", None)  # desconhecido não é zero: continua à vista
    mundo.ver(PARCIAL, "Financiamento final 061f: valor não informado", nao=("zerados",))


def test_conta_mostra_a_data_na_linha_e_o_resto_ao_abrir(mundo: Mundo) -> None:
    real = mundo.conta("fin", "loan", "Casa", None)
    for pid in ("34ce7dc0-aaaa", "365393af-bbbb"):  # dois na mesma conta: só o fim do id
        mundo.emprestimo(real, pid, "10.00")
    html = mundo.ver("Casa (aaaa)", "Casa (bbbb)", 'app.css?v=2"', nao=("34ce7dc0", "365393af"))
    conta = html.split('<details class="conta">')[1].split("</details>")[0]
    linha, detalhes = conta.split("</summary>")
    dia = fmt.datahora_br(NOW)
    assert f"atualizado {fmt.quando(NOW)}" in linha  # R14: a data fica à vista
    for texto in (f"atualizado em {dia}", "conexão: Banco Exemplo", "sem lançamentos"):
        assert texto in detalhes
        assert texto not in linha


def test_emprestimo_sem_conta_mostra_a_data_da_sincronizacao(mundo: Mundo) -> None:
    pid = "loan:34ce7dc0-ba1e-4f62-8e06-6961718c061f"  # como a sincronização grava: sem data
    up = accounts.upsert_account
    conta = mundo.db(lambda c: up(c, mundo.c, pid, "loan", None, None, None, None).id)
    mundo.emprestimo(conta, "L1", "400.00")
    linhas = mundo.ver().split('<details class="conta">')[1:]
    linha, detalhes = next(x for x in linhas if "final 061f" in x).split("</summary>")
    sincronizado = NOW - timedelta(hours=1)
    assert f"atualizado {fmt.quando(sincronizado)}" in linha
    assert f"atualizado em {fmt.datahora_br(sincronizado)}" in detalhes


def test_conta_real_de_financiamento_sem_emprestimo_e_parcial(mundo: Mundo) -> None:
    real = mundo.conta("fin", "loan", "Financiamento Casa", "999.00")
    mundo.ver(PARCIAL, "Financiamento Casa: valor não informado")
    mundo.emprestimo(real, "L9", "300.00")
    mundo.ver("R$ 700,00", nao=(PARCIAL,))


def test_emprestimo_passa_da_sintetica_para_a_real(mundo: Mundo) -> None:
    mundo.emprestimo(mundo.conta("loan:L1", "loan", "Sintética", None), "L1", "400.00")
    mundo.emprestimo(mundo.conta("fin", "loan", "Financiamento", None), "L1", "400.00")
    mundo.ver("R$ 600,00", nao=(PARCIAL, "Sintética"))


def test_conta_real_some_e_emprestimo_vem_sem_conta(mundo: Mundo) -> None:
    mundo.emprestimo(mundo.conta("fin", "loan", "Financiamento", None), "L1", "400.00")
    mundo.emprestimo(mundo.conta("loan:L1", "loan", "Sintética", None), "L1", "350.00")
    mundo.db(lambda conn: accounts.mark_missing_accounts(conn, mundo.c, {"cc", "loan:L1"}))
    mundo.ver("R$ 650,00", nao=(PARCIAL,))


def test_conta_real_presente_cujo_emprestimo_deixa_de_vir(mundo: Mundo) -> None:
    real = mundo.conta("fin", "loan", "Financiamento", None)
    mundo.emprestimo(real, "L1", "400.00")
    mundo.db(lambda conn: accounts.mark_missing_loans(conn, mundo.c, set()))
    mundo.ver(PARCIAL, "Financiamento: valor não informado", "R$ 1.000,00")  # sem o antigo
    mundo.emprestimo(real, "L1", "400.00")
    mundo.ver("R$ 600,00", nao=(PARCIAL,))


def test_cartao_deixa_de_ser_listado_e_volta(mundo: Mundo) -> None:
    mundo.conta("cartao", "credit_card", "Cartão", "200.00")
    mundo.db(lambda conn: accounts.mark_missing_accounts(conn, mundo.c, {"cc"}))
    hoje = mundo.db(lambda c: c.execute("select (now() at time zone 'America/Sao_Paulo')::date"))
    desde = hoje.fetchone()[0].strftime("%d/%m/%Y")  # type: ignore[index]
    texto = mundo.ver(PARCIAL, "Cartão: não listada desde", "R$ 1.000,00")
    assert f"não listada desde {desde}" in texto  # na conta e na lista do que falta
    assert texto.count(f"não listada desde {desde}") >= 2
    assert "R$ 200,00" not in texto  # o saldo antigo some da linha da conta
    mundo.conta("cartao", "credit_card", "Cartão", "200.00")
    mundo.ver("R$ 800,00", nao=(PARCIAL,))


def test_datas_em_sao_paulo_e_dois_emprestimos_sem_valor_se_distinguem(mundo: Mundo) -> None:
    mundo.db(
        lambda c: c.execute(
            "update accounts set balance_at = %s", (datetime(2026, 12, 17, 2, 30, tzinfo=UTC),)
        )
    )
    mundo.ver("atualizado em 16/12/2026 23:30")  # 02:30 UTC é 23:30 de 16/12 em Brasília
    real = mundo.conta("fin", "loan", "Financiamento", None)
    mundo.emprestimo(real, "L1", None)
    mundo.emprestimo(real, "L2", None)
    mundo.ver("Financiamento (L1): valor não informado", "Financiamento (L2): valor não informado")


def test_aviso_de_erro_usa_a_data_de_sao_paulo(mundo: Mundo) -> None:
    def _erro(conn: Any) -> None:
        c = connections.upsert_connection(conn, "item-tz", "Banco TZ", "UPDATED")
        connections.mark_error(conn, c.id, "falhou", datetime(2026, 12, 17, 1, 0, tzinfo=UTC))

    mundo.db(_erro)
    mundo.ver("falhou em 16/12/2026", nao=("falhou em 17/12/2026",))


def test_sem_contas_abre_com_o_link_para_conectar(mundo: Mundo, db_url: str) -> None:
    mundo.user = uuid.uuid4()  # usuário sem conexões nem contas
    with psycopg.connect(db_url, autocommit=True) as c:
        email = f"{mundo.user}@example.com"
        c.execute("insert into users (id, email) values (%s, %s)", (mundo.user, email))
    mundo.ver(
        "Nenhuma conta ainda", '<a href="/conexoes">Conectar um banco</a>', nao=('class="barras"',)
    )


def test_login_acha_o_convidado_sem_diferenca_de_caixa(mundo: Mundo) -> None:
    with system_session() as conn:
        assert users.id_by_email(conn, f"{mundo.user}@example.com".upper()) == mundo.user
