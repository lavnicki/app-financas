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
from finapp.db import close_pool, init_pool, user_session
from finapp.db.migrate import MIGRATIONS_DIR, apply
from finapp.db.repos import accounts, connections
from finapp.web import deps
from finapp.web.routes import home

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
    nome = f"finapp_t_{uuid.uuid4().hex[:12]}"
    with admin:
        admin.execute(sql.SQL("create database {}").format(sql.Identifier(nome)))
    url = make_conninfo(**{**conninfo_to_dict(ADMIN), "dbname": nome})
    with psycopg.connect(url, autocommit=True) as c:
        apply(c, MIGRATIONS_DIR, {"app_password": None})
    init_pool(url, local_role="finapp_app")
    try:
        yield url
    finally:
        close_pool()
        with psycopg.connect(ADMIN, autocommit=True) as c:
            c.execute(
                sql.SQL("drop database if exists {} with (force)").format(sql.Identifier(nome))
            )


class Mundo:
    """Um usuário novo por teste; semeia pelos repositórios e lê a tela."""

    def __init__(self, url: str, mp: pytest.MonkeyPatch) -> None:
        self.user = uuid.uuid4()
        with psycopg.connect(url, autocommit=True) as c:
            c.execute(
                "insert into users (id, email) values (%s, %s)",
                (self.user, f"{self.user}@example.org"),
            )
        app = main.app
        app.dependency_overrides[deps.app_settings] = lambda: Settings(env="test", db_url=url)  # type: ignore[arg-type]
        app.dependency_overrides[deps.current_user] = lambda: deps.CurrentUser(id=self.user)
        mp.setattr(home, "_now", lambda: NOW)
        self.client = TestClient(app)
        self.n = 0

    def db(self, fn: Callable[[Any], Any]) -> Any:
        with user_session(self.user) as conn:
            return fn(conn)

    def conexao(self, nome: str = "Banco Exemplo", erro: bool = False) -> uuid.UUID:
        self.n += 1

        def _f(conn: Any) -> uuid.UUID:
            c = connections.upsert_connection(conn, f"item-{self.n}", nome, "UPDATED")
            connections.mark_success(conn, c.id, NOW - timedelta(hours=1), None)
            if erro:
                connections.mark_error(conn, c.id, "falhou", NOW - timedelta(days=1))
            return c.id

        return self.db(_f)  # type: ignore[no-any-return]

    def conta(self, cid: uuid.UUID, pid: str, kind: str, nome: str, saldo: str | None) -> uuid.UUID:
        return self.db(  # type: ignore[no-any-return]
            lambda conn: (
                accounts.upsert_account(
                    conn,
                    cid,
                    pid,
                    kind,
                    nome,
                    None if saldo is None else D(saldo),
                    None,
                    NOW,  # type: ignore[arg-type]
                ).id
            )
        )

    def emprestimo(self, cid: uuid.UUID, aid: uuid.UUID, pid: str, outstanding: str | None) -> None:
        self.db(
            lambda conn: accounts.upsert_loan(
                conn,
                cid,
                aid,
                pid,
                None if outstanding is None else D(outstanding),
                None,
                None,
                None,
                None,
            )
        )

    def pagina(self) -> str:
        r = self.client.get("/inicio")
        assert r.status_code == 200
        return r.text

    def sql(self, comando: str, *args: Any) -> None:
        self.db(lambda conn: conn.execute(comando, args))


@pytest.fixture
def mundo(db_url: str, monkeypatch: pytest.MonkeyPatch) -> Iterator[Mundo]:
    yield Mundo(db_url, monkeypatch)
    main.app.dependency_overrides.clear()


def test_dados_desde_diferente_por_conta(mundo: Mundo) -> None:
    c = mundo.conexao()
    a = mundo.conta(c, "cc1", "checking", "Corrente A", "100.00")
    b = mundo.conta(c, "cc2", "checking", "Corrente B", "50.00")
    mundo.conta(c, "cc3", "checking", "Corrente C", "0.00")
    for conta, dia in ((a, "2026-01-05"), (b, "2026-08-20")):
        mundo.sql(
            "insert into transactions (user_id, account_id, provider_tx_id, date, amount, status)"
            " values (%s, %s, 'tx', %s, -1, 'posted')",
            mundo.user,
            conta,
            dia,
        )
    html = mundo.pagina()
    assert "R$ 150,00" in html
    assert "dados desde 05/01/2026" in html
    assert "dados desde 20/08/2026" in html
    assert "dados desde sem lançamentos" in html
    assert "desatualizado" not in html


def test_aviso_de_conexao_que_falhou_na_primeira_sincronizacao(mundo: Mundo) -> None:
    c = mundo.conexao("Banco Bom")
    mundo.conta(c, "cc1", "checking", "Corrente", "10.00")
    ruim = mundo.conexao("Banco Ruim", erro=True)
    html = mundo.pagina()
    assert "Banco Ruim" in html
    assert "16/12/2026" in html
    assert 'href="/conexoes"' in html
    assert "inclui dado desatualizado" in html
    mundo.db(lambda conn: connections.mark_success(conn, ruim, NOW, None))
    html = mundo.pagina()
    assert "Banco Ruim" not in html
    assert "desatualizado" not in html


def test_cartao_desconta_o_balance_e_pagamento_antecipado_nao_duplica(mundo: Mundo) -> None:
    c = mundo.conexao()
    cc = mundo.conta(c, "cc", "checking", "Corrente", "1000.00")
    cartao = mundo.conta(c, "cartao", "credit_card", "Cartão", "300.00")
    mundo.db(
        lambda conn: accounts.upsert_bill(
            conn, cartao, "f1", date(2026, 12, 1), date(2026, 12, 25), D("500.00")
        )
    )
    html = mundo.pagina()
    assert "R$ 700,00" in html  # 1000 - balance (e não a fatura de 500)
    assert "próxima fatura: vence em 25/12/2026, R$ 500,00" in html
    # Pagamento antecipado de 200: corrente e dívida caem uma vez cada; a fatura é a mesma.
    mundo.conta(c, "cc", "checking", "Corrente", "800.00")
    mundo.conta(c, "cartao", "credit_card", "Cartão", "100.00")
    html = mundo.pagina()
    assert "R$ 700,00" in html
    assert cc
    assert "próxima fatura" in html
    assert "em aberto" not in html


def test_cartao_com_balance_nulo_e_parcial_ate_o_saldo_chegar(mundo: Mundo) -> None:
    c = mundo.conexao()
    mundo.conta(c, "cc", "checking", "Corrente", "100.00")
    mundo.conta(c, "cartao", "credit_card", "Cartão Roxo", None)
    html = mundo.pagina()
    assert "Total parcial" in html
    assert "Cartão Roxo: valor não informado" in html
    mundo.conta(c, "cartao", "credit_card", "Cartão Roxo", "30.00")
    html = mundo.pagina()
    assert "Total parcial" not in html
    assert "R$ 70,00" in html


def test_emprestimo_em_conta_sintetica_conta_uma_vez(mundo: Mundo) -> None:
    c = mundo.conexao()
    mundo.conta(c, "cc", "checking", "Corrente", "1000.00")
    sint = mundo.conta(c, "loan:L1", "loan", "Consignado", None)
    mundo.emprestimo(c, sint, "L1", None)
    html = mundo.pagina()
    assert "Total parcial" in html
    assert "Consignado: valor não informado" in html
    mundo.emprestimo(c, sint, "L1", "400.00")
    html = mundo.pagina()
    assert "Total parcial" not in html
    assert "R$ 600,00" in html
    assert html.count("Consignado") == 1  # uma só linha na lista


def test_conta_real_de_financiamento_sem_emprestimo_e_parcial(mundo: Mundo) -> None:
    c = mundo.conexao()
    mundo.conta(c, "cc", "checking", "Corrente", "1000.00")
    real = mundo.conta(c, "fin", "loan", "Financiamento Casa", "999.00")
    html = mundo.pagina()
    assert "Total parcial" in html
    assert "Financiamento Casa: valor não informado" in html
    mundo.emprestimo(c, real, "L9", "300.00")
    html = mundo.pagina()
    assert "Total parcial" not in html
    assert "R$ 700,00" in html


def test_emprestimo_passa_da_sintetica_para_a_real(mundo: Mundo) -> None:
    c = mundo.conexao()
    mundo.conta(c, "cc", "checking", "Corrente", "1000.00")
    sint = mundo.conta(c, "loan:L1", "loan", "Sintética", None)
    mundo.emprestimo(c, sint, "L1", "400.00")
    real = mundo.conta(c, "fin", "loan", "Financiamento", None)
    mundo.emprestimo(c, real, "L1", "400.00")  # mesma linha, agora na conta real
    html = mundo.pagina()
    assert "R$ 600,00" in html
    assert "Total parcial" not in html
    assert "Sintética" not in html


def test_conta_real_some_e_emprestimo_vem_sem_conta(mundo: Mundo) -> None:
    c = mundo.conexao()
    mundo.conta(c, "cc", "checking", "Corrente", "1000.00")
    real = mundo.conta(c, "fin", "loan", "Financiamento", None)
    mundo.emprestimo(c, real, "L1", "400.00")
    sint = mundo.conta(c, "loan:L1", "loan", "Sintética", None)
    mundo.emprestimo(c, sint, "L1", "350.00")
    mundo.db(lambda conn: accounts.mark_missing_accounts(conn, c, {"cc", "loan:L1"}))
    html = mundo.pagina()
    assert "R$ 650,00" in html
    assert "Total parcial" not in html


def test_conta_real_presente_cujo_emprestimo_deixa_de_vir(mundo: Mundo) -> None:
    c = mundo.conexao()
    mundo.conta(c, "cc", "checking", "Corrente", "1000.00")
    real = mundo.conta(c, "fin", "loan", "Financiamento", None)
    mundo.emprestimo(c, real, "L1", "400.00")
    mundo.db(lambda conn: accounts.mark_missing_loans(conn, c, set()))
    html = mundo.pagina()
    assert "Total parcial" in html
    assert "Financiamento: valor não informado" in html
    assert "R$ 1.000,00" in html  # sem descontar o outstanding antigo
    mundo.emprestimo(c, real, "L1", "400.00")
    html = mundo.pagina()
    assert "Total parcial" not in html
    assert "R$ 600,00" in html


def test_cartao_deixa_de_ser_listado_e_volta(mundo: Mundo) -> None:
    c = mundo.conexao()
    mundo.conta(c, "cc", "checking", "Corrente", "1000.00")
    mundo.conta(c, "cartao", "credit_card", "Cartão", "200.00")
    mundo.db(lambda conn: accounts.mark_missing_accounts(conn, c, {"cc"}))
    html = mundo.pagina()
    assert "Total parcial" in html
    assert "Cartão: não listada desde" in html
    assert "R$ 1.000,00" in html
    mundo.conta(c, "cartao", "credit_card", "Cartão", "200.00")
    html = mundo.pagina()
    assert "Total parcial" not in html
    assert "R$ 800,00" in html
