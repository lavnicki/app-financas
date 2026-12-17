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

from finapp.config import Settings, get_settings
from finapp.db import system_session, user_session
from finapp.db.repos import categories, users
from finapp.web.auth import AuthError, request_email

WEB_DIR = Path(__file__).resolve().parent
DEFAULT_CATEGORIES = WEB_DIR.parents[2] / "config" / "default_categories.yaml"
# Autoescape sempre ligado (ADR-08): dado do usuário nunca entra como HTML.
_env = jinja2.Environment(loader=jinja2.FileSystemLoader(WEB_DIR / "templates"), autoescape=True)
templates = Jinja2Templates(env=_env)


class CurrentUser(BaseModel):
    id: UUID


@cache
def app_settings() -> Settings:
    return get_settings()


@cache
def default_categories() -> dict[str, str]:
    """Chave → nome, de `config/default_categories.yaml` (A-T12)."""
    dados = yaml.safe_load(DEFAULT_CATEGORIES.read_text(encoding="utf-8"))
    return {str(chave): str(nome) for chave, nome in dados.items()}


def current_user(request: Request, s: Annotated[Settings, Depends(app_settings)]) -> CurrentUser:
    """401 sem token válido; 403 se o e-mail não for de um usuário convidado."""
    try:
        email = request_email(request.headers, s.env, s.iap_audience)
    except AuthError:
        raise HTTPException(401, "não autenticado") from None
    with system_session() as conn:
        user_id = users.id_by_email(conn, email)
    if user_id is None:
        raise HTTPException(403, "acesso não liberado")
    return CurrentUser(id=user_id)


# Quem já tinha as categorias padrão numa transação anterior: não toma mais a trava delas.
_com_categorias: set[UUID] = set()


def db_session(user: Annotated[CurrentUser, Depends(current_user)]) -> Iterator[Any]:
    """Transação do usuário (RLS) com a conexão de `finapp.db` (ADR-02). No 1º acesso, garante
    as categorias padrão (R6), mesmo sem nenhuma conexão."""
    with user_session(user.id) as conn:
        if user.id not in _com_categorias and not categories.ensure_defaults(
            conn, default_categories()
        ):
            _com_categorias.add(user.id)
        yield conn
