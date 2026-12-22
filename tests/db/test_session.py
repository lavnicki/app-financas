"""`user_session`/`system_session` conectados de verdade como `finapp_app` (ADR-02, R19, NF17)."""

from __future__ import annotations

import secrets
import uuid
from collections.abc import Iterator

import psycopg
import pytest
from psycopg import sql
from psycopg.conninfo import conninfo_to_dict, make_conninfo

from finapp.db import DatabaseError, close_pool, init_pool, session, system_session, user_session

A = uuid.UUID("00000000-0000-4000-8000-00000000000a")
B = uuid.UUID("00000000-0000-4000-8000-00000000000b")


@pytest.fixture(scope="module")
def conninfo_do_app(db_url: str, migrated: list[str]) -> Iterator[str]:
    """Dois usuários com uma conexão cada; papel temporário de login para o pool.

    O papel é membro de `finapp_app` e `NOBYPASSRLS`: enxerga o banco como o app. Os papéis
    compartilhados da instância (`finapp_app` inclusive) não são alterados.
    """
    papel = f"finapp_t_login_{uuid.uuid4().hex[:8]}"
    senha = secrets.token_hex(16)  # fictícia, só deste teste
    with psycopg.connect(db_url) as c:
        for uid, nome in ((A, "a"), (B, "b")):
            c.execute("insert into users (id, email) values (%s, %s)", (uid, f"{nome}@example.com"))
            c.execute(
                "insert into connections (user_id, provider_item_id, status) values (%s, %s, 'ok')",
                (uid, f"item-{nome}"),
            )
        c.execute(
            sql.SQL("create role {} login nobypassrls in role finapp_app password {}").format(
                sql.Identifier(papel), sql.Literal(senha)
            )
        )
    partes = conninfo_to_dict(db_url) | {"user": papel, "password": senha}
    try:
        yield make_conninfo(**partes)
    finally:
        with psycopg.connect(db_url, autocommit=True) as c:
            c.execute(sql.SQL("drop role {}").format(sql.Identifier(papel)))


@pytest.fixture(autouse=True)
def pool_do_app(conninfo_do_app: str) -> Iterator[None]:
    """Pool de UMA conexão por teste: quem troca ou fecha o pool não afeta os demais."""
    init_pool(conninfo_do_app, min_size=1, max_size=1)
    try:
        yield
    finally:
        close_pool()


def _itens(conn: psycopg.Connection) -> list[str]:
    rows = conn.execute("select provider_item_id from connections order by 1").fetchall()
    return [r[0] for r in rows]


def test_conecta_sem_bypassrls_e_com_os_grants_do_app() -> None:
    with user_session(A) as conn:
        row = conn.execute(
            "select r.rolbypassrls, r.rolsuper, pg_has_role(current_user, 'finapp_app', 'usage')"
            " from pg_roles r where r.rolname = current_user"
        ).fetchone()
        assert row == (False, False, True)


def test_cada_usuario_ve_so_o_seu() -> None:
    with user_session(A) as conn:
        assert _itens(conn) == ["item-a"]
        assert conn.execute("select id from users").fetchall() == [(A,)]
    with user_session(B) as conn:
        assert _itens(conn) == ["item-b"]


def test_nao_grava_para_outro_usuario() -> None:
    with pytest.raises(DatabaseError), user_session(A) as conn:
        conn.execute(
            "insert into connections (user_id, provider_item_id, status) values (%s, 'x', 'ok')",
            (B,),
        )
    with user_session(A) as conn:
        alterou = conn.execute("update connections set status = 'erro' where user_id = %s", (B,))
        assert alterou.rowcount == 0
    with user_session(B) as conn:
        assert conn.execute("select status from connections").fetchall() == [("ok",)]


def test_commit_no_sucesso() -> None:
    with user_session(A) as conn:
        conn.execute(
            "insert into connections (user_id, provider_item_id, status)"
            " values (%s, 'item-a2', 'ok')",
            (A,),
        )
    with user_session(A) as conn:
        assert _itens(conn) == ["item-a", "item-a2"]
        conn.execute("delete from connections where provider_item_id = 'item-a2'")


def _insere_e_falha() -> None:
    with user_session(A) as conn:
        conn.execute(
            "insert into connections (user_id, provider_item_id, status)"
            " values (%s, 'item-perdido', 'ok')",
            (A,),
        )
        raise RuntimeError("falha")


def test_rollback_no_erro() -> None:
    with pytest.raises(RuntimeError, match="falha"):
        _insere_e_falha()
    with user_session(A) as conn:
        assert _itens(conn) == ["item-a"]


def _user_id_na_conexao_do_pool() -> tuple[int, str]:
    # Direto no pool, sem passar por `system_session` (que zeraria o valor de qualquer jeito).
    with session._get_pool().connection() as conn:
        row = conn.execute(
            "select pg_backend_pid(), coalesce(current_setting('app.user_id', true), '')"
        ).fetchone()
        assert row is not None
        return row[0], row[1]


def test_user_id_nao_vaza_para_a_sessao_seguinte() -> None:
    # Pool de uma conexão só: as sessões usam a mesma conexão física.
    with user_session(A) as conn:
        pid = conn.info.backend_pid
    assert _user_id_na_conexao_do_pool() == (pid, "")
    with pytest.raises(RuntimeError), user_session(B):
        raise RuntimeError
    assert _user_id_na_conexao_do_pool() == (pid, "")


def test_system_session_so_ve_o_que_e_do_sistema() -> None:
    with system_session() as conn:
        assert conn.execute("select count(*) from users").fetchone() == (0,)
        email = conn.execute("select finapp_user_by_email('B@example.com')").fetchone()
        assert email == (B,)
        conn.execute("insert into sync_runs (status) values ('ok')")
    with system_session() as conn:
        assert conn.execute("select count(*) from sync_runs").fetchone() == (1,)


def test_user_session_exige_uuid() -> None:
    with pytest.raises(TypeError), user_session(str(A)):  # type: ignore[arg-type]
        pass


def test_sem_pool_da_erro_claro(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(session, "_pool", None)
    with pytest.raises(RuntimeError, match="init_pool"), system_session():
        pass


def test_local_role_aplica_papel_e_rls(db_url: str) -> None:
    """Modo local (A-T29): conexão de superusuário, mas cada transação no papel pedido."""
    try:
        # `finapp_sync` nasce na 0003 (A-T3b): antes dela, só o papel web é exercitado.
        with psycopg.connect(db_url) as admin:
            tem_sync = admin.execute(
                "select exists (select 1 from pg_roles where rolname = 'finapp_sync')"
            ).fetchone() == (True,)
        if tem_sync:
            init_pool(db_url, local_role="finapp_sync", min_size=1, max_size=1)
            with system_session() as conn:
                assert conn.execute("select current_user").fetchone() == ("finapp_sync",)
                assert conn.execute("select count(*) from connections").fetchone() == (0,)
        init_pool(db_url, local_role="finapp_app", min_size=1, max_size=1)
        with user_session(A) as conn:
            assert conn.execute("select current_user").fetchone() == ("finapp_app",)
            assert _itens(conn) == ["item-a"]
        # `system_session` também cai no papel do app: sem privilégio administrativo do Compose.
        with system_session() as conn:
            assert conn.execute("select current_user").fetchone() == ("finapp_app",)
            assert conn.execute("select count(*) from connections").fetchone() == (0,)
        with pytest.raises(ValueError, match="local_role"):
            init_pool(db_url, local_role="postgres")  # type: ignore[arg-type]
    finally:
        close_pool()
