"""`finapp dev` sem banco (A-T29): a recusa de URL remota vem antes de qualquer conexão."""

from __future__ import annotations

import os
from pathlib import Path

import pytest

from finapp.cli import _local_url, main


@pytest.mark.parametrize(
    "url",
    [
        "postgresql://u:p@db.example.com:5432/finapp",
        "postgresql://u:p@localhost.example.com/finapp",
        "postgresql://u:p@localhost,db.example.com/finapp",
        "postgresql://u:p@localhost/finapp?host=db.example.com",
        "postgresql://u:p@localhost/finapp?hostaddr=10.0.0.1",
        "postgresql:///finapp?host=/tmp",
        "host=db.example.com dbname=finapp",
    ],
)
def test_url_remota_nao_e_local(url: str) -> None:
    assert not _local_url(url)


@pytest.mark.parametrize(
    "url", ["postgresql://u:p@localhost:5433/finapp", "postgresql://u:p@127.0.0.1/finapp"]
)
def test_url_local(url: str) -> None:
    assert _local_url(url)


def test_dev_recusa_url_remota_antes_de_tocar_no_banco(
    monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    monkeypatch.setenv("FINAPP_ENV", "prod")
    monkeypatch.setenv("FINAPP_DB_URL", "postgresql://u:segredo@db.example.com:5432/finapp")

    def nao_deve_chamar(*_: object, **__: object) -> None:
        raise AssertionError("tocou no banco")

    monkeypatch.setattr("finapp.cli._dev_setup", nao_deve_chamar)
    monkeypatch.setattr("finapp.cli.migrate.run", nao_deve_chamar)
    monkeypatch.setattr("finapp.cli.init_pool", nao_deve_chamar)
    assert main(["dev"]) == 1
    saida = capsys.readouterr()
    assert "localhost" in saida.err
    assert "segredo" not in saida.err + saida.out
    assert os.environ["FINAPP_ENV"] == "dev"  # o `dev` define o ambiente para as suas fases


def test_dev_sem_fixtures_sai_com_1(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    monkeypatch.setenv("FINAPP_DB_URL", "postgresql://u:p@localhost:5433/finapp")
    monkeypatch.setenv("FINAPP_FIXTURES_DIR", str(tmp_path / "nao_existe"))

    def nao_deve_chamar(*_: object, **__: object) -> None:
        raise AssertionError("tocou no banco")

    monkeypatch.setattr("finapp.cli._dev_setup", nao_deve_chamar)
    assert main(["dev"]) == 1
    assert "fixtures não encontradas" in capsys.readouterr().err


def test_dev_sem_url_e_configuracao_invalida(
    monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    monkeypatch.setenv("FINAPP_ENV", "prod")
    monkeypatch.delenv("FINAPP_DB_URL", raising=False)
    monkeypatch.setenv("FINAPP_SECRETS_DIR", "")
    assert main(["dev"]) == 1
    assert "db_url" in capsys.readouterr().err


@pytest.mark.parametrize("variavel", ["PGHOSTADDR", "PGSERVICE"])
def test_ambiente_do_libpq_desvia_a_conexao(monkeypatch: pytest.MonkeyPatch, variavel: str) -> None:
    monkeypatch.setenv(variavel, "10.0.0.1")
    assert not _local_url("postgresql://u:p@localhost/finapp")
