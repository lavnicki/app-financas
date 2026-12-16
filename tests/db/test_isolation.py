"""A-T4: isolamento por tabela (R19, NF17, RK4, ADR-02).

Toda tabela com `user_id` é descoberta pelo `information_schema` e verificada como `finapp_app`:
(1) com `app.user_id = A`, não vê linhas de B; (2) não altera, apaga nem cria linhas de B;
(3) sem `app.user_id`, não vê nada; (4) RLS forçada (`relforcerowsecurity`).
"""

from __future__ import annotations

import uuid
from collections.abc import Callable
from typing import Protocol

import psycopg
import pytest
from psycopg import errors, sql

AsApp = Callable[[uuid.UUID | None], None]


class DoisUsuarios(Protocol):
    """Forma da fixture `dois_usuarios` do `conftest.py`."""

    @property
    def a(self) -> uuid.UUID: ...
    @property
    def b(self) -> uuid.UUID: ...
    @property
    def tabelas(self) -> frozenset[str]: ...


def _tabelas(conn: psycopg.Connection, dois: DoisUsuarios) -> list[str]:
    """Tabelas base do schema `public` com coluna `user_id`; falha se alguma não tem fixture."""
    nomes = [
        r[0]
        for r in conn.execute(
            "select c.table_name from information_schema.columns c"
            " join information_schema.tables t"
            "   on t.table_schema = c.table_schema and t.table_name = c.table_name"
            " where c.table_schema = 'public' and c.column_name = 'user_id'"
            "   and t.table_type = 'BASE TABLE'"
            " order by 1"
        )
    ]
    faltam = sorted(set(nomes) - dois.tabelas)
    if faltam:
        pytest.fail(f"adicione a tabela ao teste de isolamento: {', '.join(faltam)}")
    assert nomes, "nenhuma tabela com user_id encontrada"
    return nomes


def _conta(conn: psycopg.Connection, tabela: str, user_id: uuid.UUID | None = None) -> int:
    q = sql.SQL("select count(*) from {}").format(sql.Identifier(tabela))
    if user_id is not None:
        q = sql.SQL("{} where user_id = %s").format(q)
    row = conn.execute(q, [user_id] if user_id is not None else None).fetchone()
    assert row is not None
    return int(row[0])


def _rls_bloqueia(conn: psycopg.Connection, comando: sql.Composable, params: object) -> bool:
    """Roda `comando` num savepoint desfeito; True só se a política de RLS o recusou.

    Qualquer outro desfecho (sucesso ou erro posterior à RLS, como chave duplicada) é False.
    """
    try:
        with conn.transaction():
            conn.execute(comando, params)
            raise psycopg.Rollback()
    except errors.InsufficientPrivilege as exc:
        return "row-level security" in str(exc)
    except psycopg.Error:
        return False
    return False


def _linhas_afetadas(conn: psycopg.Connection, comando: sql.Composable, params: object) -> int:
    """Roda `comando` num savepoint desfeito e devolve o `rowcount` (-1 se der erro)."""
    try:
        with conn.transaction():
            n = conn.execute(comando, params).rowcount
            raise psycopg.Rollback()
    except psycopg.Error:
        return -1
    return n


def test_toda_tabela_com_user_id_tem_fixture(
    conn: psycopg.Connection, dois_usuarios: DoisUsuarios
) -> None:
    nomes = _tabelas(conn, dois_usuarios)
    for t in nomes:
        assert _conta(conn, t, dois_usuarios.a) == 1, t
        assert _conta(conn, t, dois_usuarios.b) == 1, t


def test_nao_ve_linhas_de_outro_usuario(
    conn: psycopg.Connection, dois_usuarios: DoisUsuarios, as_app: AsApp
) -> None:
    nomes = _tabelas(conn, dois_usuarios)
    as_app(dois_usuarios.a)
    for t in nomes:
        assert _conta(conn, t, dois_usuarios.b) == 0, f"{t}: A vê linhas de B"
        assert _conta(conn, t, dois_usuarios.a) == 1, f"{t}: A não vê a própria linha"


def test_nao_escreve_linhas_de_outro_usuario(
    conn: psycopg.Connection, dois_usuarios: DoisUsuarios, as_app: AsApp
) -> None:
    a, b = dois_usuarios.a, dois_usuarios.b
    nomes = _tabelas(conn, dois_usuarios)
    copias = {}
    for t in nomes:
        row = conn.execute(
            sql.SQL("select to_jsonb(x) from {} x where user_id = %s").format(sql.Identifier(t)),
            [b],
        ).fetchone()
        assert row is not None, t
        copias[t] = psycopg.types.json.Jsonb(row[0])
    as_app(a)
    for t in nomes:
        tab = sql.Identifier(t)
        upd = conn.execute(
            sql.SQL("update {} set user_id = user_id where user_id = %s").format(tab), [b]
        )
        assert upd.rowcount == 0, f"{t}: A alterou linha de B"
        dele = conn.execute(sql.SQL("delete from {} where user_id = %s").format(tab), [b])
        assert dele.rowcount == 0, f"{t}: A apagou linha de B"
        ins = sql.SQL("insert into {} select * from jsonb_populate_record(null::{}, %s)").format(
            tab, tab
        )
        assert _rls_bloqueia(conn, ins, [copias[t]]), f"{t}: A inseriu linha com user_id de B"
        mover = sql.SQL("update {} set user_id = %s where user_id = %s").format(tab)
        assert _rls_bloqueia(conn, mover, [b, a]), f"{t}: A passou a própria linha para B"
        # Sem WHERE nem leitura de coluna, só valem as políticas de UPDATE/DELETE (não a de SELECT).
        tudo = sql.SQL("update {} set user_id = %s").format(tab)
        assert _linhas_afetadas(conn, tudo, [a]) == 1, f"{t}: UPDATE sem filtro alcança B"
        assert _rls_bloqueia(conn, tudo, [b]), f"{t}: UPDATE sem filtro passou linha de A para B"
        apaga = sql.SQL("delete from {}").format(tab)
        assert _linhas_afetadas(conn, apaga, None) == 1, f"{t}: DELETE sem filtro alcança B"
    conn.execute("reset role")
    for t in nomes:
        assert _conta(conn, t, b) == 1, f"{t}: linha de B mudou"


def test_sem_user_id_nao_ve_nada(
    conn: psycopg.Connection, dois_usuarios: DoisUsuarios, as_app: AsApp
) -> None:
    nomes = _tabelas(conn, dois_usuarios)
    as_app(None)
    for t in nomes:
        assert _conta(conn, t) == 0, f"{t}: sem app.user_id vê linhas"


def test_rls_forcada_em_toda_tabela(
    conn: psycopg.Connection, dois_usuarios: DoisUsuarios, as_app: AsApp
) -> None:
    nomes = _tabelas(conn, dois_usuarios)
    as_app(None)
    for t in nomes:
        row = conn.execute(
            "select relrowsecurity, relforcerowsecurity from pg_class where oid = %s::regclass",
            [f"public.{t}"],
        ).fetchone()
        assert row == (True, True), f"{t}: RLS {row}"
