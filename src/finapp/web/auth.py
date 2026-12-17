"""Autenticação pelo IAP (ADR-01; R22, NF14). Nada aqui loga o token nem o e-mail."""

from __future__ import annotations

import time
import urllib.request
from collections.abc import Mapping
from dataclasses import dataclass
from typing import Any

from google.auth import exceptions as google_exceptions
from google.auth import transport
from google.oauth2 import id_token

IAP_HEADER = "x-goog-iap-jwt-assertion"
DEV_HEADER = "x-dev-user"
# Chaves em PEM (kid → chave pública), verificadas pelo próprio google-auth. O formato JWK
# (`public_key-jwk`) exigiria o pyjwt, que não é dependência do projeto.
IAP_CERTS_URL = "https://www.gstatic.com/iap/verify/public_key"
IAP_ISSUER = "https://cloud.google.com/iap"
CERTS_TTL_S = 3600.0


class AuthError(Exception):
    """Token ausente, inválido ou de outro emissor/audiência: vira 401."""


@dataclass(frozen=True)
class _Response:
    status: int
    data: bytes


class _CachedCertsRequest(transport.Request):
    """Transporte stdlib só para as chaves do IAP, com cache. `httpx` é exclusivo de
    `providers/pluggy.py` e `notify/resend.py`, e o google-auth sem `requests` não tem outro."""

    def __init__(self) -> None:
        self._cache: tuple[float, _Response] | None = None

    def __call__(  # type: ignore[override]  # só GET, sem corpo nem cabeçalhos
        self, url: str, method: str = "GET", **_: Any
    ) -> Any:
        if method != "GET" or url != IAP_CERTS_URL:
            raise google_exceptions.TransportError("só as chaves do IAP")  # type: ignore[no-untyped-call]
        if self._cache and time.monotonic() - self._cache[0] < CERTS_TTL_S:
            return self._cache[1]
        try:  # URL https fixa (checada acima), nunca vinda do usuário.
            with urllib.request.urlopen(url, timeout=10) as r:  # noqa: S310
                resp = _Response(r.status, r.read())
        except OSError as exc:
            raise google_exceptions.TransportError("chaves do IAP indisponíveis") from exc  # type: ignore[no-untyped-call]
        if resp.status == 200:
            self._cache = (time.monotonic(), resp)
        return resp


_request = _CachedCertsRequest()


def verify_iap(token: str, audience: str) -> str:
    """Valida o JWT do IAP (assinatura, expiração, audiência e emissor) e devolve o e-mail."""
    if not token or not audience:
        raise AuthError("token ou audiência ausente")
    try:
        claims = id_token.verify_token(token, _request, audience=audience, certs_url=IAP_CERTS_URL)
    except (ValueError, google_exceptions.GoogleAuthError) as exc:
        raise AuthError("token do IAP inválido") from exc
    email = claims.get("email")
    if claims.get("iss") != IAP_ISSUER or not isinstance(email, str) or not email:
        raise AuthError("token do IAP sem emissor ou e-mail válidos")
    return email


def request_email(headers: Mapping[str, str], env: str, audience: str | None) -> str:
    """E-mail autenticado da requisição. `X-Dev-User` só vale em `env == "dev"`."""
    if env == "dev" and (dev_user := headers.get(DEV_HEADER, "").strip()):
        return dev_user
    return verify_iap(headers.get(IAP_HEADER, ""), audience or "")
