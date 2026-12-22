"""Alertas e Resend sem banco (A-T14): repositórios trocados por dublês."""

from __future__ import annotations

import datetime as dt
import uuid
from collections.abc import Iterator
from contextlib import contextmanager
from types import SimpleNamespace
from typing import Any

import httpx
import pytest
import respx

from finapp.notify import alerts, resend

SINCE = dt.datetime(2024, 3, 1, 23, 59, tzinfo=dt.UTC)


class FakeConn:
    def __init__(self) -> None:
        self.savepoints = 0
        self.desfeitos = 0

    @contextmanager
    def transaction(self) -> Iterator[None]:
        self.savepoints += 1
        try:
            yield
        except BaseException:
            self.desfeitos += 1
            raise


def _con(inst: str | None, since: dt.datetime | None = SINCE) -> Any:
    return SimpleNamespace(
        id=uuid.uuid4(), institution=inst, error_since=since, last_error="falha na sincronização"
    )


@pytest.fixture
def repos(monkeypatch: pytest.MonkeyPatch) -> SimpleNamespace:
    est = SimpleNamespace(cons=[], reservas=set(), chaves=[])

    def record(conn: Any, kind: str, key: str) -> bool:
        est.chaves.append((kind, key))
        if key in est.reservas:
            return False
        est.reservas.add(key)
        return True

    monkeypatch.setattr(alerts.connections, "list_connections", lambda conn: est.cons)
    monkeypatch.setattr(
        alerts.users, "get_current", lambda conn: SimpleNamespace(email="u@example.com")
    )
    monkeypatch.setattr(alerts.alerts, "record_alert", record)
    return est


def test_um_email_por_episodio_com_instituicao_e_data(repos: SimpleNamespace) -> None:
    c = _con("Banco Azul")
    repos.cons = [c, _con("Sem erro", None)]
    enviados: list[tuple[str, str, str]] = []
    sender = lambda *a: enviados.append(a)  # noqa: E731
    assert alerts.connection_errors(FakeConn(), None, sender) == 1
    assert alerts.connection_errors(FakeConn(), None, sender) == 0
    assert len(enviados) == 1
    to, _, text = enviados[0]
    assert to == "u@example.com"
    assert "Banco Azul" in text
    assert "01/03/2024" in text
    assert repos.chaves[0] == ("connection_error", f"{c.id}:{SINCE.isoformat()}")


def test_falha_do_remetente_desfaz_so_aquela_reserva(repos: SimpleNamespace) -> None:
    a, b = _con("Banco Alfa"), _con("Banco Beta")
    repos.cons = [a, b]
    conn, vistos = FakeConn(), []

    def sender(to: str, subject: str, text: str) -> None:
        vistos.append(text)
        if "Banco Beta" in text:
            raise RuntimeError("fora")

    assert alerts.connection_errors(conn, None, sender) == 1
    assert (conn.savepoints, conn.desfeitos) == (2, 1)


def test_default_sender_fora_de_prod_so_registra(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("FINAPP_DB_URL", "postgresql://x")
    monkeypatch.setenv("FINAPP_ENV", "dev")
    alerts.default_sender()("a@example.com", "s", "t")  # não levanta nem envia


def test_default_sender_em_prod_sem_chave_falha_so_no_envio(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setenv("FINAPP_DB_URL", "postgresql://x")
    monkeypatch.setenv("FINAPP_ENV", "prod")
    monkeypatch.delenv("FINAPP_RESEND_API_KEY", raising=False)
    sender = alerts.default_sender()  # criar não falha: a rodada não depende do e-mail
    with pytest.raises(RuntimeError):
        sender("a@example.com", "s", "t")


@respx.mock
def test_resend_envia_post_com_chave() -> None:
    rota = respx.post(resend.URL).mock(return_value=httpx.Response(200, json={"id": "1"}))
    resend.send("k", "a@example.com", "Assunto", "Texto")
    req = rota.calls[0].request
    assert req.headers["authorization"] == "Bearer k"
    assert b'"a@example.com"' in req.content


@respx.mock
def test_resend_falha_sem_vazar_detalhes() -> None:
    respx.post(resend.URL).mock(return_value=httpx.Response(422, text="a@example.com invalido"))
    with pytest.raises(RuntimeError) as e:
        resend.send("k", "a@example.com", "s", "t")
    assert "a@example.com" not in str(e.value)
    respx.post(resend.URL).mock(side_effect=httpx.ConnectError("a@example.com"))
    with pytest.raises(RuntimeError) as e2:
        resend.send("k", "a@example.com", "s", "t")
    assert "a@example.com" not in str(e2.value)
