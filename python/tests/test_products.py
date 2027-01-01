# Copyright since 2026 Mifos Initiative
# This Source Code Form is subject to the terms of the Mozilla Public
# License, v. 2.0. If a copy of the MPL was not distributed with this
# file, You can obtain one at http://mozilla.org/MPL/2.0/.

"""Null-safety and malformed-response tests for loan and savings product tools."""

from typing import Any
from unittest.mock import patch

import pytest

from tools.domains import products
from tools.mcp_adapter import fineract_client


def test_list_loan_products_valid_response() -> None:
    payload = [
        {
            "id": 3,
            "name": "Small Business Loan",
            "shortName": "SBL",
            "currency": {"code": "USD"},
            "minPrincipal": 1000,
            "maxPrincipal": 50000,
            "principal": 10000,
            "interestRatePerPeriod": 12.5,
            "minInterestRatePerPeriod": 10.0,
            "maxInterestRatePerPeriod": 15.0,
            "repaymentEvery": 1,
            "repaymentFrequencyType": {"value": "Months"},
            "numberOfRepayments": 12,
        }
    ]
    with patch.object(fineract_client, "execute_get", return_value=payload):
        result = products.list_loan_products.func()

    assert result == {
        "loanProducts": [
            {
                "productId": 3,
                "name": "Small Business Loan",
                "shortName": "SBL",
                "currency": "USD",
                "minPrincipal": 1000,
                "maxPrincipal": 50000,
                "defaultPrincipal": 10000,
                "interestRate_pct": 12.5,
                "minInterestRate_pct": 10.0,
                "maxInterestRate_pct": 15.0,
                "repaymentEvery": 1,
                "repaymentFrequency": "Months",
                "numberOfRepayments": 12,
            }
        ]
    }


def test_list_loan_products_handles_null_nested_fields() -> None:
    payload = [
        {
            "id": 4,
            "name": "Null Fields Loan",
            "shortName": "NFL",
            "currency": None,
            "repaymentFrequencyType": None,
        }
    ]
    with patch.object(fineract_client, "execute_get", return_value=payload):
        result = products.list_loan_products.func()

    item = result["loanProducts"][0]
    assert item["productId"] == 4
    assert item["currency"] is None
    assert item["repaymentFrequency"] is None


def test_get_loan_product_valid_response() -> None:
    payload = {
        "id": 3,
        "name": "Small Business Loan",
        "shortName": "SBL",
        "description": "Working capital loan",
        "currency": {"code": "USD"},
        "principal": 10000,
        "minPrincipal": 1000,
        "maxPrincipal": 50000,
        "interestRatePerPeriod": 12.5,
        "minInterestRatePerPeriod": 10.0,
        "maxInterestRatePerPeriod": 15.0,
        "interestType": {"value": "Declining Balance"},
        "amortizationType": {"value": "Equal installments"},
        "repaymentEvery": 1,
        "repaymentFrequencyType": {"value": "Months"},
        "numberOfRepayments": 12,
        "charges": [{"id": 7, "name": "Late Fee", "amount": 25.0}],
    }
    with patch.object(fineract_client, "execute_get", return_value=payload):
        result = products.get_loan_product.func(3)

    assert result["productId"] == 3
    assert result["currency"] == "USD"
    assert result["interestType"] == "Declining Balance"
    assert result["amortizationType"] == "Equal installments"
    assert result["repaymentFrequency"] == "Months"
    assert result["charges"] == [{"chargeId": 7, "name": "Late Fee", "amount": 25.0}]


def test_get_loan_product_handles_null_fields() -> None:
    payload = {
        "id": 5,
        "name": "Minimal Loan",
        "shortName": "ML",
        "currency": None,
        "interestType": None,
        "amortizationType": None,
        "repaymentFrequencyType": None,
        "charges": None,
    }
    with patch.object(fineract_client, "execute_get", return_value=payload):
        result = products.get_loan_product.func(5)

    assert result["productId"] == 5
    assert result["currency"] is None
    assert result["interestType"] is None
    assert result["amortizationType"] is None
    assert result["repaymentFrequency"] is None
    assert result["charges"] == []


def test_list_savings_products_valid_response() -> None:
    payload = [
        {
            "id": 2,
            "name": "Basic Savings",
            "shortName": "BS",
            "currency": {"code": "EUR"},
            "nominalAnnualInterestRate": 4.0,
            "minRequiredOpeningBalance": 50.0,
            "withdrawalFeeForTransfers": False,
        }
    ]
    with patch.object(fineract_client, "execute_get", return_value=payload):
        result = products.list_savings_products.func()

    assert result == {
        "savingsProducts": [
            {
                "productId": 2,
                "name": "Basic Savings",
                "shortName": "BS",
                "currency": "EUR",
                "nominalAnnualInterestRate": 4.0,
                "minRequiredOpeningBalance": 50.0,
                "withdrawalFeeForTransfers": False,
            }
        ]
    }


def test_list_savings_products_handles_null_currency() -> None:
    payload = [{"id": 6, "name": "No Currency Savings", "shortName": "NCS", "currency": None}]
    with patch.object(fineract_client, "execute_get", return_value=payload):
        result = products.list_savings_products.func()

    item = result["savingsProducts"][0]
    assert item["productId"] == 6
    assert item["currency"] is None


def test_get_savings_product_valid_response() -> None:
    payload = {
        "id": 2,
        "name": "Basic Savings",
        "shortName": "BS",
        "description": "Everyday savings",
        "currency": {"code": "EUR"},
        "nominalAnnualInterestRate": 4.0,
        "interestCompoundingPeriodType": {"value": "Monthly"},
        "interestPostingPeriodType": {"value": "Quarterly"},
        "interestCalculationType": {"value": "Daily Balance"},
        "minRequiredOpeningBalance": 50.0,
        "lockinPeriodFrequency": 3,
        "lockinPeriodFrequencyType": {"value": "Months"},
        "withdrawalFeeForTransfers": False,
        "charges": [{"id": 9, "name": "Account Fee", "amount": 5.0}],
    }
    with patch.object(fineract_client, "execute_get", return_value=payload):
        result = products.get_savings_product.func(2)

    assert result["productId"] == 2
    assert result["currency"] == "EUR"
    assert result["interestCompoundingPeriod"] == "Monthly"
    assert result["interestPostingPeriod"] == "Quarterly"
    assert result["interestCalculationType"] == "Daily Balance"
    assert result["lockinPeriodFrequency"] == 3
    assert result["lockinPeriodFrequencyType"] == "Months"
    assert result["charges"] == [{"chargeId": 9, "name": "Account Fee", "amount": 5.0}]


def test_get_savings_product_handles_null_fields() -> None:
    payload = {
        "id": 8,
        "name": "Flexible Savings",
        "shortName": "FS",
        "currency": None,
        "interestCompoundingPeriodType": None,
        "interestPostingPeriodType": None,
        "interestCalculationType": None,
        "lockinPeriodFrequency": None,
        "lockinPeriodFrequencyType": None,
        "charges": None,
    }
    with patch.object(fineract_client, "execute_get", return_value=payload):
        result = products.get_savings_product.func(8)

    assert result["productId"] == 8
    assert result["currency"] is None
    assert result["interestCompoundingPeriod"] is None
    assert result["interestPostingPeriod"] is None
    assert result["interestCalculationType"] is None
    assert result["lockinPeriodFrequency"] is None
    assert result["lockinPeriodFrequencyType"] is None
    assert result["charges"] == []


@pytest.mark.parametrize(
    "tool_fn,key",
    [
        (products.list_loan_products.func, "loanProducts"),
        (products.list_savings_products.func, "savingsProducts"),
    ],
)
def test_list_products_handles_null_page_items(tool_fn: Any, key: str) -> None:
    with patch.object(fineract_client, "execute_get", return_value={"pageItems": None}):
        assert tool_fn() == {key: []}


@pytest.mark.parametrize("bad_response", [None, "unexpected", 123, {"pageItems": "invalid"}])
def test_list_loan_products_malformed_responses_return_error(bad_response: Any) -> None:
    with patch.object(fineract_client, "execute_get", return_value=bad_response):
        result = products.list_loan_products.func()

    assert isinstance(result, dict)
    assert "error" in result


@pytest.mark.parametrize("bad_response", [None, "unexpected", 123, {"pageItems": "invalid"}])
def test_list_savings_products_malformed_responses_return_error(bad_response: Any) -> None:
    with patch.object(fineract_client, "execute_get", return_value=bad_response):
        result = products.list_savings_products.func()

    assert isinstance(result, dict)
    assert "error" in result


def test_list_products_propagates_error_dict() -> None:
    err = {"error": "Connection failed", "status_code": 503}
    with patch.object(fineract_client, "execute_get", return_value=err):
        assert products.list_loan_products.func() == err
        assert products.list_savings_products.func() == err


@pytest.mark.parametrize("bad_response", [None, [], "unexpected"])
def test_get_loan_product_malformed_responses_return_error(bad_response: Any) -> None:
    with patch.object(fineract_client, "execute_get", return_value=bad_response):
        result = products.get_loan_product.func(10)

    assert isinstance(result, dict)
    assert "error" in result


@pytest.mark.parametrize("bad_response", [None, [], "unexpected"])
def test_get_savings_product_malformed_responses_return_error(bad_response: Any) -> None:
    with patch.object(fineract_client, "execute_get", return_value=bad_response):
        result = products.get_savings_product.func(11)

    assert isinstance(result, dict)
    assert "error" in result


def test_get_product_propagates_error_dict() -> None:
    err = {"error": "Not found", "status_code": 404}
    with patch.object(fineract_client, "execute_get", return_value=err):
        assert products.get_loan_product.func(99) == err
        assert products.get_savings_product.func(99) == err
