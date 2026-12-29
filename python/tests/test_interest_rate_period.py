# Copyright since 2026 Mifos Initiative
# This Source Code Form is subject to the terms of the Mozilla Public
# License, v. 2.0. If a copy of the MPL was not distributed with this
# file, You can obtain one at http://mozilla.org/MPL/2.0/.

from typing import Any, Callable
from unittest.mock import patch

import mcp_server
from tools.domains.loans import get_loan_history
from tools.mcp_adapter import fineract_client

# What Fineract sends for a product of 1% a month (12% a year).
MONTHLY_RATE = {
    "id": 1,
    "interestRatePerPeriod": 1.0,
    "interestRateFrequencyType": {"id": 2, "code": "interestRateFrequency.periodFrequencyType.months", "value": "Per month"},
    "annualInterestRate": 12.0,
}


def _tool(name: str) -> Callable[..., Any]:
    tool = getattr(mcp_server, name)
    return getattr(tool, "fn", tool)


def test_loan_product_list_says_the_rate_is_per_month() -> None:
    with patch.object(fineract_client, "execute_get", return_value=[MONTHLY_RATE]):
        product = _tool("list_available_loan_products")()["loanProducts"][0]

    assert product["interestRate_pct"] == 1.0
    assert product["interestRateFrequency"] == "Per month"
    assert product["annualInterestRate_pct"] == 12.0


def test_loan_product_details_say_the_rate_is_per_month() -> None:
    with patch.object(fineract_client, "execute_get", return_value=MONTHLY_RATE):
        product = _tool("get_loan_product_details")(productId=1)

    assert product["interestRate_pct"] == 1.0
    assert product["interestRateFrequency"] == "Per month"
    assert product["annualInterestRate_pct"] == 12.0


def test_loan_history_says_the_rate_is_per_month() -> None:
    with patch.object(fineract_client, "execute_get", return_value=MONTHLY_RATE):
        history = get_loan_history.func(9)

    assert history["interestRate"] == 1.0
    assert history["interestRateFrequency"] == "Per month"
    assert history["annualInterestRate"] == 12.0


def test_loan_details_say_the_rate_is_annual() -> None:
    with patch.object(fineract_client, "execute_get", return_value=MONTHLY_RATE):
        loan = _tool("get_loan")(loanId=9)["data"]

    assert loan["interestRate_pct"] == 12.0
    assert loan["annualInterestRate_pct"] == 12.0
