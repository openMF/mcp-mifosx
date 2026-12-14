# Copyright since 2026 Mifos Initiative
# This Source Code Form is subject to the terms of the Mozilla Public
# License, v. 2.0. If a copy of the MPL was not distributed with this
# file, You can obtain one at http://mozilla.org/MPL/2.0/.

"""Client-name lookups must distinguish failed searches from successful misses.

Exercise the MCP functions through the domain and real HTTP adapter, intercepting
Session.send after request preparation. No request reaches a live Fineract.
"""

import json
import unittest
from contextlib import contextmanager
from unittest.mock import patch
from urllib.parse import parse_qs, urlsplit

import requests
from fastmcp.exceptions import ToolError

import mcp_server
from tools.mcp_adapter import fineract_client


class ClientLookupErrorsTest(unittest.TestCase):
    """Pin failure propagation and retain successful search/account behavior."""

    @contextmanager
    def transport(self, search_result, status=200):
        """Yield captured prepared requests with synthetic GET responses only.

        A None status simulates a transport timeout. Resolved-client account
        requests return an empty account collection for the success controls.
        """
        captured = []

        def send(session, request, **kwargs):
            captured.append(request)
            self.assertEqual(request.method, "GET")
            path = urlsplit(request.url).path
            response = requests.Response()
            response.request = request
            if path == "/api/v1/search":
                self.assertEqual(parse_qs(urlsplit(request.url).query), {
                    "query": ["Aisha Bello"], "resource": ["clients"], "exactMatch": ["false"]
                })
                if status is None:
                    raise requests.exceptions.Timeout("synthetic search timeout")
                response.status_code = status
                response._content = json.dumps(search_result).encode()
            else:
                self.assertEqual(path, "/api/v1/clients/42/accounts")
                response.status_code = 200
                response._content = b"{}"
            return response

        with patch.object(fineract_client, "base_url", "https://example.test/api/v1"), \
                patch.object(fineract_client, "username", "synthetic-user"), \
                patch.object(fineract_client, "password", "synthetic-password"), \
                patch.object(requests.Session, "send", send):
            yield captured

    @staticmethod
    def call(tool_name, **kwargs):
        """Use the tool callable across supported FastMCP registration versions."""
        registered = getattr(mcp_server, tool_name)
        return getattr(registered, "fn", registered)(**kwargs)

    def test_failed_searches_preserve_the_backend_error(self):
        """HTTP failures and timeouts are errors for search and both name aliases."""
        for status in (401, 403, 404, 429, 503, None):
            expected = ("Connection failed: synthetic search timeout" if status is None
                        else "Fineract Error: Service not available.")
            for tool, kwargs in (
                ("search_clients", {"nameQuery": "Aisha Bello"}),
                ("get_client_accts", {"nameQuery": "Aisha Bello"}),
                ("get_client_accts", {"name": "Aisha Bello"}),
            ):
                with self.subTest(status=status, tool=tool, kwargs=kwargs):
                    with self.transport({"developerMessage": "Service not available."}, status) as captured:
                        with self.assertRaises(ToolError) as error:
                            self.call(tool, **kwargs)
                    self.assertEqual(str(error.exception), expected)
                    self.assertEqual(len(captured), 1)

    def test_successful_empty_search_remains_empty(self):
        """A genuine empty result keeps the existing client-search contract."""
        for result in ([], {"totalFilteredRecords": 0, "pageItems": []}):
            with self.subTest(result=result), self.transport(result) as captured:
                self.assertEqual(self.call("search_clients", nameQuery="Aisha Bello"), {"clients": []})
                self.assertEqual(len(captured), 1)

    def test_successful_name_miss_retains_the_existing_message(self):
        """Only a successful empty lookup tells the caller to verify the name."""
        for result in ([], {"totalFilteredRecords": 0, "pageItems": []}):
            for kwargs in ({"nameQuery": "Aisha Bello"}, {"name": "Aisha Bello"}):
                with self.subTest(result=result, kwargs=kwargs), self.transport(result) as captured:
                    with self.assertRaises(ToolError) as error:
                        self.call("get_client_accts", **kwargs)
                    self.assertEqual(str(error.exception),
                                     "No client found for name 'Aisha Bello'. Please verify the name and try again.")
                    self.assertEqual(len(captured), 1)

    def test_successful_search_retains_client_mapping(self):
        """Global-search and supported page-envelope results still map client IDs."""
        client = {"entityId": 42, "entityName": "Aisha Bello", "entityAccountNo": "000000042",
                  "entityStatus": {"value": "Active"}}
        for result in ([client], {"totalFilteredRecords": 1, "pageItems": [client]}):
            with self.subTest(result=result), self.transport(result):
                self.assertEqual(self.call("search_clients", nameQuery="Aisha Bello"), {
                    "clients": [{"clientId": 42, "displayName": "Aisha Bello", "accountNo": "000000042", "status": "Active"}]
                })

    def test_successful_name_resolution_fetches_accounts(self):
        """Both name aliases retain the resolved ID and fetch its accounts."""
        for kwargs in ({"nameQuery": "Aisha Bello"}, {"name": "Aisha Bello"}):
            with self.subTest(kwargs=kwargs), self.transport([{"entityId": 42}]) as captured:
                self.assertEqual(self.call("get_client_accts", **kwargs), {
                    "resolvedClientId": 42, "loanAccounts": [], "savingsAccounts": []
                })
                self.assertEqual(len(captured), 2)

    def test_explicit_client_id_skips_name_lookup(self):
        """Each supported ID argument continues to bypass the name-search endpoint."""
        for kwargs in ({"clientId": 42}, {"id": 42}, {"clientIds": [42]}):
            with self.subTest(kwargs=kwargs), self.transport(None, status=503) as captured:
                self.assertEqual(self.call("get_client_accts", **kwargs), {
                    "resolvedClientId": 42, "loanAccounts": [], "savingsAccounts": []
                })
                self.assertEqual(len(captured), 1)


if __name__ == "__main__":
    unittest.main()
