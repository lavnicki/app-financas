"""A-T30: `finapp user invite/list` pelo CLI (sem banco: `finapp.db.admin` substituído)."""

from __future__ import annotations

import uuid
from collections.abc import Iterator
from contextlib import contextmanager
from datetime import UTC, datetime

import psycopg
import pytest

from finapp import users
from finapp.cli import main
from finapp.db.repos.users import User

URL = "postgresql://ficticio:ficticio@localhost:5433/finapp"


class FakeAdmin:
    """Guarda os usuários em memória, com o `on conflict` por e-mail sem caixa."""

    def __init__(self) -> None:
        self.users: list[User] = []
        self.urls: list[str] = []

    @contextmanager
    def admin_session(self, db_url: str) -> Iterator[object]:
        self.urls.append(db_url)
        yield object()

    def invite_user(self, conn: object, email: str, display_name: str | None, role: str) -> User:
        if achado := [u for u in self.users if u.email.lower() == email.lower()]:
            return achado[0]
        dados = {"email": email, "display_name": display_name, "role": role, "consent_at": None}
        self.users.append(
            User(id=uuid.uuid4(), created_at=datetime(2026, 12, 1, tzinfo=UTC), **dados)
        )
        return self.users[-1]

    def list_users(self, conn: object) -> list[User]:
        return list(self.users)


@pytest.fixture
def fake(monkeypatch: pytest.MonkeyPatch) -> FakeAdmin:
    admin = FakeAdmin()
    for nome in ("admin_session", "invite_user", "list_users"):
        monkeypatch.setattr(users.admin, nome, getattr(admin, nome))
    monkeypatch.setenv("FINAPP_DB_URL", URL)
    return admin


@pytest.mark.parametrize(
    ("bruto", "esperado"),
    [("Dono@Example.COM", "dono@example.com"), ("  a.b@sub.example.com \n", "a.b@sub.example.com")],
)
def test_normaliza_email(bruto: str, esperado: str) -> None:
    assert users.normalize_email(bruto) == esperado


@pytest.mark.parametrize(
    "bruto", ["", "sem-arroba", "@example.com", "a@", "a@b", "a@@example.com", "a b@example.com"]
)
def test_recusa_email_invalido(bruto: str) -> None:
    with pytest.raises(users.InvalidEmailError):
        users.normalize_email(bruto)


def test_invite_cria_dono_e_imprime_lembrete(
    fake: FakeAdmin, capsys: pytest.CaptureFixture[str]
) -> None:
    assert main(["user", "invite", "Dono@Example.com", "--name", "Dono", "--owner"]) == 0
    [u] = fake.users
    assert (u.email, u.display_name, u.role) == ("dono@example.com", "Dono", "owner")
    assert fake.urls == [URL]
    saida = capsys.readouterr()
    assert str(u.id) in saida.out
    assert "`iap_members` (Terraform)" in saida.out
    assert "test user do OAuth" in saida.out
    # A saída vai para o log do job: sem e-mail, nome nem URL.
    for valor in ("example.com", "Dono", URL):
        assert valor not in saida.out + saida.err


def test_invite_idempotente_sem_duplicar_por_caixa(fake: FakeAdmin) -> None:
    assert main(["user", "invite", "pessoa@example.com"]) == 0
    assert main(["user", "invite", "PESSOA@Example.com", "--owner"]) == 0
    [u] = fake.users
    assert (u.email, u.role, u.display_name) == ("pessoa@example.com", "member", None)


def test_invite_recusa_email_invalido_sem_ecoar(
    fake: FakeAdmin, capsys: pytest.CaptureFixture[str]
) -> None:
    assert main(["user", "invite", "nao-e-email"]) == 1
    assert fake.users == []
    assert fake.urls == []
    assert "nao-e-email" not in capsys.readouterr().err


@pytest.mark.parametrize(
    "argv",
    [
        ["user", "invite", "fulana@example.com", "--name", "Fulana", "Ficticia"],
        ["user", "invite", "fulana@example.com", "beltrano@example.com"],
        ["user", "fulana@example.com"],
    ],
)
def test_erro_de_sintaxe_nao_ecoa_valores(
    fake: FakeAdmin, argv: list[str], capsys: pytest.CaptureFixture[str]
) -> None:
    with pytest.raises(SystemExit) as exc:
        main(argv)
    assert exc.value.code == 2
    saida = capsys.readouterr()
    assert "usage: finapp" in saida.err
    assert "argumentos inválidos (valores omitidos)" in saida.err
    for valor in ("Fulana", "Ficticia", "example.com"):
        assert valor not in saida.out + saida.err
    assert fake.urls == []


def test_list_mostra_id_e_papel_sem_email(
    fake: FakeAdmin, capsys: pytest.CaptureFixture[str]
) -> None:
    main(["user", "invite", "a@example.com", "--owner"])
    main(["user", "invite", "b@example.com"])
    capsys.readouterr()
    assert main(["user", "list"]) == 0
    saida = capsys.readouterr().out
    for u in fake.users:
        assert f"{u.id}  {u.role:<6}  2026-12-01" in saida
    assert "2 usuário(s)" in saida
    assert "example.com" not in saida


@pytest.mark.parametrize("argv", [["user", "invite", "vaza@example.com"], ["user", "list"]])
def test_erro_de_banco_nao_vaza_a_mensagem_bruta(
    fake: FakeAdmin, monkeypatch: pytest.MonkeyPatch, argv: list[str],
    capsys: pytest.CaptureFixture[str],
) -> None:  # fmt: skip
    def falha(*_: object, **__: object) -> object:
        raise psycopg.DatabaseError('Key (email)=(vaza@example.com) já existe; "Fulana Ficticia"')

    monkeypatch.setattr(users.admin, "invite_user", falha)
    monkeypatch.setattr(users.admin, "list_users", falha)
    assert main(argv) == 1
    saida = capsys.readouterr()
    assert "falhou (DatabaseError, sem SQLSTATE)" in saida.err
    for valor in ("vaza", "example.com", "Fulana", "Key (email)"):
        assert valor not in saida.out + saida.err
