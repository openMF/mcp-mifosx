# Copyright since 2025 Mifos Initiative
# This Source Code Form is subject to the terms of the Mozilla Public
# License, v. 2.0. If a copy of the MPL was not distributed with this
# file, You can obtain one at http://mozilla.org/MPL/2.0/.

from typing import Any, Dict
from unittest.mock import patch

import pytest

from tools.domains.loans import update_loan
from tools.mcp_adapter import fineract_client


@pytest.fixture
def pending_loan():
    # A weekly flat-interest loan on a product other than the default. These
    # fields must not be reset when the caller changes only the principal.
    return {
        "loanProductId": 17,
        "clientId": 3,
        "status": {"value": "Submitted and pending approval"},
        "loanType": {"id": 1, "code": "accountType.individual", "value": "Individual"},
        "principal": 1000,
        "termFrequency": 12,
        "termPeriodFrequencyType": {"id": 1, "value": "Weeks"},
        "numberOfRepayments": 6,
        "repaymentEvery": 2,
        "repaymentFrequencyType": {"id": 1, "value": "Weeks"},
        "amortizationType": {"id": 0},
        "interestType": {"id": 1},
        "interestCalculationPeriodType": {"id": 0},
        "interestRatePerPeriod": 1.5,
        "timeline": {"submittedOnDate": [2026, 1, 2], "expectedDisbursementDate": [2026, 1, 3]},
    }


@pytest.mark.parametrize("changes, expected", [
    ({"principal": 2500}, {"locale": "en", "principal": "2500"}),
    ({"product_id": 17}, {"locale": "en", "productId": 17}),
    ({"months": 8}, {"locale": "en", "loanTermFrequency": 8, "loanTermFrequencyType": 2,
                     "numberOfRepayments": 8, "repaymentEvery": 1, "repaymentFrequencyType": 2}),
    ({"principal": 2500, "product_id": 17}, {"locale": "en", "principal": "2500", "productId": 17}),
])
def test_updates_only_requested_terms(pending_loan, changes, expected):
    with patch.object(fineract_client, "execute_get", return_value=pending_loan) as get, patch.object(
        fineract_client, "execute_put", return_value={"resourceId": 5}
    ) as put:
        assert update_loan.func(5, **changes) == {"resourceId": 5}
    # Only the loan is read: the product stays, so its terms are not loaded.
    get.assert_called_once_with("loans/5")
    # loanType is the one field Fineract requires on every modify.
    put.assert_called_once_with("loans/5", {**expected, "loanType": "individual"})


# Product 22 is 36% a year, declining balance. The loan is on product 17 at 1.5% flat a period.
NEW_PRODUCT_TEMPLATE: Dict[str, Any] = {
    "interestRatePerPeriod": 36,
    "interestRateFrequencyType": {"id": 3, "value": "Per year"},
    "interestType": {"id": 0, "value": "Declining Balance"},
    "amortizationType": {"id": 1, "value": "Equal installments"},
    "interestCalculationPeriodType": {"id": 1, "value": "Same as repayment period"},
    "transactionProcessingStrategyCode": "mifos-standard-strategy",
}
NEW_PRODUCT_TERMS: Dict[str, Any] = {
    "interestRatePerPeriod": 36,
    "interestRateFrequencyType": 3,
    "interestType": 0,
    "amortizationType": 1,
    "interestCalculationPeriodType": 1,
    "transactionProcessingStrategyCode": "mifos-standard-strategy",
}


@pytest.mark.parametrize("kind, template_query", [
    ("individual", "templateType=individual&clientId=3&productId=22"),
    ("group", "templateType=group&groupId=8&productId=22"),
    ("jlg", "templateType=jlg&clientId=3&groupId=8&productId=22"),
])
def test_a_new_product_brings_its_interest_terms(pending_loan: Dict[str, Any], kind: str, template_query: str) -> None:
    pending_loan["loanType"] = {"code": f"accountType.{kind}"}
    if kind != "individual":
        pending_loan["group"] = {"id": 8}
    if kind == "group":
        # Fineract leaves clientId out of a group loan.
        del pending_loan["clientId"]
    gets = {"loans/5": pending_loan, f"loans/template?{template_query}": NEW_PRODUCT_TEMPLATE}
    with patch.object(fineract_client, "execute_get", side_effect=gets.__getitem__), patch.object(
        fineract_client, "execute_put", return_value={"resourceId": 5}
    ) as put:
        assert update_loan.func(5, principal=2500, product_id=22) == {"resourceId": 5}
    payload = put.call_args.args[1]
    assert payload["productId"] == 22
    assert {name: payload.get(name) for name in NEW_PRODUCT_TERMS} == NEW_PRODUCT_TERMS
    assert payload["principal"] == "2500"
    assert payload["loanType"] == kind


def test_no_update_when_the_new_product_terms_cannot_be_read(pending_loan: Dict[str, Any]) -> None:
    gets = {
        "loans/5": pending_loan,
        "loans/template?templateType=individual&clientId=3&productId=22": {"error": "Error 404: not found"},
    }
    with patch.object(fineract_client, "execute_get", side_effect=gets.__getitem__), patch.object(
        fineract_client, "execute_put"
    ) as put:
        result = update_loan.func(5, product_id=22)
    assert "Could not load the terms of loan product 22" in result["error"]
    put.assert_not_called()


@pytest.mark.parametrize("code, expected", [
    ("accountType.individual", "individual"),
    ("accountType.group", "group"),
    ("accountType.jlg", "jlg"),
])
def test_sends_the_loan_type_the_loan_already_has(pending_loan, code, expected):
    pending_loan["loanType"] = {"id": 0, "code": code, "value": "ignored"}
    with patch.object(fineract_client, "execute_get", return_value=pending_loan), patch.object(
        fineract_client, "execute_put", return_value={"resourceId": 5}
    ) as put:
        update_loan.func(5, principal=2500)
    assert put.call_args.args[1]["loanType"] == expected


def test_update_passes_fineract_modify_validation(pending_loan):
    # LoanApplicationValidator.validateForModify rejects a body without loanType.
    def put(endpoint, payload):
        if not payload.get("loanType"):
            return {"error": "Validation Error: The parameter `loanType` is mandatory.", "status_code": 400}
        return {"resourceId": 5, "loanId": 5}

    with patch.object(fineract_client, "execute_get", return_value=pending_loan), patch.object(
        fineract_client, "execute_put", side_effect=put
    ):
        assert update_loan.func(5, principal=2500) == {"resourceId": 5, "loanId": 5}


def test_does_not_guess_a_loan_type_the_loan_does_not_report(pending_loan):
    del pending_loan["loanType"]
    with patch.object(fineract_client, "execute_get", return_value=pending_loan), patch.object(
        fineract_client, "execute_put", return_value={"resourceId": 5}
    ) as put:
        update_loan.func(5, principal=2500)
    put.assert_called_once_with("loans/5", {"locale": "en", "principal": "2500"})


def test_no_changes_does_not_write(pending_loan):
    with patch.object(fineract_client, "execute_get", return_value=pending_loan), patch.object(fineract_client, "execute_put") as put:
        assert "error" in update_loan.func(5)
    put.assert_not_called()


def test_active_loan_remains_uneditable(pending_loan):
    pending_loan["status"] = {"value": "Active"}
    with patch.object(fineract_client, "execute_get", return_value=pending_loan), patch.object(fineract_client, "execute_put") as put:
        assert "error" in update_loan.func(5, principal=2500)
    put.assert_not_called()


def test_fetch_error_is_preserved():
    error = {"error": "Connection failed"}
    with patch.object(fineract_client, "execute_get", return_value=error), patch.object(fineract_client, "execute_put") as put:
        assert update_loan.func(5, principal=2500) == error
    put.assert_not_called()
