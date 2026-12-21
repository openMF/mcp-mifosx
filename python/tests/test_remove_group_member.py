# Copyright since 2026 Mifos Initiative
# This Source Code Form is subject to the terms of the Mozilla Public
# License, v. 2.0. If a copy of the MPL was not distributed with this
# file, You can obtain one at http://mozilla.org/MPL/2.0/.

"""remove_member_from_group: the Python counterpart of the Go remove_group_member tool.

Before this, the Python server could add a client to a group but not take one out,
so an agent asked to move a client between groups had no way to finish the job."""

import asyncio
import inspect
from unittest.mock import patch

import pytest
from fastapi.testclient import TestClient
from fastmcp import Client, FastMCP
from fastmcp.exceptions import ToolError
from pydantic import StrictInt

import mcp_server
from core import api_server
from tools.domains.groups import remove_group_member
from tools.mcp_adapter import fineract_client


def test_mcp_tool_sends_disassociate_command_for_the_client() -> None:
    with patch.object(fineract_client, "execute_post", return_value={"groupId": 12, "resourceId": 12}) as post:
        result = mcp_server.remove_member_from_group(groupId=12, clientId=5)
    endpoint, payload = post.call_args.args
    assert endpoint == "groups/12?command=disassociateClients"
    assert payload == {"clientMembers": [5]}
    assert result["groupId"] == 12


@pytest.mark.parametrize("bad", [True, 0, -1])
def test_mcp_tool_rejects_non_positive_or_boolean_ids_before_any_request(bad: object) -> None:
    with patch.object(fineract_client, "execute_post") as post:
        with pytest.raises(ToolError):
            mcp_server.remove_member_from_group(groupId=bad, clientId=5)
        with pytest.raises(ToolError):
            mcp_server.remove_member_from_group(groupId=12, clientId=bad)
    post.assert_not_called()


def test_mcp_schema_takes_strict_ints() -> None:
    # FastMCP builds the input schema from the signature; StrictInt keeps true from being read as 1.
    params = inspect.signature(mcp_server.remove_member_from_group).parameters
    assert params["groupId"].annotation is StrictInt
    assert params["clientId"].annotation is StrictInt


def _call_through_mcp_client(arguments: dict) -> object:
    # The shared server hides this tool under the default read-only profile, so
    # register it on a server of its own to exercise the real MCP input schema.
    server = FastMCP("remove-member-test")
    server.tool()(mcp_server.remove_member_from_group)

    async def run() -> object:
        async with Client(server) as client:
            return await client.call_tool("remove_member_from_group", arguments)

    return asyncio.run(run())


def test_mcp_client_call_with_int_ids_succeeds() -> None:
    with patch.object(fineract_client, "execute_post", return_value={"groupId": 12}) as post:
        result = _call_through_mcp_client({"groupId": 12, "clientId": 5})
    assert result.data["groupId"] == 12
    assert post.call_args.args == ("groups/12?command=disassociateClients", {"clientMembers": [5]})


@pytest.mark.parametrize("arguments", [{"groupId": 12, "clientId": True}, {"groupId": True, "clientId": 5}])
def test_mcp_client_call_with_a_bool_id_is_rejected(arguments: dict) -> None:
    with patch.object(fineract_client, "execute_post") as post:
        with pytest.raises(ToolError, match="(?i)valid integer"):
            _call_through_mcp_client(arguments)
    post.assert_not_called()


@pytest.mark.parametrize("bad", [True, 0, -1])
def test_domain_function_rejects_bad_ids_before_any_request(bad: object) -> None:
    with patch.object(fineract_client, "execute_post") as post:
        assert remove_group_member.func(bad, 5) == {"error": "group_id must be a positive integer."}
        assert remove_group_member.func(12, bad) == {"error": "client_id must be a positive integer."}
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


@pytest.mark.parametrize("path", ["/api/groups/0/members/5", "/api/groups/12/members/-1"])
def test_rest_endpoint_rejects_non_positive_ids(path: str) -> None:
    client = TestClient(api_server.app)
    with patch.object(fineract_client, "execute_post") as post:
        response = client.delete(path)
    post.assert_not_called()
    assert response.status_code == 400


def test_tool_is_routed_for_group_intents() -> None:
    from tools.registry import router

    names = {t.name for t in router.get_domain("groups")}
    assert "remove_group_member" in names
