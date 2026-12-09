# Copyright since 2025 Mifos Initiative
# This Source Code Form is subject to the terms of the Mozilla Public
# License, v. 2.0. If a copy of the MPL was not distributed with this
# file, You can obtain one at http://mozilla.org/MPL/2.0/.


import logging
from datetime import date
from typing import Optional

from langchain_core.tools import tool

from tools.domains.products import product_required
from tools.mcp_adapter import fineract_client
from tools.utils import get_fineract_today

logger = logging.getLogger(__name__)

# --- SAVINGS READ & SEARCH OPERATIONS ---

@tool
def get_savings_account(account_id: int):
    """Answers: 'What is the balance of savings account #123?'"""
    logger.info(f"[Tool] Fetching details for Savings Account #{account_id}...")
    return fineract_client.execute_get(f"savingsaccounts/{account_id}")

@tool
def get_savings_transactions(account_id: int):
    """Answers: 'Show me the transaction history for savings account #123'"""
    logger.info(f"[Tool] Fetching transaction history for Savings Account #{account_id}...")
    # Fineract returns transactions in the associations parameter
    response = fineract_client.execute_get(f"savingsaccounts/{account_id}?associations=transactions")
    if "error" in response: return response
    return response.get("transactions", [])


# --- SAVINGS LIFECYCLE OPERATIONS (WRITE) ---

@tool
def create_savings_account(client_id: int, product_id: Optional[int] = None):
    """Answers: 'Open a new savings account for this client'
    product_id has to be one of this tenant's savings products; without it nothing is created
    and the error lists them."""
    logger.info(f"[Tool] Opening Savings Account for Client #{client_id}...")
    if product_id is None:
        return product_required("savings")
    today = get_fineract_today()

    payload = {
        "clientId": client_id,
        "productId": product_id,
        "submittedOnDate": today,
        "dateFormat": "dd MMMM yyyy",
        "locale": "en"
    }
    return fineract_client.execute_post("savingsaccounts", payload)

def _savings_status(account_id: int):
    """The account's status as Fineract reports it now, or None if it can't be read."""
    account = fineract_client.execute_get(f"savingsaccounts/{account_id}")
    if not isinstance(account, dict) or "error" in account:
        return None
    return account.get("status", {}).get("value")

@tool
def approve_and_activate_savings(account_id: int, already_approved: bool = False):
    """Answers: 'Approve and activate this pending savings account'
    With already_approved=True only the activation is done (finishing an earlier
    call whose approval succeeded but whose activation failed)."""
    logger.info(f"[Tool] Approving & Activating Savings Account #{account_id}...")
    today = get_fineract_today()
    base_payload = {"dateFormat": "dd MMMM yyyy", "locale": "en"}

    # Step 1: Approve
    if not already_approved:
        approve_payload = {**base_payload, "approvedOnDate": today}
        approval = fineract_client.execute_post(f"savingsaccounts/{account_id}?command=approve", approve_payload)
        if "error" in approval: return approval

    # Step 2: Activate
    activate_payload = {**base_payload, "activatedOnDate": today}
    activation = fineract_client.execute_post(f"savingsaccounts/{account_id}?command=activate", activate_payload)
    if "error" not in activation:
        return activation
    # A timeout or server error can follow an activation Fineract did make, so read
    # the account's status instead of assuming it is still 'Approved'
    status = _savings_status(account_id)
    if status == "Active":
        return {"savingsId": account_id, "status": status,
                "note": f"The activation call returned an error ({activation['error']}), but savings account "
                        f"{account_id} is now Active, so it was activated."}
    if status is None:
        return {
            **activation,
            "error": f"The activation of savings account {account_id} failed: {activation['error']} Its current "
                     "status could not be read, so check it with get_savings_account before calling this tool again.",
        }
    if not already_approved and status == "Approved":
        return {
            **activation,
            "error": f"Savings account {account_id} was approved, but the activation failed: {activation['error']} "
                     "The account is now 'Approved'. Fix the cause and call this tool again to activate it.",
        }
    return activation

@tool
def close_savings_account(account_id: int):
    """Answers: 'Close this savings account'"""
    logger.info(f"[Tool] Closing Savings Account #{account_id}...")
    today = get_fineract_today()

    payload = {
        "closedOnDate": today,
        "dateFormat": "dd MMMM yyyy",
        "locale": "en"
    }
    return fineract_client.execute_post(f"savingsaccounts/{account_id}?command=close", payload)


# --- SAVINGS TRANSACTION OPERATIONS ---

def _payment_type_required(action: str) -> dict:
    """Error for a deposit or withdrawal without a payment type, listing the ones Fineract has.

    Fineract's SavingsAccountTransactionDataValidator has paymentTypeId as notNull, so the
    request cannot go through without one. The ids are tenant-specific (a stock Fineract ships
    only 'Money Transfer', 'Repayment Adjustment Chargeback' and 'Repayment Adjustment Refund'),
    so there is no id that is right everywhere and the configured ones are returned instead.
    """
    payment_types = fineract_client.execute_get("paymenttypes")
    if not isinstance(payment_types, list):
        reason = payment_types.get("error") if isinstance(payment_types, dict) else payment_types
        return {"error": f"payment_type_id is required for a {action}, and the payment types could "
                         f"not be loaded: {reason}"}
    options = [{"id": p.get("id"), "name": p.get("name")} for p in payment_types if p.get("id") is not None]
    if not options:
        return {"error": f"payment_type_id is required for a {action}, but no payment types are "
                         "configured. Add a payment type in Fineract first."}
    # The MCP wrapper (safe_tool) passes on only the message, so the options have to be in it
    listed = "; ".join(f"{o['id']} = {o['name']}" for o in options)
    return {"error": f"payment_type_id is required for a {action}. Ask the user which payment type "
                     f"applies: {listed}.",
            "payment_types": options}


def _deposit_business_date(account_id: int) -> dict:
    """Resolve the deposit's date using the same adapter/tenant as the write.

    Return ``{"date": "YYYY-MM-DD"}`` for a validated date, or an error sentinel
    without making a deposit. Disabled tenants may return a stale stored date
    with HTTP 200, or no date with 404. Check the named configuration in both
    cases. In confirmed disabled mode, use the savings transaction template:
    Fineract supplies its effective date in the tenant timezone. Preserve lookup
    errors; never fall back to the host clock or cache a date.
    """
    response = fineract_client.execute_get("businessdate/BUSINESS_DATE")
    lookup_failed = isinstance(response, dict) and "error" in response
    if lookup_failed and response.get("status_code") != 404:
        return response

    configuration = fineract_client.execute_get("configurations/name/enable-business-date")
    if not isinstance(configuration, dict) or "error" in configuration or type(configuration.get("enabled")) is not bool:
        if lookup_failed:
            return response
        if isinstance(configuration, dict) and "error" in configuration:
            return configuration
        return {"error": "Fineract returned an invalid business-date configuration; an implicit savings deposit was not made."}
    if configuration["enabled"] is False:
        response = fineract_client.execute_get(f"savingsaccounts/{account_id}/transactions/template")
        if isinstance(response, dict) and "error" in response:
            return response
    elif lookup_failed:
        return response

    value = response.get("date") if isinstance(response, dict) else None
    try:
        if isinstance(value, list) and len(value) == 3 and all(type(part) is int for part in value):
            resolved = date(*value)
        elif isinstance(value, str):
            resolved = date.fromisoformat(value)
        else:
            raise ValueError("Missing business date")
    except (ValueError, OverflowError):
        return {"error": "Fineract returned an invalid business date; an implicit savings deposit was not made."}
    return {"date": resolved.isoformat()}


@tool
def deposit_savings(account_id: int, amount: float, payment_type_id: Optional[int] = None):
    """Answers: 'Deposit $500 into this savings account'
    Fineract requires a payment type on a deposit, and payment types are tenant-specific, so
    payment_type_id has to be the id of one this tenant actually has.
    The implicit transaction date comes from this tenant's configured Fineract
    business date, or the account transaction template date when business dates
    are confirmed disabled. Lookup failures and invalid dates make no deposit;
    no host-clock fallback is used. Returns the deposit response or an
    error sentinel (with status_code when supplied by the adapter).
    """
    # The amount is financial data; log the action, never the value.
    logger.info(f"[Tool] Depositing into Savings Account #{account_id}...")
    if payment_type_id is None:
        return _payment_type_required("deposit")
    business_date = _deposit_business_date(account_id)
    if "error" in business_date:
        return business_date

    payload = {
        "transactionDate": business_date["date"],
        "transactionAmount": amount,
        "dateFormat": "yyyy-MM-dd",
        "locale": "en",
        "paymentTypeId": payment_type_id
    }
    return fineract_client.execute_post(f"savingsaccounts/{account_id}/transactions?command=deposit", payload)

@tool
def withdraw_savings(account_id: int, amount: float, payment_type_id: Optional[int] = None):
    """Answers: 'Withdraw $100 from this savings account'
    Fineract requires a payment type on a withdrawal, and payment types are tenant-specific, so
    payment_type_id has to be the id of one this tenant actually has."""
    # The amount is financial data; log the action, never the value.
    logger.info(f"[Tool] Withdrawing from Savings Account #{account_id}...")
    if payment_type_id is None:
        return _payment_type_required("withdrawal")
    today = get_fineract_today()

    payload = {
        "transactionDate": today,
        "transactionAmount": amount,
        "dateFormat": "dd MMMM yyyy",
        "locale": "en",
        "paymentTypeId": payment_type_id
    }
    return fineract_client.execute_post(f"savingsaccounts/{account_id}/transactions?command=withdrawal", payload)

@tool
def apply_savings_charge(account_id: int, amount: float, charge_id: int = 1):
    """Answers: 'Deduct a $15 account maintenance fee from this savings account'"""
    # The amount is financial data; log the action, never the value.
    logger.info(f"[Tool] Applying a charge to Savings Account #{account_id}...")
    today = get_fineract_today()

    payload = {
        "chargeId": charge_id,
        "amount": amount,
        "dueDate": today,
        "dateFormat": "dd MMMM yyyy",
        "locale": "en"
    }
    return fineract_client.execute_post(f"savingsaccounts/{account_id}/charges", payload)

@tool
def calculate_and_post_interest(account_id: int):
    """Answers: 'Calculate and post the accrued interest for this savings account'"""
    logger.info(f"[Tool] Posting interest for Savings Account #{account_id}...")
    # This specific command usually doesn't require a payload in Fineract
    return fineract_client.execute_post(f"savingsaccounts/{account_id}?command=postInterest", payload={})
