"""Rodada com Postgres (A-T13b): derivados, competência pela fatura e decisão da categoria."""

from __future__ import annotations

import datetime as dt
import json
import uuid
from collections.abc import Iterator
from decimal import Decimal
from pathlib import Path
from typing import Any

import psycopg
import pytest

from finapp.db import close_pool, init_pool, user_session
from finapp.db.repos import categories, purchases, rules, transactions
from finapp.providers.base import ProviderAccount, ProviderBill, ProviderItem, ProviderTransaction
from finapp.providers.fake import FakeProvider
from finapp.rules.categorize import RuleUpsert, reapply
from finapp.sync import seed
from finapp.sync.runner import run

FIXTURES = Path(__file__).resolve().parents[1] / "fixtures" / "pluggy"
JAN, FEV = dt.date(2025, 1, 20), dt.date(2025, 2, 5)
REST = "JOAO RESTAURANTE"


class Prov:  # um cartão (`card`) com lançamentos e faturas mutáveis
    def __init__(self) -> None:
        self.txs: dict[str, ProviderTransaction] = {}
        self.bills: dict[str, ProviderBill] = {}

    def tx(self, id: str, d: dt.date, desc: str = "COMPRA", cat: str | None = None,
           status: Any = "posted", bill: str | None = None) -> None:  # fmt: skip
        self.txs[id] = ProviderTransaction(
            id=id, account_id="card", date=d, amount=Decimal("-10"), description=desc,
            category=cat, status=status, installment_no=None, installment_total=None,
            bill_id=bill, raw={"id": id},
        )  # fmt: skip

    def bill(self, id: str, due: dt.date, close: dt.date | None = None) -> None:
        self.bills[id] = ProviderBill(
            id=id, account_id="card", close_date=close or due - dt.timedelta(days=10), due_date=due,
            total=Decimal("10"), raw={"id": id},
        )  # fmt: skip

    def get_item(self, item_id: str) -> ProviderItem:
        return ProviderItem(id=item_id, institution="B", status="ok", updated_at=None)

    def list_bills(self, account_id: str) -> list[ProviderBill]:
        return list(self.bills.values())

    def list_loans(self, item_id: str) -> list[Any]:
        return []

    def list_accounts(self, item_id: str) -> list[ProviderAccount]:
        return [ProviderAccount(id="card", item_id=item_id, kind="credit_card", name="c",
                                balance=None, credit_limit=None, raw={})]  # fmt: skip

    def list_transactions(self, account_id: str, since: dt.date) -> list[ProviderTransaction]:
        return [t for t in self.txs.values() if t.date >= since]


@pytest.fixture
def adm(db_url: str, migrated: list[str]) -> Iterator[psycopg.Connection]:
    with psycopg.connect(db_url, autocommit=True) as c:
        c.execute("truncate users, sync_runs cascade")
        init_pool(db_url, local_role="finapp_sync", min_size=1, max_size=2)
        yield c
        close_pool()


@pytest.fixture
def user(adm: psycopg.Connection) -> uuid.UUID:
    u = uuid.uuid4()
    adm.execute("insert into users (id, email) values (%s, %s)", (u, f"{u.hex}@example.com"))
    sql = "insert into connections (user_id, provider_item_id, status) values (%s, 'i1', 'ok')"
    adm.execute(sql, (u,))
    with user_session(u) as conn:
        seed.load(conn)
    return u


def _sync(p: Any, hoje: dt.date) -> None:
    """Uma rodada esperada: uma conexão com erro a desfaz e deixaria o estado da anterior."""
    stats = run(p, hoje, now=dt.datetime.combine(hoje, dt.time(12), dt.UTC))
    assert stats.connections_error == 0


def _ids(adm: psycopg.Connection) -> dict[str, uuid.UUID]:
    return dict(adm.execute("select name, id from categories").fetchall())


def _cat(adm: psycopg.Connection, tx: str | uuid.UUID) -> tuple[Any, ...]:
    sql = "select t.id, c.name, t.category_source, t.competence_month from transactions t join"
    sql += " categories c on c.id = t.category_id where t.provider_tx_id = %s or t.id::text = %s"
    row = adm.execute(sql, (str(tx), str(tx))).fetchone()
    assert row is not None
    return tuple(row)


def _regra(adm: psycopg.Connection, u: uuid.UUID, hoje: dt.date, ref: str | None = None) -> None:
    """Como a A-T18: corrige `ref` (se houver), grava a regra de REST e a reaplica desde `hoje`."""
    cat, tx = _ids(adm)["Restaurante"], _cat(adm, ref)[0] if ref else None
    with user_session(u) as conn:
        if tx is not None:
            purchases.correct_category(conn, tx, cat)
        categories.lock_categorization(conn)
        rules.upsert_rule(conn, REST, cat, tx)
        txs = transactions.list_by_merchant_from(conn, REST, hoje)
        for i in reapply(RuleUpsert(REST, cat), txs, hoje):
            transactions.set_category(conn, i, cat, "rule")


def test_edicao_manual_sobrevive_e_derivados(adm: psycopg.Connection, user: uuid.UUID) -> None:
    adm.execute("update connections set provider_item_id = 'item-exemplo-1'")
    fake, hoje = FakeProvider(FIXTURES), dt.date(2026, 10, 31)
    _sync(fake, hoje)
    chaves = "select array_agg(distinct purchase_key) from transactions where installment_no > 0"
    k = adm.execute(chaves).fetchone()[0]  # type: ignore[index]
    assert [len(x) for x in k] == [32]  # 3/12 e 4/12: uma compra, uma chave
    vazios = "select count(*) from transactions where category_id is null or merchant_norm is null"
    assert adm.execute(vazios).fetchone() == (0,)
    alvo = adm.execute("select id from transactions order by id limit 1").fetchone()[0]  # type: ignore[index]
    with user_session(user) as conn:
        purchases.correct_category(conn, alvo, _ids(adm)["Lazer"])
    sql = "update transactions set category_id = null where category_source = 'map'"
    assert adm.execute(sql + " and competence_month < '2026-10-01'").rowcount > 0  # FK
    adm.execute("update connections set provider_updated_at = null, last_success_at = null")
    _sync(fake, hoje)  # (5); 12 meses: a histórica inalterada sem categoria volta a ter uma
    assert adm.execute(vazios).fetchone() == (0,)
    assert _cat(adm, alvo)[1:3] == ("Lazer", "user")
    assert adm.execute(chaves).fetchone() == (k,)  # a chave é estável na reimportação


def test_categorias_padrao_mapa_e_regras_pelo_id(adm: psycopg.Connection, user: uuid.UUID) -> None:
    ids = _ids(adm)
    with user_session(user) as conn:
        categories.rename_category(conn, ids["Mercado"], "Feira")
        categories.rename_category(conn, ids["Outros"], "Diversos")
    p = Prov()
    p.tx("m", JAN, cat="Groceries")
    p.tx("o", JAN)
    _sync(p, JAN)
    assert (_cat(adm, "m")[1], _cat(adm, "o")[1]) == ("Feira", "Diversos")
    assert set(_ids(adm).values()) == set(ids.values())  # mesmos ids, nenhuma nova
    with user_session(user) as conn:
        categories.merge_categories(conn, ids["Mercado"], ids["Restaurante"])
        categories.merge_categories(conn, ids["Outros"], ids["Lazer"])
        minha = categories.create_category(conn, "Minha").id
        regra = categories.create_category(conn, "Padaria").id
        categories.upsert_provider_map(conn, "Food and drinks", minha)
        categories.rename_category(conn, minha, "Renomeada")
        categories.create_category(conn, "Minha")  # nome antigo reutilizado
        rules.upsert_rule(conn, "PADARIA", regra, None)
    p.tx("m2", JAN, cat="Groceries")
    p.tx("o2", JAN)
    p.tx("map", JAN, cat="Food and drinks")
    p.tx("reg", JAN, desc="PADARIA", cat="Eating out")
    _sync(p, JAN)
    assert [_cat(adm, t)[1] for t in ("m2", "o2", "map", "reg")] == [
        "Restaurante", "Lazer", "Renomeada", "Padaria"]  # fmt: skip
    with user_session(user) as conn:
        categories.archive_category(conn, minha)
        categories.archive_category(conn, regra)
    p.tx("map2", JAN, cat="Food and drinks")
    p.tx("reg2", JAN, desc="PADARIA", cat="Groceries")
    _sync(p, JAN)  # a próxima opção ativa; as antigas (inalteradas) ficam
    assert [_cat(adm, t)[1] for t in ("map2", "reg2", "map", "reg")] == [
        "Restaurante", "Restaurante", "Renomeada", "Padaria"]  # fmt: skip


@pytest.mark.parametrize("antes", [True, False])
def test_janeiro_correcao_antes_ou_depois_da_efetivacao(
    adm: psycopg.Connection, user: uuid.UUID, antes: bool
) -> None:
    hoje = dt.date(2025, 1, 10)
    p = Prov()
    p.bill("fev", dt.date(2025, 2, 10))
    p.tx("ref", dt.date(2025, 1, 5), desc=REST)
    p.tx("dez", dt.date(2024, 11, 20), desc=REST)  # in the previous month's bill
    p.tx("inst", dt.date(2025, 1, 6), desc=REST, status="pending", bill="fev")
    p.tx("p", dt.date(2025, 1, 8), status="pending", bill="fev")
    p.tx("q", dt.date(2025, 1, 9), status="pending")  # do mês, descrição genérica
    _sync(p, hoje)
    adm.execute("update transactions set category_source = 'installment', category_id = %s"
                " where provider_tx_id = 'inst'", (_ids(adm)["Lazer"],))  # fmt: skip
    pid, qid = _cat(adm, "p")[0], _cat(adm, "q")[0]
    if antes:
        _regra(adm, user, hoje, "ref")
    p.tx("p", dt.date(2025, 1, 8), desc=REST, bill="fev")
    p.tx("inst", dt.date(2025, 1, 6), desc=REST, bill="fev")
    p.tx("q", dt.date(2025, 1, 9), desc=REST)
    _sync(p, hoje)
    if not antes:
        _regra(adm, user, hoje, "ref")
    for d in (hoje, dt.date(2025, 2, 3)):
        _sync(p, d)
        assert _cat(adm, "p") == (pid, "Restaurante", "rule", dt.date(2025, 2, 1))
        assert _cat(adm, "q") == (qid, "Restaurante", "rule", dt.date(2025, 2, 1))
        assert _cat(adm, "dez")[1:3] == ("Outros", "default")
        assert _cat(adm, "inst")[1:3] == ("Lazer", "installment")


@pytest.mark.parametrize("so_vencimento", [False, True])
@pytest.mark.parametrize("antes", [True, False])
def test_fevereiro_pendente_de_janeiro_vai_para_fevereiro(
    adm: psycopg.Connection, user: uuid.UUID, antes: bool, so_vencimento: bool
) -> None:
    p = Prov()
    p.bill("jan", dt.date(2025, 1, 25))
    p.bill("fev", dt.date(2025, 2, 25))
    p.tx("ref", dt.date(2025, 2, 1), desc=REST)
    p.tx("p", dt.date(2025, 1, 12), desc=REST, status="pending", bill="jan")
    _sync(p, FEV)
    pid = _cat(adm, "p")[0]
    assert _cat(adm, "p")[1:] == ("Outros", "default", dt.date(2025, 1, 1))
    if antes:
        _regra(adm, user, FEV, "ref")
    if so_vencimento:  # o fechamento fica: só o vencimento muda
        p.bill("jan", dt.date(2025, 2, 25), close=dt.date(2025, 1, 15))
    else:
        p.tx("p", dt.date(2025, 1, 12), desc=REST, bill="fev")
    _sync(p, FEV)
    assert _cat(adm, "p")[3] == dt.date(2025, 2, 1)  # já nesta rodada
    if not antes:
        _regra(adm, user, FEV, "ref")
    for d in (FEV, FEV + dt.timedelta(days=1)):
        _sync(p, d)
        assert _cat(adm, "p") == (pid, "Restaurante", "rule", dt.date(2025, 2, 1))


def test_fatura_volta_ao_mes_anterior(adm: psycopg.Connection, user: uuid.UUID) -> None:
    p = Prov()
    p.bill("f", dt.date(2025, 2, 25))
    p.tx("p", dt.date(2025, 1, 20), status="pending", bill="f")
    _sync(p, FEV)
    _regra(adm, user, FEV)
    p.tx("p", dt.date(2025, 1, 20), desc=REST, bill="f")  # efetivada e, na mesma resposta,
    p.bill("f", dt.date(2025, 1, 25))  # a fatura volta para janeiro: a categoria fica
    for d in (FEV, FEV + dt.timedelta(days=1)):
        _sync(p, d)
        assert _cat(adm, "p")[1:] == ("Outros", "default", dt.date(2025, 1, 1))


@pytest.mark.parametrize(("reservada", "antes"), [(False, True), (False, False), (True, True)])
def test_fatura_sem_transacoes_refaz_compra_fora_da_janela(
    adm: psycopg.Connection, user: uuid.UUID, reservada: bool, antes: bool
) -> None:
    p = Prov()
    if not reservada:  # senão a fatura ainda não foi listada: `ensure_bill` a reserva
        p.bill("f", dt.date(2025, 1, 25))
    p.tx("c", dt.date(2025, 1, 5), desc=REST, bill="f")
    _sync(p, JAN)
    cid = _cat(adm, "c")[0]
    assert _cat(adm, "c")[1:] == ("Outros", "default", dt.date(2025, 1, 1))
    p.txs.clear()  # fora da janela: o provedor só devolve a fatura, com vencimento em fevereiro
    p.bill("f", dt.date(2025, 2, 25))
    if antes:
        _regra(adm, user, FEV)
    _sync(p, FEV)
    if not antes:
        _regra(adm, user, FEV)
    for d in (FEV, FEV + dt.timedelta(days=1)):
        _sync(p, d)
        assert _cat(adm, "c") == (cid, "Restaurante", "rule", dt.date(2025, 2, 1))


def _fake_fevereiro(dir: Path) -> FakeProvider:
    """Fixtures sintéticas: o item e o cartão das fixtures, com uma só compra de fevereiro."""
    (dir / "item.json").write_text((FIXTURES / "item.json").read_text(encoding="utf-8"))
    contas = json.loads((FIXTURES / "accounts.json").read_text(encoding="utf-8"))["results"]
    cartao = [c for c in contas if c["id"] == "acc-exemplo-cartao"]
    compra = {"id": "tx-fev", "accountId": "acc-exemplo-cartao", "date": "2025-02-05T12:00:00.000Z",
              "description": "COMPRA EXEMPLO", "amount": 10.0, "amountInAccountCurrency": None,
              "currencyCode": "BRL", "category": "Food and drinks", "status": "POSTED",
              "type": "DEBIT", "creditCardMetadata": None}  # fmt: skip
    for nome, res in [("accounts", cartao), ("transactions_card", [compra]),
                      ("transactions_checking", []), ("bills", []), ("loans", [])]:  # fmt: skip
        (dir / f"{nome}.json").write_text(json.dumps({"results": res}), encoding="utf-8")
    return FakeProvider(dir)


def test_competencia_nula_preenchida_no_mesmo_mes_nao_muda(
    adm: psycopg.Connection, user: uuid.UUID, tmp_path: Path
) -> None:
    adm.execute("update connections set provider_item_id = 'item-exemplo-1'")
    fake = _fake_fevereiro(tmp_path)
    with user_session(user) as conn:
        minha = categories.create_category(conn, "Minha").id
        categories.upsert_provider_map(conn, "Food and drinks", minha)
    sql = "select id, category_id, category_source, competence_month from transactions"
    sql += " where provider_tx_id = 'tx-fev'"
    _sync(fake, FEV)
    mid, cat, origem, _ = adm.execute(sql).fetchone()  # type: ignore[misc]
    assert (cat, origem) == (minha, "map")
    adm.execute("update transactions set competence_month = null where id = %s", (mid,))
    with user_session(user) as conn:
        categories.archive_category(conn, minha)
    adm.execute("update connections set provider_updated_at = null, last_success_at = null")
    _sync(fake, FEV)  # reimportada inalterada: a competência efetiva já era fevereiro
    assert adm.execute(sql).fetchone() == (mid, minha, "map", dt.date(2025, 2, 1))
