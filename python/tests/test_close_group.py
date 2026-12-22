# Copyright since 2026 Mifos Initiative
# This Source Code Form is subject to the terms of the Mozilla Public
# License, v. 2.0. If a copy of the MPL was not distributed with this
# file, You can obtain one at http://mozilla.org/MPL/2.0/.

"""close_lending_group: closes a group, and asks for the closure reason instead of guessing one."""

import asyncio
from unittest.mock import patch

import pytest
from fastapi.testclient import TestClient
from fastmcp import Client, FastMCP
from fastmcp.exceptions import ToolError
from pydantic import ValidationError

import mcp_server
from core import api_server
from tools.domains.groups import close_group
from tools.mcp_adapter import fineract_client

# GET groups/template?command=close, trimmed: the active GroupClosureReason values
TEMPLATE: dict[str, list[dict]] = {"closureReasons": [
    {"id": 51, "name": "Dissolved", "position": 0, "active": True, "mandatory": False},
    {"id": 52, "name": "Merged", "position": 1, "active": True, "mandatory": False},
]}


def _call_through_mcp_client(arguments: dict) -> object:
    # The shared server hides write tools under the default read-only profile, so
    # register it on a server of its own to exercise the real MCP input schema.
    server = FastMCP("close-group-test")
    server.tool()(mcp_server.close_lending_group)

    async def run() -> object:
        async with Client(server) as client:
            return await client.call_tool("close_lending_group", arguments)

    return asyncio.run(run())


def test_sends_the_requested_reason() -> None:
    with patch("tools.domains.groups.get_fineract_today", return_value="22 December 2026"), patch.object(
        fineract_client, "execute_post", return_value={"groupId": 12, "resourceId": 12}
    ) as post:
        result = _call_through_mcp_client({"groupId": 12, "closureReasonId": 52})
    assert result.data["groupId"] == 12
    post.assert_called_once_with(
        "groups/12?command=close",
        {
            "closureDate": "22 December 2026",
            "closureReasonId": 52,
            "dateFormat": "dd MMMM yyyy",
            "locale": "en",
        },
    )


@pytest.mark.parametrize(
    ("template", "message"),
    [
        # The list is in the message, which is all an agent gets through safe_tool
        (TEMPLATE, "closure_reason_id is required.*51 = Dissolved; 52 = Merged"),
        # A stock Fineract has the GroupClosureReason code but no values in it
        ({"closureReasons": []}, "GroupClosureReason"),
        ({"error": "boom", "status_code": 503}, "could not be loaded: boom"),
    ],
    ids=["configured", "none-configured", "template-fails"],
)
def test_without_a_reason_closes_nothing_and_says_what_to_do(template: dict, message: str) -> None:
    with patch.object(fineract_client, "execute_get", return_value=template) as get, patch.object(
        fineract_client, "execute_post"
    ) as post:
        with pytest.raises(ToolError, match=message):
            _call_through_mcp_client({"groupId": 12})
    get.assert_called_once_with("groups/template?command=close")
    post.assert_not_called()


@pytest.mark.parametrize("arguments", [{"groupId": True, "closureReasonId": 52}, {"groupId": 12, "closureReasonId": True}])
def test_mcp_client_call_with_a_bool_id_is_rejected(arguments: dict) -> None:
    with patch.object(fineract_client, "execute_post") as post:
        with pytest.raises(ToolError, match="(?i)valid integer"):
            _call_through_mcp_client(arguments)
    post.assert_not_called()


@pytest.mark.parametrize("bad", [True, 0, -1])
def test_domain_function_rejects_bad_ids_before_any_request(bad: object) -> None:
    with patch.object(fineract_client, "execute_post") as post, patch.object(fineract_client, "execute_get") as get:
        assert close_group.func(bad, 52) == {"error": "group_id must be a positive integer."}
        assert close_group.func(12, bad) == {"error": "closure_reason_id must be a positive integer."}
    post.assert_not_called()
    get.assert_not_called()


@pytest.mark.parametrize("arguments", [{"group_id": True, "closure_reason_id": 52}, {"group_id": 12, "closure_reason_id": True}])
def test_langchain_schema_rejects_a_bool_id(arguments: dict) -> None:
    # A lax int would turn true into 1 before the function's own checks see it
    with patch.object(fineract_client, "execute_post") as post:
        with pytest.raises(ValidationError):
            close_group.invoke(arguments)
    post.assert_not_called()


def test_fineract_refusal_surfaces_as_an_error_not_a_success() -> None:
    refusal = {"error": "Group cannot be closed because of active clients associated with it", "status_code": 403}
    with patch.object(fineract_client, "execute_post", return_value=refusal):
        with pytest.raises(ToolError, match="active clients"):
            _call_through_mcp_client({"groupId": 12, "closureReasonId": 52})


def test_rest_endpoint_closes_the_group() -> None:
    with patch.object(fineract_client, "execute_post", return_value={"groupId": 12}) as post:
        response = TestClient(api_server.app).post("/api/groups/12/close", json={"closure_reason_id": 52})
    assert response.status_code == 200
    endpoint, payload = post.call_args.args
    assert endpoint == "groups/12?command=close"
    assert payload["closureReasonId"] == 52


@pytest.mark.parametrize(
    ("path", "body", "status"),
    [
        ("/api/groups/0/close", {"closure_reason_id": 52}, 400),
        ("/api/groups/12/close", {"closure_reason_id": True}, 422),
        ("/api/groups/12/close", {}, 400),
    ],
    ids=["bad-group", "bool-reason", "no-reason"],
)
def test_rest_endpoint_refuses_a_bad_request(path: str, body: dict, status: int) -> None:
    with patch.object(fineract_client, "execute_get", return_value=TEMPLATE), patch.object(
        fineract_client, "execute_post"
    ) as post:
        response = TestClient(api_server.app).post(path, json=body)
    post.assert_not_called()
    assert response.status_code == status


def test_tool_is_routed_for_group_intents() -> None:
    from tools.registry import router

    assert "close_group" in {t.name for t in router.get_domain("groups")}
