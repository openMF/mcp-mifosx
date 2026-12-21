# Copyright since 2025 Mifos Initiative
# This Source Code Form is subject to the terms of the Mozilla Public
# License, v. 2.0. If a copy of the MPL was not distributed with this
# file, You can obtain one at http://mozilla.org/MPL/2.0/.

"""update_mobile used to send a blank mobile number to Fineract, which cleared the client's mobile (AI-356)."""

from typing import Any, Dict
from unittest.mock import patch

import pytest
from fastapi.testclient import TestClient
from fastmcp.exceptions import ToolError

import mcp_server
from core import api_server
from tools.mcp_adapter import fineract_client


def _call(**kwargs: Any) -> Dict[str, Any]:
    """Call the MCP tool the way an agent does, returning the result or the error message."""
    fn = getattr(mcp_server.update_mobile, "fn", mcp_server.update_mobile)
    try:
        return fn(**kwargs)
    except ToolError as exc:  # safe_tool raises ToolError for {"error": ...}
        return {"error": str(exc)}


@pytest.mark.parametrize("blank", ["", "   "])
def test_a_blank_number_is_rejected_and_nothing_is_sent(blank: str) -> None:
    with patch.object(fineract_client, "execute_put") as put:
        result = _call(clientId=5, newMobileNo=blank)
    put.assert_not_called()
    assert "new_mobile_no must be a non-empty string" in result["error"]


def test_a_valid_number_is_sent_stripped() -> None:
    with patch.object(fineract_client, "execute_put", return_value={"clientId": 5, "resourceId": 5}) as put:
        assert _call(clientId=5, newMobileNo="  555-0199  ") == {"clientId": 5, "resourceId": 5}
    put.assert_called_once_with("clients/5", {"mobileNo": "555-0199"})


def test_rest_endpoint_rejects_a_blank_number_with_400() -> None:
    with patch.object(fineract_client, "execute_put") as put:
        response = TestClient(api_server.app).put("/api/clients/5/mobile", json={"new_mobile_no": "   "})
    assert response.status_code == 400
    assert "new_mobile_no must be a non-empty string" in response.json()["detail"]
    put.assert_not_called()
