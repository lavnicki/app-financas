"""Categorias e mapa de categorias do provedor (R6, R7). Nomes únicos por usuário, sem caixa."""

from __future__ import annotations

from collections.abc import Mapping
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
    merged_into: UUID | None
    archived_at: datetime | None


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


FALLBACK_KEY = "outros"


def default_ids(conn: Connection[Any]) -> dict[str, UUID]:
    """Chave da padrão → id da categoria ativa: segue `merged_into` até o fim da junção.

    Chave cuja categoria foi arquivada sem junção aponta para a do fallback (`outros`).
    """
    rows = conn.execute(
        "with recursive c(key, id, merged_into, archived, n) as ("
        " select default_key, id, merged_into, archived_at is not null, 0"
        " from categories where default_key is not null"
        " union all select c.key, k.id, k.merged_into, k.archived_at is not null, c.n + 1"
        " from c join categories k on k.id = c.merged_into where c.n < 50)"
        " select key, id, archived from c where merged_into is null"
    ).fetchall()
    ids = {key: id for key, id, arquivada in rows if not arquivada}
    for key, _, arquivada in rows:
        if arquivada and FALLBACK_KEY in ids:
            ids[key] = ids[FALLBACK_KEY]
    return ids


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
    """A categoria do fallback não pode ser arquivada: o usuário a junta em outra ativa."""
    conn.execute("select 1 from categories where id = %s for update", (id,))
    if default_ids(conn).get(FALLBACK_KEY) == id:
        raise ValueError("a categoria do fallback não pode ser arquivada; junte-a em outra")
    cur = conn.execute(
        "update categories set archived_at = coalesce(archived_at, now()) where id = %s", (id,)
    )
    return cur.rowcount == 1


def merge_categories(conn: Connection[Any], origem: UUID, destino: UUID) -> None:
    """Move transações, regras e o mapa do usuário de `origem` para `destino`, em todo o
    histórico, grava `merged_into` e arquiva `origem`. Tudo ou nada (savepoint). O mapa global
    não muda."""
    with conn.transaction():
        ativas = {
            r[0]
            for r in conn.execute(
                # Trava as duas linhas (em ordem de id): duas junções inversas concorrentes
                # não criam ciclo; a segunda revalida e vê a origem já arquivada.
                "select id from categories where id = any(%s) and archived_at is null"
                " order by id for update",
                ([origem, destino],),
            ).fetchall()
        }
        # Destino arquivado (inclusive já juntado) criaria ciclo em `merged_into`.
        if origem == destino or ativas != {origem, destino}:
            raise LookupError("categoria de origem ou destino inválida")
        conn.execute(
            "update transactions set category_id = %s where category_id = %s", (destino, origem)
        )
        conn.execute(  # a escolha direta guardada (0005, A-T3g) também segue a junção
            "update transactions set user_category_id = %s where user_category_id = %s",
            (destino, origem),
        )
        conn.execute(
            "update category_rules set category_id = %s where category_id = %s",
            (destino, origem),
        )
        conn.execute(
            "update provider_category_map set category_id = %s where category_id = %s",
            (destino, origem),
        )
        conn.execute(
            "update categories set merged_into = %s, archived_at = coalesce(archived_at, now())"
            " where id = %s",
            (destino, origem),
        )


def upsert_provider_map(conn: Connection[Any], provider_category: str, category_id: UUID) -> None:
    """Linha do usuário, pelo id: renomear a categoria não quebra o vínculo."""
    conn.execute(
        "insert into provider_category_map (user_id, provider_category, category_id)"
        " values (nullif(current_setting('app.user_id', true), '')::uuid, %s, %s)"
        " on conflict (user_id, provider_category)"
        " do update set category_id = excluded.category_id, category_name = null",
        (provider_category, category_id),
    )


def user_provider_map(conn: Connection[Any]) -> dict[str, UUID]:
    """Só as linhas do usuário que apontam para categoria ativa (a arquivada não recebe compra
    nova). O mapa global da E1 vem do YAML, por chave (A-T12/A-T13)."""
    rows = conn.execute(
        "select m.provider_category, m.category_id from provider_category_map m"
        " join categories c on c.id = m.category_id"
        " where m.user_id is not null and c.archived_at is null"
    ).fetchall()
    return dict(rows)
