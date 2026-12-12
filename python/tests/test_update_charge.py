# Copyright since 2025 Mifos Initiative
# This Source Code Form is subject to the terms of the Mozilla Public
# License, v. 2.0. If a copy of the MPL was not distributed with this
# file, You can obtain one at http://mozilla.org/MPL/2.0/.

"""update_existing_charge sent a PUT with only a locale when no field was given,
and reported success although nothing changed."""

from typing import Any, Dict
from unittest.mock import patch

import pytest
from fastmcp.exceptions import ToolError

import mcp_server
from tools.domains.charges import update_charge
from tools.mcp_adapter import fineract_client


def _tool(**kwargs: Any) -> Dict[str, Any]:
    """Call the MCP tool the way an agent does."""
    fn = getattr(mcp_server.update_existing_charge, "fn", mcp_server.update_existing_charge)
    return fn(**kwargs)


def test_update_without_fields_is_rejected_before_any_request() -> None:
    with patch.object(fineract_client, "execute_put") as put:
        result = update_charge.func(4)
    put.assert_not_called()
    assert "at least one field" in result["error"]


def test_the_mcp_tool_reports_the_empty_update_as_an_error() -> None:
    with patch.object(fineract_client, "execute_put") as put, pytest.raises(ToolError, match="at least one field"):
        _tool(chargeId=4)
    put.assert_not_called()


@pytest.mark.parametrize(
    ("kwargs", "expected"),
    [
        ({"name": "Late fee"}, {"name": "Late fee"}),
        ({"amount": 75}, {"amount": 75}),
        ({"is_active": False}, {"active": False}),
    ],
)
def test_each_field_on_its_own_is_still_sent(kwargs: Dict[str, Any], expected: Dict[str, Any]) -> None:
    with patch.object(fineract_client, "execute_put", return_value={"resourceId": 4}) as put:
        assert update_charge.func(4, **kwargs) == {"resourceId": 4}
    endpoint, payload = put.call_args.args
    assert endpoint == "charges/4"
    assert payload == {"locale": "en", **expected}


def test_api_failure_is_passed_through() -> None:
    error = {"error": "Charge with identifier 99 does not exist", "httpStatusCode": 404}
    with patch.object(fineract_client, "execute_put", return_value=error):
        assert update_charge.func(99, amount=10) == error
