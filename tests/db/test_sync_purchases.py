"""Rodada com Postgres (A-T13c): compras parceladas reconciliadas depois do lote da conta."""

from __future__ import annotations

import datetime as dt
import json
import uuid
from collections.abc import Iterator
from pathlib import Path
from typing import Any

import psycopg
import pytest

from finapp.db import close_pool, init_pool, user_session
from finapp.db.repos import categories, purchases, rules, transactions
from finapp.providers.fake import FakeProvider
from finapp.rules.categorize import RuleUpsert, reapply
from finapp.sync import seed
from finapp.sync.runner import run

HOJE = dt.date(2025, 2, 5)
LOJA = "LOJA"
FIXTURES = Path(__file__).resolve().parents[1] / "fixtures" / "pluggy"
CARTAO = "acc-exemplo-cartao"


class Prov:
    """Fixtures sintéticas no formato da Pluggy, regravadas em `dir` antes de cada rodada e lidas
    pelo `FakeProvider`: o item e o cartão das fixtures, com lançamentos e faturas mutáveis."""

    def __init__(self, dir: Path) -> None:
        self.dir = dir
        self.txs: dict[str, Any] = {}
        self.bills: dict[str, Any] = {}
        self.contas = [c for c in _json("accounts.json") if c["id"] == CARTAO]

    def tx(self, id: str, d: dt.date, no: int | None = None, total: int = 3,
           status: str = "POSTED", cat: str | None = None, bill: str | None = None,
           amount: float = 10.0) -> None:  # fmt: skip
        meta: dict[str, Any] = {"billId": bill} if bill else {}
        if no is not None:
            meta |= {"installmentNumber": no, "totalInstallments": total}
        self.txs[id] = {"id": id, "accountId": CARTAO, "date": f"{d}T12:00:00.000Z",
                        "description": LOJA, "amount": amount, "amountInAccountCurrency": None,
                        "currencyCode": "BRL", "category": cat, "status": status,
                        "type": "DEBIT", "creditCardMetadata": meta or None}  # fmt: skip

    def bill(self, id: str, due: dt.date) -> None:
        self.bills[id] = {"id": id, "dueDate": f"{due}T00:00:00.000Z", "totalAmount": 10.0,
                          "totalAmountCurrencyCode": "BRL"}  # fmt: skip

    def provider(self) -> FakeProvider:
        (self.dir / "item.json").write_text((FIXTURES / "item.json").read_text(encoding="utf-8"))
        for nome, res in [("accounts", self.contas), ("transactions_card", list(self.txs.values())),
                          ("transactions_checking", []), ("bills", list(self.bills.values())),
                          ("loans", [])]:  # fmt: skip
            (self.dir / f"{nome}.json").write_text(json.dumps({"results": res}), encoding="utf-8")
        return FakeProvider(self.dir)


def _json(nome: str) -> list[Any]:
    resultados: list[Any] = json.loads((FIXTURES / nome).read_text(encoding="utf-8"))["results"]
    return resultados


@pytest.fixture
def p(tmp_path: Path) -> Prov:
    return Prov(tmp_path)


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
    sql = "insert into connections (user_id, provider_item_id, status)"
    sql += " values (%s, 'item-exemplo-1', 'ok')"
    adm.execute(sql, (u,))
    with user_session(u) as conn:
        seed.load(conn)
    return u


def _sync(adm: psycopg.Connection, p: Prov) -> None:
    """Uma rodada com a janela de 12 meses (sem sucesso anterior): estornos em qualquer data."""
    adm.execute("update connections set provider_updated_at = null, last_success_at = null")
    stats = run(p.provider(), HOJE, now=dt.datetime.combine(HOJE, dt.time(12), dt.UTC))
    assert stats.connections_error == 0


def _ids(adm: psycopg.Connection) -> dict[str, uuid.UUID]:
    return dict(adm.execute("select name, id from categories").fetchall())


def _tx(adm: psycopg.Connection, ptx: str) -> tuple[Any, ...]:
    """(id, categoria, origem, `user_category_seq`, ativa)."""
    sql = "select t.id, c.name, t.category_source, t.user_category_seq, t.removed_at is null"
    sql += " from transactions t left join categories c on c.id = t.category_id"
    row = adm.execute(sql + " where t.provider_tx_id = %s", (ptx,)).fetchone()
    assert row is not None
    return tuple(row)


def _corrige(adm: psycopg.Connection, u: uuid.UUID, ptx: str, nome: str) -> None:
    with user_session(u) as conn:
        assert purchases.correct_category(conn, _tx(adm, ptx)[0], _ids(adm)[nome])


def _regra(adm: psycopg.Connection, u: uuid.UUID, ptx: str) -> None:
    """Como a A-T18: corrige `ptx` para Restaurante, grava a regra e a reaplica (pula as
    protegidas)."""
    _corrige(adm, u, ptx, "Restaurante")
    cat = _ids(adm)["Restaurante"]
    with user_session(u) as conn:
        categories.lock_categorization(conn)
        rules.upsert_rule(conn, LOJA, cat, _tx(adm, ptx)[0])
        txs = transactions.list_by_merchant_from(conn, LOJA, HOJE)
        for i in reapply(RuleUpsert(LOJA, cat), txs, HOJE):
            transactions.set_category(conn, i, cat, "rule")


def test_estorno_da_unica_editada_e_reativacao(
    adm: psycopg.Connection, user: uuid.UUID, p: Prov
) -> None:
    p.tx("a1", dt.date(2025, 1, 3), no=1, total=2)
    p.tx("a2", dt.date(2025, 2, 3), no=2, total=2)
    p.tx("ref", dt.date(2025, 2, 1))  # outra compra do estabelecimento
    _sync(adm, p)
    _corrige(adm, user, "a1", "Saúde")
    _regra(adm, user, "ref")  # a A-T18 pula a `installment`
    a1, a2 = _tx(adm, "a1"), _tx(adm, "a2")
    assert (a1[1:], a2[1:3]) == (("Saúde", "user", a1[3], True), ("Saúde", "installment"))
    del p.txs["a1"]  # (4b) estornada: a outra perde a herança e é decidida na mesma rodada
    _sync(adm, p)
    assert _tx(adm, "a2") == (a2[0], "Restaurante", "rule", None, True)
    assert _tx(adm, "a1") == (a1[0], "Saúde", "user", a1[3], False)
    p.tx("a1", dt.date(2025, 1, 3), no=1, total=2)  # reativada com a mesma chave
    for _ in range(2):
        _sync(adm, p)
        assert _tx(adm, "a1") == a1  # sem nova edição nem avanço da ordem
        assert _tx(adm, "a2") == (a2[0], "Saúde", "installment", None, True)


@pytest.mark.parametrize("editada", ["b1", "b2"])
def test_pendente_efetivada_entra_na_compra(
    adm: psycopg.Connection, user: uuid.UUID, p: Prov, editada: str
) -> None:
    p.tx("b1", dt.date(2025, 1, 3), no=1, total=2)
    p.tx("b2", dt.date(2025, 2, 3), status="PENDING")  # sem os dados da parcela, sem chave
    _sync(adm, p)
    ids = {t: _tx(adm, t)[0] for t in ("b1", "b2")}
    _corrige(adm, user, editada, "Saúde")
    p.tx("b2", dt.date(2025, 2, 3), no=2, total=2)  # efetivada com a mesma chave
    for _ in range(2):
        _sync(adm, p)
        for t in ("b1", "b2"):
            origem = "user" if t == editada else "installment"
            assert _tx(adm, t)[:3] == (ids[t], "Saúde", origem)
    sql = "select competence_month, count(*) filter (where category_source = 'user')"
    sql += " from transactions group by 1 order by 1"
    mes = dt.date(2025, 1 if editada == "b1" else 2, 1)
    esperado = [(dt.date(2025, m, 1), int(mes.month == m)) for m in (1, 2)]
    assert adm.execute(sql).fetchall() == esperado  # só o mês da editada conta uma correção


def test_duas_correcoes_e_a_terceira_importada_depois(
    adm: psycopg.Connection, user: uuid.UUID, p: Prov
) -> None:
    p.tx("c1", dt.date(2024, 12, 3), no=1)
    p.tx("c2", dt.date(2025, 1, 3), no=2)
    _sync(adm, p)
    _corrige(adm, user, "c1", "Mercado")
    _corrige(adm, user, "c2", "Saúde")
    p.tx("c3", dt.date(2025, 2, 3), no=3)
    _sync(adm, p)
    c = [_tx(adm, t) for t in ("c1", "c2", "c3")]
    assert [x[1:3] for x in c] == [("Saúde", "user"), ("Saúde", "user"), ("Saúde", "installment")]
    assert c[0][3] < c[1][3]
    assert c[2][3] is None


@pytest.mark.parametrize("ordem", [("d1", "d2"), ("d2", "d1")])
def test_duas_editadas_formam_o_grupo(
    adm: psycopg.Connection, user: uuid.UUID, p: Prov, ordem: tuple[str, str]
) -> None:
    p.tx("d1", dt.date(2025, 1, 3), no=1, total=2)
    p.tx("d2", dt.date(2025, 2, 3), status="PENDING")
    _sync(adm, p)
    escolha = {"d1": "Mercado", "d2": "Saúde"}
    for t in ordem:
        _corrige(adm, user, t, escolha[t])
    p.tx("d2", dt.date(2025, 2, 3), no=2, total=2)
    _sync(adm, p)
    antes = [_tx(adm, t) for t in ("d1", "d2")]
    assert [x[1:3] for x in antes] == [(escolha[ordem[1]], "user")] * 2
    _sync(adm, p)  # reimportação: nada muda
    assert [_tx(adm, t) for t in ("d1", "d2")] == antes


@pytest.mark.parametrize("antes", [True, False])
def test_liberada_da_proxima_fatura_recebe_a_regra(
    adm: psycopg.Connection, user: uuid.UUID, p: Prov, antes: bool
) -> None:
    p.bill("mar", dt.date(2025, 3, 10))
    p.tx("e1", dt.date(2025, 1, 3), no=1, total=2, cat="Groceries")
    p.tx("e2", dt.date(2025, 2, 3), no=2, total=2, cat="Groceries", bill="mar")
    p.tx("ref", dt.date(2025, 2, 1))
    _sync(adm, p)
    assert _tx(adm, "e2")[1:3] == ("Mercado", "map")
    _corrige(adm, user, "e1", "Saúde")
    assert _tx(adm, "e2")[1:3] == ("Saúde", "installment")
    if antes:
        _regra(adm, user, "ref")
    p.tx("e1", dt.date(2025, 1, 3), no=1, total=2, cat="Groceries", amount=11.0)  # nova chave
    _sync(adm, p)
    assert _tx(adm, "e2")[1:3] == (("Restaurante", "rule") if antes else ("Mercado", "map"))
    if not antes:
        _regra(adm, user, "ref")
    for i in range(3):  # logo depois da rodada (ou da reaplicação) e nas reimportações
        if i:
            _sync(adm, p)
        assert _tx(adm, "e2")[1:3] == ("Restaurante", "rule")
        assert _tx(adm, "e1")[1:3] == ("Saúde", "user")
