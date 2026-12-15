# Copyright since 2025 Mifos Initiative
# This Source Code Form is subject to the terms of the Mozilla Public
# License, v. 2.0. If a copy of the MPL was not distributed with this
# file, You can obtain one at http://mozilla.org/MPL/2.0/.

from typing import Any, Dict
from unittest.mock import patch

import pytest
from fastmcp.exceptions import ToolError

import mcp_server
from tools.domains.reports import update_report
from tools.mcp_adapter import fineract_client


def _update_report_definition(**kwargs: Any) -> Dict[str, Any]:
    """Call the MCP tool the way an agent does."""
    return getattr(mcp_server.update_report_definition, "fn", mcp_server.update_report_definition)(**kwargs)


def test_without_a_field_nothing_is_submitted() -> None:
    with patch.object(fineract_client, "execute_put") as put:
        result = update_report.func(1)
    put.assert_not_called()
    assert "Provide at least one field" in result["error"]
    assert "report_name" in result["error"]
    assert "description" in result["error"]


def test_without_a_field_the_mcp_tool_reports_it_as_an_error() -> None:
    with patch.object(fineract_client, "execute_put") as put:
        with pytest.raises(ToolError, match="Provide at least one field"):
            _update_report_definition(reportId=1)
    put.assert_not_called()


def test_a_single_field_sends_only_that_field() -> None:
    with patch.object(fineract_client, "execute_put", return_value={"resourceId": 1}) as put:
        result = update_report.func(1, report_sql="select 1")
    assert result == {"resourceId": 1}
    put.assert_called_once_with("reports/1", {"reportSql": "select 1"})


def test_all_four_fields_are_sent_together() -> None:
    with patch.object(fineract_client, "execute_put", return_value={"resourceId": 1}) as put:
        update_report.func(1, report_name="Arrears by office", report_type="Table",
                           report_sql="select 2", description="Loans in arrears")
    put.assert_called_once_with(
        "reports/1",
        {
            "reportName": "Arrears by office",
            "reportType": "Table",
            "reportSql": "select 2",
            "description": "Loans in arrears",
        },
    )
