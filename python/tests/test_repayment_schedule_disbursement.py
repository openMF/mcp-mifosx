# Copyright since 2025 Mifos Initiative
# This Source Code Form is subject to the terms of the Mozilla Public
# License, v. 2.0. If a copy of the MPL was not distributed with this
# file, You can obtain one at http://mozilla.org/MPL/2.0/.

from unittest.mock import patch

import mcp_server
from tools.mcp_adapter import fineract_client


def _schedule(periods: list) -> dict:
    fn = getattr(mcp_server.get_repayment_sched, "fn", mcp_server.get_repayment_sched)
    with patch.object(fineract_client, "execute_get", return_value={"repaymentSchedule": {"periods": periods}}):
        return fn(loanId=31)


def test_fee_at_disbursement_is_in_the_schedule() -> None:
    # Loan 31 on a local Fineract: 1000 with a fee of 15 at disbursement. Fineract puts the fee
    # on the disbursement row, which has no period number.
    result = _schedule([
        {"dueDate": [2026, 12, 30], "principalDisbursed": 1000.0, "feeChargesDue": 15.0,
         "totalDueForPeriod": 15.0, "totalOutstandingForPeriod": 15.0},
        {"period": 1, "dueDate": [2027, 1, 30], "principalDue": 83.33, "interestDue": 10.0,
         "feeChargesDue": 0, "totalDueForPeriod": 93.33, "complete": False},
    ])
    disbursement, first = result["periods"]
    assert disbursement["period"] is None
    assert disbursement["dueDate"] == "30 December 2026"
    assert disbursement["feesDue"] == 15.0 and disbursement["totalDue"] == 15.0
    assert disbursement["principalDue"] == 0
    assert disbursement["isComplete"] is False
    assert first["period"] == 1 and first["isComplete"] is False


def test_fee_paid_at_disbursement_is_complete() -> None:
    # After the disbursement the fee is paid. Fineract sends no "complete" on this row.
    result = _schedule([
        {"dueDate": [2026, 12, 30], "principalDisbursed": 1000.0, "feeChargesDue": 15.0, "feeChargesPaid": 15.0,
         "totalDueForPeriod": 15.0, "totalPaidForPeriod": 15.0},
        {"period": 1, "dueDate": [2027, 1, 30], "principalDue": 83.33, "totalDueForPeriod": 93.33, "complete": False},
    ])
    disbursement, first = result["periods"]
    assert disbursement["totalPaid"] == 15.0
    assert disbursement["isComplete"] is True
    assert first["isComplete"] is False


def test_disbursement_row_with_nothing_due_is_still_left_out() -> None:
    # A tranche row of a multi-disbursal loan can come with a negative fee, from a Fineract
    # read bug when a tranche has two tranche fees. It is left out, as before.
    result = _schedule([
        {"dueDate": [2026, 12, 30], "principalDisbursed": 1000.0, "feeChargesDue": 0, "totalDueForPeriod": 0},
        {"period": 1, "dueDate": [2027, 1, 30], "principalDue": 500.0, "totalDueForPeriod": 500.0, "complete": False},
        {"dueDate": [2027, 2, 15], "principalDisbursed": 500.0, "feeChargesDue": -5.0, "totalDueForPeriod": -5.0},
    ])
    assert [p["period"] for p in result["periods"]] == [1]
