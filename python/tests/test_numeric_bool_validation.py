import os
import sys

import pytest
from pydantic import TypeAdapter
from pydantic import ValidationError as PydanticValidationError

PYTHON_DIR = os.path.abspath(os.path.join(os.path.dirname(__file__), ".."))
if PYTHON_DIR not in sys.path:
    sys.path.insert(0, PYTHON_DIR)

import mcp_server  # noqa: E402
from core.validation_engine import ValidationError, validate_input  # noqa: E402
from tools.domains import clients, loans  # noqa: E402


@pytest.mark.parametrize(
    "tool_name,params",
    [
        ("update_existing_loan", {"loanId": True, "principal": 1000}),
        ("update_existing_loan", {"loanId": 1, "principal": True}),
        ("update_existing_loan", {"loanId": 1, "principal": float("nan")}),
        ("update_existing_loan", {"loanId": 1, "principal": float("inf")}),
        ("update_existing_loan", {"loanId": 1, "principal": -50}),
        ("update_existing_loan", {"loanId": 1, "months": True}),
        ("update_existing_loan", {"loanId": 1, "months": 0}),
        ("update_existing_loan", {"loanId": 1, "productId": True}),
        ("create_new_charge", {"name": "   ", "amount": 10}),
        ("create_new_charge", {"name": "Late fee", "amount": True}),
        ("create_new_charge", {"name": "Late fee", "amount": 0}),
        ("create_new_charge", {"name": "Late fee", "amount": float("nan")}),
        ("update_existing_charge", {"chargeId": True, "amount": 10}),
        ("update_existing_charge", {"chargeId": 1, "name": "   "}),
        ("update_existing_charge", {"chargeId": 1, "amount": -5}),
    ],
)
def test_validate_input_rejects_invalid_loan_and_charge_inputs(tool_name, params):
    with pytest.raises(ValidationError):
        validate_input(tool_name, params)


def test_validate_input_accepts_valid_loan_and_charge_inputs():
    validate_input("update_existing_loan", {"loanId": 1, "principal": 1500.0})
    validate_input("create_new_charge", {"name": "Late fee", "amount": 25.0})
    validate_input("update_existing_charge", {"chargeId": 2, "amount": 30.0})


def test_domain_tools_reject_bool_and_non_finite_without_http(monkeypatch):
    def fail_http(*args, **kwargs):
        raise AssertionError("HTTP client should not be called on invalid input")

    monkeypatch.setattr(loans.fineract_client, "execute_get", fail_http)
    monkeypatch.setattr(clients.fineract_client, "execute_get", fail_http)

    assert "error" in loans.update_loan.func(loan_id=True, principal=100)
    assert "error" in loans.update_loan.func(loan_id=1, principal=True)
    assert "error" in loans.update_loan.func(loan_id=1, principal=float("nan"))
    assert "error" in loans.update_loan.func(loan_id=1, principal=float("inf"))
    assert "error" in loans.update_loan.func(loan_id=1, principal=10**400)
    assert "error" in loans.update_loan.func(loan_id=1, months=True)
    assert "error" in loans.update_loan.func(loan_id=1, product_id=True)
    assert "error" in loans.delete_loan.func(loan_id=True)
    assert "error" in clients.update_client.func(client_id=True, firstname="Ada")
    assert "error" in clients.delete_client.func(client_id=True)


@pytest.mark.parametrize(
    "tool_obj,kwargs",
    [
        (mcp_server.update_existing_client, {"clientId": True}),
        (mcp_server.delete_client_profile, {"clientId": True}),
        (mcp_server.update_existing_loan, {"loanId": True}),
        (mcp_server.update_existing_loan, {"loanId": 1, "principal": True}),
        (mcp_server.update_existing_loan, {"loanId": 1, "months": True}),
        (mcp_server.update_existing_loan, {"loanId": 1, "productId": True}),
        (mcp_server.delete_loan_app, {"loanId": True}),
        (mcp_server.create_new_charge, {"name": "Fee", "amount": True}),
        (mcp_server.update_existing_charge, {"chargeId": True}),
        (mcp_server.update_existing_charge, {"chargeId": 1, "amount": True}),
    ],
)
def test_mcp_tool_annotations_reject_bool_before_coercion(tool_obj, kwargs):
    fn = getattr(tool_obj, "fn", tool_obj)
    adapter = TypeAdapter(fn)
    with pytest.raises(PydanticValidationError):
        adapter.validate_python(kwargs)


def test_mcp_tool_annotations_accept_int_for_strict_float(monkeypatch):
    monkeypatch.setattr(mcp_server.create_charge_domain, "func", lambda *args: {"resourceId": 1})
    fn = getattr(mcp_server.create_new_charge, "fn", mcp_server.create_new_charge)
    adapter = TypeAdapter(fn)
    result = adapter.validate_python({"name": "Fee", "amount": 100})
    assert result == {"resourceId": 1}
