# Copyright since 2026 Mifos Initiative
# This Source Code Form is subject to the terms of the Mozilla Public
# License, v. 2.0. If a copy of the MPL was not distributed with this
# file, You can obtain one at http://mozilla.org/MPL/2.0/.

"""A loan whose summary.totalOverdue is null used to crash the overdue listing."""

from unittest.mock import patch

from tools.domains.loans import get_overdue_loans
from tools.mcp_adapter import fineract_client


def _loans(items):
    with patch.object(fineract_client, "execute_get", return_value={"pageItems": items}):
        return get_overdue_loans.func(7)


def test_null_overdue_does_not_raise_and_is_not_listed() -> None:
    result = _loans([
        {"id": 3, "accountNo": "0003", "summary": {"totalOverdue": None}, "status": {"value": "Active"}},
    ])
    assert result == {"overdueLoans": [], "count": 0}


def test_a_missing_summary_is_skipped() -> None:
    result = _loans([{"id": 4, "accountNo": "0004", "status": {"value": "Active"}}])
    assert result["count"] == 0


def test_a_positive_overdue_amount_is_listed() -> None:
    result = _loans([
        {
            "id": 8,
            "accountNo": "0008",
            "summary": {"totalOverdue": 40.5, "principalOutstanding": 200},
            "status": {"value": "Active"},
        }
    ])
    assert result["count"] == 1
    assert result["overdueLoans"][0]["loanId"] == 8
    assert result["overdueLoans"][0]["totalOverdue"] == 40.5


def test_in_arrears_is_listed_even_when_the_amount_is_null() -> None:
    result = _loans([
        {"id": 9, "accountNo": "0009", "inArrears": True, "summary": {"totalOverdue": None}, "status": {"value": "Active"}},
    ])
    assert result["overdueLoans"][0]["loanId"] == 9


def test_a_backend_error_is_returned() -> None:
    failure = {"error": "Connection failed: Read timed out.", "status_code": 503}
    with patch.object(fineract_client, "execute_get", return_value=failure):
        assert get_overdue_loans.func(7) == failure
