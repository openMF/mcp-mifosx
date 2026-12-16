# Copyright since 2026 Mifos Initiative
# This Source Code Form is subject to the terms of the Mozilla Public
# License, v. 2.0. If a copy of the MPL was not distributed with this
# file, You can obtain one at http://mozilla.org/MPL/2.0/.

"""Overdue lookups distinguish invalid loan collections from empty results."""

import asyncio
import re
from unittest.mock import patch

import pytest

from tools.domains.loans import get_overdue_loans
from tools.mcp_adapter import fineract_client

INVALID_RESPONSES = [
    {},
    {"totalFilteredRecords": 2},
    {"pageItems": None},
    {"pageItems": {}},
    {"pageItems": "invalid"},
    None,
    "invalid",
    42,
    False,
]
ERROR_MESSAGE = "Invalid loan response from Fineract: expected a loan list."


@pytest.mark.parametrize("response", INVALID_RESPONSES)
def test_invalid_loan_collection_returns_error(response: object) -> None:
    with patch.object(fineract_client, "execute_get", return_value=response):
        assert get_overdue_loans.func(7) == {"error": ERROR_MESSAGE}


@pytest.mark.parametrize("response", [[], {"pageItems": []}])
def test_empty_loan_collection_remains_successful(response: object) -> None:
    with patch.object(fineract_client, "execute_get", return_value=response):
        assert get_overdue_loans.func(7) == {"overdueLoans": [], "count": 0}


@pytest.mark.parametrize("paginated", [False, True])
def test_valid_loan_collection_preserves_filtering(paginated: bool) -> None:
    loans = [
        {
            "id": 1,
            "accountNo": "0001",
            "summary": {"totalOverdue": 10, "principalOutstanding": 100},
            "status": {"value": "Active"},
        },
        {"id": 2, "summary": {"totalOverdue": 0}, "inArrears": False},
        {"id": 3, "summary": {"totalOverdue": 0}, "inArrears": True},
    ]
    response = {"pageItems": loans, "totalFilteredRecords": 3} if paginated else loans
    with patch.object(fineract_client, "execute_get", return_value=response):
        result = get_overdue_loans.func(7)

    assert result == {
        "overdueLoans": [
            {"loanId": 1, "accountNo": "0001", "principal": 100, "totalOverdue": 10, "status": "Active"},
            {"loanId": 3, "accountNo": None, "principal": None, "totalOverdue": 0, "status": None},
        ],
        "count": 2,
    }


def test_backend_error_is_preserved() -> None:
    failure = {"error": "Backend unavailable", "status_code": 503}
    with patch.object(fineract_client, "execute_get", return_value=failure):
        assert get_overdue_loans.func(7) == failure


def test_mcp_rejects_invalid_collection_without_suggestions() -> None:
    from fastmcp import Client
    from fastmcp.exceptions import ToolError

    import mcp_server

    async def call_tool() -> None:
        async with Client(mcp_server.mcp) as client:
            await client.call_tool("get_overdue_loans_for_client", {"clientId": 7})

    with patch.object(fineract_client, "execute_get", return_value={"totalFilteredRecords": 2}), patch(
        "mcp_server.generate_suggestions"
    ) as suggestions:
        with pytest.raises(ToolError, match=re.escape(ERROR_MESSAGE)):
            asyncio.run(call_tool())
        suggestions.assert_not_called()
