# Copyright since 2025 Mifos Initiative
# SPDX-License-Identifier: MPL-2.0

"""Tests for creating loans and savings accounts without a product id.

create_loan, create_group_loan and create_savings_account used product 1 whenever
no product_id was given, and the tool registry told agents that 1 was the default.
Fineract has no default product (LoanApplicationValidator and
SavingsAccountDataValidator check productId with notNull()), and product ids are
tenant data, so product 1 is either missing or an arbitrary product. Without a
product_id nothing is created now, and the tenant's products are returned so the
agent can ask the user which one applies. The Python MCP server made the same
change for AI-269 (#668).

Run: pytest agent-skill/tests/test_product_required.py -v
"""

from unittest.mock import MagicMock

import pytest
from fineract_skill import get_tool
from fineract_skill.client import FineractClient, FineractError
from fineract_skill.domains.loans import create_group_loan, create_loan
from fineract_skill.domains.savings import create_savings_account
from fineract_skill.tools import get_mcp_tools, get_openai_tools

LOAN_PRODUCTS = [
    {"id": 3, "name": "Small Business Loan", "currency": {"code": "MXN"}},
    {"id": 7, "name": "Agriculture Loan", "currency": {"code": "MXN"}},
]
SAVINGS_PRODUCTS = [
    {"id": 2, "name": "Basic Savings", "currency": {"code": "USD"}},
    {"id": 5, "name": "Student Savings", "currency": {"code": "USD"}},
]

# (tool name, how to call the domain function without a product, products endpoint, products, result key, kind)
CASES = [
    ("create_loan", lambda c, **kw: create_loan(c, 42, 5000.0, 12, **kw), "loanproducts", LOAN_PRODUCTS, "loan_products", "loan"),
    ("create_group_loan", lambda c, **kw: create_group_loan(c, 9, 10000.0, 24, **kw), "loanproducts", LOAN_PRODUCTS, "loan_products", "loan"),
    ("create_savings_account", lambda c, **kw: create_savings_account(c, 42, **kw), "savingsproducts", SAVINGS_PRODUCTS, "savings_products", "savings"),
]
IDS = [case[0] for case in CASES]


def _client(products_response=None, products_error=None) -> MagicMock:
    """A FineractClient stand-in: get() answers the products list, post() records writes."""
    client = MagicMock(spec=FineractClient)
    client.get.side_effect = products_error if products_error else (lambda endpoint, params=None: products_response)
    client.post.return_value = {"resourceId": 101}
    return client


@pytest.mark.parametrize("name, call, endpoint, products, key, kind", CASES, ids=IDS)
def test_without_a_product_nothing_is_created_and_the_products_are_listed(name, call, endpoint, products, key, kind) -> None:
    client = _client(products)

    result = call(client)

    client.post.assert_not_called()
    client.get.assert_called_once_with(endpoint)
    assert result["ok"] is False
    assert f"product_id is required for a new {kind} account" in result["error"]
    # An agent may only see the message, so the choices have to be spelled out in it
    listed = "; ".join(f"{p['id']} = {p['name']}" for p in products)
    assert listed in result["error"]
    assert result[key] == [{"id": p["id"], "name": p["name"]} for p in products]


@pytest.mark.parametrize("name, call, endpoint, products, key, kind", CASES, ids=IDS)
def test_the_given_product_is_the_one_sent(name, call, endpoint, products, key, kind) -> None:
    client = _client(products)

    result = call(client, product_id=products[1]["id"])

    assert result == {"ok": True, "data": {"resourceId": 101}}
    client.get.assert_not_called()
    sent = client.post.call_args.args[1]
    assert sent["productId"] == products[1]["id"]


@pytest.mark.parametrize("name, call, endpoint, products, key, kind", CASES, ids=IDS)
def test_registered_tool_called_with_only_the_required_arguments_creates_nothing(name, call, endpoint, products, key, kind) -> None:
    # This is how an agent calls a tool when it follows the schema and leaves optional fields out
    client = _client(products)
    required = {
        "create_loan": {"client_id": 42, "principal": 5000.0, "months": 12},
        "create_group_loan": {"group_id": 9, "principal": 10000.0, "months": 24},
        "create_savings_account": {"client_id": 42},
    }[name]

    result = get_tool(name).handler(client, **required)

    client.post.assert_not_called()
    assert result["ok"] is False and result[key]


@pytest.mark.parametrize("name, call, endpoint, products, key, kind", CASES, ids=IDS)
def test_products_that_cannot_be_loaded_are_reported(name, call, endpoint, products, key, kind) -> None:
    client = _client(products_error=FineractError(500, "Internal server error"))

    result = call(client)

    client.post.assert_not_called()
    assert result["ok"] is False
    assert f"the {kind} products could not be loaded: HTTP 500: Internal server error" in result["error"]


@pytest.mark.parametrize("name, call, endpoint, products, key, kind", CASES, ids=IDS)
def test_a_response_that_is_not_a_list_is_a_failed_load(name, call, endpoint, products, key, kind) -> None:
    # FineractClient returns the raw text when a response is not JSON, e.g. a proxy's HTML error page
    client = _client("<html><body>502 Bad Gateway</body></html>")

    result = call(client)

    client.post.assert_not_called()
    assert result["ok"] is False
    assert f"the {kind} products could not be loaded" in result["error"]
    # Telling the user to add a product would send them after a problem they do not have
    assert "no " + kind + " products are configured" not in result["error"]


@pytest.mark.parametrize("name, call, endpoint, products, key, kind", CASES, ids=IDS)
def test_a_tenant_without_products_is_told_to_add_one(name, call, endpoint, products, key, kind) -> None:
    client = _client([])

    result = call(client)

    client.post.assert_not_called()
    assert result["ok"] is False
    assert f"no {kind} products are configured" in result["error"]


@pytest.mark.parametrize("name", IDS)
def test_schemas_do_not_offer_product_1_as_a_default(name) -> None:
    openai = {t["function"]["name"]: t["function"]["parameters"] for t in get_openai_tools()}[name]
    mcp = {t["name"]: t["inputSchema"] for t in get_mcp_tools()}[name]
    for schema in (openai, mcp):
        assert "default" not in schema["properties"]["product_id"]
        # Left optional on purpose: leaving it out is how an agent gets the list to ask from
        assert "product_id" not in schema["required"]
