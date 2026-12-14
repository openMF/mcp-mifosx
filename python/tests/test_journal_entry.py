# Copyright since 2025 Mifos Initiative
# This Source Code Form is subject to the terms of the Mozilla Public
# License, v. 2.0. If a copy of the MPL was not distributed with this
# file, You can obtain one at http://mozilla.org/MPL/2.0/.

"""Tests for listing and recording journal entries."""

import asyncio
import inspect
from typing import Any, Dict
from unittest.mock import patch

import pytest
from fastapi.testclient import TestClient
from fastmcp import Client
from fastmcp.exceptions import ToolError
from pydantic import StrictInt

import mcp_server
from core import api_server
from tools.domains import accounting
from tools.mcp_adapter import fineract_client

CREDITS = [{"glAccountId": 1, "amount": 100}]
DEBITS = [{"glAccountId": 2, "amount": 100}]


def test_mcp_list_journal_entries_forwards_optional_pagination() -> None:
    page = {"totalFilteredRecords": 125, "pageItems": [{"id": 51}]}

    async def list_entries():
        async with Client(mcp_server.mcp) as client:
            for pagination in ({}, {"offset": 0, "limit": 50}, {"offset": 50, "limit": 50}):
                filters = {"glAccountId": 5, "transactionId": "MAN1"}
                args = {**filters, **pagination}
                result = await client.call_tool("list_journal_entries", args)

                assert result.data == page
                get.assert_called_once_with("journalentries", params=args)
                get.reset_mock()

    with patch.object(fineract_client, "execute_get", return_value=page) as get:
        asyncio.run(list_entries())


def test_mcp_list_journal_entries_rejects_negative_offset() -> None:
    async def list_entries():
        async with Client(mcp_server.mcp) as client:
            await client.call_tool("list_journal_entries", {"glAccountId": 5, "offset": -1, "limit": 50})

    with patch.object(fineract_client, "execute_get", return_value={"pageItems": []}) as get:
        with pytest.raises(ToolError, match="offset must be zero or greater"):
            asyncio.run(list_entries())
        get.assert_not_called()


def _call(**kwargs: Any) -> Dict[str, Any]:
    """Call the MCP tool the way an agent does, returning the result or the error message."""
    fn = getattr(mcp_server.record_journal_entry, "fn", mcp_server.record_journal_entry)
    try:
        return fn(**kwargs)
    except ToolError as exc:  # safe_tool raises ToolError for {"error": ...}
        return {"error": str(exc)}


def test_mcp_tool_sends_the_currency() -> None:
    with patch.object(fineract_client, "execute_post", return_value={"transactionId": "MAN1"}) as post:
        result = _call(officeId=1, date="10 March 2026", credits=CREDITS, debits=DEBITS,
                       currencyCode="USD", comment="Opening balance")
    assert result == {"transactionId": "MAN1"}
    endpoint, payload = post.call_args.args
    assert endpoint == "journalentries"
    assert payload["currencyCode"] == "USD"
    assert payload["comments"] == "Opening balance"


@pytest.mark.parametrize("currency", [{}, {"currencyCode": ""}, {"currencyCode": "   "}])
def test_mcp_tool_without_a_currency_posts_nothing(currency: Dict[str, str]) -> None:
    with patch.object(fineract_client, "execute_post") as post:
        result = _call(officeId=1, date="10 March 2026", credits=CREDITS, debits=DEBITS, **currency)
    post.assert_not_called()
    assert "currencyCode is required" in result["error"]


@pytest.mark.parametrize("currency", ["", "   "])
def test_domain_tool_rejects_a_blank_currency(currency: str) -> None:
    with patch.object(fineract_client, "execute_post") as post:
        result = accounting.create_journal_entry.func(1, "10 March 2026", CREDITS, DEBITS, currency)
    post.assert_not_called()
    assert "currency_code is required" in result["error"]


def test_rest_endpoint_sends_the_currency() -> None:
    body = {"office_id": 1, "date": "10 March 2026", "credits": CREDITS, "debits": DEBITS, "currency_code": "INR"}
    with patch.object(fineract_client, "execute_post", return_value={"transactionId": "MAN2"}) as post:
        response = TestClient(api_server.app).post("/api/accounting/journal-entries", json=body)
    assert response.status_code == 200
    assert post.call_args.args[1]["currencyCode"] == "INR"


@pytest.mark.parametrize("currency", [{}, {"currency_code": ""}, {"currency_code": "   "}])
def test_rest_endpoint_needs_a_currency(currency: Dict[str, str]) -> None:
    body = {"office_id": 1, "date": "10 March 2026", "credits": CREDITS, "debits": DEBITS, **currency}
    with patch.object(fineract_client, "execute_post") as post:
        response = TestClient(api_server.app).post("/api/accounting/journal-entries", json=body)
    assert response.status_code == 422
    post.assert_not_called()


def test_mcp_tool_office_signature_and_strict_int() -> None:
    param = inspect.signature(mcp_server.record_journal_entry).parameters["officeId"]
    assert param.default is inspect.Parameter.empty
    assert param.annotation is StrictInt


@pytest.mark.parametrize("office_id", [True, 0, -3, "1"])
def test_mcp_tool_rejects_invalid_office(office_id: Any) -> None:
    with patch.object(fineract_client, "execute_post") as post:
        result = _call(officeId=office_id, date="10 March 2026", credits=CREDITS, debits=DEBITS, currencyCode="USD")
    post.assert_not_called()
    assert "officeId" in result["error"]


@pytest.mark.parametrize("credits_val,debits_val", [
    ([], DEBITS),
    (CREDITS, []),
    ([], [])
])
def test_mcp_tool_rejects_empty_credits_or_debits(credits_val: list, debits_val: list) -> None:
    with patch.object(fineract_client, "execute_post") as post:
        result = _call(officeId=1, date="10 March 2026", credits=credits_val, debits=debits_val, currencyCode="USD")
    post.assert_not_called()
    assert "non-empty list" in result["error"]


@pytest.mark.parametrize("bad_credits", [
    [{"glAccountId": 0, "amount": 100}],
    [{"glAccountId": -1, "amount": 100}],
    [{"glAccountId": True, "amount": 100}],
    [{"glAccountId": 1, "amount": 0}],
    [{"glAccountId": 1, "amount": -50}],
    ["invalid_item"],
])
def test_mcp_tool_rejects_invalid_entry_items(bad_credits: list) -> None:
    with patch.object(fineract_client, "execute_post") as post:
        result = _call(officeId=1, date="10 March 2026", credits=bad_credits, debits=DEBITS, currencyCode="USD")
    post.assert_not_called()
    assert "error" in result


@pytest.mark.parametrize("office_id", [True, 0, -1, "2"])
def test_domain_tool_rejects_invalid_office(office_id: Any) -> None:
    with patch.object(fineract_client, "execute_post") as post:
        result = accounting.create_journal_entry.func(office_id, "10 March 2026", CREDITS, DEBITS, "USD")
    post.assert_not_called()
    assert "office_id must be a positive integer" in result["error"]


def test_domain_tool_rejects_empty_credits_or_debits() -> None:
    with patch.object(fineract_client, "execute_post") as post:
        result1 = accounting.create_journal_entry.func(1, "10 March 2026", [], DEBITS, "USD")
        result2 = accounting.create_journal_entry.func(1, "10 March 2026", CREDITS, [], "USD")
    post.assert_not_called()
    assert "credits must be a non-empty list" in result1["error"]
    assert "debits must be a non-empty list" in result2["error"]


@pytest.mark.parametrize("bad_items", [
    [{"glAccountId": 0, "amount": 100}],
    [{"glAccountId": 1, "amount": 0}],
    [{"glAccountId": 1, "amount": -10}],
    ["not_a_dict"]
])
def test_domain_tool_rejects_bad_entry_items(bad_items: list) -> None:
    with patch.object(fineract_client, "execute_post") as post:
        result = accounting.create_journal_entry.func(1, "10 March 2026", bad_items, DEBITS, "USD")
    post.assert_not_called()
    assert "error" in result


@pytest.mark.parametrize("office_id", [True, 0, -1, "bad"])
def test_rest_endpoint_rejects_invalid_office(office_id: Any) -> None:
    body = {"office_id": office_id, "date": "10 March 2026", "credits": CREDITS, "debits": DEBITS, "currency_code": "USD"}
    with patch.object(fineract_client, "execute_post") as post:
        response = TestClient(api_server.app).post("/api/accounting/journal-entries", json=body)
    assert response.status_code == 422
    post.assert_not_called()


@pytest.mark.parametrize("credits_val,debits_val", [
    ([], DEBITS),
    (CREDITS, []),
    ([], [])
])
def test_rest_endpoint_rejects_empty_credits_or_debits(credits_val: list, debits_val: list) -> None:
    body = {"office_id": 1, "date": "10 March 2026", "credits": credits_val, "debits": debits_val, "currency_code": "USD"}
    with patch.object(fineract_client, "execute_post") as post:
        response = TestClient(api_server.app).post("/api/accounting/journal-entries", json=body)
    assert response.status_code == 422
    post.assert_not_called()


@pytest.mark.parametrize("bad_credits", [
    [{"glAccountId": 0, "amount": 100}],
    [{"glAccountId": 1, "amount": 0}],
    [{"glAccountId": 1, "amount": -10}],
    [{"glAccountId": True, "amount": 100}],
])
def test_rest_endpoint_rejects_invalid_items(bad_credits: list) -> None:
    body = {"office_id": 1, "date": "10 March 2026", "credits": bad_credits, "debits": DEBITS, "currency_code": "USD"}
    with patch.object(fineract_client, "execute_post") as post:
        response = TestClient(api_server.app).post("/api/accounting/journal-entries", json=body)
    assert response.status_code == 422
    post.assert_not_called()


def test_domain_tool_rejects_unbalanced_entry() -> None:
    debits = [{"glAccountId": 2, "amount": 90}]
    with patch.object(fineract_client, "execute_post") as post:
        result = accounting.create_journal_entry.func(1, "10 March 2026", CREDITS, debits, "USD")
    post.assert_not_called()
    assert result["error"] == "Total debits (90) must equal total credits (100)."


def test_domain_tool_rejects_third_decimal_difference() -> None:
    debits = [{"glAccountId": 2, "amount": 100.001}]
    with patch.object(fineract_client, "execute_post") as post:
        result = accounting.create_journal_entry.func(1, "10 March 2026", CREDITS, debits, "KWD")
    post.assert_not_called()
    assert result["error"] == "Total debits (100.001) must equal total credits (100)."


def test_domain_tool_rejects_difference_beyond_default_decimal_precision() -> None:
    credits = [{"glAccountId": 1, "amount": 10**28}]
    debits = [{"glAccountId": 2, "amount": 10**28}, {"glAccountId": 3, "amount": 1}]
    with patch.object(fineract_client, "execute_post") as post:
        result = accounting.create_journal_entry.func(1, "10 March 2026", credits, debits, "USD")
    post.assert_not_called()
    assert "must equal total credits" in result["error"]


def test_domain_tool_posts_multi_line_entry_that_balances() -> None:
    credits = [{"glAccountId": 1, "amount": 60}, {"glAccountId": 3, "amount": 40}]
    with patch.object(fineract_client, "execute_post") as post:
        accounting.create_journal_entry.func(1, "10 March 2026", credits, DEBITS, "USD")
    post.assert_called_once()


def test_domain_tool_posts_float_amounts_that_balance() -> None:
    credits = [{"glAccountId": 1, "amount": 0.3}]
    debits = [{"glAccountId": 2, "amount": 0.1}, {"glAccountId": 3, "amount": 0.2}]
    with patch.object(fineract_client, "execute_post") as post:
        accounting.create_journal_entry.func(1, "10 March 2026", credits, debits, "USD")
    post.assert_called_once()


def test_mcp_tool_rejects_unbalanced_entry() -> None:
    debits = [{"glAccountId": 2, "amount": 90}]
    with patch.object(fineract_client, "execute_post") as post:
        result = _call(officeId=1, date="10 March 2026", credits=CREDITS, debits=debits, currencyCode="USD")
    post.assert_not_called()
    assert "must equal total credits" in result["error"]
