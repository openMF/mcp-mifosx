# Copyright since 2025 Mifos Initiative
# This Source Code Form is subject to the terms of the Mozilla Public
# License, v. 2.0. If a copy of the MPL was not distributed with this
# file, You can obtain one at http://mozilla.org/MPL/2.0/.

"""update_existing_client used to report success when given no field to change.

The payload was filled with the client's current names before the "nothing to
update" check ran, so the check never fired: the tool sent a PUT that rewrote the
same values and returned Fineract's empty-changes response as a success.
"""

from typing import Any, Dict
from unittest.mock import patch

from fastmcp.exceptions import ToolError

import mcp_server
from tools.domains.clients import update_client
from tools.mcp_adapter import fineract_client

CLIENT = {"id": 5, "firstname": "Maria", "lastname": "Lopez", "mobileNo": "5550100", "status": {"value": "Active"}}


def _call(**kwargs: Any) -> Dict[str, Any]:
    """Call the MCP tool the way an agent does, returning the result or the error message."""
    fn = getattr(mcp_server.update_existing_client, "fn", mcp_server.update_existing_client)
    try:
        return fn(**kwargs)
    except ToolError as exc:  # safe_tool raises ToolError for {"error": ...}
        return {"error": str(exc)}


def test_no_field_is_an_error_and_nothing_is_sent() -> None:
    with patch.object(fineract_client, "execute_get", return_value=CLIENT) as get, patch.object(
        fineract_client, "execute_put", return_value={"resourceId": 5, "changes": {}}
    ) as put:
        result = update_client.func(5)
    put.assert_not_called()
    # Nothing to change, so there is no reason to read the client either
    get.assert_not_called()
    assert "at least one" in result["error"]


def test_mcp_tool_with_no_field_is_an_error_and_nothing_is_sent() -> None:
    with patch.object(fineract_client, "execute_get", return_value=CLIENT), patch.object(
        fineract_client, "execute_put", return_value={"resourceId": 5, "changes": {}}
    ) as put:
        result = _call(clientId=5)
    put.assert_not_called()
    assert "at least one" in result["error"]


def test_one_field_still_updates_the_client() -> None:
    with patch.object(fineract_client, "execute_get", return_value=CLIENT), patch.object(
        fineract_client, "execute_put", return_value={"resourceId": 5, "changes": {"mobileNo": "5550199"}}
    ) as put:
        result = _call(clientId=5, mobileNo=" 5550199 ")
    assert result == {"resourceId": 5, "changes": {"mobileNo": "5550199"}}
    put.assert_called_once()
    endpoint, payload = put.call_args.args
    assert endpoint == "clients/5"
    assert payload["mobileNo"] == "5550199"
