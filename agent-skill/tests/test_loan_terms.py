# Copyright since 2025 Mifos Initiative
# SPDX-License-Identifier: MPL-2.0

"""Tests that a new loan takes its interest terms from its loan product.

Fineract prices a loan by the terms in the create request. The skill used to send
1.5% declining balance for every product, so a product at 24% a year gave a loan
at 1.5% a year.

Run: pytest agent-skill/tests/test_loan_terms.py -v
"""

import json
from typing import Any

import httpx
import pytest
from fineract_skill import client as client_module
from fineract_skill.client import FineractClient
from fineract_skill.domains.loans import create_group_loan, create_loan

BASE_URL = "https://fineract.example/fineract-provider/api/v1"

# What GET loans/template gives for a product at 24% a year, flat, interest by day.
PRODUCT_TEMPLATE = {
    "interestRatePerPeriod": 24.0,
    "interestRateFrequencyType": {"id": 3, "code": "interestRateFrequency.periodFrequencyType.years", "value": "Per year"},
    "interestType": {"id": 1, "code": "interestType.flat", "value": "Flat"},
    "amortizationType": {"id": 1, "code": "amortizationType.equal.installments", "value": "Equal installments"},
    "interestCalculationPeriodType": {"id": 0, "code": "interestCalculationPeriodType.daily", "value": "Daily"},
    "transactionProcessingStrategyCode": "due-penalty-fee-interest-principal-in-advance-principal-penalty-fee-interest-strategy",
}

PRODUCT_TERMS = {
    "interestRatePerPeriod": 24.0,
    "interestType": 1,
    "amortizationType": 1,
    "interestCalculationPeriodType": 0,
    "transactionProcessingStrategyCode": "due-penalty-fee-interest-principal-in-advance-principal-penalty-fee-interest-strategy",
}


def fake_fineract(monkeypatch: pytest.MonkeyPatch, template: httpx.Response) -> tuple[FineractClient, list[str], list[dict[str, Any]]]:
    """A client on a fake Fineract that answers the loan template with ``template``."""
    real_client = httpx.Client
    read: list[str] = []
    posted: list[dict[str, Any]] = []

    def handler(request: httpx.Request) -> httpx.Response:
        if request.method == "POST":
            posted.append(json.loads(request.content))
            return httpx.Response(200, json={"resourceId": 19})
        if request.url.path.endswith("loans/template"):
            read.append(str(request.url.query, "ascii"))
            return template
        return httpx.Response(404, json={})

    monkeypatch.setattr(client_module.httpx, "Client", lambda **kw: real_client(transport=httpx.MockTransport(handler), **kw))
    return FineractClient(base_url=BASE_URL, username="mifos", password="password"), read, posted


@pytest.mark.parametrize("create, owner, query", [
    (create_loan, 5, "templateType=individual&clientId=5&productId=7"),
    (create_group_loan, 2, "templateType=group&groupId=2&productId=7"),
])
def test_a_new_loan_takes_the_terms_of_its_product(monkeypatch: pytest.MonkeyPatch, create, owner: int, query: str) -> None:
    fineract, read, posted = fake_fineract(monkeypatch, httpx.Response(200, json=PRODUCT_TEMPLATE))

    assert create(fineract, owner, 1000.0, 12, product_id=7) == {"ok": True, "data": {"resourceId": 19}}

    assert read == [query]
    [payload] = posted
    assert {name: payload.get(name) for name in PRODUCT_TERMS} == PRODUCT_TERMS
    assert payload["productId"] == 7


@pytest.mark.parametrize("template, reason", [
    (httpx.Response(404, json={"developerMessage": "Loan product with identifier 7 does not exist"}), "HTTP 404"),
    # A proxy can answer with a page that is not JSON.
    (httpx.Response(200, text="<html>Bad gateway</html>"), "Fineract did not return a loan template."),
])
def test_nothing_is_created_when_the_product_terms_cannot_be_read(monkeypatch: pytest.MonkeyPatch, template: httpx.Response, reason: str) -> None:
    fineract, _, posted = fake_fineract(monkeypatch, template)

    result = create_loan(fineract, 5, 1000.0, 12, product_id=7)

    assert result["ok"] is False
    assert result["error"].startswith(f"Could not load the terms of loan product 7: {reason}")
    assert posted == []


def test_nothing_is_created_when_the_product_has_no_rate(monkeypatch: pytest.MonkeyPatch) -> None:
    template = {name: value for name, value in PRODUCT_TEMPLATE.items() if name != "interestRatePerPeriod"}
    fineract, _, posted = fake_fineract(monkeypatch, httpx.Response(200, json=template))

    result = create_group_loan(fineract, 2, 1000.0, 12, product_id=7)

    assert result == {"ok": False, "error": "Loan product 7 has no default for: interestRatePerPeriod."}
    assert posted == []
