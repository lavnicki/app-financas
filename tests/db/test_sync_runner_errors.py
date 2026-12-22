"""Rodada com Postgres (A-T13a1): erros por conexão, episódios de erro e a regra de pular."""

from __future__ import annotations

import datetime as dt
import uuid
from collections.abc import Iterator
from decimal import Decimal
from typing import Any

import psycopg
import pytest

from finapp.db import close_pool, init_pool, user_session
from finapp.db.repos import categories, connections
from finapp.providers.base import (
    ProviderAccount,
    ProviderBill,
    ProviderItem,
    ProviderLoan,
    ProviderTransaction,
)
from finapp.sync import runner
from finapp.sync.runner import run

T1 = dt.datetime(2024, 2, 20, 9, tzinfo=dt.UTC)
T2 = dt.datetime(2024, 2, 25, 9, tzinfo=dt.UTC)
D0 = dt.date(2024, 3, 1)


def _now(d: dt.date) -> dt.datetime:
    return dt.datetime.combine(d, dt.time(12), dt.UTC)


class Scripted:
    """Provedor de teste: itens, contas e lançamentos mutáveis; `fail` faz o item falhar."""

    def __init__(self) -> None:
        self.updated: dict[str, dt.datetime | None] = {}
        self.accounts: dict[str, list[ProviderAccount]] = {}
        self.txs: dict[str, list[ProviderTransaction]] = {}
        self.fail: set[str] = set()
        self.since: dict[str, dt.date] = {}

    def get_item(self, item_id: str) -> ProviderItem:
        if item_id in self.fail:
            raise RuntimeError("provedor fora")
        return ProviderItem(
            id=item_id, institution="B", status="ok", updated_at=self.updated.get(item_id)
        )

    def account(self, item: str, acc: str, kind: Any = "checking", balance: Any = "1") -> None:
        conta = ProviderAccount(
            id=acc, item_id=item, kind=kind, name=acc, credit_limit=None, raw={"id": acc},
            balance=None if balance is None else Decimal(balance),
        )  # fmt: skip
        self.accounts.setdefault(item, []).append(conta)

    def tx(self, acc: str, id: str, d: dt.date, amount: str = "-1", status: Any = "posted") -> None:
        t = ProviderTransaction(
            id=id, account_id=acc, date=d, amount=Decimal(amount), description="x",
            category=None, status=status, installment_no=None, installment_total=None,
            bill_id=None, raw={"id": id},
        )  # fmt: skip
        self.txs[acc] = [x for x in self.txs.get(acc, []) if x.id != id] + [t]

    def list_accounts(self, item_id: str) -> list[ProviderAccount]:
        return self.accounts.get(item_id, [])

    def list_transactions(self, account_id: str, since: dt.date) -> list[ProviderTransaction]:
        self.since[account_id] = since
        return [t for t in self.txs.get(account_id, []) if t.date >= since]

    def list_bills(self, account_id: str) -> list[ProviderBill]:
        return []

    def list_loans(self, item_id: str) -> list[ProviderLoan]:
        return []


@pytest.fixture
def adm(db_url: str, migrated: list[str]) -> Iterator[psycopg.Connection]:
    """Banco limpo, pool do job como `finapp_sync` e uma conexão de superusuário para conferir."""
    with psycopg.connect(db_url, autocommit=True) as c:
        c.execute("truncate users, sync_runs cascade")
        init_pool(db_url, local_role="finapp_sync", min_size=1, max_size=2)
        yield c  # o pytest retoma o gerador mesmo se o teste falhar
        close_pool()


def _user(adm: psycopg.Connection, *items: str) -> list[uuid.UUID]:
    """Um usuário com uma conexão por item, na ordem dada (`institution` ordena)."""
    u = uuid.uuid4()
    adm.execute("insert into users (id, email) values (%s, %s)", (u, f"{u.hex}@example.com"))
    sql = "insert into connections (user_id, provider_item_id, institution, status)"
    sql += " values (%s, %s, %s, 'ok') returning id"
    return [_one(adm, sql, u, it, str(n)) for n, it in enumerate(items)]


def _one(adm: psycopg.Connection, sql: str, *args: object) -> Any:
    row = adm.execute(sql, args or None).fetchone()
    return row[0] if row and len(row) == 1 else row


def _conn(adm: psycopg.Connection, c: uuid.UUID) -> Any:
    sql = "select last_success_at, provider_updated_at, last_error, error_since"
    return _one(adm, sql + " from connections where id = %s", c)


def test_erros_nao_bloqueiam_as_outras_conexoes(adm: psycopg.Connection) -> None:
    ruim, boa = _user(adm, "sql", "ok")  # (8): erro de SQL na 1ª conexão do usuário
    (fora,) = _user(adm, "fora")  # (6): o provedor falha nesta
    p = Scripted()
    p.fail.add("fora")
    for item in ("sql", "ok"):
        p.account(item, f"a-{item}")
        p.tx(f"a-{item}", f"t-{item}", D0)
    p.tx("a-sql", "estouro", D0, amount="1e20")  # numeric(14, 2): erro no servidor
    s = run(p, D0, now=_now(D0))
    assert (s.connections_ok, s.connections_error) == (1, 2)
    for c in (ruim, fora):
        assert _conn(adm, c)[2:] == ("falha na sincronização", _now(D0))
    assert _conn(adm, boa) == (_now(D0), None, None, None)
    assert _one(adm, "select array_agg(provider_tx_id) from transactions") == ["t-ok"]
    assert _one(adm, "select count(*) from raw_records where provider_id like 'a-sql'") == 0
    assert _one(adm, "select status from sync_runs") == "partial"


def test_primeira_rodada_importa_com_datas_iguais_ou_nulas(adm: psycopg.Connection) -> None:
    igual, _ = _user(adm, "igual", "nula")  # (9)
    adm.execute("update connections set provider_updated_at = %s where id = %s", (T1, igual))
    p = Scripted()
    p.updated = {"igual": T1, "nula": None}
    for item in ("igual", "nula"):
        p.account(item, item)
        p.tx(item, item, D0)
    assert run(p, D0, now=_now(D0)).inserted == 2


def test_episodios_de_erro_e_recuperacao_com_a_mesma_data(adm: psycopg.Connection) -> None:
    (c,) = _user(adm, "i1")  # (11)
    p = Scripted()
    p.updated["i1"] = T1
    p.account("i1", "chk")
    dias = [D0 + dt.timedelta(days=n) for n in range(4)]
    run(p, dias[0], now=_now(dias[0]))
    p.fail.add("i1")
    run(p, dias[1], now=_now(dias[1]))
    assert _conn(adm, c)[3] == _now(dias[1])
    p.fail.clear()
    p.tx("chk", "novo", dias[2])
    assert run(p, dias[2], now=_now(dias[2])).inserted == 1  # mesma data do item: importa
    assert _conn(adm, c) == (_now(dias[2]), T1, None, None)
    p.fail.add("i1")
    run(p, dias[3], now=_now(dias[3]))
    assert _conn(adm, c)[3] == _now(dias[3])  # outro episódio


def test_recadastro_e_nova_data_so_gravada_no_sucesso(adm: psycopg.Connection) -> None:
    (c,) = _user(adm, "i1")
    u = _one(adm, "select user_id from connections where id = %s", c)
    p = Scripted()
    p.updated["i1"] = T1
    p.account("i1", "chk")
    run(p, D0, now=_now(D0))
    p.tx("chk", "antigo", D0)
    assert run(p, D0, now=_now(D0)).connections_skipped == 1  # sem recadastro, a mesma data pula
    with user_session(u) as s:
        connections.upsert_connection(s, "i1", "B", "ok")
    assert _conn(adm, c)[:2] == (_now(D0), T1)  # o recadastro não zera a data nem o sucesso
    s2 = run(p, D0, now=_now(D0))  # mesma data T1 depois do recadastro: continua pulando
    assert (s2.connections_skipped, s2.inserted) == (1, 0)
    p.updated["i1"] = T2  # só uma data nova do item faz importar
    p.tx("chk", "novo", D0)
    p.tx("chk", "estouro", D0, amount="1e20")
    run(p, D0, now=_now(D0))
    assert _conn(adm, c)[1] == T1  # a rodada falhou: a data não avança
    p.txs["chk"].pop()
    assert run(p, D0, now=_now(D0)).inserted == 2  # "antigo" e "novo"
    assert _conn(adm, c)[1] == T2


def test_cartao_sem_saldo_e_conta_corrente(adm: psycopg.Connection) -> None:
    _user(adm, "i1")
    p = Scripted()
    p.account("i1", "card", "credit_card", balance=None)
    p.account("i1", "chk", balance="10")
    p.account("i1", "inv", "investment")
    assert run(p, D0, now=_now(D0)).connections_ok == 1
    sql = "select array_agg((provider_account_id, balance)::text"
    sql += " order by provider_account_id) from accounts"
    assert _one(adm, sql) == ["(card,)", "(chk,10.00)"]
    p.accounts["i1"][0] = p.accounts["i1"][0].model_copy(update={"balance": Decimal("5")})
    run(p, D0, now=_now(D0))
    assert _one(adm, sql) == ["(card,5.00)", "(chk,10.00)"]


def test_savepoint_desfeito_nao_deixa_contagens(adm: psycopg.Connection) -> None:
    _user(adm, "sql")
    p = Scripted()
    p.account("sql", "a-sql")
    p.tx("a-sql", "t1", D0)
    p.tx("a-sql", "estouro", D0, amount="1e20")
    s = run(p, D0, now=_now(D0))
    assert (s.connections_error, s.accounts, s.inserted, s.updated) == (1, 0, 0, 0)
    stats = _one(adm, "select stats from sync_runs")
    assert (stats["accounts"], stats["inserted"], stats["updated"]) == (0, 0, 0)


def test_erro_fora_do_savepoint_fecha_a_rodada(
    adm: psycopg.Connection, monkeypatch: pytest.MonkeyPatch
) -> None:
    _user(adm, "i1")

    def boom(conn: Any) -> None:
        raise RuntimeError("trava")

    monkeypatch.setattr(categories, "lock_categorization", boom)
    with pytest.raises(RuntimeError):
        run(Scripted(), D0, now=_now(D0))
    assert _one(adm, "select status from sync_runs") == "error"
    assert _one(adm, "select finished_at is not null from sync_runs") is True


def _dois_usuarios(adm: psycopg.Connection) -> Scripted:
    _user(adm, "i1")
    _user(adm, "i2")
    p = Scripted()
    for item in ("i1", "i2"):
        p.account(item, f"a-{item}")
        p.tx(f"a-{item}", f"t-{item}", D0)
    return p


def _falha_no_segundo_usuario(monkeypatch: pytest.MonkeyPatch) -> None:
    chamadas: list[int] = []

    def alerta(*_: Any, **__: Any) -> None:  # fora do savepoint, dentro de user_session
        chamadas.append(1)
        if len(chamadas) == 2:
            raise RuntimeError("original")

    monkeypatch.setattr(runner.alerts, "connection_errors", alerta)


def test_erro_fora_do_savepoint_nao_conta_o_usuario_desfeito(
    adm: psycopg.Connection, monkeypatch: pytest.MonkeyPatch, caplog: pytest.LogCaptureFixture
) -> None:
    p = _dois_usuarios(adm)
    _falha_no_segundo_usuario(monkeypatch)
    with caplog.at_level("INFO", logger="finapp.sync.runner"), pytest.raises(RuntimeError):
        run(p, D0, now=_now(D0))
    status, stats = adm.execute("select status, stats from sync_runs").fetchone() or ("", {})
    assert status == "error"
    assert (stats["users"], stats["connections_ok"], stats["inserted"]) == (1, 1, 1)
    assert _one(adm, "select count(*) from transactions") == 1  # só o 1º usuário gravou
    fim = [r for r in caplog.records if getattr(r, "event", "") == "sync.end"]
    assert [getattr(r, "status", "") for r in fim] == ["error"]


def test_falha_do_finish_run_nao_troca_a_excecao_original(
    adm: psycopg.Connection, monkeypatch: pytest.MonkeyPatch
) -> None:
    p = _dois_usuarios(adm)
    _falha_no_segundo_usuario(monkeypatch)

    def finish(*_: Any, **__: Any) -> None:
        raise ConnectionError("banco fora")

    monkeypatch.setattr(runner.sync_runs, "finish_run", finish)
    with pytest.raises(RuntimeError, match="original"):
        run(p, D0, now=_now(D0))


def test_internal_so_roda_com_alguma_conexao_bem_sucedida(
    adm: psycopg.Connection, monkeypatch: pytest.MonkeyPatch
) -> None:
    _user(adm, "i1")
    p = Scripted()
    p.account("i1", "chk")
    chamadas: list[int] = []
    monkeypatch.setattr(runner.internal, "sync_internal", lambda conn: chamadas.append(1))
    p.fail.add("i1")
    run(p, D0, now=_now(D0))
    assert chamadas == []  # todas as conexões falharam
    p.fail.clear()
    run(p, D0, now=_now(D0))
    assert chamadas == [1]


def test_internal_nao_roda_quando_todas_as_conexoes_foram_puladas(
    adm: psycopg.Connection, monkeypatch: pytest.MonkeyPatch
) -> None:
    _user(adm, "i1")
    p = Scripted()
    p.updated["i1"] = T1
    p.account("i1", "chk")
    chamadas: list[int] = []
    monkeypatch.setattr(runner.internal, "sync_internal", lambda conn: chamadas.append(1))
    run(p, D0, now=_now(D0))
    assert chamadas == [1]  # a 1ª rodada importa
    assert run(p, D0, now=_now(D0)).connections_skipped == 1
    assert chamadas == [1]  # a 2ª só pulou: nada mudou
