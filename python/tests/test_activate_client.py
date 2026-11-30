# Copyright since 2025 Mifos Initiative
# This Source Code Form is subject to the terms of the Mozilla Public
# License, v. 2.0. If a copy of the MPL was not distributed with this
# file, You can obtain one at http://mozilla.org/MPL/2.0/.

"""Tests for activate_pending_client pre-fetch and pending status validation."""

from typing import Any, Dict
from unittest.mock import patch

import pytest

import mcp_server
from tools.mcp_adapter import fineract_client


def _call(client_id: int = 5, **kwargs: Any) -> Dict[str, Any]:
    """Call the MCP tool the way an agent does, returning the result or the error message."""
    fn = getattr(mcp_server.activate_pending_client, "fn", mcp_server.activate_pending_client)
    call_kwargs = {"clientId": kwargs.pop("clientId", client_id)}
    call_kwargs.update(kwargs)
    try:
        return fn(**call_kwargs)
    except Exception as exc:  # safe_tool raises ToolError for {"error": ...}
        return {"error": str(exc)}


def test_activates_a_pending_client() -> None:
    pending_client = {"id": 5, "status": {"value": "Pending"}}
    with (
        patch.object(mcp_server.get_client_details, "func", return_value=pending_client),
        patch.object(fineract_client, "execute_post", return_value={"clientId": 5, "resourceId": 5}) as post,
    ):
        assert _call(client_id=5) == {"clientId": 5, "resourceId": 5}
    post.assert_called_once()
    endpoint = post.call_args.args[0]
    assert endpoint == "clients/5?command=activate"


def test_non_existent_client_returns_prefetch_failure() -> None:
    missing = {"error": "Fineract Error: The requested resource is not available.", "status_code": 404}
    with (
        patch.object(mcp_server.get_client_details, "func", return_value=missing),
        patch.object(fineract_client, "execute_post") as post,
    ):
        result = _call(client_id=5)
    post.assert_not_called()
    assert result == {"error": "Client ID 5 not found."}


def test_client_prefetch_outage_is_reported_as_itself() -> None:
    outage = {"error": "Connection failed: ('Connection aborted.', RemoteDisconnected())", "status_code": 503}
    with (
        patch.object(mcp_server.get_client_details, "func", return_value=outage),
        patch.object(fineract_client, "execute_post") as post,
    ):
        result = _call(client_id=5)
    post.assert_not_called()
    assert result == {"error": outage["error"]}
    assert "not found" not in result["error"]


@pytest.mark.parametrize("status", ["Active", "Closed", "Transfer in progress"])
def test_does_not_activate_client_that_is_not_pending(status: str) -> None:
    client_data = {"id": 5, "status": {"value": status}}
    with (
        patch.object(mcp_server.get_client_details, "func", return_value=client_data),
        patch.object(fineract_client, "execute_post") as post,
    ):
        result = _call(client_id=5)
    post.assert_not_called()
    assert result == {"error": f"Client 5 is in status '{status}'. Only pending clients can be activated."}
