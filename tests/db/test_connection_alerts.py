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


def test_mesmo_erro_um_email_e_novo_episodio_outro(adm: psycopg.Connection) -> None:
    u, (c,) = _user(adm, "Banco A")
    s = Coletor()
    assert (_rodar(u, s), _rodar(u, s)) == (1, 0)  # mesmo episódio, duas rodadas
    adm.execute("update connections set error_since = null where id = %s", (c,))  # sucesso
    adm.execute("update connections set error_since = %s where id = %s", (T2, c))  # erro novo
    assert (_rodar(u, s), _rodar(u, s)) == (1, 0)  # outro episódio, no mesmo dia: outro e-mail
    assert len(s.textos) == 2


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
