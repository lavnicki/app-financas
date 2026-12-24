"""Smoke tests do esqueleto (A-T1): pacote importa, configuração lê FINAPP_* e a CLI existe."""

from __future__ import annotations

import json
import os
import uuid
from pathlib import Path

import pytest
from pydantic import ValidationError

from finapp import __version__
from finapp.cli import COMMANDS, main
from finapp.config import REPO_CONFIG_DIR, Settings, config_dir, get_settings


def _limpa_ambiente(monkeypatch: pytest.MonkeyPatch) -> None:
    for name in list(os.environ):
        if name.startswith("FINAPP_"):
            monkeypatch.delenv(name)


def test_pacote_tem_versao() -> None:
    assert __version__ == "0.1.0"


def test_db_url_e_obrigatoria(monkeypatch: pytest.MonkeyPatch) -> None:
    _limpa_ambiente(monkeypatch)
    with pytest.raises(ValidationError):
        Settings()


def test_settings_defaults_com_db_url(monkeypatch: pytest.MonkeyPatch) -> None:
    _limpa_ambiente(monkeypatch)
    monkeypatch.setenv("FINAPP_DB_URL", "postgresql://finapp:finapp@localhost:5433/finapp")
    settings = Settings()
    assert settings.env == "prod"  # fail-closed (#133): `dev` só se definido
    assert settings.pluggy_client_id is None
    assert settings.pluggy_client_secret is None
    assert settings.resend_api_key is None
    assert settings.iap_audience is None
    assert settings.secrets_dir is None


def test_settings_le_variaveis_fini_app(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("FINAPP_ENV", "test")
    monkeypatch.setenv("FINAPP_DB_URL", "postgresql://u:p@host:1/db")
    monkeypatch.setenv("FINAPP_IAP_AUDIENCE", "aud-x")
    settings = Settings()
    assert settings.env == "test"
    assert settings.db_url == "postgresql://u:p@host:1/db"
    assert settings.iap_audience == "aud-x"


def test_settings_rejeita_ambiente_desconhecido(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("FINAPP_ENV", "staging")
    with pytest.raises(ValidationError, match="env"):
        Settings()


def test_get_settings_le_arquivos_montados(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    _limpa_ambiente(monkeypatch)
    secrets = tmp_path / "secrets"
    secrets.mkdir()
    (secrets / "FINAPP_RESEND_API_KEY").write_text("re_fake_value", encoding="utf-8")
    (secrets / "FINAPP_DB_URL").write_text("postgresql://x:y@h:1/db", encoding="utf-8")
    monkeypatch.setenv("FINAPP_SECRETS_DIR", str(secrets))
    settings = get_settings()
    assert settings.secrets_dir == str(secrets)
    assert settings.resend_api_key == "re_fake_value"


def test_cli_subcomandos_registrados() -> None:
    assert set(COMMANDS) == {
        "migrate",
        "sync",
        "dev",
        "user",
        "report",
        "dump-shape",
        "serve",
        "backup",
    }


def test_serve_sobe_uvicorn_na_porta_8080(monkeypatch: pytest.MonkeyPatch) -> None:
    chamadas: list[tuple[object, dict[str, object]]] = []

    def falso_run(app: object, **kwargs: object) -> None:
        chamadas.append((app, kwargs))

    monkeypatch.setattr("uvicorn.run", falso_run)
    assert main(["serve"]) == 0
    assert chamadas == [("finapp.web.main:app", {"host": "0.0.0.0", "port": 8080})]


def test_user_list_chama_finapp_users(monkeypatch: pytest.MonkeyPatch) -> None:
    urls: list[str] = []
    monkeypatch.setenv("FINAPP_DB_URL", "postgresql://u:p@localhost:1/db")
    monkeypatch.setattr("finapp.users.list_all", lambda url: urls.append(url) or [])
    assert main(["user", "list"]) == 0
    assert urls == ["postgresql://u:p@localhost:1/db"]


def test_sync_roda_a_rodada_com_o_provider_fake(monkeypatch: pytest.MonkeyPatch) -> None:
    from finapp.providers.fake import FakeProvider
    from finapp.sync.runner import RunStats

    chamadas: list[tuple[object, ...]] = []
    monkeypatch.setenv("FINAPP_ENV", "test")
    monkeypatch.setenv("FINAPP_DB_URL", "postgresql://u:p@localhost:1/db")
    monkeypatch.setattr("finapp.cli.init_pool", lambda url: chamadas.append(("init", url)))
    monkeypatch.setattr("finapp.cli.close_pool", lambda: chamadas.append(("close",)))

    def falso_run(provider: object, today: object, *, connection_id: object) -> RunStats:
        chamadas.append(("run", type(provider), connection_id))
        return RunStats(connections_error=1)

    monkeypatch.setattr("finapp.sync.runner.run", falso_run)
    conexao = "00000000-0000-4000-8000-000000000001"
    assert main(["sync", "--provider", "fake", "--connection", conexao]) == 0
    assert chamadas == [
        ("init", "postgresql://u:p@localhost:1/db"),
        ("run", FakeProvider, uuid.UUID(conexao)),
        ("close",),
    ]


def test_sync_fake_sem_fixtures_sai_com_1(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    monkeypatch.setenv("FINAPP_ENV", "test")
    monkeypatch.setenv("FINAPP_DB_URL", "postgresql://u:p@localhost:1/db")
    monkeypatch.setenv("FINAPP_FIXTURES_DIR", str(tmp_path / "nao_existe"))
    assert main(["sync", "--provider", "fake"]) == 1
    assert "fixtures não encontradas" in capsys.readouterr().err


def test_sync_fake_le_o_fixtures_dir_na_hora(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    from finapp.cli import FIXTURES_ENV, _fake_fixtures

    monkeypatch.setenv(FIXTURES_ENV, str(tmp_path))
    assert _fake_fixtures() == tmp_path


@pytest.mark.parametrize("env", ["prod", None])
def test_sync_fake_recusa_prod(
    monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str], env: str | None
) -> None:
    if env is None:
        monkeypatch.delenv("FINAPP_ENV", raising=False)  # o padrão é prod (fail-closed)
    else:
        monkeypatch.setenv("FINAPP_ENV", env)
    monkeypatch.setenv("FINAPP_DB_URL", "postgresql://u:p@localhost:1/db")

    def nao_deve_chamar(*_: object, **__: object) -> None:
        raise AssertionError("abriu o pool")

    monkeypatch.setattr("finapp.cli.init_pool", nao_deve_chamar)
    assert main(["sync", "--provider", "fake"]) == 1
    assert "recusado em prod" in capsys.readouterr().err


def test_sync_com_erro_de_banco_sai_com_1_sem_vazar_a_url(
    monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    from finapp.db import DatabaseError

    monkeypatch.setenv("FINAPP_ENV", "test")
    monkeypatch.setenv("FINAPP_DB_URL", "postgresql://u:segredo@localhost:1/db")
    monkeypatch.setattr("finapp.cli.init_pool", lambda url: None)
    fechou: list[bool] = []
    monkeypatch.setattr("finapp.cli.close_pool", lambda: fechou.append(True))

    def falso_run(*_: object, **__: object) -> None:
        raise DatabaseError("postgresql://u:segredo@localhost:1/db caiu")

    monkeypatch.setattr("finapp.sync.runner.run", falso_run)
    assert main(["sync", "--provider", "fake"]) == 1
    saida = capsys.readouterr()
    assert "segredo" not in saida.out + saida.err
    assert "localhost" not in saida.out + saida.err
    assert fechou == [True]


def test_sync_pluggy_sem_credenciais_falha(monkeypatch: pytest.MonkeyPatch) -> None:
    _limpa_ambiente(monkeypatch)
    monkeypatch.setenv("FINAPP_DB_URL", "postgresql://u:p@localhost:1/db")
    assert main(["sync"]) == 1


def _dump_shape(tmp_path: Path, *args: str) -> int:
    return main(["dump-shape", "--out", str(tmp_path / "saida"), *args])


def test_dump_shape_grava_so_a_forma_e_dispensa_o_banco(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    monkeypatch.setenv("FINAPP_ENV", "test")
    monkeypatch.setenv("FINAPP_DB_URL", "")
    monkeypatch.delenv("FINAPP_DB_URL")
    assert _dump_shape(tmp_path, "--item", "item-exemplo-1", "--provider", "fake") == 0
    arquivos = {p.stem: json.loads(p.read_text("utf-8")) for p in (tmp_path / "saida").iterdir()}
    nomes = {"accounts", "transactions_checking", "transactions_card", "bills", "loans"}
    assert set(arquivos) == nomes
    assert all(len(forma) == 1 for forma in arquivos.values())  # todo endpoint trouxe registros
    assert arquivos["accounts"][0]["id"] == "str"
    out = capsys.readouterr()
    assert len(out.out.splitlines()) == len(nomes)
    assert "exemplo" not in out.out + out.err


def test_dump_shape_sem_credenciais_nao_grava(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    for nome in ("FINAPP_PLUGGY_CLIENT_ID", "FINAPP_PLUGGY_CLIENT_SECRET", "FINAPP_SECRETS_DIR"):
        monkeypatch.delenv(nome, raising=False)
    monkeypatch.setenv("FINAPP_DB_URL", "")
    assert _dump_shape(tmp_path, "--item", "x") == 1
    assert "faltam as credenciais" in capsys.readouterr().err
    assert not (tmp_path / "saida").exists()


@pytest.mark.parametrize(
    "argv",
    [
        [],
        ["--month", "2026-11"],
        *(
            ["--month", m, "--user", "a@example.com"]
            for m in ["2026-13", "2026-00", "2026/11", "2026-11-99"]
        ),
    ],
)
def test_report_argumento_invalido_e_erro_de_uso(
    argv: list[str], capsys: pytest.CaptureFixture[str]
) -> None:
    with pytest.raises(SystemExit) as exc:
        main(["report", *argv])
    assert exc.value.code == 2
    assert "não implementado" not in capsys.readouterr().err


def test_report_imprime_m1_m2_e_so_a_fatura_divergente(
    monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    from contextlib import contextmanager
    from decimal import Decimal
    from types import SimpleNamespace as NS
    from uuid import uuid4

    ok, falta = uuid4(), uuid4()
    rep = NS(
        correction_rate=None,
        reconciliation=[NS(bill_id=ok, diff=Decimal(0)), NS(bill_id=falta, diff=Decimal("265.44"))],
        m2=NS(app_side=Decimal("2234.56"), statement_side=Decimal(2500), diff=Decimal("-265.44")),
    )

    @contextmanager
    def sessao(*args: object):  # type: ignore[no-untyped-def]
        yield "conn"

    monkeypatch.setenv("FINAPP_DB_URL", "postgresql://u:p@localhost:1/db")
    monkeypatch.setattr("finapp.db.init_pool", lambda url: None)
    monkeypatch.setattr("finapp.db.close_pool", lambda: None)
    monkeypatch.setattr("finapp.db.system_session", sessao)
    monkeypatch.setattr("finapp.db.user_session", sessao)
    monkeypatch.setattr("finapp.db.repos.users.id_by_email", lambda conn, email: uuid4())
    monkeypatch.setattr("finapp.web.routes.report.build_report", lambda conn, m: rep)
    assert main(["report", "--month", "2026-11", "--user", "a@example.com"]) == 0
    saida = capsys.readouterr().out
    assert "M1 (correção, meta <= 10%): sem dados" in saida
    assert "app R$ 2.234,56 x extratos R$ 2.500,00" in saida
    assert "diff R$ -265,44" in saida
    assert f"NF10: fatura {falta} diverge em R$ 265,44" in saida
    assert str(ok) not in saida


def test_config_dir_padrao_e_o_do_repositorio(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.delenv("FINAPP_CONFIG_DIR", raising=False)
    assert config_dir() == REPO_CONFIG_DIR
    assert (config_dir() / "default_categories.yaml").is_file()


def test_config_dir_do_ambiente(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    """Na imagem o pacote fica em site-packages: deps e seed leem os YAML de `FINAPP_CONFIG_DIR`."""
    from finapp.sync import seed
    from finapp.web import deps

    (tmp_path / "default_categories.yaml").write_text("x: Xis\n", encoding="utf-8")
    (tmp_path / "merchant_prefixes.yaml").write_text("- 'PG *'\n", encoding="utf-8")
    monkeypatch.setenv("FINAPP_CONFIG_DIR", str(tmp_path))
    deps.default_categories.cache_clear()
    seed._yaml.cache_clear()
    try:
        assert config_dir() == tmp_path
        assert deps.default_categories() == {"x": "Xis"}
        assert seed._yaml("merchant_prefixes.yaml") == ["PG *"]
    finally:
        deps.default_categories.cache_clear()
        seed._yaml.cache_clear()
