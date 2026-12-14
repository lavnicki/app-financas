"""Aplica `db/migrations/NNNN_*.sql` em ordem, uma transação cada (ADR-12). Valores fora de log."""

from __future__ import annotations

import re
from collections.abc import Mapping
from pathlib import Path

import psycopg

MIGRATIONS_DIR = Path(__file__).parent / "migrations"

_FILE_RE = re.compile(r"^(\d{4})_[a-z0-9_]+\.sql$")
# `:'nome'`, mas não `::'...'` (cast) nem `':'` dentro de literal.
_PARAM_RE = re.compile(r"(?<![:'\w]):'([a-z_][a-z0-9_]*)'")
# Chave do advisory lock: duas execuções de `finapp migrate` não aplicam ao mesmo tempo.
_LOCK_KEY = 4_243_001


class MissingParameterError(LookupError):
    """Uma migração pendente usa um parâmetro que não foi informado."""

    def __init__(self, name: str) -> None:
        super().__init__(f"parâmetro de migração não informado: {name}")


def list_migrations(migrations_dir: Path) -> list[Path]:
    """Arquivos `NNNN_*.sql` em ordem de versão. Versão repetida é erro."""
    found: dict[str, Path] = {}
    if not migrations_dir.is_dir():  # o pacote ainda sem nenhuma migração
        return []
    for path in migrations_dir.iterdir():
        if (match := _FILE_RE.match(path.name)) is None:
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
    # Sem prepared statements: o pooler em modo transaction pode trocar a sessão entre transações.
    conn.prepare_threshold = None
    # Só lock de transação: o pooler do Supabase (modo transaction) não garante a mesma conexão
    # entre transações, e um lock de sessão poderia ficar preso.
    with conn.transaction():
        conn.execute("select pg_advisory_xact_lock(%s)", [_LOCK_KEY])
        conn.execute(
            "create table if not exists schema_migrations ("
            " version text primary key,"
            " applied_at timestamptz not null default now())"
        )
    done: list[str] = []
    for path in list_migrations(migrations_dir):
        version = path.name[:4]
        with conn.transaction():
            conn.execute("select pg_advisory_xact_lock(%s)", [_LOCK_KEY])
            ja = conn.execute("select 1 from schema_migrations where version = %s", [version])
            if ja.fetchone() is not None:
                continue
            body = render(path.read_text(encoding="utf-8"), values)
            # Registra antes do corpo: a migração pode trocar de papel (`set local role`).
            conn.execute("insert into schema_migrations (version) values (%s)", [version])
            conn.execute(body.encode("utf-8"))
        done.append(version)
    return done


def run(db_url: str, params: Mapping[str, str | None]) -> list[str]:
    """Abre a conexão e aplica as migrações do pacote."""
    with psycopg.connect(db_url, autocommit=True) as conn:
        return apply(conn, MIGRATIONS_DIR, params)
