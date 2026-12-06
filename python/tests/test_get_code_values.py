# Copyright since 2025 Mifos Initiative
# This Source Code Form is subject to the terms of the Mozilla Public
# License, v. 2.0. If a copy of the MPL was not distributed with this
# file, You can obtain one at http://mozilla.org/MPL/2.0/.

"""get_code_values answered {"codeValues": []} for a code that does not exist,
the same as for a real code with no values: Fineract's /codes/{id}/codevalues
never checks the code. The tool now looks the code up first."""

from typing import Any, Dict, List
from unittest.mock import patch

from fastmcp.exceptions import ToolError

import mcp_server
from tools.domains.codetables import get_code
from tools.mcp_adapter import fineract_client

_MISSING = {"error": "Fineract Error: The requested resource is not available.", "status_code": 404}
_OUTAGE = {"error": "Error 503: Service Unavailable", "status_code": 503}


def _tool(code_id: int, responses: Dict[str, Any]) -> Any:
    """Call the MCP tool the way an agent does; `responses` maps endpoint -> reply."""
    fn = getattr(mcp_server.get_code_values, "fn", mcp_server.get_code_values)
    with patch.object(fineract_client, "execute_get", side_effect=lambda endpoint: responses[endpoint]) as get:
        try:
            return fn(codeId=code_id), get
        except ToolError as e:
            return e, get


def _endpoints(get: Any) -> List[str]:
    return [c.args[0] for c in get.call_args_list]


def test_unknown_code_is_reported_as_not_found() -> None:
    result, get = _tool(999, {"codes/999": _MISSING})
    assert isinstance(result, ToolError)
    assert "Code ID 999 not found" in str(result)
    assert _endpoints(get) == ["codes/999"]  # the values are never asked for


def test_known_code_returns_its_values() -> None:
    values = [{"id": 15, "name": "Male"}, {"id": 16, "name": "Female"}]
    result, get = _tool(4, {"codes/4": {"id": 4, "name": "Gender"}, "codes/4/codevalues": values})
    assert result == {"codeValues": values}
    assert _endpoints(get) == ["codes/4", "codes/4/codevalues"]


def test_known_code_without_values_still_returns_an_empty_list() -> None:
    result, _ = _tool(7, {"codes/7": {"id": 7, "name": "Empty"}, "codes/7/codevalues": []})
    assert result == {"codeValues": []}


def test_an_outage_is_not_called_not_found() -> None:
    result, _ = _tool(4, {"codes/4": _OUTAGE})
    assert isinstance(result, ToolError)
    assert "not found" not in str(result)
    assert "503" in str(result)


def test_get_code_reads_the_code_definition() -> None:
    with patch.object(fineract_client, "execute_get", return_value={"id": 4, "name": "Gender"}) as get:
        assert get_code.func(4) == {"id": 4, "name": "Gender"}
    get.assert_called_once_with("codes/4")
