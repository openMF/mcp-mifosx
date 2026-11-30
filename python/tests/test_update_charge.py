# Copyright since 2026 Mifos Initiative
# This Source Code Form is subject to the terms of the Mozilla Public
# License, v. 2.0. If a copy of the MPL was not distributed with this
# file, You can obtain one at http://mozilla.org/MPL/2.0/.

"""update_charge always sent locale, so a call with no field still PUT and
reported the charge's resourceId. Nothing had changed."""

from typing import Any
from unittest.mock import patch

import pytest

import mcp_server
from tools.domains.charges import update_charge
from tools.mcp_adapter import fineract_client

EMPTY = "Provide at least one field to update: name, amount, or is_active."


def _domain(charge_id: int = 4, **changes: Any):
    with patch.object(fineract_client, "execute_put", return_value={"resourceId": charge_id}) as put:
        result = update_charge.func(charge_id, **changes)
    return result, put


def _tool(**kwargs: Any):
    fn = getattr(mcp_server.update_existing_charge, "fn", mcp_server.update_existing_charge)
    with patch.object(fineract_client, "execute_put", return_value={"resourceId": 4}) as put:
        try:
            result = fn(**kwargs)
        except Exception as exc:  # safe_tool raises ToolError for {"error": ...}
            result = {"error": str(exc)}
    return result, put


def test_empty_update_is_rejected_before_any_request() -> None:
    result, put = _domain()
    assert result == {"error": EMPTY}
    put.assert_not_called()


def test_mcp_tool_rejects_an_empty_update() -> None:
    result, put = _tool(chargeId=4)
    assert result == {"error": EMPTY}
    put.assert_not_called()


@pytest.mark.parametrize("changes, expected", [
    ({"name": "Late fee"}, {"locale": "en", "name": "Late fee"}),
    ({"amount": 75}, {"locale": "en", "amount": 75}),
    ({"amount": 0}, {"locale": "en", "amount": 0}),
    ({"is_active": False}, {"locale": "en", "active": False}),
    ({"name": "Late fee", "amount": 75, "is_active": True},
     {"locale": "en", "name": "Late fee", "amount": 75, "active": True}),
])
def test_each_field_is_sent_on_its_own(changes, expected) -> None:
    result, put = _domain(**changes)
    assert result == {"resourceId": 4}
    put.assert_called_once_with("charges/4", expected)


def test_fineract_error_is_passed_through() -> None:
    fineract = {"error": "Validation Error: charge name already exists", "status_code": 403}
    with patch.object(fineract_client, "execute_put", return_value=fineract):
        assert update_charge.func(4, name="Late fee") == fineract
