"""Backup (RK3): comando do pg_dump, variáveis do libpq, nome do objeto e erros sem segredo."""

from __future__ import annotations

import subprocess
from datetime import date
from pathlib import Path

import pytest

from finapp import backup
from finapp.cli import main

URL = "postgresql://finapp_backup:s%40nha-fict@db.exemplo.test:6543/finapp?sslmode=require"


def test_nome_do_objeto_e_a_data() -> None:
    assert backup.object_name(date(2026, 1, 4)) == "2026-01-04.dump"


def test_pg_env_separa_a_senha_da_linha_de_comando() -> None:
    assert backup.pg_env(URL) == {
        "PGHOST": "db.exemplo.test",
        "PGPORT": "6543",
        "PGUSER": "finapp_backup",
        "PGPASSWORD": "s@nha-fict",
        "PGDATABASE": "finapp",
        "PGSSLMODE": "require",
    }


@pytest.mark.parametrize("url", ["mysql://u:p@h/db", "postgresql://u:p@h:porta/db", ""])
def test_url_invalida_nao_ecoa_o_valor(url: str) -> None:
    with pytest.raises(backup.BackupError) as exc:
        backup.pg_env(url)
    assert "porta" not in str(exc.value)


def test_dump_usa_formato_custom_e_senha_so_no_ambiente(monkeypatch: pytest.MonkeyPatch) -> None:
    chamadas: list[tuple[list[str], dict[str, str]]] = []

    def falso(cmd: list[str], **kw: object) -> subprocess.CompletedProcess[bytes]:
        chamadas.append((cmd, kw["env"]))  # type: ignore[arg-type]
        return subprocess.CompletedProcess(cmd, 0, b"", b"")

    monkeypatch.setattr(subprocess, "run", falso)
    backup.dump(URL, Path("x.dump"), {"PATH": "/bin"})
    cmd, env = chamadas[0]
    assert cmd[0] == "pg_dump"
    assert "--format=custom" in cmd
    linha = " ".join(cmd)
    assert "s@nha-fict" not in linha
    assert "finapp_backup" not in linha
    assert env["PGPASSWORD"] == "s@nha-fict"
    assert env["PATH"] == "/bin"


def test_falha_do_pg_dump_nao_vaza_a_saida(monkeypatch: pytest.MonkeyPatch) -> None:
    def falso(cmd: list[str], **kw: object) -> subprocess.CompletedProcess[bytes]:
        return subprocess.CompletedProcess(cmd, 1, b"", b"senha s@nha-fict invalida")

    monkeypatch.setattr(subprocess, "run", falso)
    with pytest.raises(backup.BackupError) as exc:
        backup.dump(URL, Path("x.dump"), {})
    assert str(exc.value) == "pg_dump falhou (código 1)"


def test_pg_dump_ausente_vira_backup_error(monkeypatch: pytest.MonkeyPatch) -> None:
    def falso(cmd: list[str], **kw: object) -> subprocess.CompletedProcess[bytes]:
        raise FileNotFoundError(cmd[0])

    monkeypatch.setattr(subprocess, "run", falso)
    with pytest.raises(backup.BackupError, match="FileNotFoundError"):
        backup.dump(URL, Path("x.dump"), {})


def _dump_falso(conteudo: bytes) -> object:
    def falso(cmd: list[str], **kw: object) -> subprocess.CompletedProcess[bytes]:
        Path(cmd[cmd.index("--file") + 1]).write_bytes(conteudo)
        return subprocess.CompletedProcess(cmd, 0, b"", b"")

    return falso


def test_run_envia_o_dump_com_o_nome_da_data(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(subprocess, "run", _dump_falso(b"PGDMP"))
    enviados: list[tuple[str, str, bytes]] = []

    def envia(bucket: str, nome: str, arquivo: Path) -> None:
        enviados.append((bucket, nome, arquivo.read_bytes()))

    res = backup.run(URL, "bkt", date(2026, 3, 1), {}, send=envia)
    assert res == ("2026-03-01.dump", 5)
    assert enviados == [("bkt", "2026-03-01.dump", b"PGDMP")]


def test_dump_vazio_nao_e_enviado(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(subprocess, "run", _dump_falso(b""))
    with pytest.raises(backup.BackupError, match="vazio"):
        backup.run(URL, "bkt", date(2026, 3, 1), {}, send=lambda *a: pytest.fail("enviou"))


def test_cli_exige_o_bucket(
    monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    monkeypatch.setenv("FINAPP_DB_URL", URL)
    monkeypatch.delenv(backup.BACKUP_BUCKET_ENV, raising=False)
    assert main(["backup"]) == 1
    assert backup.BACKUP_BUCKET_ENV in capsys.readouterr().err


def test_cli_imprime_so_nome_e_tamanho(
    monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    monkeypatch.setenv("FINAPP_DB_URL", URL)
    monkeypatch.setenv(backup.BACKUP_BUCKET_ENV, "bkt")
    monkeypatch.setattr(backup, "run", lambda *a, **k: ("2026-03-01.dump", 5))
    assert main(["backup"]) == 0
    out = capsys.readouterr().out
    assert out == "finapp backup: 2026-03-01.dump enviado (5 bytes)\n"


def test_cli_falha_sem_segredo(
    monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    monkeypatch.setenv("FINAPP_DB_URL", URL)
    monkeypatch.setenv(backup.BACKUP_BUCKET_ENV, "bkt")

    def falha(*a: object, **k: object) -> tuple[str, int]:
        raise backup.BackupError("pg_dump falhou (código 1)")

    monkeypatch.setattr(backup, "run", falha)
    assert main(["backup"]) == 1
    assert "s%40nha" not in capsys.readouterr().err
