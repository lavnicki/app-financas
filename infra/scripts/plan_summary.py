"""Summarize a Terraform plan without leaking values (ADR-10).

Reads ``terraform show -json <planfile>`` from stdin (or a file given as the only argument) and
prints ``<symbol> <type>.<name>`` per resource change, then a totals line. Never values, and never
instance keys or module paths either: a ``for_each`` key may be an email (``iap_members``).
"""

from __future__ import annotations

import json
import sys
from pathlib import Path
from typing import Any

SYMBOLS = {"create": "+", "update": "~", "delete": "-"}
SYMBOLS |= {"delete,create": "-/+", "create,delete": "+/-"}


def _address(rc: dict[str, Any]) -> str:
    module = "module.*." if rc.get("module_address") else ""
    data = "data." if rc.get("mode") == "data" else ""
    return f"{module}{data}{rc.get('type', '?')}.{rc.get('name', '?')}"


def summarize(plan: dict[str, Any]) -> list[str]:
    """Return the summary lines for a ``terraform show -json`` plan document."""
    lines: list[str] = []
    add = change = destroy = imported = 0
    for rc in plan.get("resource_changes", []):
        address = _address(rc)
        change_doc = rc.get("change", {})
        actions = tuple(change_doc.get("actions", []))
        importing = "importing" in change_doc
        imported += importing
        symbol = SYMBOLS.get(",".join(actions))
        if symbol is None:
            if importing:
                lines.append(f"<= {address} (import)")
            continue  # no-op / read
        lines.append(f"{symbol} {address}" + (" (import)" if importing else ""))
        add += "create" in actions
        change += actions == ("update",)
        destroy += "delete" in actions
    outputs = sum(
        any(a != "no-op" for a in oc.get("actions", []))
        for oc in plan.get("output_changes", {}).values()
    )
    if outputs:  # count only: output names and values may be private
        lines.append(f"Outputs: {outputs} changed.")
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
