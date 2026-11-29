# Copyright since 2025 Mifos Initiative
# SPDX-License-Identifier: MPL-2.0

"""Tests for the charge id on ``apply_savings_charge``.

Charge ids are tenant data: Fineract's ``SavingsAccountChargeDataValidator`` only
checks that ``chargeId`` is a positive number, so a guessed id books the fee as
whatever charge has that id on the tenant. The Python server stopped guessing in
#648; these tests check the agent-skill does the same.

Run: pytest agent-skill/tests/test_savings_charge.py -v
"""

import json
from typing import Any

import httpx
import pytest
from fineract_skill import client as client_module
from fineract_skill import get_tool
from fineract_skill.client import FineractClient
from fineract_skill.domains.savings import apply_savings_charge

BASE_URL = "https://fineract.example/fineract-provider/api/v1"


def _charge(charge_id: int, name: str, applies_to: str, time_type: str, active: bool = True) -> dict[str, Any]:
    return {
        "id": charge_id,
        "name": name,
        "amount": 15.0,
        "active": active,
        "chargeAppliesTo": {"value": applies_to},
        "chargeTimeType": {"value": time_type},
    }


CHARGES = [
    _charge(1, "Loan processing fee", "Loan", "Disbursement"),
    _charge(2, "Monthly maintenance", "Savings", "Monthly Fee"),
    _charge(3, "Statement fee", "Savings", "Specified due date"),
    _charge(4, "Old statement fee", "Savings", "Specified due date", active=False),
]


@pytest.fixture
def posted() -> list[dict[str, Any]]:
    """The payloads of every POST made during a test."""
    return []


@pytest.fixture
def charges() -> list[dict[str, Any]]:
    """What GET charges answers; a test can empty it."""
    return list(CHARGES)


@pytest.fixture
def fineract(
    monkeypatch: pytest.MonkeyPatch, posted: list[dict[str, Any]], charges: list[dict[str, Any]]
) -> FineractClient:
    """A client whose POSTs are recorded and answered by a fake Fineract."""
    real_client = httpx.Client

    def handler(request: httpx.Request) -> httpx.Response:
        if request.method == "POST":
            posted.append(json.loads(request.content) if request.content else {})
            return httpx.Response(200, json={"resourceId": 1})
        if request.url.path.endswith("/charges"):
            return httpx.Response(200, json=charges)
        return httpx.Response(404, json={})

    monkeypatch.setattr(client_module.httpx, "Client", lambda **kw: real_client(transport=httpx.MockTransport(handler), **kw))
    return FineractClient(base_url=BASE_URL, username="mifos", password="password")


def test_without_a_charge_id_nothing_is_posted(fineract: FineractClient, posted: list[dict[str, Any]]) -> None:
    result = apply_savings_charge(fineract, 7, 15.0)

    assert result["ok"] is False
    assert posted == []


def test_the_error_lists_only_active_savings_charges_with_a_due_date(fineract: FineractClient) -> None:
    result = apply_savings_charge(fineract, 7, 15.0)

    assert "3 = Statement fee (15.0)" in result["error"]
    assert result["savings_charges"] == [{"id": 3, "name": "Statement fee", "amount": 15.0}]


def test_with_no_charge_that_fits_the_error_says_so(
    fineract: FineractClient, posted: list[dict[str, Any]], charges: list[dict[str, Any]]
) -> None:
    charges.clear()

    result = apply_savings_charge(fineract, 7, 15.0)

    assert result == {
        "ok": False,
        "error": "charge_id is required, but no active savings charge with a specified due date exists.",
    }
    assert posted == []


def test_the_given_charge_id_is_the_one_posted(fineract: FineractClient, posted: list[dict[str, Any]]) -> None:
    result = apply_savings_charge(fineract, 7, 15.0, charge_id=3)

    assert result["ok"] is True
    assert posted[0]["chargeId"] == 3
    assert posted[0]["amount"] == 15.0


def test_the_tool_spec_has_no_default_charge_id() -> None:
    param = next(p for p in get_tool("apply_savings_charge").parameters if p.name == "charge_id")

    assert param.default is None
