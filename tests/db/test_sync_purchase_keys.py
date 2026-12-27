"""Rodada com Postgres (A-T13c2): duas compras (A e B) com a mesma chave estimada; com o mesmo
número de parcela a chave é ambígua e nada se propaga (R7, R9; design "Installments
and competence month")."""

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
from finapp.sync.derive import Deriver
from finapp.sync.runner import run

HOJE = dt.date(2025, 2, 15)  # janeiro é mês fechado
JAN, FEV, MAR = (dt.date(2025, m, 10) for m in (1, 2, 3))
FIXTURES = Path(__file__).resolve().parents[1] / "fixtures" / "pluggy"
CARTAO = "acc-exemplo-cartao"


class Pluggy:
    """Fixtures sintéticas no formato da Pluggy, regravadas em `dir` a cada rodada e lidas pelo
    `FakeProvider`: o item e o cartão das fixtures, com lançamentos mutáveis (a ordem do dict é a
    ordem do lote)."""

    def __init__(self, dir: Path) -> None:
        self.dir = dir
        self.txs: dict[str, Any] = {}
        contas = json.loads((FIXTURES / "accounts.json").read_text(encoding="utf-8"))["results"]
        self.contas = [c for c in contas if c["id"] == CARTAO]

    def tx(self, id: str, d: dt.date, no: int | None = None, pendente: bool = False,
           valor: float = 10.0, cat: str | None = None) -> None:  # fmt: skip
        meta = {"installmentNumber": no, "totalInstallments": 3} if no else None
        self.txs.pop(id, None)
        self.txs[id] = {"id": id, "accountId": CARTAO, "date": f"{d}T12:00:00.000Z",
                        "description": "LOJA", "amount": valor, "amountInAccountCurrency": None,
                        "currencyCode": "BRL", "category": cat, "type": "DEBIT",
                        "status": "PENDING" if pendente else "POSTED",
                        "creditCardMetadata": meta}  # fmt: skip

    def provider(self) -> FakeProvider:
        (self.dir / "item.json").write_text((FIXTURES / "item.json").read_text(encoding="utf-8"))
        for nome, res in [("accounts", self.contas), ("transactions_card", list(self.txs.values())),
                          ("transactions_checking", []), ("bills", []), ("loans", [])]:  # fmt: skip
            (self.dir / f"{nome}.json").write_text(json.dumps({"results": res}), encoding="utf-8")
        return FakeProvider(self.dir)


@pytest.fixture
def p(tmp_path: Path) -> Pluggy:
    return Pluggy(tmp_path)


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
    adm.execute(sql + " values (%s, 'item-exemplo-1', 'ok')", (u,))
    with user_session(u) as conn:
        seed.load(conn)
    return u


def _sync(adm: psycopg.Connection, p: Pluggy) -> None:
    """Uma rodada com a janela de 12 meses (sem sucesso anterior): estornos em qualquer data."""
    adm.execute("update connections set provider_updated_at = null, last_success_at = null")
    stats = run(p.provider(), HOJE, now=dt.datetime.combine(HOJE, dt.time(12), dt.UTC))
    assert stats.connections_error == 0


def _cat(adm: psycopg.Connection, nome: str) -> uuid.UUID:
    row = adm.execute("select id from categories where name = %s", (nome,)).fetchone()
    assert row is not None
    return uuid.UUID(str(row[0]))


def _tx(adm: psycopg.Connection, ptx: str) -> tuple[Any, ...]:
    """(categoria, origem, `user_category_seq`)."""
    sql = "select c.name, t.category_source, t.user_category_seq from transactions t"
    sql += " left join categories c on c.id = t.category_id where t.provider_tx_id = %s"
    row = adm.execute(sql, (ptx,)).fetchone()
    assert row is not None
    return tuple(row)


def _txs(adm: psycopg.Connection, *ptxs: str) -> dict[str, tuple[Any, ...]]:
    return {t: _tx(adm, t) for t in ptxs}


def _corrige(adm: psycopg.Connection, u: uuid.UUID, ptx: str, nome: str) -> None:
    row = adm.execute("select id from transactions where provider_tx_id = %s", (ptx,)).fetchone()
    assert row is not None
    with user_session(u) as conn:
        assert purchases.correct_category(conn, row[0], _cat(adm, nome))


def _regra(adm: psycopg.Connection, u: uuid.UUID, nome: str, ptx: str | None = None) -> None:
    """Como a A-T18: corrige `ptx` (se houver), grava a regra e a reaplica (pula as protegidas)."""
    if ptx is not None:
        _corrige(adm, u, ptx, nome)
    with user_session(u) as conn:
        categories.lock_categorization(conn)
        rules.upsert_rule(conn, "LOJA", _cat(adm, nome), None)
        txs = transactions.list_by_merchant_from(conn, "LOJA", HOJE)
        for i in reapply(RuleUpsert("LOJA", _cat(adm, nome)), txs, HOJE):
            transactions.set_category(conn, i, _cat(adm, nome), "rule")


@pytest.mark.parametrize("primeira", ["b2", "b1"])
def test_efetivadas_em_rodadas_distintas(
    adm: psycopg.Connection, user: uuid.UUID, p: Pluggy, primeira: str
) -> None:
    p.tx("a1", JAN, no=1)
    p.tx("a3", MAR, no=3)
    p.tx("b1", JAN, pendente=True)  # sem os dados da parcela: sem chave
    p.tx("b2", FEV, pendente=True)
    _sync(adm, p)
    auto = _txs(adm, "a3", "b1")
    _corrige(adm, user, "a1", "Mercado")
    _corrige(adm, user, "b2", "Saúde")
    seq = {t: _tx(adm, t)[2] for t in ("a1", "b2")}  # capturadas só para conferir a ordem
    assert seq["a1"] < seq["b2"]
    editadas = {"a1": ("Mercado", "user", seq["a1"]), "b2": ("Saúde", "user", seq["b2"])}
    for t in (primeira, "b1" if primeira == "b2" else "b2"):
        p.tx(t, JAN if t == "b1" else FEV, no=int(t[1]))
        _sync(adm, p)
        if t == "b2" == primeira:  # B2 entra na chave: a compra fica com a edição mais recente
            assert _tx(adm, "a3")[:2] == ("Saúde", "installment")
    for _ in range(2):  # no fim e na reimportação
        assert _txs(adm, "a1", "b2", "a3", "b1") == editadas | auto
        _sync(adm, p)


def test_pendente_efetivada_com_outro_valor(
    adm: psycopg.Connection, user: uuid.UUID, p: Pluggy
) -> None:
    p.tx("a1", JAN, no=1)
    p.tx("b2", FEV, no=2, pendente=True)  # com os dados da parcela: mesma chave estimada
    _sync(adm, p)
    _corrige(adm, user, "a1", "Mercado")
    _corrige(adm, user, "b2", "Saúde")
    a1, b2 = _tx(adm, "a1"), _tx(adm, "b2")
    assert (a1[:2], b2[:2]) == (("Saúde", "user"), ("Saúde", "user"))
    p.tx("b2", FEV, no=2, valor=11.0)  # a chave muda
    for _ in range(2):
        _sync(adm, p)
        assert _txs(adm, "a1", "b2") == {"a1": ("Mercado", "user", a1[2]), "b2": b2}


def test_efetivada_sem_dados_de_parcelamento(
    adm: psycopg.Connection, user: uuid.UUID, p: Pluggy
) -> None:
    p.tx("a1", JAN, no=1, pendente=True)
    p.tx("b2", FEV, no=2)
    _sync(adm, p)
    _corrige(adm, user, "a1", "Mercado")
    _corrige(adm, user, "b2", "Saúde")
    a1, b2 = _tx(adm, "a1"), _tx(adm, "b2")
    assert a1[:2] == ("Saúde", "user")
    p.tx("a1", JAN)  # efetivada sem os dados da parcela: fica sem chave
    for _ in range(2):
        _sync(adm, p)
        assert _txs(adm, "a1", "b2") == {"a1": ("Mercado", "user", a1[2]), "b2": b2}


def test_efetivada_com_outro_numero_torna_a_chave_ambigua(
    adm: psycopg.Connection, user: uuid.UUID, p: Pluggy
) -> None:
    p.tx("a", JAN, no=1, pendente=True)
    p.tx("b", FEV, no=2)
    _sync(adm, p)
    _corrige(adm, user, "a", "Mercado")
    _corrige(adm, user, "b", "Saúde")
    a, b = _tx(adm, "a"), _tx(adm, "b")
    p.tx("a", FEV, no=2)  # 2/3 de 10/02: a mesma chave, só muda o `installment_no`
    for _ in range(2):  # na efetivação e na reimportação
        _sync(adm, p)
        assert _txs(adm, "a", "b") == {"a": ("Mercado", "user", a[2]), "b": b}


def test_herdeira_liberada_recebe_a_regra_vigente(
    adm: psycopg.Connection, user: uuid.UUID, p: Pluggy
) -> None:
    p.tx("a1", FEV, no=1)  # do mês corrente
    p.tx("b2", MAR, no=2, pendente=True)
    _sync(adm, p)
    _corrige(adm, user, "b2", "Saúde")
    assert _tx(adm, "a1")[:2] == ("Saúde", "installment")
    _regra(adm, user, "Mercado")  # a reaplicação pula a `installment`
    assert _tx(adm, "a1")[:2] == ("Saúde", "installment")
    p.tx("b2", MAR, no=2, valor=11.0)  # muda de chave
    for _ in range(2):  # na mesma rodada e na reimportação
        _sync(adm, p)
        assert _tx(adm, "a1") == ("Mercado", "rule", None)
        assert _tx(adm, "b2")[:2] == ("Saúde", "user")


def test_colisao_com_estorno_e_reativacao(
    adm: psycopg.Connection, user: uuid.UUID, p: Pluggy
) -> None:
    p.tx("a1", JAN, no=1)
    p.tx("a2", FEV, no=2)
    p.tx("b2", FEV, no=2)  # mesmo número de A2: chave ambígua
    _sync(adm, p)
    _corrige(adm, user, "a1", "Mercado")
    _corrige(adm, user, "b2", "Saúde")
    esperado = _txs(adm, "a1", "b2")
    assert [x[:2] for x in esperado.values()] == [("Mercado", "user"), ("Saúde", "user")]
    a2 = p.txs.pop("a2")
    for i in range(4):  # estorno, reimportação, reativação e reimportação
        if i == 2:
            p.txs["a2"] = a2
        _sync(adm, p)
        assert _txs(adm, "a1", "b2") == esperado
        sql = "select removed_at is null from transactions where provider_tx_id = 'a2'"
        assert adm.execute(sql).fetchone() == (i >= 2,)  # estornada nas duas primeiras


def _inicio(adm: psycopg.Connection, u: uuid.UUID, p: Pluggy) -> None:
    """A1 de janeiro em Mercado pelo mapa; B2 pendente (sem chave) corrigida para Saúde, criando a
    regra."""
    p.tx("a1", JAN, no=1, cat="Groceries")
    p.tx("b2", FEV, pendente=True)
    _sync(adm, p)
    assert _tx(adm, "a1") == ("Mercado", "map", None)
    _regra(adm, u, "Saúde", "b2")


@pytest.mark.parametrize("lote", [("b2", "a2"), ("a2", "b2")])
def test_chave_e_colisao_na_mesma_rodada(
    adm: psycopg.Connection, user: uuid.UUID, p: Pluggy, lote: tuple[str, str]
) -> None:
    _inicio(adm, user, p)
    for t in lote:  # B2 ganha a chave de A1 e chega A2 com o mesmo número
        p.tx(t, FEV, no=2)
    for _ in range(2):
        _sync(adm, p)
        assert _tx(adm, "a1") == ("Mercado", "map", None)
        assert _tx(adm, "b2")[:2] == ("Saúde", "user")


@pytest.mark.parametrize(("primeira", "juntar"), [("b2", False), ("a2", False), ("b2", True)])
def test_chave_e_colisao_em_rodadas_separadas(
    adm: psycopg.Connection, user: uuid.UUID, p: Pluggy, primeira: str, juntar: bool
) -> None:
    _inicio(adm, user, p)
    p.tx(primeira, FEV, no=2)
    _sync(adm, p)
    if primeira == "b2":  # herança: A1 fica com a escolha de B2
        assert _tx(adm, "a1")[:2] == ("Saúde", "installment")
    if juntar:
        with user_session(user) as conn:
            categories.merge_categories(conn, _cat(adm, "Mercado"), _cat(adm, "Restaurante"))
    p.tx("a2" if primeira == "b2" else "b2", FEV, no=2)
    for _ in range(2):  # a herança desfeita devolve a anterior, sem a regra de Saúde (mês fechado)
        _sync(adm, p)
        assert _tx(adm, "a1") == ("Restaurante" if juntar else "Mercado", "map", None)
        assert _tx(adm, "b2")[:2] == ("Saúde", "user")


def test_competencia_anterior_e_a_da_linha_antes_da_gravacao(
    adm: psycopg.Connection, user: uuid.UUID, p: Pluggy, monkeypatch: pytest.MonkeyPatch
) -> None:
    """#222: linha antiga com competência nula e data nova: o mês anterior é o da data antiga."""
    p.tx("x", JAN)
    _sync(adm, p)
    adm.execute("update transactions set competence_month = null where provider_tx_id = 'x'")
    pend: dict[uuid.UUID, tuple[bool, dt.date]] = {}
    flush = Deriver.flush

    def espia(self: Deriver) -> None:
        pend.update(self.pend)
        flush(self)

    monkeypatch.setattr(Deriver, "flush", espia)
    p.tx("x", FEV)
    _sync(adm, p)
    assert list(pend.values()) == [(True, JAN.replace(day=1))]
