"""Aplica as migrações `db/migrations/NNNN_*.sql` em ordem, uma transação cada (ADR-12).

Parâmetros no estilo do psql (`:'nome'`) viram literais escapados; valores nunca vão para logs.
"""

from __future__ import annotations

import re
from collections.abc import Mapping
from pathlib import Path

import psycopg
from psycopg import sql

MIGRATIONS_DIR = Path(__file__).parent / "migrations"

_FILE_RE = re.compile(r"^(\d{4})_[a-z0-9_]+\.sql$")
# `:'nome'`, mas não `::'...'` (cast) nem `':'` dentro de literal.
_PARAM_RE = re.compile(r"(?<![:'\w]):'([a-z_][a-z0-9_]*)'")
# Chave fixa do advisory lock: impede duas execuções de `finapp migrate` ao mesmo tempo.
_LOCK_KEY = 4_243_001


class MissingParameterError(LookupError):
    """Uma migração pendente usa um parâmetro que não foi informado."""

    def __init__(self, name: str) -> None:
        super().__init__(f"parâmetro de migração não informado: {name}")
        self.name = name


def list_migrations(migrations_dir: Path) -> list[Path]:
    """Arquivos `NNNN_*.sql` em ordem de versão. Versão repetida é erro."""
    found: dict[str, Path] = {}
    for path in migrations_dir.iterdir():
        match = _FILE_RE.match(path.name)
        if match is None:
            continue
        version = match.group(1)
        if version in found:
            raise ValueError(f"versão de migração repetida: {version}")
        found[version] = path
    return [found[v] for v in sorted(found)]


def render(text: str, params: Mapping[str, str | None]) -> str:
    """Troca `:'nome'` pelo literal escapado do valor (`None` vira `NULL`)."""

    def _sub(match: re.Match[str]) -> str:
        name = match.group(1)
        if name not in params:
            raise MissingParameterError(name)
        value = params[name]
        if value is None:
            return "NULL"
        return "'" + value.replace("'", "''") + "'"

    return _PARAM_RE.sub(_sub, text)


def apply(
    conn: psycopg.Connection,
    migrations_dir: Path,
    params: Mapping[str, str | None] | None = None,
) -> list[str]:
    """Aplica as pendentes e devolve as versões aplicadas. Exige conexão em autocommit."""
    if not conn.autocommit:
        raise ValueError("apply() exige conexão em autocommit")
    values: Mapping[str, str | None] = params or {}
    conn.execute(
        "create table if not exists schema_migrations ("
        " version text primary key,"
        " applied_at timestamptz not null default now())"
    )
    conn.execute("select pg_advisory_lock(%s)", [_LOCK_KEY])
    try:
        applied = {row[0] for row in conn.execute("select version from schema_migrations")}
        done: list[str] = []
        for path in list_migrations(migrations_dir):
            version = path.name[:4]
            if version in applied:
                continue
            body = render(path.read_text(encoding="utf-8"), values)
            with conn.transaction():
                conn.execute(body.encode("utf-8"))
                # A migração pode trocar de papel (`set local role`); o registro volta ao original.
                conn.execute("reset role")
                conn.execute(
                    sql.SQL("insert into schema_migrations (version) values ({})").format(
                        sql.Literal(version)
                    )
                )
            done.append(version)
        return done
    finally:
        conn.execute("select pg_advisory_unlock(%s)", [_LOCK_KEY])


def run(db_url: str, params: Mapping[str, str | None]) -> list[str]:
    """Abre a conexão e aplica as migrações do pacote."""
    with psycopg.connect(db_url, autocommit=True) as conn:
        return apply(conn, MIGRATIONS_DIR, params)
