# Copyright since 2025 Mifos Initiative
# SPDX-License-Identifier: MPL-2.0

"""Tests for the agent skill's get_client_addresses tool (AI-300).

Fineract serves client addresses at /v1/client/{clientid}/addresses, with client
singular (ClientAddressApiResource is mapped to @Path("/v1/client")). The tool asked
for /clients/{id}/addresses, which Fineract does not route, so every call came back
as a 404. The Python MCP server had the same bug and was fixed in #729.

Run: pytest agent-skill/tests/test_client_addresses.py -v
"""

from unittest.mock import MagicMock

from fineract_skill import get_tool
from fineract_skill.client import FineractClient, FineractError
from fineract_skill.domains.clients import get_client_addresses

ADDRESSES = [{"addressId": 7, "addressLine1": "123 Test Street"}]


def _client(**get_behaviour) -> MagicMock:
    """A FineractClient stand-in whose get() returns or raises what the test sets."""
    client = MagicMock(spec=FineractClient)
    client.get.configure_mock(**get_behaviour)
    return client


def test_requests_the_singular_client_address_path() -> None:
    client = _client(return_value=ADDRESSES)

    result = get_client_addresses(client, 42)

    client.get.assert_called_once_with("client/42/addresses")
    assert result == {"ok": True, "data": ADDRESSES}


def test_registered_tool_uses_the_same_path() -> None:
    # Agents call tools through the registry, not the domain function directly
    client = _client(return_value=ADDRESSES)

    result = get_tool("get_client_addresses").handler(client, client_id=42)

    client.get.assert_called_once_with("client/42/addresses")
    assert result == {"ok": True, "data": ADDRESSES}


def test_client_without_addresses_is_not_an_error() -> None:
    client = _client(return_value=[])

    assert get_client_addresses(client, 42) == {"ok": True, "data": []}


def test_fineract_error_is_returned_as_a_failure() -> None:
    client = _client(side_effect=FineractError(500, "Internal server error"))

    result = get_client_addresses(client, 42)

    assert result == {"ok": False, "error": "HTTP 500: Internal server error"}
