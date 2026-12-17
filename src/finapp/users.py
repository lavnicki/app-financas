"""Gestão de usuários pelo CLI (A-T30; R18, R21): convite e listagem."""

from __future__ import annotations

import re

from finapp.db import admin
from finapp.db.repos.users import User

_EMAIL_RE = re.compile(r"[^@\s]+@[^@\s]+\.[^@\s]+")
LEMBRETE = "adicione o e-mail em `iap_members` (Terraform) e como test user do OAuth"


class InvalidEmailError(ValueError):
    """E-mail mal formado. A mensagem nunca traz o valor."""

    def __init__(self) -> None:
        super().__init__("e-mail inválido")


def normalize_email(email: str) -> str:
    """Tira espaços das pontas e põe em minúsculas; recusa o que não parece e-mail."""
    valor = email.strip().lower()
    if not _EMAIL_RE.fullmatch(valor):
        raise InvalidEmailError()
    return valor


def invite(db_url: str, email: str, display_name: str | None = None, owner: bool = False) -> User:
    """Cria (ou devolve, se já existe) o usuário do e-mail normalizado."""
    normalizado = normalize_email(email)
    nome = display_name.strip() if display_name and display_name.strip() else None
    with admin.admin_session(db_url) as conn:
        return admin.invite_user(conn, normalizado, nome, "owner" if owner else "member")


def list_all(db_url: str) -> list[User]:
    with admin.admin_session(db_url) as conn:
        return admin.list_users(conn)
