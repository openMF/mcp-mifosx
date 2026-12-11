# Copyright since 2026 Mifos Initiative
# This Source Code Form is subject to the terms of the Mozilla Public
# License, v. 2.0. If a copy of the MPL was not distributed with this
# file, You can obtain one at http://mozilla.org/MPL/2.0/.

"""Regression tests for FineractAdapter response handling, URL validation, and session reuse."""

from concurrent.futures import ThreadPoolExecutor
from unittest.mock import patch

import pytest
import requests

from tools.mcp_adapter import FineractAdapter


def _make_response(status_code: int, content: bytes) -> requests.Response:
    """Build a real requests.Response with status_code and raw body bytes."""
    resp = requests.Response()
    resp.status_code = status_code
    resp._content = content
    resp.encoding = "utf-8"
    return resp


def _invoke(adapter: FineractAdapter, method: str, endpoint: str = "clients/1"):
    if method == "get":
        return adapter.execute_get(endpoint)
    if method == "post":
        return adapter.execute_post(endpoint, {"active": True})
    if method == "put":
        return adapter.execute_put(endpoint, {"mobileNo": "555-0100"})
    if method == "delete":
        return adapter.execute_delete(endpoint)
    if method == "multipart":
        return adapter.execute_multipart(endpoint, {"name": "doc"}, b"img-bytes", filename="id.png")
    raise ValueError(method)


@pytest.fixture
def adapter(monkeypatch: pytest.MonkeyPatch) -> FineractAdapter:
    monkeypatch.setenv("MIFOSX_BASE_URL", "https://example.test/fineract-provider/api/v1/")
    monkeypatch.setenv("MIFOSX_USERNAME", "mifos")
    monkeypatch.setenv("MIFOSX_PASSWORD", "password")
    return FineractAdapter()


@pytest.mark.parametrize("method", ["get", "post", "put", "delete", "multipart"])
@pytest.mark.parametrize(
    ("status_code", "body"),
    [
        (204, b""),
        (200, b""),
        (200, b"   \n\t "),
    ],
)
def test_empty_2xx_responses_return_empty_dict_not_connection_failed(
    adapter: FineractAdapter, method: str, status_code: int, body: bytes
) -> None:
    resp = _make_response(status_code, body)
    with patch.object(adapter._get_session(), "request", return_value=resp):
        result = _invoke(adapter, method)
    assert result == {}


@pytest.mark.parametrize("method", ["get", "post", "put", "delete", "multipart"])
def test_non_json_2xx_response_returns_http_error_not_connection_failed(
    adapter: FineractAdapter, method: str
) -> None:
    resp = _make_response(200, b"<html>502 Bad Gateway</html>")
    with patch.object(adapter._get_session(), "request", return_value=resp):
        result = _invoke(adapter, method)
    assert result == {
        "error": "Invalid JSON response from Fineract (HTTP 200)",
        "status_code": 200,
    }


def test_base_url_normalizes_trailing_and_leading_slashes(adapter: FineractAdapter) -> None:
    assert adapter.base_url == "https://example.test/fineract-provider/api/v1"
    resp = _make_response(200, b'{"ok": true}')
    with patch.object(adapter._get_session(), "request", return_value=resp) as mock_req:
        assert adapter.execute_get("/clients/1") == {"ok": True}
    assert mock_req.call_args.args[1] == "https://example.test/fineract-provider/api/v1/clients/1"


@pytest.mark.parametrize("bad_url", ["", "   ", "ftp://example.test/api", "example.test/api", "http://"])
def test_invalid_or_missing_base_url_returns_error_without_request(
    monkeypatch: pytest.MonkeyPatch, bad_url: str
) -> None:
    monkeypatch.setenv("MIFOSX_BASE_URL", bad_url)
    bad_adapter = FineractAdapter()
    with patch.object(bad_adapter._get_session(), "request") as mock_req:
        result = bad_adapter.execute_get("clients")
    assert "error" in result
    assert "MIFOSX_BASE_URL" in result["error"]
    mock_req.assert_not_called()


def test_session_reused_on_same_thread_and_isolated_across_threads(adapter: FineractAdapter) -> None:
    s1 = adapter._get_session()
    s2 = adapter._get_session()
    assert s1 is s2

    with ThreadPoolExecutor(max_workers=2) as pool:
        other = pool.submit(adapter._get_session).result()
    assert other is not s1


@pytest.mark.parametrize("status_code", [302, 304])
@pytest.mark.parametrize("method", ["get", "post", "put", "delete", "multipart"])
def test_non_2xx_empty_response_returns_error_not_success(
    adapter: FineractAdapter, method: str, status_code: int
) -> None:
    resp = _make_response(status_code, b"")
    with patch.object(adapter._get_session(), "request", return_value=resp):
        result = _invoke(adapter, method)
    assert result["status_code"] == status_code
    assert "error" in result


def test_http_error_and_connection_error_contracts_preserved(adapter: FineractAdapter) -> None:
    err_resp = _make_response(404, b'{"developerMessage": "Client not found"}')
    http_err = requests.exceptions.HTTPError("404 Client Error", response=err_resp)
    with patch.object(adapter._get_session(), "request", side_effect=http_err):
        result = adapter.execute_get("clients/999")
    assert result == {"error": "Fineract Error: Client not found", "status_code": 404}

    conn_err = requests.exceptions.ConnectionError("NameResolutionError")
    with patch.object(adapter._get_session(), "request", side_effect=conn_err):
        result = adapter.execute_get("clients/999")
    assert "error" in result
    assert result["error"].startswith("Connection failed:")
    assert "status_code" not in result


def test_multipart_omits_content_type_header(adapter: FineractAdapter) -> None:
    resp = _make_response(200, b'{"resourceId": 10}')
    with patch.object(adapter._get_session(), "request", return_value=resp) as mock_req:
        result = adapter.execute_multipart("clients/1/documents", {"name": "id"}, b"abc", filename="id.png")
    assert result == {"resourceId": 10}
    headers = mock_req.call_args.kwargs["headers"]
    assert "Content-Type" not in headers
    assert "Fineract-Platform-TenantId" in headers
