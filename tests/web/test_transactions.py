"""Corrigir categoria e desfazer interna em `finapp.web.main:app` (A-T18; R7, R8, R9).

Roda sobre o Postgres de verdade (RLS ligado); sem ele, os testes são pulados.
"""

from __future__ import annotations

import os
import re
import uuid
from collections.abc import Iterator
from datetime import UTC, date, datetime
from typing import Any

import psycopg
import pytest
from fastapi.testclient import TestClient

import finapp.web.main as main
from finapp.config import Settings
from finapp.db import close_pool, init_pool, user_session
from finapp.db.migrate import MIGRATIONS_DIR, apply
from finapp.db.repos import categories
from finapp.web import format as fmt
from finapp.web.deps import CurrentUser, app_settings, current_user
from finapp.web.routes import home
from finapp.web.routes.transactions import hoje

URL = os.environ.get("FINAPP_DB_URL", "postgresql://finapp:finapp@localhost:5433/finapp")
HOJE = date(2026, 12, 17)
A, B = uuid.uuid4(), uuid.uuid4()
quem = {"id": A}


@pytest.fixture(scope="module")
def db() -> Iterator[psycopg.Connection[Any]]:
    try:
        admin = psycopg.connect(URL, autocommit=True, connect_timeout=3)
    except psycopg.OperationalError as exc:
        if os.environ.get("FINAPP_REQUIRE_DB") == "1":
            raise
        pytest.skip(f"Postgres indisponível: {type(exc).__name__}")
    nome = f"finapp_t_{uuid.uuid4().hex[:12]}"
    admin.execute(f'create database "{nome}"')
    url = psycopg.conninfo.make_conninfo(URL, dbname=nome)
    conn = psycopg.connect(url, autocommit=True)
    apply(conn, MIGRATIONS_DIR, {"app_password": None})
    init_pool(url, local_role="finapp_app")
    yield conn
    close_pool()
    conn.close()
    admin.execute(f'drop database "{nome}" with (force)')
    admin.close()


@pytest.fixture
def client(db: psycopg.Connection[Any]) -> Iterator[TestClient]:
    for u in (A, B):
        db.execute(
            "insert into users (id, email) values (%s, %s) on conflict do nothing",
            (u, f"{u}@example.com"),
        )
    ov = main.app.dependency_overrides
    ov[app_settings] = lambda: Settings(env="prod", db_url="x")
    ov[current_user] = lambda: CurrentUser(id=quem["id"])
    ov[hoje] = lambda: HOJE
    quem["id"] = A
    yield TestClient(main.app)
    ov.clear()
    db.execute("delete from transactions")


def _cat(user: uuid.UUID, nome: str) -> uuid.UUID:
    with user_session(user) as c:
        return categories.create_category(c, f"{nome}-{uuid.uuid4().hex[:6]}").id


def _tx(
    db: psycopg.Connection[Any], user: uuid.UUID, dia: str, valor: str = "-10", **kw: Any
) -> uuid.UUID:
    conta = db.execute("select id from accounts where user_id = %s", (user,)).fetchone()
    if conta is None:
        db.execute(
            "insert into connections (user_id, provider_item_id, status) values (%s, %s, 'ok')",
            (user, str(user)),
        )
        db.execute(
            "insert into accounts (user_id, connection_id, provider_account_id, kind)"
            " select %s, id, 'a', 'credit_card' from connections where user_id = %s",
            (user, user),
        )
        conta = db.execute("select id from accounts where user_id = %s", (user,)).fetchone()
    campos = {"merchant_norm": "loja", "category_source": "map", **kw}
    cols = ", ".join(campos)
    marcas = ", ".join(["%s"] * len(campos))
    return db.execute(  # type: ignore[no-any-return]
        "insert into transactions (user_id, account_id, provider_tx_id, date, amount, status,"
        f" {cols}) values (%s, %s, %s, %s, %s, 'posted', {marcas}) returning id",
        (user, conta[0], uuid.uuid4().hex, dia, valor, *campos.values()),
    ).fetchone()[0]  # type: ignore[index]


def _estado(db: psycopg.Connection[Any], *ids: uuid.UUID) -> list[tuple[Any, ...]]:
    return [
        db.execute(
            "select category_id, category_source from transactions where id = %s", (i,)
        ).fetchone()  # type: ignore[misc]
        for i in ids
    ]


def _corrigir(c: TestClient, tx: uuid.UUID, cat: uuid.UUID) -> Any:
    return c.post(f"/tx/{tx}/categoria", content=f"category_id={cat}",
                  headers={"content-type": "application/x-www-form-urlencoded"})  # fmt: skip


def test_correcao_cria_regra_e_reaplica_so_de_agora_em_diante(
    client: TestClient, db: psycopg.Connection[Any]
) -> None:
    antes, outro, novo = _cat(A, "Antes"), _cat(A, "Mercado"), _cat(A, "Rest")
    nov = _tx(db, A, "2026-11-10", category_id=antes)
    alvo = _tx(db, A, "2026-12-02", category_id=antes)
    dez = _tx(db, A, "2026-12-05", category_id=antes)
    jan = _tx(db, A, "2027-01-05", category_id=antes)
    manual = _tx(db, A, "2026-12-06", category_id=outro, category_source="user")
    alheia = _tx(db, B, "2026-12-07", category_id=_cat(B, "Dele"))
    r = _corrigir(client, alvo, novo)
    assert r.status_code == 200
    assert f'id="linha-{alvo}"' in r.text
    assert _estado(db, alvo, dez, jan) == [(novo, "user"), (novo, "rule"), (novo, "rule")]
    assert _estado(db, nov, manual)[0][0] == antes
    assert _estado(db, manual)[0] == (outro, "user")
    assert _estado(db, alheia)[0][1] == "map"
    assert db.execute(
        "select category_id from category_rules where user_id = %s", (A,)
    ).fetchall() == [(novo,)]


def test_duas_correcoes_em_parcelas_deixam_a_ultima_categoria(
    client: TestClient, db: psycopg.Connection[Any]
) -> None:
    c1, c2 = _cat(A, "Um"), _cat(A, "Dois")
    p = {"purchase_key": "k1", "merchant_norm": None, "category_id": c1}
    t1, t2, t3 = (_tx(db, A, d, **p) for d in ("2026-10-01", "2026-11-01", "2026-12-01"))
    assert _corrigir(client, t1, c1).status_code == 200
    assert _corrigir(client, t2, c2).status_code == 200
    assert _estado(db, t1, t2, t3) == [(c2, "user"), (c2, "user"), (c2, "installment")]


@pytest.mark.parametrize(
    ("corpo", "status"), [("category_id=", 422), ("category_id=nao", 422), ("", 422)]
)
def test_form_invalido(
    client: TestClient, db: psycopg.Connection[Any], corpo: str, status: int
) -> None:
    t = _tx(db, A, "2026-12-02")
    r = client.post(
        f"/tx/{t}/categoria",
        content=corpo,
        headers={"content-type": "application/x-www-form-urlencoded"},
    )
    assert r.status_code == status


def test_transacao_ou_categoria_de_outro_usuario(
    client: TestClient, db: psycopg.Connection[Any]
) -> None:
    dele = _tx(db, B, "2026-12-02", category_id=_cat(B, "Dele"))
    minha = _tx(db, A, "2026-12-03")
    assert _corrigir(client, dele, _cat(A, "Minha")).status_code == 404
    assert _corrigir(client, minha, _cat(B, "Dele2")).status_code == 422
    assert client.post(f"/tx/{dele}/interna/desfazer").status_code == 404
    assert _estado(db, dele)[0][1] == "map"


def _hx(html: str, attr: str, tx: uuid.UUID) -> str:
    """URL do atributo `hx-get`/`hx-post` da linha da transação, como o navegador a segue."""
    linha = re.search(rf'<li id="linha-{tx}">.*?</li>', html, re.S)
    assert linha, "linha ausente"
    m = re.search(rf'{attr}="([^"]+)"', linha.group(0))
    assert m, f"{attr} ausente"
    return m.group(1)


def test_botoes_nas_listas_e_desfazer_par(client: TestClient, db: psycopg.Connection[Any]) -> None:
    cat = _cat(A, "Mercado")
    nova = _cat(A, "Casa")
    comum = _tx(db, A, "2026-12-02", "-40", category_id=cat, merchant_norm="x")
    saida = _tx(db, A, "2026-12-03", "-300", internal_kind="transfer", internal_source="auto")
    entrada = _tx(db, A, "2026-12-03", "300", internal_kind="transfer", internal_source="auto")
    db.execute("update transactions set internal_pair_id = %s where id = %s", (entrada, saida))
    db.execute("update transactions set internal_pair_id = %s where id = %s", (saida, entrada))
    lista = client.get(f"/gastos/transacoes?mes=2026-12&categoria={cat}").text
    form = client.get(_hx(lista, "hx-get", comum)).text  # segue o botão da lista
    assert form.count("<option") >= 1
    alvo = re.search(r'hx-post="([^"]+)"', form)
    assert alvo
    r = client.post(
        alvo.group(1),
        content=f"category_id={nova}",
        headers={"content-type": "application/x-www-form-urlencoded"},
    )
    assert r.status_code == 200
    assert _estado(db, comum) == [(nova, "user")]
    rev = client.get("/gastos?revisar=internas&mes=2026-12").text
    assert f"/tx/{saida}/interna/desfazer" in rev
    assert f"/tx/{entrada}/interna/desfazer" in rev
    assert re.search(r'id="total">R\$ 40,00<', client.get("/gastos?mes=2026-12").text)
    r = client.post(_hx(rev, "hx-post", saida))  # o formulário da página de revisão
    assert r.status_code == 200
    assert r.headers["HX-Refresh"] == "true"  # a lista inteira é recarregada
    linhas = db.execute("select internal_kind, internal_source, internal_pair_id from transactions"
                        " where id in (%s, %s)", (saida, entrada)).fetchall()  # fmt: skip
    assert linhas == [(None, "user", None)] * 2
    rev = client.get("/gastos?revisar=internas&mes=2026-12").text  # o que o refresh mostra
    # (o banco já desfazia os dois lados; quem guarda a lista velha é só o HX-Refresh acima)
    assert "interna/desfazer" not in rev  # nem a linha clicada nem o outro lado do par
    assert 'id="total">R$ 340,00<' in client.get("/gastos?mes=2026-12").text  # o débito volta


def test_total_de_gastos_e_o_mesmo_do_inicio(
    client: TestClient, db: psycopg.Connection[Any], monkeypatch: pytest.MonkeyPatch
) -> None:
    agora = datetime(2026, 12, 23, 15, 0, tzinfo=UTC)
    monkeypatch.setattr(home, "_now", lambda: agora)
    monkeypatch.setattr(fmt, "agora", lambda: agora)
    _tx(db, A, "2026-11-20", "-70", competence_month="2026-12-01")  # na fatura de dezembro
    _tx(db, A, "2026-12-02", "-8", competence_month="2027-01-01")
    _tx(db, A, "2026-12-03", "-5")  # cartão, ainda sem fatura
    _tx(db, A, "2026-12-04", "-900", internal_kind="bill_payment", internal_source="auto")
    assert 'id="total">R$ 13,00<' in client.get("/gastos").text
    inicio = client.get("/inicio").text
    assert re.search(r'Compras de dezembro</a> <span class="valor">R\$ 13,00<', inicio)
