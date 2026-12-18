"""Rodada com Postgres (A-T13i): movimentações internas sobre o conjunto ativo (R4, R8, NF9)."""

from __future__ import annotations

import datetime as dt
import json
import uuid
from collections.abc import Iterator
from pathlib import Path
from typing import Any

import psycopg
import pytest

from finapp.db import close_pool, init_pool
from finapp.providers.fake import FakeProvider
from finapp.rules.spending import SpendTx, counts
from finapp.sync.runner import run

CONTAS = {"chk": "BANK", "pp": "BANK", "chk2": "BANK", "card": "CREDIT"}


def D(dia: int) -> dt.date:
    return dt.date(2024, 3, dia)


class Fixtures:
    """Fixtures no formato da Pluggy, regravadas antes de cada rodada do `FakeProvider`."""

    def __init__(self, pasta: Path) -> None:
        self.pasta = pasta
        self.txs: dict[str, dict[str, Any]] = {}
        self.bills: list[dict[str, Any]] = []

    def tx(self, acc: str, id: str, dia: int, valor: float, **extra: Any) -> None:
        self.txs[id] = {
            "id": id, "accountId": acc, "date": f"{D(dia).isoformat()}T00:00:00.000Z",
            "description": "x", "amount": abs(valor), "category": extra.get("category"),
            "status": extra.get("status", "POSTED"), "type": "DEBIT" if valor < 0 else "CREDIT",
            "creditCardMetadata": {"billId": extra["bill"]} if "bill" in extra else None,
        }  # fmt: skip

    def bill(self, id: str, vencimento: int, total: float) -> None:
        venc = f"{D(vencimento).isoformat()}T00:00:00.000Z"
        self.bills.append({"id": id, "dueDate": venc, "totalAmount": total})

    def rodada(self, hoje: dt.date) -> None:
        item = {"id": "i1", "connector": {"name": "B"}, "status": "UPDATED", "lastUpdatedAt": None}
        contas = [{"id": a, "itemId": "i1", "type": t, "name": a} for a, t in CONTAS.items()]
        arquivos = {
            "item.json": item, "accounts.json": {"results": contas},
            "transactions_checking.json": {"results": list(self.txs.values())},
            "transactions_card.json": {"results": []}, "bills.json": {"results": self.bills},
            "loans.json": {"results": []},
        }  # fmt: skip
        for nome, conteudo in arquivos.items():
            (self.pasta / nome).write_text(json.dumps(conteudo), encoding="utf-8")
        agora = dt.datetime.combine(hoje, dt.time(12), dt.UTC)
        run(FakeProvider(self.pasta), hoje, now=agora)


@pytest.fixture
def adm(db_url: str, migrated: list[str]) -> Iterator[psycopg.Connection]:
    """Banco limpo, pool do job como `finapp_sync` e uma conexão de superusuário para conferir."""
    with psycopg.connect(db_url, autocommit=True) as c:
        c.execute("truncate users, sync_runs cascade")
        init_pool(db_url, local_role="finapp_sync", min_size=1, max_size=2)
        yield c
        close_pool()


@pytest.fixture
def fx(adm: psycopg.Connection, tmp_path: Path) -> Fixtures:
    u = uuid.uuid4()
    adm.execute("insert into users (id, email) values (%s, %s)", (u, f"{u.hex}@example.com"))
    adm.execute(
        "insert into connections (user_id, provider_item_id, institution, status)"
        " values (%s, 'i1', 'B', 'ok')",
        (u,),
    )
    return Fixtures(tmp_path)


def _marca(adm: psycopg.Connection, pid: str) -> tuple[Any, ...]:
    """(tipo, origem, id de provedor do par) da transação."""
    row = adm.execute(
        "select t.internal_kind, t.internal_source, p.provider_tx_id from transactions t"
        " left join transactions p on p.id = t.internal_pair_id where t.provider_tx_id = %s",
        (pid,),
    ).fetchone()
    assert row is not None
    return tuple(row)


def _nos_gastos(adm: psycopg.Connection, pid: str) -> bool:
    row = adm.execute(
        "select category_id, amount, date, competence_month, internal_kind, removed_at"
        " from transactions where provider_tx_id = %s",
        (pid,),
    ).fetchone()
    assert row is not None
    return counts(SpendTx(*row), D(1))


def _par(adm: psycopg.Connection, a: str, b: str) -> None:
    assert _marca(adm, a) == ("transfer", "auto", b)
    assert _marca(adm, b) == ("transfer", "auto", a)


def _sem_marca(adm: psycopg.Connection, *pids: str) -> None:
    for pid in pids:
        assert _marca(adm, pid)[0::2] == (None, None)


@pytest.mark.parametrize(("dia_d", "dia_c"), [(15, 15), (9, 10)])
def test_credito_efetivado_com_outro_valor_desfaz_o_par(
    adm: psycopg.Connection, fx: Fixtures, dia_d: int, dia_c: int
) -> None:
    fx.tx("chk", "d", dia_d, -100)
    fx.tx("pp", "c", dia_c, 100, status="PENDING")
    fx.rodada(D(20))
    _par(adm, "d", "c")
    assert not _nos_gastos(adm, "d")
    fx.tx("pp", "c", dia_c, 90)  # efetivado com outro valor
    fx.rodada(D(21))  # a janela começa no dia 10 (último sucesso no dia 20 menos 10 dias)
    _sem_marca(adm, "d", "c")
    assert _nos_gastos(adm, "d")


def test_credito_estornado_devolve_o_debito_aos_gastos(
    adm: psycopg.Connection, fx: Fixtures
) -> None:
    fx.tx("chk", "d", 9, -100)
    fx.tx("pp", "c", 10, 100)
    fx.rodada(D(20))
    _par(adm, "d", "c")
    del fx.txs["c"]
    fx.rodada(D(21))
    _sem_marca(adm, "d", "c")
    assert _nos_gastos(adm, "d")
    sql = "select removed_at is not null from transactions where provider_tx_id = 'c'"
    assert adm.execute(sql).fetchone() == (True,)


def test_debito_novo_fora_da_janela_do_par_antigo_nao_o_desfaz(
    adm: psycopg.Connection, fx: Fixtures
) -> None:
    fx.tx("chk", "d6", 6, -100)
    fx.tx("pp", "c7", 7, 100)
    fx.rodada(D(20))
    _par(adm, "d6", "c7")
    fx.tx("chk2", "d10", 10, -100)
    fx.rodada(D(21))
    _par(adm, "d6", "c7")
    _sem_marca(adm, "d10")
    assert _nos_gastos(adm, "d10")


def test_debito_novo_mais_proximo_vence_o_par(adm: psycopg.Connection, fx: Fixtures) -> None:
    fx.tx("chk", "d6", 6, -100)
    fx.tx("pp", "c8", 8, 100)
    fx.rodada(D(20))
    _par(adm, "d6", "c8")
    fx.tx("chk2", "d8", 8, -100)
    fx.rodada(D(21))
    _par(adm, "d8", "c8")
    _sem_marca(adm, "d6")
    assert _nos_gastos(adm, "d6")


def test_transferencia_desfeita_pelo_usuario_continua_desfeita(
    adm: psycopg.Connection, fx: Fixtures
) -> None:
    fx.tx("chk", "d", 15, -100)
    fx.tx("pp", "c", 15, 100)
    fx.rodada(D(20))
    _par(adm, "d", "c")
    adm.execute(
        "update transactions set internal_kind = null, internal_source = 'user',"
        " internal_pair_id = null"
    )
    fx.rodada(D(21))
    for pid in ("d", "c"):
        assert _marca(adm, pid) == (None, "user", None)
    assert _nos_gastos(adm, "d")


def test_fatura_reservada_fica_fora_ate_os_dados_chegarem(
    adm: psycopg.Connection, fx: Fixtures
) -> None:
    fx.tx("card", "k1", 5, -50, bill="b1")
    fx.tx("chk", "pag", 8, -422.15)
    fx.rodada(D(20))
    sql = "select status, (stats->>'connections_error')::int from sync_runs"
    assert adm.execute(sql).fetchall() == [("ok", 0)]
    reservada = "select due_date, total_amount from bills where provider_bill_id = 'b1'"
    assert adm.execute(reservada).fetchone() == (None, None)
    _sem_marca(adm, "pag")
    fx.bill("b1", 10, 422.15)
    fx.rodada(D(21))
    assert _marca(adm, "pag") == ("bill_payment", "auto", None)
    assert not _nos_gastos(adm, "pag")
