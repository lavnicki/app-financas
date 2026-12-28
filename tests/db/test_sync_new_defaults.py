"""A-T33 com Postgres: categorias padrão novas valem para o que já foi importado (R6, R7, R8)."""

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
from finapp.providers.base import ProviderAccount, ProviderItem, ProviderTransaction
from finapp.sync import runner, seed
from finapp.sync.runner import run

HOJE, ANTIGO = dt.date(2025, 3, 20), dt.date(2025, 1, 5)
NOVAS = ("Pix e transferências", "Boletos", "Financiamentos", "Serviços")
PEDIDAS = {
    "pix": "Transfer - PIX", "boleto": "Bank slip", "emprestimo": "Loans", "servico": "Services",
    "proprio": "Same person transfer - PIX", "doacao": "Donations", "nada": None,
}  # fmt: skip


class Prov:
    """Uma conta corrente por conexão, com `updated_at` fixo: a 2ª rodada pula a conexão."""

    def get_item(self, item_id: str) -> ProviderItem:
        quando = dt.datetime(2025, 3, 1, tzinfo=dt.UTC)
        return ProviderItem(id=item_id, institution="B", status="ok", updated_at=quando)

    def list_accounts(self, item_id: str) -> list[ProviderAccount]:
        return [ProviderAccount(id=f"{item_id}-chk", item_id=item_id, kind="checking", name="c",
                                balance=None, credit_limit=None, raw={})]  # fmt: skip

    def list_transactions(self, account_id: str, since: dt.date) -> list[ProviderTransaction]:
        return [
            ProviderTransaction(
                id=f"{account_id}-{id}", account_id=account_id, date=ANTIGO,
                amount=Decimal(-10 - n), description=id, category=cat, status="posted",
                installment_no=None, installment_total=None, bill_id=None, raw={},
            )
            for n, (id, cat) in enumerate(PEDIDAS.items())
        ]  # fmt: skip

    def list_bills(self, account_id: str) -> list[Any]:
        return []

    def list_loans(self, item_id: str) -> list[Any]:
        return []


@pytest.fixture
def adm(db_url: str, migrated: list[str]) -> Iterator[psycopg.Connection]:
    with psycopg.connect(db_url, autocommit=True) as c:
        c.execute("truncate users, sync_runs cascade")
        init_pool(db_url, local_role="finapp_sync", min_size=1, max_size=2)
        yield c
        close_pool()


def _rodada(conexao: uuid.UUID | None = None) -> tuple[int, int]:
    agora = dt.datetime.combine(HOJE, dt.time(12), dt.UTC)
    stats = run(Prov(), HOJE, now=agora, connection_id=conexao)
    assert stats.connections_error == 0
    return stats.connections_ok, stats.connections_skipped


def _usuario(adm: psycopg.Connection, item: str) -> uuid.UUID:
    u = uuid.uuid4()
    adm.execute("insert into users (id, email) values (%s, %s)", (u, f"{u.hex}@example.com"))
    sql = "insert into connections (user_id, provider_item_id, status) values (%s, %s, 'ok')"
    adm.execute(sql, (u, item))
    return u


def _como_antes(adm: psycopg.Connection) -> None:
    """O estado de antes da A-T33: tudo em Outros, sem as quatro padrão novas nem marcas."""
    adm.execute(
        "update transactions t set internal_kind = null, internal_source = null, category_id ="
        " (select id from categories c where c.user_id = t.user_id and default_key = 'outros')"
    )
    adm.execute("delete from categories where name = any(%s)", (list(NOVAS),))


def _estado(adm: psycopg.Connection, item: str) -> dict[str, tuple[Any, ...]]:
    rows = adm.execute(
        "select t.description, c.name, t.category_source, t.internal_kind from transactions t"
        " join categories c on c.id = t.category_id where t.provider_tx_id like %s",
        (f"{item}-%",),
    ).fetchall()
    return {r[0]: tuple(r[1:]) for r in rows}


ESPERADO = {
    "pix": ("Pix e transferências", "map", None), "boleto": ("Boletos", "map", None),
    "emprestimo": ("Financiamentos", "map", None), "servico": ("Serviços", "map", None),
    "proprio": ("Pix e transferências", "map", "transfer"),
    "doacao": ("Outros", "map", None), "nada": ("Outros", "default", None),
}  # fmt: skip


def test_ja_importadas_mudam_com_a_conexao_pulada(adm: psycopg.Connection) -> None:
    _usuario(adm, "i1")
    assert _rodada() == (1, 0)
    assert _estado(adm, "i1") == ESPERADO  # importação nova
    _como_antes(adm)
    assert _rodada() == (0, 1)
    assert _estado(adm, "i1") == ESPERADO  # mês fechado e conexão pulada


@pytest.mark.parametrize("origem", ["user", "rule", "installment"])
def test_outras_origens_nao_mudam(adm: psycopg.Connection, origem: str) -> None:
    _usuario(adm, "i1")
    _rodada()
    _como_antes(adm)
    adm.execute("update transactions set category_source = %s", (origem,))
    _rodada()
    assert {e[:2] for e in _estado(adm, "i1").values()} == {("Outros", origem)}


def test_sem_mapa_antes_muda_quando_o_mapa_passa_a_cobrir(adm: psycopg.Connection) -> None:
    """A-T40: the bank writes the category in another case, or in a way the map did not have."""
    a, _ = _usuario(adm, "i1"), _usuario(adm, "i2")
    _rodada()
    sql = "update transactions set provider_category = %s where description = %s"
    escritas = {"emprestimo": "Loans and financing", "servico": "Accomodation", "nada": None}
    escritas |= {"boleto": "BANK SLIP", "doacao": "donations", "pix": "Unknown to the map"}
    for descricao, categoria in escritas.items():
        adm.execute(sql, (categoria, descricao))
    _como_antes(adm)
    adm.execute("update transactions set category_source = 'default'")
    with user_session(a) as conn:
        minha = categories.create_category(conn, "Minha").id
        categories.upsert_provider_map(conn, "Bank Slip", minha)  # in the user's map: stays
        [conexao] = connections.list_connections(conn)
    assert _rodada(conexao.id) == (0, 1)  # closed month and skipped connection
    fica = ("Outros", "default")
    assert {d: e[:2] for d, e in _estado(adm, "i1").items()} == {
        "emprestimo": ("Financiamentos", "map"), "servico": ("Viagem", "map"),
        "proprio": ("Pix e transferências", "map"),
        "boleto": fica, "doacao": fica, "pix": fica, "nada": fica,
    }  # fmt: skip
    assert {e[:2] for e in _estado(adm, "i2").values()} == {fica}
    with user_session(a) as conn:
        assert seed.move_from_outros(conn) == 0


def test_propria_com_categoria_corrigida_vira_interna(adm: psycopg.Connection) -> None:
    _usuario(adm, "i1")
    _rodada()
    _como_antes(adm)
    adm.execute("update transactions set category_source = 'user' where description = 'proprio'")
    assert _rodada() == (0, 1)  # as outras se movem, então as marcas são refeitas
    assert _estado(adm, "i1")["proprio"] == ("Outros", "user", "transfer")


def test_mapa_do_usuario_e_outro_usuario_nao_mudam(adm: psycopg.Connection) -> None:
    a, b = _usuario(adm, "i1"), _usuario(adm, "i2")
    _rodada()
    _como_antes(adm)
    with user_session(a) as conn:
        minha = categories.create_category(conn, "Minha").id
        categories.upsert_provider_map(conn, "Transfer - PIX", minha)
        categories.archive_category(conn, minha)  # a linha do mapa fica, com destino arquivado
        categories.upsert_provider_map(conn, "Bank slip", categories.default_ids(conn)["outros"])
        [conexao] = connections.list_connections(conn)
    assert _rodada(conexao.id) == (0, 1)  # só a conexão de A, pulada
    fica = ("Outros", "map", None)
    assert _estado(adm, "i1") == ESPERADO | {"pix": fica, "boleto": fica}
    assert {(e[0], e[2]) for e in _estado(adm, "i2").values()} == {("Outros", None)}
    with user_session(b) as conn:
        assert (seed.move_from_outros(conn), seed.move_from_outros(conn)) == (5, 0)  # idempotente


def test_falha_da_etapa_nao_para_a_rodada(
    adm: psycopg.Connection, monkeypatch: pytest.MonkeyPatch
) -> None:
    _usuario(adm, "i1")
    _usuario(adm, "i2")

    def falha(conn: Any) -> int:
        conn.execute("update transactions set description = 'x'")
        raise ValueError("falha")

    monkeypatch.setattr(runner.seed, "move_from_outros", falha)
    assert _rodada() == (2, 0)
    assert _estado(adm, "i1") == _estado(adm, "i2") == ESPERADO  # importados; a etapa foi desfeita


def test_outros_juntada_em_outra_nao_perde_nada(adm: psycopg.Connection) -> None:
    u = _usuario(adm, "i1")
    _rodada()
    _como_antes(adm)
    with user_session(u) as conn:
        ids = categories.default_ids(conn)
        categories.merge_categories(conn, ids["outros"], ids["lazer"])
        assert seed.move_from_outros(conn) == 0
    assert {e[0] for e in _estado(adm, "i1").values()} == {"Lazer"}


def test_etapa_nao_le_as_regras_nem_o_mapa_do_usuario(
    adm: psycopg.Connection, monkeypatch: pytest.MonkeyPatch
) -> None:
    u = _usuario(adm, "i1")
    _rodada()
    _como_antes(adm)

    def nao_deve_ler(conn: Any) -> None:
        raise AssertionError("read the user's choices")

    monkeypatch.setattr(seed.rules, "list_rules", nao_deve_ler)
    monkeypatch.setattr(seed.categories, "user_provider_map", nao_deve_ler)
    with user_session(u) as conn:
        assert seed.move_from_outros(conn) > 0
