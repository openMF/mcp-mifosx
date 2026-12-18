# Copyright since 2026 Mifos Initiative
# This Source Code Form is subject to the terms of the Mozilla Public
# License, v. 2.0. If a copy of the MPL was not distributed with this
# file, You can obtain one at http://mozilla.org/MPL/2.0/.

"""Applied loan charges must survive the domain-to-MCP response mapping."""

import asyncio
from unittest.mock import patch

import pytest
from fastmcp import Client
from fastmcp.exceptions import ToolError

import mcp_server
from tools.domains.loans import get_loan_history
from tools.mcp_adapter import fineract_client


@pytest.mark.parametrize(
    "charge_state",
    [
        {"amountPaid": 0, "paid": False, "waived": False},
        {"amountPaid": 25, "paid": True, "waived": False},
        {"amountPaid": 0, "paid": False, "waived": True},
        None,
    ],
    ids=["unpaid", "paid", "waived", "no-charges"],
)
def test_loan_history_preserves_charges(charge_state: dict | None) -> None:
    """Expose processed charges without changing transactions or their notes."""
    charges = [] if charge_state is None else [{
        "chargeId": 7, "name": "Processing fee", "amount": 25,
        "dueDate": [2026, 12, 7], **charge_state,
    }]
    response = {
        "currency": {"code": "USD"},
        "charges": charges,
        "transactions": [
            {"id": 3, "type": {"value": "Repayment"}, "date": [2026, 12, 8],
             "amount": 100, "outstandingLoanBalance": 900},
            {"id": 4, "reversed": True},
            {"id": 5, "manuallyReversed": True},
        ],
        "notes": [{"loanTransactionId": 3, "note": "Paid in branch"}],
    }

    async def call() -> dict:
        async with Client(mcp_server.mcp) as client:
            return (await client.call_tool("get_loan_hist", {"loanId": 9})).data

    with patch.object(fineract_client, "execute_get", return_value=response) as execute_get:
        history = get_loan_history.func(9)
        result = asyncio.run(call())

    expected_charges = [] if charge_state is None else [
        {**charges[0], "dueDate": "2026-12-7"},
    ]
    assert history["charges"] == expected_charges
    assert result == {
        "loanId": 9,
        "currency": "USD",
        "charges": history["charges"],
        "transactions": [{
            "transactionId": 3, "type": "Repayment", "date": "8 December 2026",
            "amount": 100, "runningBalance": 900, "note": "Paid in branch",
        }],
    }
    assert all(
        call.args == ("loans/9?associations=transactions,repaymentSchedule,charges,notes",)
        for call in execute_get.call_args_list
    )


def test_loan_history_backend_error_remains_a_tool_error() -> None:
    """A failed loan lookup must not become a successful empty history."""
    async def call() -> None:
        async with Client(mcp_server.mcp) as client:
            await client.call_tool("get_loan_hist", {"loanId": 9})

    error = {"error": "Loan not found", "httpStatusCode": 404}
    with patch.object(fineract_client, "execute_get", return_value=error):
        assert get_loan_history.func(9) == error
        with pytest.raises(ToolError, match="Loan not found"):
            asyncio.run(call())
