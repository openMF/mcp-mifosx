# Copyright since 2025 Mifos Initiative
# This Source Code Form is subject to the terms of the Mozilla Public
# License, v. 2.0. If a copy of the MPL was not distributed with this
# file, You can obtain one at http://mozilla.org/MPL/2.0/.


import logging
from typing import Optional

from langchain_core.tools import tool
from pydantic import StrictInt

from tools.mcp_adapter import fineract_client
from tools.utils import get_fineract_today

logger = logging.getLogger(__name__)

# --- GROUP OPERATIONS ---

@tool
def list_groups(office_id: int = None):
    """Answers: 'Show me all lending groups' or 'List groups in office #1'"""
    endpoint = "groups"
    if office_id:
        endpoint += f"?officeId={office_id}"
    logger.info("[Tool] Fetching Groups...")
    return fineract_client.execute_get(endpoint)

@tool
def get_group(group_id: int):
    """Answers: 'Show me details for group #12'"""
    logger.info(f"[Tool] Fetching details for Group #{group_id}...")
    return fineract_client.execute_get(f"groups/{group_id}?associations=all")

@tool
def create_group(name: str, office_id: int, external_id: str = None):
    """Answers: 'Create a new lending group named "Alpha Group" in office 1'"""
    logger.info(f"[Tool] Creating Group '{name}'...")
    payload = {
        "name": name,
        "officeId": office_id,
        "active": False,
        "externalId": external_id
    }
    return fineract_client.execute_post("groups", payload)

@tool
def activate_group(group_id: int):
    """Answers: 'Activate this pending group'"""
    logger.info(f"[Tool] Activating Group #{group_id}...")
    today = get_fineract_today()
    payload = {
        "activationDate": today,
        "dateFormat": "dd MMMM yyyy",
        "locale": "en"
    }
    return fineract_client.execute_post(f"groups/{group_id}?command=activate", payload)

def _group_closure_reason_required() -> dict:
    """Error for a close request without a reason, listing the reasons Fineract offers."""
    template = fineract_client.execute_get("groups/template?command=close")
    if not isinstance(template, dict) or "error" in template:
        return {"error": "closure_reason_id is required, and the available closure reasons "
                         f"could not be loaded: {template.get('error') if isinstance(template, dict) else template}"}
    reasons: list[dict] = [{"id": r.get("id"), "name": r.get("name")} for r in template.get("closureReasons") or []]
    if not reasons:
        return {"error": "closure_reason_id is required, but no closure reasons are configured. "
                         "Add a value to the 'GroupClosureReason' code in Fineract first."}
    # The MCP wrapper (safe_tool) passes on only the message, so the reasons have to be in it
    listed = "; ".join(f"{r['id']} = {r['name']}" for r in reasons)
    return {"error": f"closure_reason_id is required. Ask the user which reason applies: {listed}.",
            "closure_reasons": reasons}

@tool
def close_group(group_id: StrictInt, closure_reason_id: Optional[StrictInt] = None) -> dict:
    """Answers: 'Close group #12, it has been dissolved'
    Fineract requires a closure reason (a GroupClosureReason code value). Without
    closure_reason_id nothing is submitted; the reasons configured in Fineract are
    returned so the user can pick one. Fineract refuses to close a group that still
    has active clients or open loans or savings."""
    # The REST route calls this directly, without the MCP wrapper's checks.
    if isinstance(group_id, bool) or not isinstance(group_id, int) or group_id <= 0:
        return {"error": "group_id must be a positive integer."}
    if closure_reason_id is None:
        return _group_closure_reason_required()
    if isinstance(closure_reason_id, bool) or not isinstance(closure_reason_id, int) or closure_reason_id <= 0:
        return {"error": "closure_reason_id must be a positive integer."}
    logger.info(f"[Tool] Closing Group #{group_id}...")
    payload = {
        "closureDate": get_fineract_today(),
        "closureReasonId": closure_reason_id,
        "dateFormat": "dd MMMM yyyy",
        "locale": "en"
    }
    return fineract_client.execute_post(f"groups/{group_id}?command=close", payload)

@tool
def add_group_member(group_id: int, client_id: int):
    """Answers: 'Add client #5 to group #12'"""
    logger.info(f"[Tool] Adding Client #{client_id} to Group #{group_id}...")
    payload = {"clientMembers": [client_id]}
    return fineract_client.execute_post(f"groups/{group_id}?command=associateClients", payload)

# --- CENTER OPERATIONS ---

@tool
def list_centers(office_id: int = None):
    """Answers: 'List all centers'"""
    endpoint = "centers"
    if office_id:
        endpoint += f"?officeId={office_id}"
    logger.info("[Tool] Fetching Centers...")
    return fineract_client.execute_get(endpoint)

@tool
def get_center(center_id: int):
    """Answers: 'Show me details for center #5'"""
    logger.info(f"[Tool] Fetching details for Center #{center_id}...")
    return fineract_client.execute_get(f"centers/{center_id}?associations=groupMembers,collectionMeetingCalendar")

@tool
def create_center(name: str, office_id: int, external_id: str = None):
    """Answers: 'Create a new center named "Main Center" in office 1'"""
    logger.info(f"[Tool] Creating Center '{name}'...")
    payload = {
        "name": name,
        "officeId": office_id,
        "active": False,
        "externalId": external_id
    }
    return fineract_client.execute_post("centers", payload)
