# Copyright since 2025 Mifos Initiative
# SPDX-License-Identifier: MPL-2.0

"""Tests for leaving reversed transactions out of loan and savings history.

When a repayment or deposit is undone, Fineract keeps it in the account's
transaction list, marked as reversed, and books opposite journal entries for it.
get_loan_transactions and get_savings_transactions summarised every entry and
dropped that mark, so an undone payment read as a real one. Loan transactions
carry the mark as manuallyReversed, savings transactions as reversed. The Python
MCP server made the same change for loan history (AI-299) and savings (#718).

Run: pytest agent-skill/tests/test_reversed_transactions.py -v
"""

from unittest.mock import MagicMock

import pytest
from fineract_skill import get_tool
from fineract_skill.client import FineractClient
from fineract_skill.domains.loans import get_loan_transactions
from fineract_skill.domains.savings import get_savings_transactions
from fineract_skill.helpers import is_reversed

# A loan of 1000 repaid 100, then 250 that was undone, as Fineract returns it
LOAN = {
    "id": 5,
    "transactions": [
        {"id": 1, "type": {"value": "Disbursement"}, "date": [2026, 12, 7], "amount": 1000.0,
         "outstandingLoanBalance": 1000.0, "manuallyReversed": False},
        {"id": 2, "type": {"value": "Repayment"}, "date": [2026, 12, 7], "amount": 100.0,
         "outstandingLoanBalance": 900.0, "manuallyReversed": False},
        {"id": 3, "type": {"value": "Repayment"}, "date": [2026, 12, 7], "amount": 250.0,
         "outstandingLoanBalance": 650.0, "manuallyReversed": True},
    ],
}

# A savings account with a deposit of 20000 that was undone, then a deposit of 500
SAVINGS = {
    "id": 7,
    "transactions": [
        {"id": 12, "transactionType": {"value": "Deposit"}, "date": [2026, 12, 7], "amount": 20000.0,
         "runningBalance": 20500.0, "reversed": True},
        {"id": 11, "transactionType": {"value": "Deposit"}, "date": [2026, 12, 7], "amount": 500.0,
         "runningBalance": 500.0, "reversed": False},
    ],
}


def _client(response: dict) -> MagicMock:
    client = MagicMock(spec=FineractClient)
    client.get.return_value = response
    return client


def _ids(result: dict) -> list:
    assert result["ok"] is True
    return [t["transactionId"] for t in result["data"]["transactions"]]


def test_loan_history_leaves_out_a_reversed_repayment() -> None:
    result = get_loan_transactions(_client(LOAN), 5)

    assert _ids(result) == [1, 2]
    repaid = sum(t["amount"] for t in result["data"]["transactions"] if t["type"] == "Repayment")
    assert repaid == 100.0


def test_savings_history_leaves_out_a_reversed_deposit() -> None:
    result = get_savings_transactions(_client(SAVINGS), 7)

    assert _ids(result) == [11]
    assert result["data"]["transactions"][0]["runningBalance"] == 500.0


@pytest.mark.parametrize("call, response", [
    (lambda c: get_loan_transactions(c, 5), LOAN),
    (lambda c: get_savings_transactions(c, 7), SAVINGS),
], ids=["loan", "savings"])
def test_history_without_reversals_is_unchanged(call, response) -> None:
    active = {**response, "transactions": [t for t in response["transactions"] if not is_reversed(t)]}

    assert len(_ids(call(_client(active)))) == len(active["transactions"])


@pytest.mark.parametrize("transaction, expected", [
    ({"reversed": True}, True),            # savings transaction
    ({"manuallyReversed": True}, True),    # loan transaction
    ({"reversed": False, "manuallyReversed": False}, False),
    ({}, False),
])
def test_is_reversed_reads_either_flag(transaction, expected) -> None:
    assert is_reversed(transaction) is expected


@pytest.mark.parametrize("name, args, response, expected", [
    ("get_loan_transactions", {"loan_id": 5}, LOAN, [1, 2]),
    ("get_savings_transactions", {"account_id": 7}, SAVINGS, [11]),
])
def test_registered_tools_leave_out_reversed_transactions(name, args, response, expected) -> None:
    # The way an agent reaches these functions
    assert _ids(get_tool(name).handler(_client(response), **args)) == expected
