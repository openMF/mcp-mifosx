# Copyright since 2026 Mifos Initiative
# This Source Code Form is subject to the terms of the Mozilla Public
# License, v. 2.0. If a copy of the MPL was not distributed with this
# file, You can obtain one at http://mozilla.org/MPL/2.0/.

"""Client search used to read a failed backend call as an empty page.

An outage then became {"clients": []} or "No client found", and an agent
would tell the user the person does not exist. A real miss still does.
"""

from typing import Any, Dict
from unittest.mock import patch

import mcp_server
from tools.mcp_adapter import fineract_client

OUTAGE = {"error": "Connection failed: Read timed out. (read timeout=30)", "status_code": 503}
MISS = "No client found for name 'Ada Lovelace'. Please verify the name and try again."


def _search(payload) -> Dict[str, Any]:
    fn = getattr(mcp_server.search_clients, "fn", mcp_server.search_clients)
    with patch.object(mcp_server.search_clients_by_name, "func", return_value=payload):
        try:
            return fn(nameQuery="Ada Lovelace")
        except Exception as exc:  # safe_tool raises ToolError for {"error": ...}
            return {"error": str(exc)}


def _accounts_by_name(payload) -> Dict[str, Any]:
    fn = getattr(mcp_server.get_client_accts, "fn", mcp_server.get_client_accts)
    with patch.object(mcp_server.search_clients_by_name, "func", return_value=payload), patch.object(
        fineract_client, "execute_get", return_value={"loanAccounts": [], "savingsAccounts": []}
    ) as get:
        try:
            result = fn(nameQuery="Ada Lovelace")
        except Exception as exc:
            result = {"error": str(exc)}
    return result, get


def test_search_outage_is_not_an_empty_client_list() -> None:
    result = _search(OUTAGE)
    assert result == {"error": OUTAGE["error"]}
    assert result != {"clients": []}


def test_search_with_no_matches_is_still_empty() -> None:
    assert _search([]) == {"clients": []}
    assert _search({"pageItems": []}) == {"clients": []}


def test_search_still_returns_a_real_match() -> None:
    result = _search([{"entityId": 7, "entityName": "Ada Lovelace", "entityAccountNo": "000000007"}])
    assert result == {
        "clients": [{
            "clientId": 7,
            "displayName": "Ada Lovelace",
            "accountNo": "000000007",
            "status": None,
        }]
    }


def test_named_account_lookup_reports_the_outage() -> None:
    result, get = _accounts_by_name(OUTAGE)
    assert result == {"error": OUTAGE["error"]}
    assert "No client found" not in result["error"]
    get.assert_not_called()


def test_named_account_lookup_still_reports_a_genuine_miss() -> None:
    result, get = _accounts_by_name([])
    assert result == {"error": MISS}
    get.assert_not_called()


def test_named_account_lookup_uses_the_resolved_id() -> None:
    result, get = _accounts_by_name([{"entityId": 7, "entityName": "Ada Lovelace"}])
    assert result["resolvedClientId"] == 7
    get.assert_called_once_with("clients/7/accounts")
