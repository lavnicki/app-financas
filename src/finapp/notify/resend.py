"""Único módulo que envia e-mail (Resend, httpx). ADR-09.

As mensagens de erro nunca levam destinatário, assunto, texto nem a resposta do servidor.
"""

from __future__ import annotations

import httpx

URL = "https://api.resend.com/emails"
REMETENTE = "Finapp <onboarding@resend.dev>"  # domínio de teste do Resend (piloto, ADR-09)
TIMEOUT_S = 15.0


def send(api_key: str, to: str, subject: str, text: str) -> None:
    """`POST /emails`. Qualquer falha (rede ou status não 2xx) vira `RuntimeError` sem detalhe."""
    try:
        r = httpx.post(
            URL,
            headers={"Authorization": f"Bearer {api_key}"},
            json={"from": REMETENTE, "to": [to], "subject": subject, "text": text},
            timeout=TIMEOUT_S,
        )
    except httpx.HTTPError:
        raise RuntimeError("falha no envio de e-mail") from None
    if not r.is_success:
        raise RuntimeError(f"falha no envio de e-mail (HTTP {r.status_code})")
