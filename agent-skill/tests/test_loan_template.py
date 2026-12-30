# Copyright since 2025 Mifos Initiative
# SPDX-License-Identifier: MPL-2.0

"""Tests for get_loan_template, which the agent is told to use before creating a loan.

Fineract's ``LoansApiResource.template`` throws ``LoanTemplateTypeRequiredException``
(HTTP 403, "Loan template type must be provided") when the request has no
``templateType``, with or without a ``productId``. The fake Fineract below does the same.

Run: pytest agent-skill/tests/test_loan_template.py -v
"""

import httpx
import pytest
from fineract_skill import client as client_module
from fineract_skill.client import FineractClient
from fineract_skill.domains.loans import get_loan_template

BASE_URL = "https://fineract.example/fineract-provider/api/v1"

TEMPLATE = {"clientId": 5, "clientName": "Jane Doe", "productOptions": [{"id": 4, "name": "Personal Loan"}]}


@pytest.fixture
def asked() -> list[dict[str, str]]:
    """The query of every loans/template request made during a test."""
    return []


@pytest.fixture
def fineract(monkeypatch: pytest.MonkeyPatch, asked: list[dict[str, str]]) -> FineractClient:
    """A client whose requests are answered by a fake Fineract."""
    real_client = httpx.Client

    def handler(request: httpx.Request) -> httpx.Response:
        if request.method == "GET" and request.url.path.endswith("loans/template"):
            query = dict(request.url.params)
            asked.append(query)
            if "templateType" not in query:
                return httpx.Response(
                    403,
                    json={
                        "httpStatusCode": "403",
                        "defaultUserMessage": "Errors contain reason for domain rule violation.",
                        "errors": [{"defaultUserMessage": "Loan template type must be provided"}],
                    },
                )
            return httpx.Response(200, json=TEMPLATE)
        return httpx.Response(404, json={})

    monkeypatch.setattr(client_module.httpx, "Client", lambda **kw: real_client(transport=httpx.MockTransport(handler), **kw))
    return FineractClient(base_url=BASE_URL, username="mifos", password="password")


def test_the_template_of_a_client_is_returned(fineract: FineractClient, asked: list[dict[str, str]]) -> None:
    result = get_loan_template(fineract, 5)

    assert result == {"ok": True, "data": TEMPLATE}
    assert asked == [{"templateType": "individual", "clientId": "5"}]


def test_the_product_is_sent_with_the_template_type(fineract: FineractClient, asked: list[dict[str, str]]) -> None:
    result = get_loan_template(fineract, 5, product_id=4)

    assert result["ok"] is True
    assert asked == [{"templateType": "individual", "clientId": "5", "productId": "4"}]
