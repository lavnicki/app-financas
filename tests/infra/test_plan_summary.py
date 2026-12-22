"""A-T23c: o resumo do plan mostra só endereço e ação, nunca valores (ADR-10)."""

from __future__ import annotations

import importlib.util
import io
import json
import sys
from pathlib import Path

import pytest

_spec = importlib.util.spec_from_file_location(
    "plan_summary", Path(__file__).resolve().parents[2] / "infra" / "scripts" / "plan_summary.py"
)
assert _spec is not None
assert _spec.loader is not None
ps = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(ps)

SEGREDO = "valor-secreto-nao-pode-vazar"
EMAIL = "convidada@exemplo.test"
PROJETO = "finapp-projeto-ficticio"
AFTER = {"project": PROJETO, "secret_data": SEGREDO, "member": f"user:{EMAIL}"}


def _rc(address: str, *actions: str, **extra: object) -> dict[str, object]:
    change = {"actions": list(actions), "after": AFTER, "after_sensitive": {"secret_data": True}}
    return {"address": address, "change": {**change, **extra}}


PLAN = {
    "variables": {"project_id": {"value": PROJETO}, "alert_email": {"value": EMAIL}},
    "resource_changes": [
        _rc('google_secret_manager_secret.this["db-url-app"]', "create"),
        _rc("google_cloud_run_v2_service.web", "update"),
        _rc(f'google_iap_web_cloud_run_service_iam_member.members["{EMAIL}"]', "delete"),
        _rc("google_cloud_scheduler_job.sync", "delete", "create"),
        _rc("google_storage_bucket.tfstate", "no-op"),
        _rc("data.google_project.this", "read"),
        _rc("google_billing_budget.this[0]", "no-op", importing={"id": PROJETO}),
    ],
    "output_changes": {"web_url": {"actions": ["create"], "after": SEGREDO}},
}


def test_lists_address_and_action_with_totals() -> None:
    assert ps.summarize(PLAN) == [
        '+ google_secret_manager_secret.this["db-url-app"]',
        "~ google_cloud_run_v2_service.web",
        '- google_iap_web_cloud_run_service_iam_member.members["<redacted>"]',
        "-/+ google_cloud_scheduler_job.sync",
        "<= google_billing_budget.this[0] (import)",
        "Plan: 1 to import, 2 to add, 1 to change, 2 to destroy.",
    ]
    assert ps.summarize({"resource_changes": [_rc("x.y", "no-op")]}) == ["No changes."]


def test_never_prints_values(
    monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    monkeypatch.setattr(sys, "stdin", io.StringIO(json.dumps(PLAN)))
    assert ps.main([]) == 0
    monkeypatch.setattr(sys, "stdin", io.StringIO(f"Error: {SEGREDO}"))
    assert ps.main([]) == 1
    captured = capsys.readouterr()
    for valor in (SEGREDO, EMAIL, PROJETO, "@"):
        assert valor not in captured.out + captured.err
