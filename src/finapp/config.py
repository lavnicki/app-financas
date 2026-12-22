"""Configuração do app, lida de variáveis `FINAPP_*` (e de arquivos montados em `secrets_dir`)."""

from __future__ import annotations

import os
from pathlib import Path
from typing import Literal

from pydantic_settings import BaseSettings, SettingsConfigDict

# `config/` do repositório (instalação editável). Na imagem o pacote vai para `site-packages`, então
# o `Dockerfile` copia os YAML para `/app/config` e define `FINAPP_CONFIG_DIR` (#113).
REPO_CONFIG_DIR = Path(__file__).resolve().parents[2] / "config"


class Settings(BaseSettings):
    """Segredos e parâmetros de execução. Nunca logar estes valores (AGENTS.md, regra 4)."""

    model_config = SettingsConfigDict(env_prefix="FINAPP_", extra="ignore")

    # Fail-closed (#133): sem `FINAPP_ENV`, vale `prod` e o `X-Dev-User` não é aceito.
    env: Literal["dev", "test", "prod"] = "prod"
    db_url: str
    pluggy_client_id: str | None = None
    pluggy_client_secret: str | None = None
    resend_api_key: str | None = None
    iap_audience: str | None = None
    # Diretório com um arquivo por segredo (containers/Secret Manager montados).
    secrets_dir: str | None = None


def get_settings() -> Settings:
    """Lê o ambiente e, se houver `FINAPP_SECRETS_DIR`, completa com os arquivos montados nele.

    Valores vindos do ambiente têm prioridade sobre os arquivos. O diretório é lido direto do
    ambiente, para que `db_url` também possa vir de arquivo montado.
    """
    # pydantic-settings aceita `_secrets_dir` em runtime, mas o mypy não o vê: o dataclass_transform
    # do pydantic sintetiza o __init__ só a partir dos campos.
    return Settings(_secrets_dir=os.environ.get("FINAPP_SECRETS_DIR"))  # type: ignore[call-arg]


def config_dir() -> Path:
    """Diretório dos YAML lidos pelo app: `FINAPP_CONFIG_DIR` ou o `config/` do repositório."""
    return Path(os.environ.get("FINAPP_CONFIG_DIR") or REPO_CONFIG_DIR)
