"""A-T23c: o resumo do plan mostra só endereço e ação, nunca valores (ADR-10)."""

from __future__ import annotations

import io
import json
import sys
from pathlib import Path
from typing import Any

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "infra" / "scripts"))
import plan_summary as ps

SEGREDO = "valor-secreto-nao-pode-vazar"
EMAIL = "convidada@exemplo.test"
PROJETO = "finapp-projeto-ficticio"
AFTER = {"project": PROJETO, "secret_data": SEGREDO, "member": f"user:{EMAIL}"}
# Chaves fictícias: e-mail, aspas escapadas e um id privado (PROJETO).
ESCAPADA = f'x\\"]{EMAIL}'


def _rc(addr: str, key: object, *actions: str, module: str = "", **ex: object) -> dict[str, Any]:
    *data, rtype, name = addr.split(".")
    change = {"actions": list(actions), "after": AFTER, "after_sensitive": {"secret_data": True}}
    return {
        **{"address": f"{module}.{addr}[{key!r}]", "module_address": module, "index": key},
        **{"mode": "data" if data else "managed", "type": rtype, "name": name},
        "change": {**change, **ex},
    }


NOOP = {"actions": ["no-op"]}
PLAN = {
    "variables": {"project_id": {"value": PROJETO}, "alert_email": {"value": EMAIL}},
    "resource_changes": [
        _rc("google_secret_manager_secret.this", "db-url-app", "create"),
        _rc("google_cloud_run_v2_service.web", None, "update"),
        _rc("google_iap_web_cloud_run_service_iam_member.members", EMAIL, "delete"),
        _rc("google_cloud_scheduler_job.sync", ESCAPADA, "delete", "create"),
        _rc("google_storage_bucket.b", PROJETO, "create", module=f'module.m["{PROJETO}"]'),
        _rc("google_storage_bucket.tfstate", None, "no-op"),
        _rc("data.google_project.this", None, "read"),
        _rc("google_billing_budget.this", 0, "no-op", importing={"id": PROJETO}),
    ],
    "output_changes": {"web_url": {"actions": ["create"], "after": SEGREDO}},
}


def test_lists_static_address_and_action_with_totals() -> None:
    assert ps.summarize(PLAN) == [
        "+ google_secret_manager_secret.this",
        "~ google_cloud_run_v2_service.web",
        "- google_iap_web_cloud_run_service_iam_member.members",
        "-/+ google_cloud_scheduler_job.sync",
        "+ module.*.google_storage_bucket.b",
        "<= google_billing_budget.this (import)",
        "Outputs: 1 changed.",
        "Plan: 1 to import, 3 to add, 1 to change, 2 to destroy.",
    ]
    noop = {"resource_changes": [_rc("x.y", None, "no-op")], "output_changes": {"o": NOOP}}
    assert ps.summarize(noop) == ["No changes."]
    # Só outputs da raiz mudam: conta, sem nomes nem valores.
    only_outputs = {"output_changes": {"web_url": {"actions": ["update"]}, "o": NOOP}}
    assert ps.summarize(only_outputs) == [
        "Outputs: 1 changed.",
        "Plan: 0 to add, 0 to change, 0 to destroy.",
    ]


def test_never_prints_values(
    monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    monkeypatch.setattr(sys, "stdin", io.StringIO(json.dumps(PLAN)))
    assert ps.main([]) == 0
    monkeypatch.setattr(sys, "stdin", io.StringIO(f"Error: {SEGREDO}"))
    assert ps.main([]) == 1
    captured = capsys.readouterr()
    for valor in (SEGREDO, EMAIL, PROJETO, "web_url", "@", "[", '"'):
        assert valor not in captured.out + captured.err
