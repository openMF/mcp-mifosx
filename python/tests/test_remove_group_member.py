# Copyright since 2026 Mifos Initiative
# This Source Code Form is subject to the terms of the Mozilla Public
# License, v. 2.0. If a copy of the MPL was not distributed with this
# file, You can obtain one at http://mozilla.org/MPL/2.0/.

"""remove_member_from_group: the Python counterpart of the Go remove_group_member tool.

Before this, the Python server could add a client to a group but not take one out,
so an agent asked to move a client between groups had no way to finish the job."""

import asyncio
from unittest.mock import patch

import pytest
from fastapi.testclient import TestClient
from fastmcp import Client
from fastmcp.exceptions import ToolError

import mcp_server
from core import api_server
from tools.mcp_adapter import fineract_client


def test_mcp_tool_sends_disassociate_command_for_the_client() -> None:
    with patch.object(fineract_client, "execute_post", return_value={"groupId": 12, "resourceId": 12}) as post:
        result = mcp_server.remove_member_from_group(groupId=12, clientId=5)
    endpoint, payload = post.call_args.args
    assert endpoint == "groups/12?command=disassociateClients"
    assert payload == {"clientMembers": [5]}
    assert result["groupId"] == 12


@pytest.mark.parametrize("bad", [0, -1])
def test_mcp_tool_rejects_non_positive_ids_before_any_request(bad: int) -> None:
    with patch.object(fineract_client, "execute_post") as post:
        with pytest.raises(ToolError):
            mcp_server.remove_member_from_group(groupId=bad, clientId=5)
        with pytest.raises(ToolError):
            mcp_server.remove_member_from_group(groupId=12, clientId=bad)
    post.assert_not_called()


def test_mcp_schema_rejects_bool_ids() -> None:
    # StrictInt: true must not be read as client 1.
    async def call() -> None:
        async with Client(mcp_server.mcp) as client:
            await client.call_tool("remove_member_from_group", {"groupId": 12, "clientId": True})

    with patch.object(fineract_client, "execute_post") as post:
        with pytest.raises(ToolError):
            asyncio.run(call())
    post.assert_not_called()


def test_fineract_refusal_surfaces_as_an_error_not_a_success() -> None:
    # e.g. the client still has an active JLG loan in this group
    sentinel = {"error": "Client has active group loan", "status_code": 403}
    with patch.object(fineract_client, "execute_post", return_value=sentinel):
        with pytest.raises(ToolError, match="active group loan"):
            mcp_server.remove_member_from_group(groupId=12, clientId=5)


def test_rest_endpoint_removes_the_member() -> None:
    client = TestClient(api_server.app)
    with patch.object(fineract_client, "execute_post", return_value={"groupId": 12}) as post:
        response = client.delete("/api/groups/12/members/5")
    assert response.status_code == 200
    endpoint, payload = post.call_args.args
    assert endpoint == "groups/12?command=disassociateClients"
    assert payload == {"clientMembers": [5]}


def test_tool_is_routed_for_group_intents() -> None:
    from tools.registry import router

    names = {t.name for t in router.get_domain("groups")}
    assert "remove_group_member" in names
