"""JWT do IAP, `X-Dev-User` só em dev, 401/403 e categorias padrão no 1º acesso (A-T15)."""

from __future__ import annotations

import json
import time
from contextlib import contextmanager
from typing import Any
from uuid import uuid4

import pytest
from cryptography.hazmat.primitives import serialization as ser
from cryptography.hazmat.primitives.asymmetric import ec
from fastapi import Depends, FastAPI
from fastapi.testclient import TestClient
from google.auth import jwt
from google.auth.crypt import es256
from starlette.datastructures import Headers

from finapp.config import Settings
from finapp.web import auth, deps
from finapp.web.auth import IAP_CERTS_URL, IAP_HEADER, IAP_ISSUER, AuthError, verify_iap

AUD, EMAIL, USER = "/projects/1/us-east1/backendServices/2", "dono@exemplo.test", uuid4()
CHAVE = ec.generate_private_key(ec.SECP256R1())
PEM_PRIV = CHAVE.private_bytes(ser.Encoding.PEM, ser.PrivateFormat.PKCS8, ser.NoEncryption())
PEM_PUB = CHAVE.public_key().public_bytes(ser.Encoding.PEM, ser.PublicFormat.SubjectPublicKeyInfo)
CERTS = auth._Response(200, json.dumps({"kid-1": PEM_PUB.decode()}).encode())


@pytest.fixture(autouse=True)
def urls(monkeypatch: pytest.MonkeyPatch) -> list[str]:
    """As chaves do IAP vêm de um transporte falso (sem rede)."""
    urls: list[str] = []
    monkeypatch.setattr(auth, "_request", lambda url, **_: urls.append(url) or CERTS)
    return urls


def _token(kid: str = "kid-1", **mudancas: Any) -> str:
    agora = int(time.time())
    claims = {"iss": IAP_ISSUER, "aud": AUD, "email": EMAIL, "iat": agora, "exp": agora + 600}
    signer = es256.ES256Signer.from_string(PEM_PRIV, key_id=kid)
    return jwt.encode(signer, claims | mudancas).decode()


def test_verify_iap_valido(urls: list[str]) -> None:
    assert verify_iap(_token(), AUD) == EMAIL
    assert urls == [IAP_CERTS_URL]


@pytest.mark.parametrize(
    "token",
    [
        lambda: "",
        lambda: "lixo",
        lambda: _token(aud="/projects/1/outro"),
        lambda: _token(iss="https://accounts.google.com"),
        lambda: _token(exp=int(time.time()) - 3600, iat=int(time.time()) - 7200),
        lambda: _token(email=""),
        lambda: _token(kid="kid-desconhecido"),
        lambda: _token()[:-4] + "AAAA",  # assinatura adulterada
    ],
)
def test_verify_iap_invalido(token: Any) -> None:
    with pytest.raises(AuthError):
        verify_iap(token(), AUD)


def test_transporte_so_busca_as_chaves_do_iap() -> None:
    with pytest.raises(auth.google_exceptions.TransportError):
        auth._CachedCertsRequest()("https://exemplo.test/outra")


@pytest.fixture
def banco(monkeypatch: pytest.MonkeyPatch) -> dict[str, list[Any]]:
    """Sessões falsas: só `EMAIL` está em `users`; `ensure_defaults` cria na 1ª chamada."""
    log: dict[str, list[Any]] = {"sessoes": [], "defaults": []}

    @contextmanager
    def sessao(user_id: Any = None) -> Any:
        log["sessoes"].append(user_id)
        yield "conn"

    def ensure_defaults(conn: str, defaults: dict[str, str]) -> bool:
        log["defaults"].append(defaults)
        return len(log["defaults"]) == 1

    monkeypatch.setattr(deps, "system_session", sessao)
    monkeypatch.setattr(deps, "user_session", sessao)
    monkeypatch.setattr(deps.users, "id_by_email", lambda c, e: USER if e == EMAIL else None)
    monkeypatch.setattr(deps.categories, "ensure_defaults", ensure_defaults)
    monkeypatch.setattr(deps, "_com_categorias", set())
    return log


def _get(env: str, headers: dict[str, str]) -> Any:
    app = FastAPI()
    app.get("/eu")(lambda conn=Depends(deps.db_session): {"conn": conn})  # noqa: B008
    s = Settings(env=env, db_url="postgresql://exemplo.test/x", iap_audience=AUD)  # type: ignore[arg-type]
    app.dependency_overrides[deps.app_settings] = lambda: s
    return TestClient(app).get("/eu", headers=headers)


@pytest.mark.parametrize("env", ["dev", "test", "prod"])
def test_sem_token_401(banco: dict[str, list[Any]], env: str) -> None:
    assert _get(env, {}).status_code == 401
    assert _get(env, {IAP_HEADER: "lixo"}).status_code == 401
    assert banco["sessoes"] == []


@pytest.mark.parametrize("env", ["test", "prod"])
def test_x_dev_user_ignorado_fora_de_dev(banco: dict[str, list[Any]], env: str) -> None:
    assert _get(env, {"X-Dev-User": EMAIL}).status_code == 401
    # Com token válido, o cabeçalho de dev não troca o usuário (o e-mail do token vale).
    r = _get(env, {"X-Dev-User": "outro@exemplo.test", IAP_HEADER: _token()})
    assert r.status_code == 200


def test_sem_finapp_env_x_dev_user_nao_vale(monkeypatch: pytest.MonkeyPatch) -> None:
    """Fail-closed (#133): sem `FINAPP_ENV`, o ambiente é `prod` e o `X-Dev-User` não autentica."""
    monkeypatch.delenv("FINAPP_ENV", raising=False)
    s = Settings(db_url="postgresql://exemplo.test/x", iap_audience=AUD)
    # Headers não distingue maiúsculas, como na requisição real: a mesma entrada autentica em dev.
    headers = Headers({"X-Dev-User": EMAIL})
    assert auth.request_email(headers, "dev", s.iap_audience) == EMAIL
    with pytest.raises(AuthError):
        auth.request_email(headers, s.env, s.iap_audience)


def test_x_dev_user_em_dev(banco: dict[str, list[Any]]) -> None:
    assert _get("dev", {"X-Dev-User": EMAIL}).status_code == 200
    assert _get("dev", {"X-Dev-User": "outro@exemplo.test"}).status_code == 403


def test_email_nao_cadastrado_403(banco: dict[str, list[Any]]) -> None:
    assert _get("prod", {IAP_HEADER: _token(email="outro@exemplo.test")}).status_code == 403
    assert banco["sessoes"] == [None]  # só o login, em system_session


def test_primeiro_acesso_cria_categorias_padrao(banco: dict[str, list[Any]]) -> None:
    for _ in range(3):
        assert _get("prod", {IAP_HEADER: _token()}).json() == {"conn": "conn"}
    assert banco["sessoes"] == [None, USER] * 3
    # 1º acesso cria; o 2º confirma que já existem; do 3º em diante não chama mais.
    assert banco["defaults"] == [deps.default_categories()] * 2
    assert len(banco["defaults"][0]) == 20
    assert banco["defaults"][0]["outros"] == "Outros"


def test_cache_de_categorias_e_limpo_ao_chegar_no_limite(
    banco: dict[str, list[Any]], monkeypatch: pytest.MonkeyPatch
) -> None:
    outros = {uuid4(), uuid4()}
    monkeypatch.setattr(deps, "_MAX_COM_CATEGORIAS", 2)
    monkeypatch.setattr(deps, "_com_categorias", set(outros))
    _get("prod", {IAP_HEADER: _token()})  # 1º acesso: cria as categorias, não entra no cache
    assert deps._com_categorias == outros
    _get("prod", {IAP_HEADER: _token()})  # já existiam e o cache está cheio: zera e guarda só ele
    assert deps._com_categorias == {USER}
