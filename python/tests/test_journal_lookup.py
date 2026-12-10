# Copyright since 2026 Mifos Initiative
# This Source Code Form is subject to the terms of the Mozilla Public
# License, v. 2.0. If a copy of the MPL was not distributed with this
# file, You can obtain one at http://mozilla.org/MPL/2.0/.

"""Journal lookup filters survive HTTP query encoding without changing responses."""

from unittest.mock import Mock, patch
from urllib.parse import parse_qs, urlsplit

import requests

from tools.domains.accounting import get_journal_entries
from tools.mcp_adapter import fineract_client


def _lookup_query(**filters):
    """Call the domain tool and return its prepared HTTP query's decoded fields.

    The HTTP call is mocked; Requests performs the real query encoding. Also
    check the endpoint and that the backend's paginated response is preserved.
    """
    payload = {"totalFilteredRecords": 1, "pageItems": [{"id": 42}]}
    response = Mock()
    response.json.return_value = payload
    with patch.object(fineract_client, "base_url", "https://example.test/fineract-provider/api/v1"), patch(
        "tools.mcp_adapter.requests.get", return_value=response
    ) as get:
        assert get_journal_entries.func(**filters) == payload

    get.assert_called_once()
    args, kwargs = get.call_args
    prepared = requests.Request("GET", args[0], params=kwargs.get("params")).prepare()
    url = urlsplit(prepared.url)
    assert url.path == "/fineract-provider/api/v1/journalentries"
    assert url.fragment == ""
    response.raise_for_status.assert_called_once()
    return parse_qs(url.query, keep_blank_values=True)


def test_journal_lookup_preserves_literal_plus():
    """A literal plus in an identifier must not decode to a space."""
    assert _lookup_query(transaction_id="LDGR+A") == {"transactionId": ["LDGR+A"]}


def test_journal_lookup_preserves_literal_ampersand():
    """An ampersand in an identifier must not introduce another filter."""
    assert _lookup_query(transaction_id="LDGR&A") == {"transactionId": ["LDGR&A"]}


def test_journal_lookup_preserves_other_reserved_characters():
    """Fragments and percent escapes remain part of the original identifier."""
    assert _lookup_query(transaction_id="LDGR#A%2B") == {"transactionId": ["LDGR#A%2B"]}


def test_journal_lookup_with_ordinary_transaction_id():
    """An ordinary transaction-only lookup keeps the same filter."""
    assert _lookup_query(transaction_id="LDGR-123") == {"transactionId": ["LDGR-123"]}


def test_journal_lookup_with_account_only():
    """Account-only lookups retain the GL account filter."""
    assert _lookup_query(account_id=5) == {"glAccountId": ["5"]}


def test_journal_lookup_with_combined_filters():
    """The account and complete transaction identifier are independent filters."""
    assert _lookup_query(account_id=5, transaction_id="LDGR+A&B") == {
        "glAccountId": ["5"], "transactionId": ["LDGR+A&B"],
    }


def test_journal_lookup_without_filters():
    """Omitted filters keep the unfiltered lookup behavior."""
    assert _lookup_query() == {}


def test_journal_lookup_with_empty_optional_filters():
    """Explicitly absent or empty optional filters stay omitted."""
    assert _lookup_query(account_id=None, transaction_id=None) == {}
    assert _lookup_query(account_id=None, transaction_id="") == {}


def test_journal_lookup_preserves_backend_failure():
    """Filter encoding must not turn a failed backend lookup into success."""
    response = requests.Response()
    response.status_code = 503
    response._content = b'{"developerMessage":"Service unavailable"}'
    with patch("tools.mcp_adapter.requests.get", return_value=response):
        result = get_journal_entries.func(transaction_id="LDGR+A")

    assert result == {"error": "Fineract Error: Service unavailable", "status_code": 503}
