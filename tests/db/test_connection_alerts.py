"""Alertas de falha de conexão com Postgres (A-T14): episódios, concorrência e savepoint."""

from __future__ import annotations

import datetime as dt
import threading
import uuid
from collections.abc import Iterator

import psycopg
import pytest

from finapp.db import close_pool, init_pool, user_session
from finapp.notify import alerts
from finapp.providers.base import ProviderAccount, ProviderItem, ProviderTransaction
from finapp.sync.runner import run

T1 = dt.datetime(2024, 3, 1, 23, 59, tzinfo=dt.UTC)
T2 = T1 + dt.timedelta(minutes=2)  # atravessa a meia-noite


@pytest.fixture
def adm(db_url: str, migrated: list[str]) -> Iterator[psycopg.Connection]:
    with psycopg.connect(db_url, autocommit=True) as c:
        c.execute("truncate users cascade")
        init_pool(db_url, local_role="finapp_sync", min_size=1, max_size=4)
        yield c
        close_pool()


def _user(adm: psycopg.Connection, *instituicoes: str) -> tuple[uuid.UUID, list[uuid.UUID]]:
    u = uuid.uuid4()
    adm.execute("insert into users (id, email) values (%s, %s)", (u, f"{u.hex}@example.com"))
    sql = "insert into connections (user_id, provider_item_id, institution, status,"
    sql += " last_error, error_since) values (%s, %s, %s, 'ok', 'x', %s) returning id"
    ids = [adm.execute(sql, (u, f"i{n}", i, T1)).fetchone() for n, i in enumerate(instituicoes)]
    return u, [r[0] for r in ids if r]


class Coletor:
    def __init__(self, falha_em: str | None = None) -> None:
        self.textos: list[str] = []
        self.falha_em = falha_em

    def __call__(self, to: str, subject: str, text: str) -> None:
        if self.falha_em and self.falha_em in text:
            raise RuntimeError("fora")
        self.textos.append(text)


def _rodar(u: uuid.UUID, sender: Coletor) -> int:
    with user_session(u) as conn:
        return alerts.connection_errors(conn, u, sender)


class Provedor:
    """Item com uma conta; `fail` faz o provedor falhar."""

    fail = False

    def get_item(self, item_id: str) -> ProviderItem:
        if self.fail:
            raise RuntimeError("provedor fora")
        return ProviderItem(id=item_id, institution="B", status="ok", updated_at=None)

    def list_accounts(self, item_id: str) -> list[ProviderAccount]:
        return []

    def list_transactions(self, account_id: str, since: dt.date) -> list[ProviderTransaction]:
        return []


def test_episodios_via_run_atravessando_a_meia_noite(adm: psycopg.Connection) -> None:
    adm.execute("truncate users cascade")
    u = uuid.uuid4()
    adm.execute("insert into users (id, email) values (%s, %s)", (u, f"{u.hex}@example.com"))
    adm.execute(
        "insert into connections (user_id, provider_item_id, institution, status)"
        " values (%s, 'i1', 'Banco A', 'ok')",
        (u,),
    )
    s, p = Coletor(), Provedor()
    d1 = dt.date(2024, 3, 1)
    t = [T1, T1 + dt.timedelta(minutes=2), T1 + dt.timedelta(hours=1), T1 + dt.timedelta(hours=2)]
    acumulado = []
    for n, quando in enumerate(t):
        p.fail = n != 2  # falha, falha, sucesso, falha
        run(p, d1, now=quando, sender=s)
        acumulado.append(len(s.textos))
    assert acumulado == [1, 1, 1, 2]
    assert t[1].date() > t[0].date()
    assert t[3].date() == t[1].date()


def test_rodadas_concorrentes_enviam_um_so(adm: psycopg.Connection) -> None:
    u, _ = _user(adm, "Banco A")
    s = Coletor()
    barreira = threading.Barrier(2)
    res: list[int] = []

    def rodada() -> None:
        with user_session(u) as conn:
            barreira.wait()
            res.append(alerts.connection_errors(conn, u, s))

    ts = [threading.Thread(target=rodada) for _ in range(2)]
    for t in ts:
        t.start()
    for t in ts:
        t.join()
    assert sorted(res) == [0, 1]
    assert len(s.textos) == 1


def test_falha_no_segundo_envio_repete_so_o_segundo(adm: psycopg.Connection) -> None:
    u, _ = _user(adm, "Banco A", "Banco B")
    s = Coletor(falha_em="Banco B")
    assert _rodar(u, s) == 1  # o 1º ficou gravado; a falha do 2º desfez só a reserva dele
    assert adm.execute("select count(*) from alert_log").fetchone() == (1,)
    s2 = Coletor()
    assert _rodar(u, s2) == 1
    assert len(s2.textos) == 1
    assert "Banco B" in s2.textos[0]


def test_falha_do_remetente_nao_grava_e_a_proxima_envia(adm: psycopg.Connection) -> None:
    u, _ = _user(adm, "Banco A")
    assert _rodar(u, Coletor(falha_em="Banco A")) == 0
    assert adm.execute("select count(*) from alert_log").fetchone() == (0,)
    assert _rodar(u, Coletor()) == 1


def test_dado_de_outro_usuario_nao_e_alertado(adm: psycopg.Connection) -> None:
    u1, _ = _user(adm, "Banco A")
    _user(adm, "Banco Z")
    s = Coletor()
    assert _rodar(u1, s) == 1
    assert "Banco Z" not in s.textos[0]


def test_prod_sem_chave_nao_impede_a_sincronizacao(
    adm: psycopg.Connection, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv("FINAPP_ENV", "prod")
    monkeypatch.delenv("FINAPP_RESEND_API_KEY", raising=False)
    monkeypatch.delenv("FINAPP_SECRETS_DIR", raising=False)
    monkeypatch.setenv("FINAPP_DB_URL", "postgresql://x")
    _u, (c,) = _user(adm, "Banco A")
    p = Provedor()
    p.fail = True
    s = run(p, dt.date(2024, 3, 1), now=T2)  # sender padrão, sem chave
    assert s.connections_error == 1
    assert adm.execute("select count(*) from alert_log").fetchone() == (0,)  # alerta pendente
    p.fail = False
    run(p, dt.date(2024, 3, 2), now=T2)  # a rodada termina e a conexão sincroniza
    assert adm.execute("select error_since from connections where id = %s", (c,)).fetchone() == (
        None,
    )
