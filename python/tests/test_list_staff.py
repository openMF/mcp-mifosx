# Copyright since 2026 Mifos Initiative
# This Source Code Form is subject to the terms of the Mozilla Public
# License, v. 2.0. If a copy of the MPL was not distributed with this
# file, You can obtain one at http://mozilla.org/MPL/2.0/.

"""Regression tests for staff.list_staff parameter validation and encoding."""

from typing import Any
from unittest.mock import patch

import pytest
from fastapi.testclient import TestClient
from fastmcp.exceptions import ToolError

import mcp_server
from core import api_server
from tools.domains import staff as staff_domain
from tools.mcp_adapter import fineract_client

STAFF_FIXTURE: list[dict[str, Any]] = [
    {"id": 1, "displayName": "Ada Lovelace", "officeId": 1, "isActive": True},
]


def test_list_staff_passes_params_dict_and_preserves_order() -> None:
    """Valid filters go through execute_get's params dict, never string interpolation."""
    with patch.object(fineract_client, "execute_get", return_value=STAFF_FIXTURE) as get:
        result = staff_domain.list_staff.func(office_id=1, status=" Active ")
    assert result == STAFF_FIXTURE
    get.assert_called_once_with("staff", params={"officeId": 1, "status": "active"})


def test_list_staff_defaults_to_all_without_office_filter() -> None:
    """Omitting office_id omits officeId and defaults status to 'all'."""
    with patch.object(fineract_client, "execute_get", return_value=STAFF_FIXTURE) as get:
        result = staff_domain.list_staff.func()
    assert result == STAFF_FIXTURE
    get.assert_called_once_with("staff", params={"status": "all"})


@pytest.mark.parametrize(
    "bad_status",
    [
        "active&officeId=2",
        "active&loanOfficersOnly=true",
        "active?foo=bar",
        "active#frag",
        "deleted",
        "",
        "   ",
        None,
        123,
    ],
)
def test_list_staff_rejects_invalid_and_injected_status(bad_status: Any) -> None:
    """Invalid, blank, non-string, or injected status values fail without hitting Fineract."""
    with patch.object(fineract_client, "execute_get") as get:
        result = staff_domain.list_staff.func(office_id=1, status=bad_status)
    assert isinstance(result, dict) and "error" in result
    assert "active, all, inactive" in result["error"]
    get.assert_not_called()


@pytest.mark.parametrize("bad_office_id", [0, -1, True, False, "1&status=inactive", 1.5])
def test_list_staff_rejects_non_positive_bool_and_non_int_office_id(bad_office_id: Any) -> None:
    """office_id=0 and invalid IDs fail closed instead of dropping the filter."""
    with patch.object(fineract_client, "execute_get") as get:
        result = staff_domain.list_staff.func(office_id=bad_office_id, status="all")
    assert result == {"error": "office_id must be a positive integer"}
    get.assert_not_called()


def test_list_staff_passes_backend_errors_through() -> None:
    """Adapter error sentinels propagate unchanged."""
    error: dict[str, Any] = {"error": "HTTP 503", "status_code": 503}
    with patch.object(fineract_client, "execute_get", return_value=error):
        assert staff_domain.list_staff.func(office_id=1, status="inactive") == error


def test_mcp_list_all_staff_blocks_injection_and_wraps_valid_response() -> None:
    """MCP wrapper surfaces validation errors as ToolError and wraps lists under 'staff'."""
    with patch.object(fineract_client, "execute_get", return_value=STAFF_FIXTURE) as get:
        ok = mcp_server.list_all_staff(officeId=2, status="INACTIVE")
    assert ok == {"staff": STAFF_FIXTURE}
    get.assert_called_once_with("staff", params={"officeId": 2, "status": "inactive"})

    with patch.object(fineract_client, "execute_get") as get:
        with pytest.raises(ToolError, match="active, all, inactive"):
            mcp_server.list_all_staff(officeId=1, status="active&officeId=2")
    get.assert_not_called()


def test_rest_api_list_staff_blocks_injection_and_zero_office_id() -> None:
    """REST endpoint returns HTTP 400 on injected status or office_id=0 without calling Fineract."""
    client = TestClient(api_server.app)
    with patch.object(fineract_client, "execute_get") as get:
        r_status = client.get("/api/staff", params={"office_id": 1, "status": "active&officeId=2"})
        r_office = client.get("/api/staff", params={"office_id": 0, "status": "all"})
    assert r_status.status_code == 400
    assert r_office.status_code == 400
    get.assert_not_called()

    with patch.object(fineract_client, "execute_get", return_value=STAFF_FIXTURE) as get:
        r_ok = client.get("/api/staff", params={"office_id": 1, "status": "active"})
    assert r_ok.status_code == 200
    assert r_ok.json() == STAFF_FIXTURE
    get.assert_called_once_with("staff", params={"officeId": 1, "status": "active"})
