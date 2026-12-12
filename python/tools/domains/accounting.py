# Copyright since 2025 Mifos Initiative
# This Source Code Form is subject to the terms of the Mozilla Public
# License, v. 2.0. If a copy of the MPL was not distributed with this
# file, You can obtain one at http://mozilla.org/MPL/2.0/.

import logging
import math
from decimal import Decimal, localcontext

from langchain_core.tools import tool

from tools.mcp_adapter import fineract_client

logger = logging.getLogger(__name__)


@tool
def list_gl_accounts(type: int = None):
    """Answers: 'Show me the Chart of Accounts' or 'List Asset accounts'
    Types: 1=Asset, 2=Liability, 3=Equity, 4=Income, 5=Expense
    """
    endpoint = "glaccounts"
    if type: endpoint += f"?type={type}"
    logger.info("[Tool] Fetching GL Accounts...")
    return fineract_client.execute_get(endpoint)

@tool
def get_journal_entries(
    account_id: int = None,
    transaction_id: str = None,
    offset: int | None = None,
    limit: int | None = None,
):
    """List journal entries by account or transaction ID, with optional pagination."""
    if offset is not None and offset < 0:
        return {"error": "offset must be zero or greater."}

    params = {}
    if account_id:
        params["glAccountId"] = account_id
    if transaction_id:
        params["transactionId"] = transaction_id
    if offset is not None:
        params["offset"] = offset
    if limit is not None:
        params["limit"] = limit

    logger.info("[Tool] Fetching Journal Entries...")
    return fineract_client.execute_get("journalentries", params=params)

def _validate_journal_items(items: list, label: str) -> dict | None:
    for item in items:
        if not isinstance(item, dict):
            return {"error": f"Each {label} item must be a dictionary with glAccountId and amount."}
        gl_id = item.get("glAccountId")
        if isinstance(gl_id, bool) or not isinstance(gl_id, int) or gl_id <= 0:
            return {"error": f"Each {label} item must have a positive glAccountId."}
        amt = item.get("amount")
        if isinstance(amt, bool) or not isinstance(amt, (int, float)) or amt <= 0:
            return {"error": f"Each {label} item must have a positive amount."}
        try:
            if not math.isfinite(amt):
                return {"error": f"Each {label} item must have a positive amount."}
        except OverflowError:
            return {"error": f"Each {label} item must have a positive amount."}
    return None


@tool
def create_journal_entry(office_id: int, date: str, credits: list, debits: list, currency_code: str,
                         comment: str = ""):
    """Answers: 'Record a manual journal entry'
    credits/debits format: [{"glAccountId": 1, "amount": 100}]
    currency_code is the entry's currency (e.g. "USD"). Fineract requires it, and it differs per
    tenant, so it is not guessed.
    Total debits must equal total credits.
    """
    if isinstance(office_id, bool) or not isinstance(office_id, int) or office_id <= 0:
        return {"error": "office_id must be a positive integer."}
    if not isinstance(currency_code, str) or not currency_code.strip():
        return {"error": "currency_code is required for a journal entry (e.g. \"USD\") and cannot be blank."}
    if not isinstance(credits, list) or len(credits) == 0:
        return {"error": "credits must be a non-empty list."}
    if not isinstance(debits, list) or len(debits) == 0:
        return {"error": "debits must be a non-empty list."}
    credits_err = _validate_journal_items(credits, "credit")
    if credits_err:
        return credits_err
    debits_err = _validate_journal_items(debits, "debit")
    if debits_err:
        return debits_err
    with localcontext() as ctx:
        # The default 28 digits can round a real difference away. Accepted amounts span float range.
        ctx.prec = 1000
        total_debits = sum(Decimal(str(item["amount"])) for item in debits)
        total_credits = sum(Decimal(str(item["amount"])) for item in credits)
    if total_debits != total_credits:
        return {"error": f"Total debits ({total_debits}) must equal total credits ({total_credits})."}
    logger.info("[Tool] Creating Journal Entry...")
    payload = {
        "officeId": office_id,
        "currencyCode": currency_code.strip(),
        "transactionDate": date,
        "comments": comment,
        "dateFormat": "dd MMMM yyyy",
        "locale": "en",
        "credits": credits,
        "debits": debits
    }
    return fineract_client.execute_post("journalentries", payload)
