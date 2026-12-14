"""Fronteiras do código (ADR-02; AGENTS.md, regras do produto), checadas com `ast`."""

from __future__ import annotations

import ast
from pathlib import Path

import pytest

SRC = Path(__file__).resolve().parents[1] / "src"

BANCO = ("psycopg", "psycopg_pool")
HTTP_PERMITIDO = {"finapp/providers/pluggy.py", "finapp/notify/resend.py"}
PROIBIDO_EM_RULES = ("finapp.db", "httpx", *BANCO)


def _importa(modulo: str, alvo: str) -> bool:
    return modulo == alvo or modulo.startswith(alvo + ".")


def _modulos_importados(rel: str, fonte: str) -> list[str]:
    """Nomes absolutos importados pelo arquivo `rel` (relativo a `src/`, com `/`)."""
    pacote = rel.removesuffix(".py").split("/")[:-1]
    nomes: list[str] = []
    for no in ast.walk(ast.parse(fonte)):
        if isinstance(no, ast.Import):
            nomes += [a.name for a in no.names]
        elif isinstance(no, ast.ImportFrom):
            base = pacote[: len(pacote) - no.level + 1] if no.level else []
            if no.module:
                base = [*base, *no.module.split(".")]
            raiz = ".".join(base)
            # `from finapp import db` também é importar `finapp.db`.
            nomes += [raiz, *(f"{raiz}.{a.name}" for a in no.names)]
    return nomes


def violacoes(rel: str, fonte: str) -> list[str]:
    erros = []
    for modulo in _modulos_importados(rel, fonte):
        if any(_importa(modulo, b) for b in BANCO) and not rel.startswith("finapp/db/"):
            erros.append(f"{rel}: importa {modulo} fora de finapp/db/")
        if _importa(modulo, "httpx") and rel not in HTTP_PERMITIDO:
            erros.append(f"{rel}: importa httpx fora de providers/pluggy.py e notify/resend.py")
        if rel.startswith("finapp/rules/") and any(_importa(modulo, p) for p in PROIBIDO_EM_RULES):
            erros.append(f"{rel}: rules/ é pura e não pode importar {modulo}")
    return erros


def test_codigo_respeita_as_fronteiras() -> None:
    arquivos = sorted(SRC.rglob("*.py"))
    assert arquivos, "nenhum arquivo em src/"
    erros = []
    for arquivo in arquivos:
        rel = arquivo.relative_to(SRC).as_posix()
        erros += violacoes(rel, arquivo.read_text(encoding="utf-8"))
    assert erros == []


@pytest.mark.parametrize(
    ("rel", "fonte"),
    [
        ("finapp/cli.py", "import psycopg"),
        ("finapp/web/deps.py", "from psycopg_pool import ConnectionPool"),
        ("finapp/web/deps.py", "import psycopg.rows"),
        ("finapp/sync/runner.py", "import httpx"),
        ("finapp/providers/fake.py", "from httpx import Client"),
        ("finapp/rules/categorize.py", "from finapp.db import user_session"),
        ("finapp/rules/categorize.py", "from finapp import db"),
        ("finapp/rules/categorize.py", "from ..db.repos import users"),
        ("finapp/rules/categorize.py", "import finapp.db.session"),
    ],
)
def test_detecta_violacao(rel: str, fonte: str) -> None:
    assert violacoes(rel, fonte)


@pytest.mark.parametrize(
    ("rel", "fonte"),
    [
        ("finapp/db/session.py", "import psycopg\nfrom psycopg_pool import ConnectionPool"),
        ("finapp/db/repos/users.py", "from psycopg.rows import class_row"),
        ("finapp/providers/pluggy.py", "import httpx"),
        ("finapp/notify/resend.py", "import httpx"),
        ("finapp/rules/categorize.py", "from finapp.rules import merchant\nfrom . import merchant"),
        ("finapp/cli.py", "from finapp.db import DatabaseError"),
        ("finapp/web/deps.py", "import psycopgx"),
    ],
)
def test_aceita_importacao_permitida(rel: str, fonte: str) -> None:
    assert violacoes(rel, fonte) == []
