
import pytest

from core.validation_engine import ValidationError, validate_input


@pytest.mark.parametrize("params", [
    {"loanId": True},
    {"loanId": -1},
    {"loanId": 0},
    {"loanId": 5, "principal": True},
    {"loanId": 5, "principal": float("nan")},
    {"loanId": 5, "principal": float("inf")},
    {"loanId": 5, "principal": -100},
    {"loanId": 5, "months": False},
    {"loanId": 5, "months": 0},
    {"loanId": 5, "productId": True},
    {"loanId": 5, "productId": 0},
])
def test_update_existing_loan_rejects_invalid_inputs(params):
    with pytest.raises(ValidationError):
        validate_input("update_existing_loan", params)


@pytest.mark.parametrize("params", [
    {"name": "", "amount": 10},
    {"name": "   ", "amount": 10},
    {"name": "Late fee", "amount": True},
    {"name": "Late fee", "amount": 0},
    {"name": "Late fee", "amount": -10},
    {"name": "Late fee", "amount": float("nan")},
    {"name": "Late fee", "amount": float("inf")},
])
def test_create_new_charge_rejects_invalid_inputs(params):
    with pytest.raises(ValidationError):
        validate_input("create_new_charge", params)


@pytest.mark.parametrize("params", [
    {"chargeId": True},
    {"chargeId": 0},
    {"chargeId": -1},
    {"chargeId": 5, "name": ""},
    {"chargeId": 5, "name": "   "},
    {"chargeId": 5, "amount": True},
    {"chargeId": 5, "amount": 0},
    {"chargeId": 5, "amount": -10},
    {"chargeId": 5, "amount": float("nan")},
    {"chargeId": 5, "amount": float("inf")},
])
def test_update_existing_charge_rejects_invalid_inputs(params):
    with pytest.raises(ValidationError):
        validate_input("update_existing_charge", params)


def test_update_existing_loan_allows_partial_updates():
    validate_input("update_existing_loan", {"loanId": 5, "principal": 2500})
    validate_input("update_existing_loan", {"loanId": 5, "months": 12})
    validate_input("update_existing_loan", {"loanId": 5, "productId": 10})


def test_update_existing_charge_allows_optional_fields():
    validate_input("update_existing_charge", {"chargeId": 5})
    validate_input("update_existing_charge", {"chargeId": 5, "name": "Late fee"})
    validate_input("update_existing_charge", {"chargeId": 5, "amount": 20})
