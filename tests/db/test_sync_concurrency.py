"""Rodada concorrente com a correção (A-T18) e a junção (A-T3e2), com duas conexões reais: a trava
`lock_categorization` serializa as duas (R6, R7, R9, ADR-04; design "Rodada de sincronização").

Padrão da A-T3e2 e da A-T3g2: a espera é comprovada por `pg_stat_activity` (trava consultiva) e
`pg_blocking_pids`, com prazo, antes do commit da primeira; as exceções das threads chegam ao
teste."""

from __future__ import annotations

import datetime as dt
import json
import threading
import time
import uuid
from collections.abc import Callable, Iterator
from pathlib import Path
from typing import Any

import psycopg
import pytest

from finapp.db import close_pool, init_pool, user_session
from finapp.db.repos import categories, purchases, rules, transactions
from finapp.providers.base import ProviderLoan
from finapp.providers.fake import FakeProvider
from finapp.rules.categorize import reapply, rule_from_correction
from finapp.sync import seed
from finapp.sync.runner import RunStats, run

HOJE = dt.date(2025, 2, 5)
JAN, FEV1, FEV3 = dt.date(2025, 1, 3), dt.date(2025, 2, 1), dt.date(2025, 2, 3)
FIXTURES = Path(__file__).resolve().parents[1] / "fixtures" / "pluggy"
CARTAO = "acc-exemplo-cartao"
# A sessão `pid` espera a trava consultiva de outra / alguma sessão espera a trava de `pid`.
ESPERA = "select wait_event = 'advisory' and cardinality(pg_blocking_pids(pid)) > 0"
ESPERA += " from pg_stat_activity where pid = %s"
ESPERA_POR = "select exists (select 1 from pg_stat_activity where wait_event = 'advisory'"
ESPERA_POR += " and %s = any(pg_blocking_pids(pid)))"

Abrir = Callable[[], psycopg.Connection]


class Pluggy:
    """Fixtures sintéticas no formato da Pluggy, regravadas em `dir` e lidas pelo `FakeProvider`
    (a ordem do dict é a ordem do lote). Com `pausa`, a rodada para em `list_loans`, depois de
    gravar e categorizar as transações do cartão, ainda sem commit, até `segue`."""

    def __init__(self, dir: Path) -> None:
        self.dir = dir
        self.txs: dict[str, Any] = {}
        contas = json.loads((FIXTURES / "accounts.json").read_text(encoding="utf-8"))["results"]
        self.contas = [c for c in contas if c["id"] == CARTAO]
        self.chegou, self.segue = threading.Event(), threading.Event()

    def tx(self, id: str, d: dt.date, no: int | None = None, cat: str | None = None) -> None:
        meta = {"installmentNumber": no, "totalInstallments": 2} if no else None
        self.txs[id] = {"id": id, "accountId": CARTAO, "date": f"{d}T12:00:00.000Z",
                        "description": "LOJA", "amount": 10.0, "amountInAccountCurrency": None,
                        "currencyCode": "BRL", "category": cat, "type": "DEBIT",
                        "status": "POSTED", "creditCardMetadata": meta}  # fmt: skip

    def provider(self, pausa: bool = False) -> FakeProvider:
        (self.dir / "item.json").write_text((FIXTURES / "item.json").read_text(encoding="utf-8"))
        for nome, res in [("accounts", self.contas), ("transactions_card", list(self.txs.values())),
                          ("transactions_checking", []), ("bills", []), ("loans", [])]:  # fmt: skip
            (self.dir / f"{nome}.json").write_text(json.dumps({"results": res}), encoding="utf-8")
        return _Pausa(self) if pausa else FakeProvider(self.dir)


class _Pausa(FakeProvider):
    def __init__(self, p: Pluggy) -> None:
        super().__init__(p.dir)
        self.p = p
        p.chegou.clear()
        p.segue.clear()

    def list_loans(self, item_id: str) -> list[ProviderLoan]:
        self.p.chegou.set()
        assert self.p.segue.wait(30), "a rodada não foi liberada"
        return super().list_loans(item_id)


class Em(threading.Thread):
    """`alvo()` numa thread; `fim()` espera e repassa a exceção dela."""

    def __init__(self, alvo: Callable[[], object]) -> None:
        super().__init__(daemon=True)
        self.alvo = alvo
        self.res: Any = None
        self.erro: BaseException | None = None

    def run(self) -> None:
        try:
            self.res = self.alvo()
        except BaseException as e:  # repassada em `fim`
            self.erro = e

    def fim(self) -> Any:
        self.join(30)
        assert not self.is_alive(), "não terminou (deadlock?)"
        if self.erro is not None:
            raise self.erro
        return self.res


class Rodada(Em):
    """Uma rodada (janela de 12 meses) numa thread; `fim()` libera a pausa e exige sucesso."""

    def __init__(self, adm: psycopg.Connection, p: Pluggy, pausa: bool = False) -> None:
        adm.execute("update connections set provider_updated_at = null, last_success_at = null")
        prov = p.provider(pausa)
        super().__init__(
            lambda: run(prov, HOJE, now=dt.datetime.combine(HOJE, dt.time(12), dt.UTC))
        )
        self.p = p
        self.start()

    def fim(self) -> RunStats:
        self.p.segue.set()
        stats: RunStats = super().fim()
        assert (stats.connections_error, stats.connections_ok) == (0, 1)
        return stats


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
def abrir(adm: psycopg.Connection, db_url: str) -> Abrir:
    """Um usuário com as categorias padrão e uma conexão; `abrir()` dá uma conexão própria dele
    (como a do app), fora do pool da rodada."""
    u = uuid.uuid4()
    adm.execute("insert into users (id, email) values (%s, %s)", (u, f"{u.hex}@example.com"))
    sql = "insert into connections (user_id, provider_item_id, status)"
    adm.execute(sql + " values (%s, 'item-exemplo-1', 'ok')", (u,))
    with user_session(u) as conn:
        seed.load(conn)

    def _abrir() -> psycopg.Connection:
        c = psycopg.connect(db_url, autocommit=True)
        c.execute("set role finapp_app")
        c.execute("select set_config('app.user_id', %s, false)", (str(u),))
        c.autocommit = False
        return c

    return _abrir


def _sync(adm: psycopg.Connection, p: Pluggy) -> None:
    Rodada(adm, p).fim()
    assert adm.execute("select error_since from connections").fetchall() == [(None,)]


def _bloqueada(adm: psycopg.Connection, consulta: str, pid: int, *vivas: Em) -> None:
    prazo = time.monotonic() + 10
    while not (r := adm.execute(consulta, (pid,)).fetchone()) or not r[0]:
        for t in vivas:
            if not t.is_alive():
                t.fim()  # repassa a exceção da thread, se houver
                raise AssertionError("terminou sem esperar a trava")
        assert time.monotonic() < prazo, "não esperou a trava no prazo"
        time.sleep(0.02)


def _ids(adm: psycopg.Connection, ptx: str, nome: str) -> tuple[uuid.UUID, uuid.UUID]:
    return _id(adm, "transactions", "provider_tx_id", ptx), _id(adm, "categories", "name", nome)


def _id(adm: psycopg.Connection, tabela: str, chave: str, valor: str) -> uuid.UUID:
    row = adm.execute(f"select id from {tabela} where {chave} = %s", (valor,)).fetchone()
    assert row is not None
    return uuid.UUID(str(row[0]))


def _tx(adm: psycopg.Connection, ptx: str) -> tuple[Any, ...]:
    """(id, categoria, origem, `user_category_seq`)."""
    sql = "select t.id, c.name, t.category_source, t.user_category_seq from transactions t"
    sql += " left join categories c on c.id = t.category_id where t.provider_tx_id = %s"
    row = adm.execute(sql, (ptx,)).fetchone()
    assert row is not None
    return tuple(row)


def _a_t18(conn: psycopg.Connection, tx_id: uuid.UUID, cat: uuid.UUID) -> None:
    """A correção da A-T18, como a rota: `correct_category` (que toma a trava antes de tudo),
    `rule_from_correction` e `reapply` a partir do mês corrente, sem commit."""
    assert purchases.correct_category(conn, tx_id, cat)
    tx = transactions.get_transaction(conn, tx_id)
    assert tx is not None
    assert tx.merchant_norm
    regra = rule_from_correction(tx.merchant_norm, cat)
    rules.upsert_rule(conn, regra.merchant_norm, cat, tx_id)
    mesmas = transactions.list_by_merchant_from(conn, tx.merchant_norm, HOJE.replace(day=1))
    for outra in reapply(regra, mesmas, HOJE):
        transactions.set_category(conn, outra, cat, "rule")


def test_rodada_espera_a_primeira_correcao(
    adm: psycopg.Connection, abrir: Abrir, p: Pluggy, monkeypatch: pytest.MonkeyPatch
) -> None:
    """A 1ª correção de janeiro aberta quando a rodada começa: a rodada espera e só depois do
    commit insere fevereiro da mesma compra, que herda a categoria corrigida."""
    p.tx("jan", JAN, no=1)
    _sync(adm, p)
    p.tx("fev", FEV3, no=2)
    inseriu_fev, upsert = threading.Event(), transactions.upsert_transaction

    def observa(conn: Any, conta: uuid.UUID, tx: transactions.TxIn) -> Any:
        if tx.provider_tx_id == "fev":  # a rodada chegou à inserção de fevereiro
            inseriu_fev.set()
        return upsert(conn, conta, tx)

    monkeypatch.setattr(transactions, "upsert_transaction", observa)  # o que a rodada chama
    with abrir() as usuario:
        _a_t18(usuario, *_ids(adm, "jan", "Saúde"))
        rodada = Rodada(adm, p)
        try:
            _bloqueada(adm, ESPERA_POR, usuario.info.backend_pid, rodada)
            assert not inseriu_fev.is_set()  # a rodada espera antes de inserir fevereiro
            usuario.commit()
        finally:
            usuario.rollback()
            rodada.fim()
    assert inseriu_fev.is_set()
    jan = _tx(adm, "jan")
    assert jan[1:3] == ("Saúde", "user")
    for i in range(2):  # logo depois dos dois commits e na reimportação
        if i:
            _sync(adm, p)
        assert _tx(adm, "jan") == jan
        assert _tx(adm, "fev")[1:] == ("Saúde", "installment", None)


@pytest.mark.parametrize("juncao_primeiro", [True, False])
def test_juncao_e_rodada(
    adm: psycopg.Connection, abrir: Abrir, p: Pluggy, juncao_primeiro: bool
) -> None:
    """Junção de Mercado em Restaurante contra a rodada com uma compra mapeada para cada uma,
    nas duas ordens da trava: sem deadlock nem erro, as duas ficam em Restaurante."""
    p.tx("r", FEV1, cat="Food and drinks")  # restaurante
    p.tx("m", FEV3, cat="Groceries")  # mercado
    mercado, restaurante = (_id(adm, "categories", "name", n) for n in ("Mercado", "Restaurante"))
    with abrir() as j:
        j.execute("set local lock_timeout = '15s'")
        if juncao_primeiro:
            categories.merge_categories(j, mercado, restaurante)  # sem commit
            rodada = Rodada(adm, p)
            try:
                _bloqueada(adm, ESPERA_POR, j.info.backend_pid, rodada)
                j.commit()
            finally:
                j.rollback()
                rodada.fim()
        else:
            rodada = Rodada(adm, p, pausa=True)
            juntar = Em(lambda: categories.merge_categories(j, mercado, restaurante))
            try:
                assert p.chegou.wait(10), "a rodada não chegou à pausa"
                juntar.start()  # a rodada já gravou as duas compras, sem commit
                _bloqueada(adm, ESPERA, j.info.backend_pid, juntar)
            finally:
                rodada.fim()
            juntar.fim()
            j.commit()
    assert adm.execute("select error_since from connections").fetchall() == [(None,)]
    for i in range(2):  # logo depois dos dois commits e na reimportação
        if i:
            _sync(adm, p)
        assert [_tx(adm, t)[1:] for t in ("r", "m")] == [("Restaurante", "map", None)] * 2


def test_correcao_espera_a_rodada(adm: psycopg.Connection, abrir: Abrir, p: Pluggy) -> None:
    """A rodada aplica a regra Mercado a uma compra nova do mês, sem commit; a A-T18 corrige
    outra compra do estabelecimento para Restaurante, espera a trava e depois leva a nova."""
    p.tx("jan", JAN)
    p.tx("jan_auto", JAN + dt.timedelta(days=1))  # janeiro, categoria automática
    p.tx("ref", FEV1)
    _sync(adm, p)
    with abrir() as c:
        _a_t18(c, *_ids(adm, "jan", "Mercado"))  # regra Mercado; `ref` (fevereiro) vai para ela
        c.commit()
    jan = _tx(adm, "jan")
    assert jan[1:3] == ("Mercado", "user")
    jan_auto = _tx(adm, "jan_auto")  # categoria e origem antes da disputa
    assert jan_auto[2] not in ("user", "installment", "rule")
    p.tx("nova", FEV3)
    rodada = Rodada(adm, p, pausa=True)
    with abrir() as usuario:
        try:
            assert p.chegou.wait(10), "a rodada não chegou à pausa"
            usuario.execute("set local lock_timeout = '15s'")
            ref = _ids(adm, "ref", "Restaurante")
            corrigir = Em(lambda: _a_t18(usuario, *ref))
            corrigir.start()
            _bloqueada(adm, ESPERA, usuario.info.backend_pid, corrigir)
        finally:
            rodada.fim()
        corrigir.fim()
        # A rodada confirmou com a regra Mercado; a correção ainda não é visível.
        assert _tx(adm, "nova")[1:3] == ("Mercado", "rule")
        usuario.commit()
    for i in range(2):  # logo depois dos dois commits e na reimportação
        if i:
            _sync(adm, p)
        assert _tx(adm, "jan") == jan  # o mês anterior não muda
        assert _tx(adm, "jan_auto") == jan_auto
        assert _tx(adm, "ref")[1:3] == ("Restaurante", "user")
        assert _tx(adm, "nova")[1:3] == ("Restaurante", "rule")
