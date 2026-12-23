"""Dependências das rotas: configuração, usuário autenticado, sessão do banco e templates."""

from __future__ import annotations

from collections.abc import Iterator
from functools import cache
from pathlib import Path
from typing import Annotated, Any
from uuid import UUID

import jinja2
import yaml
from fastapi import Depends, HTTPException, Request
from fastapi.templating import Jinja2Templates
from pydantic import BaseModel

from finapp.config import Settings, config_dir, get_settings
from finapp.db import system_session, user_session
from finapp.db.repos import categories, users
from finapp.web import format as fmt
from finapp.web.auth import AuthError, request_email

WEB_DIR = Path(__file__).resolve().parent
# Autoescape sempre ligado (ADR-08): dado do usuário nunca entra como HTML.
_env = jinja2.Environment(loader=jinja2.FileSystemLoader(WEB_DIR / "templates"), autoescape=True)
templates = Jinja2Templates(env=_env)
_env.filters.update(
    brl=fmt.brl,
    brl_sinal=fmt.brl_sinal,
    data_br=fmt.data_br,
    datahora_br=fmt.datahora_br,
    mes_nome=fmt.mes_nome,
    quando=fmt.quando,
)


class CurrentUser(BaseModel):
    id: UUID


@cache
def app_settings() -> Settings:
    return get_settings()


@cache
def default_categories() -> dict[str, str]:
    """Chave → nome, de `config/default_categories.yaml` (A-T12)."""
    dados = yaml.safe_load((config_dir() / "default_categories.yaml").read_text(encoding="utf-8"))
    return {str(chave): str(nome) for chave, nome in dados.items()}


def current_user(request: Request, s: Annotated[Settings, Depends(app_settings)]) -> CurrentUser:
    """401 sem token válido; 403 se o e-mail não for de um usuário convidado."""
    try:
        email = request_email(request.headers, s.env, s.iap_audience)
    except AuthError:
        raise HTTPException(401, "não autenticado") from None
    with system_session() as conn:  # `finapp_user_by_email` compara sem caixa (0001_e1_core.sql)
        user_id = users.id_by_email(conn, email)
    if user_id is None:
        raise HTTPException(403, "acesso não liberado")
    return CurrentUser(id=user_id)


# Quem já tinha as categorias padrão numa transação anterior: não toma mais a trava delas.
# Cache por processo, só otimização: `ensure_defaults` é idempotente. O id é um uuid4 criado com o
# usuário, então apagar e reconvidar gera outro id e não engana o cache. Limitado para não crescer.
_com_categorias: set[UUID] = set()
_MAX_COM_CATEGORIAS = 1024


def db_session(user: Annotated[CurrentUser, Depends(current_user)]) -> Iterator[Any]:
    """Transação do usuário (RLS) com a conexão de `finapp.db` (ADR-02). No 1º acesso, garante
    as categorias padrão (R6), mesmo sem nenhuma conexão."""
    with user_session(user.id) as conn:
        if user.id not in _com_categorias and not categories.ensure_defaults(
            conn, default_categories()
        ):
            if len(_com_categorias) >= _MAX_COM_CATEGORIAS:
                _com_categorias.clear()
            _com_categorias.add(user.id)
        yield conn
