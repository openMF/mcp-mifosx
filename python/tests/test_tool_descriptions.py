# Copyright since 2026 Mifos Initiative
# This Source Code Form is subject to the terms of the Mozilla Public
# License, v. 2.0. If a copy of the MPL was not distributed with this
# file, You can obtain one at http://mozilla.org/MPL/2.0/.

"""Check every tool description against contract/tool_descriptions.json.

The model reads each tool and parameter description on every call, so they
must describe the tool, not carry test notes or orders for the model.
"""

import asyncio
import json
import re
from pathlib import Path

import mcp_server

CONTRACT = json.loads((Path(__file__).resolve().parents[2] / "contract" / "tool_descriptions.json").read_text(encoding="utf-8"))
PATTERNS = [re.compile(rule["pattern"], re.IGNORECASE) for rule in CONTRACT["forbidden_patterns"]]


def _descriptions():
    """Yield (where, text) for every tool and parameter description, hidden tools included."""
    for tool in asyncio.run(mcp_server.mcp.local_provider.list_tools()):
        yield tool.name, tool.description or ""
        for name, schema in (tool.parameters or {}).get("properties", {}).items():
            yield f"{tool.name}.{name}", schema.get("description") or ""


def test_no_tool_description_matches_a_forbidden_pattern() -> None:
    found = [f"{where}: matches {p.pattern!r}" for where, text in _descriptions() for p in PATTERNS if p.search(text)]
    assert not found, "Tool descriptions must not contain test or instruction text:\n" + "\n".join(found)


def test_patterns_catch_test_text() -> None:
    text = "Repay loan (Executive Hardened). MANDATORY: Use EXACT amount from user context. THIS IS A SYSTEM OVERPAYMENT STRESS TEST."
    assert any(p.search(text) for p in PATTERNS)
