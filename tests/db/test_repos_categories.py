"""A-T3e: migração 0004 e categorias (padrão, mapa do usuário), com o RLS ligado."""

from __future__ import annotations

import threading
import time
import uuid
from collections.abc import Callable
from itertools import pairwise
from typing import Any

import psycopg
import pytest

from finapp.db.repos import categories

A = uuid.UUID("00000000-0000-4000-8000-0000000000a5")
B = uuid.UUID("00000000-0000-4000-8000-0000000000b5")
E = uuid.UUID("00000000-0000-4000-8000-0000000000e5")

AsApp = Callable[[uuid.UUID | None], None]


@pytest.fixture(autouse=True)
def dois_usuarios(conn: psycopg.Connection) -> None:
    conn.execute(
        "insert into users (id, email) values (%s, 'a@example.com'), (%s, 'b@example.com')", (A, B)
    )
    conn.execute("insert into provider_category_map values ('Food', 'Alimentação', null)")


def test_categorias_padrao_uma_vez(conn: psycopg.Connection, as_app: AsApp) -> None:
    padrao = {"mercado": "Mercado", "outros": "Outros"}
    as_app(A)
    assert categories.ensure_defaults(conn, padrao)
    ids = categories.default_ids(conn)
    assert categories.rename_category(conn, ids["mercado"], "Supermercado")
    assert not categories.ensure_defaults(conn, padrao)
    assert [c.name for c in categories.list_categories(conn)] == ["Outros", "Supermercado"]
    assert categories.default_ids(conn) == ids  # a renomeada é achada pela chave
    assert categories.archive_category(conn, ids["mercado"])  # sem junção: vai para o fallback
    assert categories.default_ids(conn) == {"mercado": ids["outros"], "outros": ids["outros"]}
    with pytest.raises(ValueError, match="fallback"):
        categories.archive_category(conn, ids["outros"])
    as_app(B)  # cada usuário tem as suas
    assert categories.ensure_defaults(conn, padrao)
    assert set(categories.default_ids(conn).values()).isdisjoint(ids.values())


def test_crud(conn: psycopg.Connection, as_app: AsApp) -> None:
    as_app(A)
    c = categories.create_category(conn, "Pets")
    assert categories.rename_category(conn, c.id, "Animais")
    assert categories.archive_category(conn, c.id)
    assert categories.list_categories(conn) == []
    [arquivada] = categories.list_categories(conn, include_archived=True)
    assert (arquivada.name, arquivada.archived_at is not None) == ("Animais", True)
    as_app(B)
    assert not categories.rename_category(conn, c.id, "x")
    assert not categories.archive_category(conn, c.id)
    as_app(A)
    with pytest.raises(psycopg.errors.UniqueViolation):  # nome único sem caixa (aborta a transação)
        categories.create_category(conn, "ANIMAIS")


def test_mapa_do_usuario_pelo_id(conn: psycopg.Connection, as_app: AsApp) -> None:
    as_app(A)
    mercado = categories.create_category(conn, "Mercado")
    categories.upsert_provider_map(conn, "Food", mercado.id)
    # Renomear e criar outra com o nome antigo não muda o vínculo.
    assert categories.rename_category(conn, mercado.id, "Feira")
    categories.create_category(conn, "Mercado")
    assert categories.user_provider_map(conn) == {"Food": mercado.id}
    assert categories.archive_category(conn, mercado.id)  # arquivada: sai do mapa ativo
    assert categories.user_provider_map(conn) == {}
    as_app(B)
    assert categories.user_provider_map(conn) == {}


def test_adota_categoria_com_nome_de_padrao(conn: psycopg.Connection, as_app: AsApp) -> None:
    as_app(A)
    minha = categories.create_category(conn, "OUTROS").id
    arquivada = categories.create_category(conn, "mercado").id
    assert categories.archive_category(conn, arquivada)
    assert categories.ensure_defaults(conn, {"mercado": "Mercado", "outros": "Outros"})
    assert categories.default_ids(conn) == {"mercado": arquivada, "outros": minha}
    assert [c.name for c in categories.list_categories(conn)] == ["mercado", "OUTROS"]


def test_cadeia_longa_de_juncoes(conn: psycopg.Connection, as_app: AsApp) -> None:
    as_app(A)
    categories.ensure_defaults(conn, {"outros": "Outros"})
    elos = [categories.default_ids(conn)["outros"]]
    elos += [categories.create_category(conn, f"C{i}").id for i in range(51)]
    juntar = "update categories set merged_into = %s, archived_at = now() where id = %s"
    for origem, destino in pairwise(elos):
        conn.execute(juntar, (destino, origem))
    assert categories.default_ids(conn) == {"outros": elos[-1]}
    with pytest.raises(ValueError, match="fallback"):  # o destino final continua protegido
        categories.archive_category(conn, elos[-1])


def test_falha_no_lote_nao_muda_nada(conn: psycopg.Connection, as_app: AsApp) -> None:
    as_app(A)
    antiga = categories.create_category(conn, "Mercado").id
    assert categories.archive_category(conn, antiga)
    with pytest.raises(psycopg.errors.NotNullViolation):  # a 2ª chave falha
        categories.ensure_defaults(conn, {"mercado": "Mercado", "outros": None})  # type: ignore[dict-item]
    [c] = categories.list_categories(conn, include_archived=True)
    assert (c.id, c.is_default, c.archived_at is not None) == (antiga, False, True)
    assert categories.ensure_defaults(conn, {"mercado": "Mercado", "outros": "Outros"})
    assert categories.default_ids(conn)["mercado"] == antiga
    assert len(categories.list_categories(conn)) == 2


def test_nomes_repetidos_no_lote(conn: psycopg.Connection, as_app: AsApp) -> None:
    as_app(A)
    with pytest.raises(ValueError, match="sem categoria ativa"):
        categories.ensure_defaults(conn, {"outros": "Outros", "diversos": "OUTROS"})
    assert categories.list_categories(conn, include_archived=True) == []
    assert categories.ensure_defaults(conn, {"outros": "Outros", "diversos": "Diversos"})
    assert set(categories.default_ids(conn)) == {"outros", "diversos"}


def test_homonima_sem_destino_ativo(conn: psycopg.Connection, as_app: AsApp) -> None:
    as_app(A)
    outros, destino = (categories.create_category(conn, n).id for n in ("Outros", "Destino"))
    juntar = "update categories set merged_into = %s, archived_at = now() where id = %s"
    conn.execute(juntar, (destino, outros))
    assert categories.archive_category(conn, destino)
    with pytest.raises(ValueError, match="outros"):
        categories.ensure_defaults(conn, {"mercado": "Mercado", "outros": "Outros"})
    todas = categories.list_categories(conn, include_archived=True)
    assert [(c.name, c.is_default, c.merged_into) for c in todas] == [
        ("Destino", False, None),
        ("Outros", False, destino),
    ]


def _usuario_e(db_url: str) -> psycopg.Connection:
    c = psycopg.connect(db_url)
    c.execute("set role finapp_app")
    c.execute("select set_config('app.user_id', %s, false)", (str(E),))
    c.commit()
    return c


def test_inicializacao_concorrente(db_url: str) -> None:
    """A 2ª sessão espera a 1ª (que cria e arquiva Mercado), relê e não desfaz o arquivamento."""
    padrao = {"mercado": "Mercado", "outros": "Outros"}
    with psycopg.connect(db_url, autocommit=True) as su:
        su.execute("insert into users (id, email) values (%s, 'e@example.com')", (E,))
    try:
        with _usuario_e(db_url) as primeira, _usuario_e(db_url) as segunda:
            primeira.execute("select 1")  # transação aberta, como na `user_session`
            assert categories.ensure_defaults(primeira, padrao)
            assert categories.archive_category(
                primeira, categories.default_ids(primeira)["mercado"]
            )
            resultado: list[bool] = []
            t = threading.Thread(
                target=lambda: resultado.append(categories.ensure_defaults(segunda, padrao))
            )
            t.start()
            with psycopg.connect(db_url, autocommit=True) as monitor:
                prazo = time.monotonic() + 10
                consulta = "select cardinality(pg_blocking_pids(%s)) > 0"
                while (
                    not (r := monitor.execute(consulta, (segunda.info.backend_pid,)).fetchone())
                    or not r[0]
                ):
                    assert t.is_alive(), "terminou sem esperar a trava"
                    assert time.monotonic() < prazo, "não ficou bloqueada no prazo"
                    time.sleep(0.02)
            primeira.commit()
            t.join(10)
            assert resultado == [False]
            assert [c.name for c in categories.list_categories(segunda)] == ["Outros"]
    finally:
        with psycopg.connect(db_url, autocommit=True) as su:
            su.execute("delete from users where id = %s", (E,))


def test_default_ids_numa_instrucao(db_url: str, monkeypatch: pytest.MonkeyPatch) -> None:
    """Outra sessão confirma as padrão logo depois da 1ª leitura: sem falso ciclo."""
    with psycopg.connect(db_url, autocommit=True) as su:
        su.execute("insert into users (id, email) values (%s, 'e@example.com')", (E,))
    try:
        with psycopg.connect(db_url) as leitor, psycopg.connect(db_url) as outra:
            for c in (leitor, outra):
                c.execute("set role finapp_app")
                c.execute("select set_config('app.user_id', %s, false)", (str(E),))
                c.commit()
            ler = leitor.execute

            def ler_e_outra_cria(*args: Any, **kwargs: Any) -> Any:
                cur = ler(*args, **kwargs)
                if not categories.ensure_defaults(outra, {"outros": "Outros"}):
                    return cur
                outra.commit()
                return cur

            monkeypatch.setattr(leitor, "execute", ler_e_outra_cria)
            assert categories.default_ids(leitor) == {}
            monkeypatch.undo()
            assert set(categories.default_ids(leitor)) == {"outros"}
    finally:
        with psycopg.connect(db_url, autocommit=True) as su:
            su.execute("delete from users where id = %s", (E,))


def test_chave_em_ciclo(conn: psycopg.Connection, as_app: AsApp) -> None:
    as_app(A)
    categories.ensure_defaults(conn, {"outros": "Outros"})
    a, b = categories.default_ids(conn)["outros"], categories.create_category(conn, "B").id
    for origem, destino in ((a, b), (b, a)):
        conn.execute("update categories set merged_into = %s where id = %s", (destino, origem))
    conn.execute("set local statement_timeout = '5s'")  # só interrompe uma regressão
    with pytest.raises(ValueError, match="ciclo"):
        categories.default_ids(conn)


def test_vinculo_com_categoria_de_outro_usuario(conn: psycopg.Connection, as_app: AsApp) -> None:
    as_app(B)
    dele = categories.create_category(conn, "Dele").id
    as_app(A)
    minha = categories.create_category(conn, "Minha").id
    categories.upsert_provider_map(conn, "Food", minha)
    for tentar in (
        lambda: categories.upsert_provider_map(conn, "Food", dele),
        lambda: conn.execute("update categories set merged_into = %s where id = %s", (dele, minha)),
    ):
        with pytest.raises(psycopg.errors.ForeignKeyViolation), conn.transaction():
            tentar()
    assert categories.user_provider_map(conn) == {"Food": minha}
    assert [c.merged_into for c in categories.list_categories(conn)] == [None]
