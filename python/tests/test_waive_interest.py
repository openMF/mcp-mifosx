# Copyright since 2025 Mifos Initiative
# This Source Code Form is subject to the terms of the Mozilla Public
# License, v. 2.0. If a copy of the MPL was not distributed with this
# file, You can obtain one at http://mozilla.org/MPL/2.0/.

"""Tests for waive_loan_interest active loan lifecycle validation."""

from typing import Any, Dict
from unittest.mock import patch

import pytest

import mcp_server
from tools.mcp_adapter import fineract_client

ACTIVE_LOAN = {"id": 8, "status": {"value": "Active"}}


def _call(loan_id: int = 8, amount: float = 50.0, note: str = "Waiver", **kwargs: Any) -> Dict[str, Any]:
    """Call the MCP tool the way an agent does, returning the result or the error message."""
    fn = getattr(mcp_server.waive_loan_interest, "fn", mcp_server.waive_loan_interest)
    call_kwargs = {"loanId": kwargs.pop("loanId", loan_id), "amount": amount, "note": note}
    call_kwargs.update(kwargs)
    try:
        return fn(**call_kwargs)
    except Exception as exc:  # safe_tool raises ToolError for {"error": ...}
        return {"error": str(exc)}


def test_waives_interest_on_active_loan() -> None:
    with (
        patch.object(mcp_server.get_loan_details, "func", return_value=ACTIVE_LOAN),
        patch("tools.domains.loans.get_fineract_today", return_value="15 October 2026"),
        patch.object(fineract_client, "execute_post", return_value={"resourceId": 1}) as post,
    ):
        assert _call(loan_id=8, amount=50.0, note="Waiver") == {"resourceId": 1}
    post.assert_called_once_with(
        "loans/8/transactions?command=waiveinterest",
        {
            "transactionDate": "15 October 2026",
            "transactionAmount": 50.0,
            "note": "Waiver",
            "dateFormat": "dd MMMM yyyy",
            "locale": "en",
        },
    )


def test_non_existent_loan_returns_prefetch_failure() -> None:
    missing = {"error": "Fineract Error: The requested resource is not available.", "status_code": 404}
    with (
        patch.object(mcp_server.get_loan_details, "func", return_value=missing),
        patch.object(fineract_client, "execute_post") as post,
    ):
        result = _call(loan_id=8, amount=50.0, note="Waiver")
    post.assert_not_called()
    assert result == {"error": "Loan ID 8 not found. Check get_client_accts to see valid loanIds."}


def test_loan_prefetch_outage_is_reported_as_itself() -> None:
    outage = {"error": "Connection failed: ('Connection aborted.', RemoteDisconnected())", "status_code": 503}
    with (
        patch.object(mcp_server.get_loan_details, "func", return_value=outage),
        patch.object(fineract_client, "execute_post") as post,
    ):
        result = _call(loan_id=8, amount=50.0, note="Waiver")
    post.assert_not_called()
    assert result == {"error": outage["error"]}
    assert "not found" not in result["error"]


@pytest.mark.parametrize("status", ["Submitted and pending approval", "Approved", "Closed", "Overpaid"])
def test_does_not_waive_interest_on_non_active_loan(status: str) -> None:
    loan = {"id": 8, "status": {"value": status}}
    with (
        patch.object(mcp_server.get_loan_details, "func", return_value=loan),
        patch.object(fineract_client, "execute_post") as post,
    ):
        result = _call(loan_id=8, amount=50.0, note="Waiver")
    post.assert_not_called()
    assert result == {
        "error": f"Loan 8 is in status '{status}'. Only Active loans can have interest waived."
    }
