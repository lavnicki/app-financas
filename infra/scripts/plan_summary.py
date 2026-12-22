"""Summarize a Terraform plan without leaking values (ADR-10).

Reads ``terraform show -json <planfile>`` from stdin (or a file given as the only argument) and
prints ``<symbol> <address>`` per resource change, then a totals line; never attribute values. A
``for_each`` key that is not a plain identifier (an ``iap_members`` email) prints as ``<redacted>``.
"""

from __future__ import annotations

import json
import re
import sys
from pathlib import Path
from typing import Any

SYMBOLS = {
    ("create",): "+",
    ("update",): "~",
    ("delete",): "-",
    ("delete", "create"): "-/+",
    ("create", "delete"): "+/-",
}

_KEY = re.compile(r'\["([^"]*)"\]')
_SAFE_KEY = re.compile(r"[A-Za-z0-9._/-]*")


def _redact(address: str) -> str:
    def repl(m: re.Match[str]) -> str:
        return m.group(0) if _SAFE_KEY.fullmatch(m.group(1)) else '["<redacted>"]'

    return _KEY.sub(repl, address)


def summarize(plan: dict[str, Any]) -> list[str]:
    """Return the summary lines for a ``terraform show -json`` plan document."""
    lines: list[str] = []
    add = change = destroy = imported = 0
    for rc in plan.get("resource_changes", []):
        address = _redact(str(rc.get("address", "?")))
        change_doc = rc.get("change", {})
        actions = tuple(change_doc.get("actions", []))
        importing = "importing" in change_doc
        imported += importing
        symbol = SYMBOLS.get(actions)
        if symbol is None:
            if importing:
                lines.append(f"<= {address} (import)")
            continue  # no-op / read
        lines.append(f"{symbol} {address}" + (" (import)" if importing else ""))
        add += "create" in actions
        change += actions == ("update",)
        destroy += "delete" in actions
    if not lines:
        return ["No changes."]
    prefix = f"{imported} to import, " if imported else ""
    return [*lines, f"Plan: {prefix}{add} to add, {change} to change, {destroy} to destroy."]


def main(argv: list[str]) -> int:
    raw = Path(argv[0]).read_text(encoding="utf-8") if argv else sys.stdin.read()
    try:
        plan = json.loads(raw)
    except json.JSONDecodeError:
        print("plan summary: input is not a terraform JSON plan", file=sys.stderr)
        return 1
    print("\n".join(summarize(plan)))
    return 0


if __name__ == "__main__":
    raise SystemExit(main(sys.argv[1:]))
