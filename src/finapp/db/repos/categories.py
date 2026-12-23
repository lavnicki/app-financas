"""Categorias e mapa de categorias do provedor (R6, R7). Nomes únicos por usuário, sem caixa."""

from __future__ import annotations

from collections.abc import Mapping
from datetime import datetime
from typing import Any
from uuid import UUID

from psycopg import Connection, sql
from psycopg.errors import UniqueViolation
from psycopg.rows import class_row
from pydantic import BaseModel


class DuplicateName(UniqueViolation):
    """Já existe categoria do usuário com esse nome (sem caixa)."""


class FallbackArchiveError(ValueError):
    """A categoria do fallback não pode ser arquivada."""


class InvalidMergeError(LookupError):
    """Origem ou destino da junção inexistente, arquivado ou igual."""


class Category(BaseModel):
    id: UUID
    user_id: UUID
    name: str
    is_default: bool
    default_key: str | None
    merged_into: UUID | None
    archived_at: datetime | None


def lock_categorization(conn: Connection[Any]) -> None:
    """Trava do usuário até o commit ou rollback, reentrante. Toda função que muda o grafo de
    categorias a toma antes de qualquer leitura e de qualquer trava de linha (deadlock)."""
    conn.execute(
        "select pg_advisory_xact_lock(hashtextextended(current_setting('app.user_id'), 0))"
    )


def ensure_defaults(conn: Connection[Any], defaults: Mapping[str, str]) -> bool:
    """Cria as padrão (chave → nome) cuja chave o usuário não tem; não recria (A-T13, A-T33).
    `True` se criou ou adotou alguma.

    Uma categoria do usuário com o nome de uma padrão (sem caixa) é adotada como a padrão
    daquela chave e, se foi arquivada sem junção, volta a ficar ativa; a que já é outra padrão
    mantém a sua chave. Num savepoint: na 1ª criação, ou todas as chaves resolvem para uma
    categoria ativa, ou nada muda (`ValueError`). Para quem já tem as padrão, a chave nova sem
    nome livre fica de fora (o mapa dela cai no fallback), para não travar o acesso."""
    with conn.transaction():
        lock_categorization(conn)  # outra sessão do usuário espera e relê
        linhas = conn.execute("select default_key from categories where is_default").fetchall()
        tem = {chave for (chave,) in linhas}
        novas = [(nome, chave) for chave, nome in defaults.items() if chave not in tem]
        if not novas:
            return False
        with conn.cursor() as cur:
            cur.executemany(
                "insert into categories (user_id, name, is_default, default_key)"
                " values (nullif(current_setting('app.user_id', true), '')::uuid, %s, true, %s)"
                " on conflict (user_id, lower(name)) do update set is_default = true,"
                " default_key = excluded.default_key, archived_at = case"
                " when categories.merged_into is null then null else categories.archived_at end"
                " where categories.default_key is null",
                novas,
            )
            mudou = cur.rowcount > 0
        # Nomes iguais sem caixa (a 2ª chave fica sem linha) ou homônima sem destino ativo.
        if not tem and (faltam := sorted(set(defaults) - set(default_ids(conn)))):
            raise ValueError("chaves sem categoria ativa: " + ", ".join(faltam))
    return mudou


FALLBACK_KEY = "outros"


def default_ids(conn: Connection[Any]) -> dict[str, UUID]:
    """Chave → id ativo (segue `merged_into` até o fim); arquivada sem junção → a do fallback.
    Uma instrução só (um snapshot): o `union` para num ciclo, e a chave sem destino final vira
    `ValueError`."""
    rows = conn.execute(
        "with recursive c(key, id, merged_into, archived) as ("
        " select default_key, id, merged_into, archived_at is not null"
        " from categories where default_key is not null"
        " union select c.key, k.id, k.merged_into, k.archived_at is not null"
        " from c join categories k on k.id = c.merged_into)"
        " select k.default_key, f.id, f.archived from categories k"
        " left join c f on f.key = k.default_key and f.merged_into is null"
        " where k.default_key is not null"
    ).fetchall()
    if faltam := sorted(key for key, id, _ in rows if id is None):  # sem fim: ciclo
        raise ValueError("ciclo em merged_into: " + ", ".join(faltam))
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
        try:
            row = cur.execute(
                "insert into categories (user_id, name)"
                " values (nullif(current_setting('app.user_id', true), '')::uuid, %s) returning *",
                (name,),
            ).fetchone()
        except UniqueViolation as exc:
            raise DuplicateName("nome de categoria repetido") from exc
    assert row is not None
    return row


def rename_category(conn: Connection[Any], id: UUID, name: str) -> bool:
    try:
        cur = conn.execute("update categories set name = %s where id = %s", (name, id))
    except UniqueViolation as exc:
        raise DuplicateName("nome de categoria repetido") from exc
    return cur.rowcount == 1


def archive_category(conn: Connection[Any], id: UUID) -> bool:
    """A categoria do fallback não pode ser arquivada: o usuário a junta em outra ativa."""
    lock_categorization(conn)
    conn.execute("select 1 from categories where id = %s for update", (id,))
    if default_ids(conn).get(FALLBACK_KEY) == id:
        raise FallbackArchiveError(
            "a categoria do fallback não pode ser arquivada; junte-a em outra"
        )
    cur = conn.execute(
        "update categories set archived_at = coalesce(archived_at, now()) where id = %s", (id,)
    )
    return cur.rowcount == 1


def merge_categories(conn: Connection[Any], origem: UUID, destino: UUID) -> None:
    """Move transações, regras e mapa do usuário para `destino` e arquiva `origem` (savepoint)."""
    lock_categorization(conn)
    with conn.transaction():
        ativas = {
            r[0]
            for r in conn.execute(
                "select id from categories where id = any(%s) and archived_at is null"
                " order by id for update",
                ([origem, destino],),
            ).fetchall()
        }
        # Em ordem de id; destino arquivado (inclusive já juntado) criaria ciclo.
        if origem == destino or ativas != {origem, destino}:
            raise InvalidMergeError("categoria de origem ou destino inválida")
        for tabela, coluna in (
            ("transactions", "category_id"),
            ("transactions", "user_category_id"),  # 0005 (A-T3g): escolha guardada
            ("transactions", "inherited_over_category_id"),  # e a anterior à herança
            ("category_rules", "category_id"),
            ("provider_category_map", "category_id"),
        ):
            mover = sql.SQL("update {} set {} = %s where {} = %s")
            col = sql.Identifier(coluna)
            conn.execute(mover.format(sql.Identifier(tabela), col, col), (destino, origem))
        conn.execute(
            "update categories set merged_into = %s, archived_at = now() where id = %s",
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
    """Só as linhas do usuário com categoria ativa (o global vem do YAML, A-T13)."""
    rows = conn.execute(
        "select m.provider_category, m.category_id from provider_category_map m"
        " join categories c on c.id = m.category_id"
        " where m.user_id is not null and c.archived_at is null"
    ).fetchall()
    return dict(rows)
