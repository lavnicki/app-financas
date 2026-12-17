"""Acesso administrativo a `users` (A-T30): só `finapp.users` e `finapp.cli` usam este módulo.

Conexão própria, fora do pool do app, como `finapp_migrator` (exceção administrativa do
design, "Papéis do Postgres"): a 0006 dá INSERT e a 0001 (`p_login_lookup`) dá SELECT em
`users` a esse papel; o RLS continua forçado e `app.user_id` fica vazio.
"""

from __future__ import annotations

from collections.abc import Iterator
from contextlib import contextmanager
from typing import Any, Literal

import psycopg
from psycopg import Connection
from psycopg.rows import class_row

from finapp.db.repos.users import User

Role = Literal["owner", "member"]


@contextmanager
def admin_session(db_url: str) -> Iterator[Connection[Any]]:
    """Transação como `finapp_migrator` (falha se a URL não pode assumi-lo, ex.: `finapp_app`)."""
    with psycopg.connect(db_url, prepare_threshold=None) as conn, conn.transaction():
        conn.execute("set local role finapp_migrator")
        conn.execute("select set_config('app.user_id', '', true)")
        yield conn


def invite_user(conn: Connection[Any], email: str, display_name: str | None, role: Role) -> User:
    """Cria o usuário; se o e-mail já existe (qualquer caixa), devolve o existente sem alterar."""
    with conn.cursor(row_factory=class_row(User)) as cur:
        novo = cur.execute(
            "insert into users (email, display_name, role) values (%s, %s, %s)"
            " on conflict (email) do nothing"
            " returning id, email::text as email, display_name, role, consent_at, created_at",
            (email, display_name, role),
        ).fetchone()
        if novo is not None:
            return novo
        # Sem depender do operador do citext (no Supabase ele fica no schema `extensions`).
        existente = cur.execute(
            "select id, email::text as email, display_name, role, consent_at, created_at"
            " from users where lower(email::text) = lower(%s)",
            (email,),
        ).fetchone()
    if existente is None:  # o RLS esconde a linha: o papel não é o migrator
        raise PermissionError("o papel atual não enxerga a tabela users")
    return existente


def list_users(conn: Connection[Any]) -> list[User]:
    """Todos os usuários, do mais antigo ao mais novo (o RLS decide o que o papel vê)."""
    with conn.cursor(row_factory=class_row(User)) as cur:
        return cur.execute(
            "select id, email::text as email, display_name, role, consent_at, created_at"
            " from users order by created_at, id"
        ).fetchall()
