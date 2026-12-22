"""Backup (RK3): comando do pg_dump, variáveis do libpq, nome do objeto e erros sem segredo."""

from __future__ import annotations

import subprocess
import urllib.error
from datetime import date
from pathlib import Path

import pytest

from finapp import backup
from finapp.cli import main

URL = "postgresql://finapp_backup:s%3Anha-fict@exemplo.test:6543/finapp?sslmode=require"


def test_nome_do_objeto_e_a_data() -> None:
    assert backup.object_name(date(2026, 1, 4)) == "2026-01-04.dump"


def test_pg_env_separa_a_senha_da_linha_de_comando() -> None:
    assert backup.pg_env(URL) == {
        "PGHOST": "exemplo.test",
        "PGPORT": "6543",
        "PGUSER": "finapp_backup",
        "PGPASSWORD": "s:nha-fict",
        "PGDATABASE": "finapp",
        "PGSSLMODE": "require",
    }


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
    assert "s:nha-fict" not in linha
    assert "finapp_backup" not in linha
    assert env["PGPASSWORD"] == "s:nha-fict"
    assert env["PATH"] == "/bin"


def test_falha_do_pg_dump_nao_vaza_a_saida(monkeypatch: pytest.MonkeyPatch) -> None:
    def falso(cmd: list[str], **kw: object) -> subprocess.CompletedProcess[bytes]:
        return subprocess.CompletedProcess(cmd, 1, b"", b"senha s:nha-fict invalida")

    monkeypatch.setattr(subprocess, "run", falso)
    with pytest.raises(backup.BackupError) as exc:
        backup.dump(URL, Path("x.dump"), {})
    assert str(exc.value) == "pg_dump falhou (código 1)"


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


class _Resp:
    def __init__(self, corpo: bytes) -> None:
        self._corpo = corpo

    def __enter__(self) -> _Resp:
        return self

    def __exit__(self, *_a: object) -> None:
        return None

    def read(self, *_a: object) -> bytes:
        return self._corpo


@pytest.mark.parametrize(
    ("efeito", "tipo"),
    [
        (OSError("segredo-x"), "OSError"),
        (urllib.error.URLError("segredo-x"), "URLError"),
        (ValueError("segredo-x"), "ValueError"),
        (b"{}", "KeyError"),
        (b"nao-json", "JSONDecodeError"),
    ],
)
def test_falha_do_metadata_server_vira_backup_error(
    monkeypatch: pytest.MonkeyPatch, efeito: object, tipo: str
) -> None:
    def falha(*_a: object, **_k: object) -> _Resp:
        if isinstance(efeito, bytes):
            return _Resp(efeito)
        assert isinstance(efeito, Exception)
        raise efeito

    monkeypatch.setattr("urllib.request.urlopen", falha)
    with pytest.raises(backup.BackupError) as info:
        backup._metadata_token()
    assert str(info.value) == f"token da SA indisponível ({tipo})"
    assert "segredo-x" not in str(info.value)
