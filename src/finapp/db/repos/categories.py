"""Categorias e mapa de categorias do provedor (R6, R7). Nomes únicos por usuário, sem caixa."""

from __future__ import annotations

from collections.abc import Iterable, Mapping
from datetime import datetime
from typing import Any
from uuid import UUID

from psycopg import Connection
from psycopg.rows import class_row
from pydantic import BaseModel


class Category(BaseModel):
    id: UUID
    user_id: UUID
    name: str
    is_default: bool
    default_key: str | None
    archived_at: datetime | None


def ensure_categories(
    conn: Connection[Any], names: Iterable[str], is_default: bool
) -> dict[str, UUID]:
    """Cria as que faltam (idempotente) e devolve nome pedido → id."""
    nomes = list(names)
    with conn.cursor() as cur:
        cur.executemany(
            "insert into categories (user_id, name, is_default)"
            " values (nullif(current_setting('app.user_id', true), '')::uuid, %s, %s)"
            " on conflict (user_id, lower(name)) do nothing",
            [(n, is_default) for n in nomes],
        )
    rows = conn.execute(
        "select lower(name), id from categories where lower(name) = any(%s)",
        ([n.lower() for n in nomes],),
    ).fetchall()
    por_nome = dict(rows)
    return {n: por_nome[n.lower()] for n in nomes}


def ensure_defaults(conn: Connection[Any], defaults: Mapping[str, str]) -> bool:
    """Cria as categorias padrão (chave estável → nome) só se o usuário ainda não tiver
    nenhuma (`True` se criou). Uma padrão renomeada ou arquivada não volta (A-T13, A-T15)."""
    ja_tem = conn.execute("select exists (select from categories where is_default)").fetchone()
    if ja_tem is None or ja_tem[0]:
        return False
    with conn.cursor() as cur:
        cur.executemany(
            "insert into categories (user_id, name, is_default, default_key)"
            " values (nullif(current_setting('app.user_id', true), '')::uuid, %s, true, %s)"
            " on conflict do nothing",
            [(nome, chave) for chave, nome in defaults.items()],
        )
    return True


def default_ids(conn: Connection[Any]) -> dict[str, UUID]:
    """Chave da padrão → id, mesmo depois de renomeada."""
    rows = conn.execute(
        "select default_key, id from categories where default_key is not null"
    ).fetchall()
    return dict(rows)


def list_categories(conn: Connection[Any], include_archived: bool = False) -> list[Category]:
    with conn.cursor(row_factory=class_row(Category)) as cur:
        return cur.execute(
            "select * from categories where %s or archived_at is null order by lower(name)",
            (include_archived,),
        ).fetchall()


def create_category(conn: Connection[Any], name: str) -> Category:
    with conn.cursor(row_factory=class_row(Category)) as cur:
        row = cur.execute(
            "insert into categories (user_id, name)"
            " values (nullif(current_setting('app.user_id', true), '')::uuid, %s) returning *",
            (name,),
        ).fetchone()
    assert row is not None
    return row


def rename_category(conn: Connection[Any], id: UUID, name: str) -> bool:
    return conn.execute("update categories set name = %s where id = %s", (name, id)).rowcount == 1


def archive_category(conn: Connection[Any], id: UUID) -> bool:
    cur = conn.execute(
        "update categories set archived_at = coalesce(archived_at, now()) where id = %s", (id,)
    )
    return cur.rowcount == 1


def merge_categories(conn: Connection[Any], origem: UUID, destino: UUID) -> None:
    """Move transações, regras e o mapa do usuário de `origem` para `destino`, em todo o
    histórico, e arquiva `origem`. Tudo ou nada (savepoint). O mapa global não muda."""
    with conn.transaction():
        nomes = dict(
            conn.execute(
                "select id, name from categories where id = any(%s)", ([origem, destino],)
            ).fetchall()
        )
        if origem == destino or set(nomes) != {origem, destino}:
            raise LookupError("categoria de origem ou destino inválida")
        conn.execute(
            "update transactions set category_id = %s where category_id = %s", (destino, origem)
        )
        conn.execute(
            "update category_rules set category_id = %s where category_id = %s",
            (destino, origem),
        )
        conn.execute(
            "update provider_category_map set category_name = %s"
            " where user_id = nullif(current_setting('app.user_id', true), '')::uuid"
            " and lower(category_name) = lower(%s)",
            (nomes[destino], nomes[origem]),
        )
        archive_category(conn, origem)


def upsert_provider_map(conn: Connection[Any], provider_category: str, category_name: str) -> None:
    conn.execute(
        "insert into provider_category_map (user_id, provider_category, category_name)"
        " values (nullif(current_setting('app.user_id', true), '')::uuid, %s, %s)"
        " on conflict (user_id, provider_category)"
        " do update set category_name = excluded.category_name",
        (provider_category, category_name),
    )


def provider_map(conn: Connection[Any]) -> dict[str, str]:
    """Categoria do provedor → nome da categoria; a linha do usuário vence a global."""
    rows = conn.execute(
        "select provider_category, category_name from provider_category_map"
        " order by user_id nulls first"
    ).fetchall()
    return dict(rows)
