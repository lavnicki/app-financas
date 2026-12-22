"""Backup semanal (RK3): `pg_dump --format=custom` e envio para `gs://<bucket>/AAAA-MM-DD.dump`.

O job conecta como `finapp_backup` (BYPASSRLS, só SELECT; `FINAPP_DB_URL` = secret `db-url-backup`).
O dono das tabelas (`finapp_migrator`) não serve: com RLS forçado ele também passa pelas policies e
exportaria 0 linhas. Nada aqui é logado além do nome do objeto e do tamanho (AGENTS.md, regra 4).
"""

from __future__ import annotations

import json
import subprocess
import tempfile
import urllib.error
import urllib.parse
import urllib.request
from collections.abc import Callable, Mapping
from datetime import date
from pathlib import Path

BACKUP_BUCKET_ENV = "FINAPP_BACKUP_BUCKET"
PG_DUMP = "pg_dump"
# Endpoint do servidor de metadados do Cloud Run, não um segredo.
TOKEN_URL = (
    "http://metadata.google.internal/computeMetadata/v1/instance/service-accounts/default/token"  # noqa: S105
)
UPLOAD_URL = "https://storage.googleapis.com/upload/storage/v1/b/{bucket}/o"
TIMEOUT_S = 600


class BackupError(Exception):
    """Falha do backup. A mensagem nunca traz URL, senha nem saída do `pg_dump`."""


def object_name(hoje: date) -> str:
    return f"{hoje:%Y-%m-%d}.dump"


def pg_env(db_url: str) -> dict[str, str]:
    """Variáveis do libpq equivalentes à URL `postgresql://u:p@host:port/db?sslmode=...`."""
    try:
        u = urllib.parse.urlsplit(db_url)
        porta = u.port
    except ValueError as exc:
        raise BackupError("URL do banco inválida") from exc
    if u.scheme not in ("postgresql", "postgres"):
        raise BackupError("URL do banco inválida")
    unquote = urllib.parse.unquote
    env = {
        "PGHOST": u.hostname or "",
        "PGPORT": str(porta) if porta else "",
        "PGUSER": unquote(u.username or ""),
        "PGPASSWORD": unquote(u.password or ""),
        "PGDATABASE": unquote(u.path.lstrip("/")),
        "PGSSLMODE": urllib.parse.parse_qs(u.query).get("sslmode", [""])[0],
    }
    return {k: v for k, v in env.items() if v}


def dump(db_url: str, destino: Path, base_env: Mapping[str, str]) -> None:
    """Gera o dump em `destino`. Só o schema `public` (o Supabase tem schemas próprios)."""
    cmd = [
        PG_DUMP,
        "--format=custom",
        "--schema=public",
        "--no-owner",
        "--no-privileges",
        "--file",
        str(destino),
    ]
    env = {**base_env, **pg_env(db_url)}
    try:
        res = subprocess.run(  # noqa: S603 (comando fixo, sem shell)
            cmd, env=env, capture_output=True, timeout=TIMEOUT_S, check=False
        )
    except (OSError, subprocess.TimeoutExpired) as exc:
        raise BackupError(f"pg_dump não rodou ({type(exc).__name__})") from exc
    if res.returncode != 0:
        raise BackupError(f"pg_dump falhou (código {res.returncode})")


def _metadata_token() -> str:
    req = urllib.request.Request(TOKEN_URL, headers={"Metadata-Flavor": "Google"})
    try:
        with urllib.request.urlopen(req, timeout=10) as resp:  # noqa: S310
            return str(json.load(resp)["access_token"])
    except (urllib.error.URLError, OSError, KeyError, ValueError, TypeError) as exc:
        raise BackupError(f"token da SA indisponível ({type(exc).__name__})") from exc


def upload(bucket: str, nome: str, arquivo: Path, token: str) -> None:
    """Envia o arquivo ao bucket (upload simples, em streaming, com o token da SA do job)."""
    query = urllib.parse.urlencode({"uploadType": "media", "name": nome})
    url = f"{UPLOAD_URL.format(bucket=urllib.parse.quote(bucket, safe=''))}?{query}"
    with arquivo.open("rb") as fh:
        req = urllib.request.Request(  # noqa: S310
            url,
            data=fh,
            method="POST",
            headers={
                "Authorization": f"Bearer {token}",
                "Content-Type": "application/octet-stream",
                "Content-Length": str(arquivo.stat().st_size),
            },
        )
        try:
            urllib.request.urlopen(req, timeout=TIMEOUT_S).close()  # noqa: S310
        except urllib.error.HTTPError as exc:
            raise BackupError(f"envio ao bucket falhou (HTTP {exc.code})") from exc
        except (urllib.error.URLError, OSError) as exc:
            raise BackupError(f"envio ao bucket falhou ({type(exc).__name__})") from exc


def run(
    db_url: str,
    bucket: str,
    hoje: date,
    base_env: Mapping[str, str],
    *,
    send: Callable[[str, str, Path], None] | None = None,
) -> tuple[str, int]:
    """Dump + envio. Devolve (nome do objeto, bytes). `send(bucket, nome, arquivo)` é injetável."""
    nome = object_name(hoje)
    with tempfile.TemporaryDirectory() as tmp:
        arquivo = Path(tmp) / nome
        dump(db_url, arquivo, base_env)
        tamanho = arquivo.stat().st_size
        if tamanho == 0:
            raise BackupError("dump vazio")
        if send is not None:
            send(bucket, nome, arquivo)
        else:
            upload(bucket, nome, arquivo, _metadata_token())
    return nome, tamanho
