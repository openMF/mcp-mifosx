# Copyright since 2025 Mifos Initiative
# This Source Code Form is subject to the terms of the Mozilla Public
# License, v. 2.0. If a copy of the MPL was not distributed with this
# file, You can obtain one at http://mozilla.org/MPL/2.0/.

import logging
from typing import Any, Optional

from langchain_core.tools import tool

from tools.mcp_adapter import fineract_client

logger = logging.getLogger(__name__)

_ALLOWED_STAFF_STATUSES: frozenset[str] = frozenset({"all", "active", "inactive"})
_ALLOWED_STAFF_STATUSES_DISPLAY: str = ", ".join(sorted(_ALLOWED_STAFF_STATUSES))


@tool
def list_staff(office_id: Optional[int] = None, status: str = "all") -> Any:
    """List bank staff members, optionally filtered by office and status.

    Answers: 'Who are the staff members?' or 'List active staff in office 1'.

    Parameters
    ----------
    office_id : int, optional
        Positive Fineract office ID. ``None`` lists staff across all offices.
    status : str, default "all"
        Staff status filter accepted by Fineract ``GET /staff``:
        ``"all"``, ``"active"``, or ``"inactive"`` (case-insensitive, trimmed).

    Returns
    -------
    Any
        Fineract response payload, or ``{"error": ...}`` when ``office_id`` or
        ``status`` fails validation (no HTTP request is sent).
    """
    if office_id is not None and (
        isinstance(office_id, bool) or not isinstance(office_id, int) or office_id <= 0
    ):
        return {"error": "office_id must be a positive integer"}

    if not isinstance(status, str):
        return {"error": f"status must be one of: {_ALLOWED_STAFF_STATUSES_DISPLAY}"}
    normalized_status: str = status.strip().lower()
    if normalized_status not in _ALLOWED_STAFF_STATUSES:
        return {"error": f"status must be one of: {_ALLOWED_STAFF_STATUSES_DISPLAY}"}

    query_params: dict[str, int | str] = {}
    if office_id is not None:
        query_params["officeId"] = office_id
    query_params["status"] = normalized_status

    logger.info("[Tool] Fetching Staff...")
    return fineract_client.execute_get("staff", params=query_params)

@tool
def get_staff_details(staff_id: int):
    """Answers: 'Show me technical details for staff member #5'"""
    logger.info(f"[Tool] Fetching Staff #{staff_id}...")
    return fineract_client.execute_get(f"staff/{staff_id}")

@tool
def list_offices():
    """Answers: 'Show me all bank branches/offices'"""
    logger.info("[Tool] Fetching Offices...")
    return fineract_client.execute_get("offices")

@tool
def get_office_details(office_id: int):
    """Answers: 'Show me details for office #1'"""
    logger.info(f"[Tool] Fetching Office #{office_id}...")
    return fineract_client.execute_get(f"offices/{office_id}")
