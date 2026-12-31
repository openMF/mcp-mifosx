# Copyright since 2025 Mifos Initiative
# This Source Code Form is subject to the terms of the Mozilla Public
# License, v. 2.0. If a copy of the MPL was not distributed with this
# file, You can obtain one at http://mozilla.org/MPL/2.0/.

import logging
from typing import Optional

from langchain_core.tools import tool

from tools.domains.products import product_required
from tools.mcp_adapter import fineract_client
from tools.utils import get_fineract_today

logger = logging.getLogger(__name__)

# --- LOAN READ OPERATIONS ---

@tool
def get_loan_details(loan_id: int):
    """Answers: 'What is the status and outstanding balance of Loan #12345?'"""
    logger.info(f"[Tool] Fetching summary details for Loan #{loan_id}...")
    return fineract_client.execute_get(f"loans/{loan_id}")

@tool
def get_repayment_schedule(loan_id: int):
    """Answers: 'What is the repayment schedule for Loan #12345?'"""
    logger.info(f"[Tool] Fetching repayment schedule for Loan #{loan_id}...")
    response = fineract_client.execute_get(f"loans/{loan_id}?associations=repaymentSchedule")
    if "error" in response: return response
    return response.get("repaymentSchedule", {})


def _normalize_history_date(value: str | list[int] | None) -> str:
    """Preserve date strings and use the existing empty string for absent dates."""
    if isinstance(value, list):
        return "-".join(str(part) for part in value)
    if isinstance(value, str):
        return value
    return ""


@tool
def get_loan_history(loan_id: int):
    """Answers: 'Show me the full transaction history for Loan #12345', 'What was the last repayment?',
    'How much has been paid so far on this loan?', 'Create a loan with the same terms as the previous cycle'"""
    logger.info(f"[Tool] Fetching full transaction history for Loan #{loan_id}...")
    response = fineract_client.execute_get(
        f"loans/{loan_id}?associations=transactions,repaymentSchedule,charges,notes"
    )
    if "error" in response:
        return response

    # --- Extract core loan metadata ---
    summary   = response.get("summary", {})
    timeline  = response.get("timeline", {})
    status    = response.get("status", {}).get("value", "Unknown")

    # Fineract returns loan and transaction notes together, newest first.
    notes_by_transaction = {}
    for note in response.get("notes") or []:
        transaction_id = note.get("loanTransactionId")
        note_text = note.get("note")
        if transaction_id is not None and note_text is not None:
            notes_by_transaction.setdefault(transaction_id, note_text)

    # --- Extract and clean each transaction ---
    raw_txns = response.get("transactions", [])
    transactions = []
    for t in raw_txns:
        if t.get("reversed") or t.get("manuallyReversed"):
            continue
        transactions.append({
            "id":           t.get("id"),
            "type":         t.get("type", {}).get("value"),          # e.g. "Repayment", "Disbursement"
            "date":         _normalize_history_date(t.get("date")),
            "amount":       t.get("amount"),
            "principalPortion":  t.get("principalPortion"),
            "interestPortion":   t.get("interestPortion"),
            "feeChargesPortion": t.get("feeChargesPortion"),
            "outstandingLoanBalance": t.get("outstandingLoanBalance"),
            "noteText":     notes_by_transaction.get(t.get("id")),
        })

    # --- Extract applied charges ---
    charges = [
        {
            "chargeId":   c.get("chargeId"),
            "name":       c.get("name"),
            "amount":     c.get("amount"),
            "amountPaid": c.get("amountPaid"),
            "dueDate":    _normalize_history_date(c.get("dueDate")),
            "paid":       c.get("paid"),
            "waived":     c.get("waived"),
        }
        for c in response.get("charges", [])
    ]

    return {
        "loanId":             loan_id,
        "accountNo":          response.get("accountNo"),
        "status":             status,
        "principal":          response.get("principal"),
        "currency":           (response.get("currency") or {}).get("code"),
        "interestRate":       response.get("interestRatePerPeriod"),
        "termMonths":         response.get("termFrequency"),
        "product":            response.get("loanProductName"),
        "disbursedOn":        _normalize_history_date(timeline.get("actualDisbursementDate")),
        "totalRepaid":        summary.get("totalRepaymentTransaction"),
        "totalOutstanding":   summary.get("totalOutstanding"),
        "totalOverdue":       summary.get("totalOverdue", 0),
        "transactions":       transactions,
        "charges":            charges,
        "transactionCount":   len(transactions),
    }

@tool
def get_overdue_loans(client_id: int):
    """Answers: 'Show me all overdue loans for this client' or 'Which loans are in arrears?'"""
    logger.info(f"[Tool] Fetching overdue loans for Client #{client_id}...")
    response = fineract_client.execute_get(f"loans?clientId={client_id}&loanStatus=300&inArrears=true&associations=repaymentSchedule")
    if "error" in response:
        return response
    loans = response.get("pageItems", response) if isinstance(response, dict) else response
    overdue = []
    for loan in (loans if isinstance(loans, list) else []):
        summary = loan.get("summary", {})
        if summary.get("totalOverdue", 0) > 0 or loan.get("inArrears", False):
            overdue.append({
                "loanId": loan.get("id"),
                "accountNo": loan.get("accountNo"),
                "principal": summary.get("principalOutstanding"),
                "totalOverdue": summary.get("totalOverdue"),
                "status": loan.get("status", {}).get("value"),
            })
    return {"overdueLoans": overdue, "count": len(overdue)}


# --- LOAN LIFECYCLE OPERATIONS (WRITE) ---

def _product_terms(template_query: str, product_id: int) -> dict:
    """Interest and schedule terms of a loan product, and its charges, read from the Fineract loan template.

    A new loan must be priced by its product. Hardcoding a rate or interest method
    (as these tools used to, with 5% declining balance) creates loans on terms the
    product never offered, and Fineract accepts them when the product sets no limits.
    """
    template = fineract_client.execute_get(f"loans/template?{template_query}")
    if not isinstance(template, dict) or "error" in template:
        reason = template.get("error") if isinstance(template, dict) else template
        return {"error": f"Could not load the terms of loan product {product_id}: {reason}"}

    def option_id(name):
        value = template.get(name)
        return value.get("id") if isinstance(value, dict) else value

    terms = {
        "interestRatePerPeriod": template.get("interestRatePerPeriod"),
        "interestType": option_id("interestType"),
        "amortizationType": option_id("amortizationType"),
        "interestCalculationPeriodType": option_id("interestCalculationPeriodType"),
        "transactionProcessingStrategyCode": template.get("transactionProcessingStrategyCode"),
    }
    missing = [name for name, value in terms.items() if value is None]
    if missing:
        return {"error": f"Loan product {product_id} has no default for: {', '.join(missing)}."}
    # The loan also gets the product's charges, as in the web app.
    terms["charges"] = [
        {"chargeId": charge["chargeId"], "amount": charge["amount"]}
        for charge in template.get("charges") or []
        if _fits_a_new_loan(charge, template)
    ]
    return terms


def _fits_a_new_loan(charge: dict, template: dict) -> bool:
    """Whether a product charge can go into a new loan as the template gives it.

    A charge on a specified due date needs a date, and Fineract refuses the loan without one.
    A charge paid by account transfer needs a linked savings account. Without one, a fee at
    disbursement stops the disbursal, and an installment fee fails in the daily transfer job.
    With interest recalculation, Fineract refuses some percentage installment fees
    (validateInterestBearingLoanProductRestriction in LoanChargeApiJsonValidator).
    """
    time_type = charge["chargeTimeType"]["code"]
    if time_type == "chargeTimeType.specifiedDueDate":
        return False
    if charge["chargePaymentMode"]["code"] == "chargepaymentmode.accounttransfer":
        return False
    if template.get("isInterestRecalculationEnabled") and time_type == "chargeTimeType.instalmentFee":
        refused = {"chargeCalculationType.percent.of.amount", "chargeCalculationType.percent.of.amount.and.interest"}
        if template.get("loanScheduleType", {}).get("code") == "PROGRESSIVE":
            refused.add("chargeCalculationType.percent.of.interest")
        return charge["chargeCalculationType"]["code"] not in refused
    return True


@tool
def create_loan(client_id: int, principal: float, months: int, product_id: Optional[int] = None):
    """Answers: 'Create a new loan for Client X for MXN 20,000 over 12 months'
    product_id has to be one of this tenant's loan products; without it nothing is created
    and the error lists them."""
    # Principal is financial data; log the action, never the amount.
    logger.info(f"[Tool] Creating a loan for Client #{client_id}...")
    if product_id is None:
        return product_required("loan")
    terms = _product_terms(f"templateType=individual&clientId={client_id}&productId={product_id}", product_id)
    if "error" in terms:
        return terms
    today = get_fineract_today()

    payload = {
        "clientId": client_id,
        "productId": product_id,
        "principal": str(principal),
        "loanTermFrequency": months,
        "loanTermFrequencyType": 2,  # 2 = Months
        "numberOfRepayments": months,
        "repaymentEvery": 1,
        "repaymentFrequencyType": 2,
        **terms,
        "expectedDisbursementDate": today,
        "submittedOnDate": today,
        "locale": "en",
        "dateFormat": "dd MMMM yyyy",
        "loanType": "individual"
    }
    return fineract_client.execute_post("loans", payload)

@tool
def create_group_loan(group_id: int, principal: float, months: int, product_id: Optional[int] = None):
    """Answers: 'Create a group loan for Group #5 for $10,000 over 6 months'
    product_id has to be one of this tenant's loan products; without it nothing is created
    and the error lists them."""
    # Principal is financial data; log the action, never the amount.
    logger.info(f"[Tool] Creating a group loan for Group #{group_id}...")
    if product_id is None:
        return product_required("loan")
    terms = _product_terms(f"templateType=group&groupId={group_id}&productId={product_id}", product_id)
    if "error" in terms:
        return terms
    today = get_fineract_today()

    payload = {
        "groupId": group_id,
        "productId": product_id,
        "principal": str(principal),
        "loanTermFrequency": months,
        "loanTermFrequencyType": 2,
        "numberOfRepayments": months,
        "repaymentEvery": 1,
        "repaymentFrequencyType": 2,
        **terms,
        "expectedDisbursementDate": today,
        "submittedOnDate": today,
        "locale": "en",
        "dateFormat": "dd MMMM yyyy",
        "loanType": "group"
    }
    return fineract_client.execute_post("loans", payload)

def _loan_status(loan_id: int) -> Optional[str]:
    """The loan's status as Fineract reports it now, or None if it can't be read."""
    loan = fineract_client.execute_get(f"loans/{loan_id}")
    if not isinstance(loan, dict) or "error" in loan:
        return None
    return loan.get("status", {}).get("value")

@tool
def approve_and_disburse_loan(loan_id: int, amount: float = None, already_approved: bool = False):
    """Answers: 'Approve this loan and disburse today'
    With already_approved=True only the disbursement is done (finishing an earlier
    call whose approval succeeded but whose disbursement failed)."""
    today = get_fineract_today()
    base_payload = {"dateFormat": "dd MMMM yyyy", "locale": "en"}

    # Step 1: Approve
    if not already_approved:
        logger.info(f"[Tool] Approving Loan #{loan_id}...")
        approve_payload = {**base_payload, "approvedOnDate": today, "note": "AI Approved"}
        approval = fineract_client.execute_post(f"loans/{loan_id}?command=approve", approve_payload)
        if "error" in approval: return approval

    # Step 2: Disburse
    logger.info(f"[Tool] Disbursing Loan #{loan_id}...")
    disburse_payload = {**base_payload, "actualDisbursementDate": today}
    if amount: disburse_payload["transactionAmount"] = amount

    disbursal = fineract_client.execute_post(f"loans/{loan_id}?command=disburse", disburse_payload)
    if "error" not in disbursal:
        return disbursal
    # A timeout or server error can follow a disbursement Fineract did make, so read
    # the loan's status instead of assuming it is still 'Approved'
    status = _loan_status(loan_id)
    if status == "Active":
        return {"loanId": loan_id, "status": status,
                "note": f"The disbursement call returned an error ({disbursal['error']}), but loan {loan_id} "
                        "is now Active, so it was disbursed."}
    if status is None:
        return {
            **disbursal,
            "error": f"The disbursement of loan {loan_id} failed: {disbursal['error']} Its current status could "
                     "not be read, so check it with get_loan_details before calling this tool again.",
        }
    if not already_approved and status == "Approved":
        # The approval stays: say so, or the agent reports a plain failure for a loan that changed state
        return {
            **disbursal,
            "error": f"Loan {loan_id} was approved, but the disbursement failed: {disbursal['error']} "
                     "The loan is now 'Approved'. Fix the cause and call this tool again to disburse it.",
        }
    return disbursal

@tool
def reject_loan_application(loan_id: int, note: str = "Rejected via AI Agent due to risk profile"):
    """Answers: 'Reject this loan application'"""
    logger.info(f"[Tool] Rejecting Loan #{loan_id}...")
    today = get_fineract_today()

    payload = {
        "rejectedOnDate": today,
        "note": note,
        "dateFormat": "dd MMMM yyyy",
        "locale": "en"
    }
    return fineract_client.execute_post(f"loans/{loan_id}?command=reject", payload)


# --- LOAN TRANSACTION OPERATIONS ---

@tool
def make_loan_repayment(loan_id: int, amount: float, payment_type_id: Optional[int] = None):
    """Answers: 'The client just paid $150 towards their loan.'
    payment_type_id records how the money arrived, when the caller knows it (payment types
    are tenant-specific, so nothing is guessed). A repayment does not need one in Fineract,
    so it is left out of the request when not given."""
    # The amount is financial data; log the action, never the value.
    logger.info(f"[Tool] Logging a repayment on Loan #{loan_id}...")
    today = get_fineract_today()

    payload = {
        "transactionDate": today,
        "transactionAmount": amount,
        "dateFormat": "dd MMMM yyyy",
        "locale": "en"
    }
    if payment_type_id is not None:
        payload["paymentTypeId"] = payment_type_id
    return fineract_client.execute_post(f"loans/{loan_id}/transactions?command=repayment", payload)

@tool
def apply_late_fee(loan_id: int, fee_amount: float, charge_id: int = 2):
    """Answers: 'Apply a late fee to the last missed installment'"""
    # The fee amount is financial data; log the action, never the value.
    logger.info(f"[Tool] Applying a late fee to Loan #{loan_id}...")
    today = get_fineract_today()

    payload = {
        "chargeId": charge_id,
        "amount": fee_amount,
        "dueDate": today,
        "dateFormat": "dd MMMM yyyy",
        "locale": "en"
    }
    return fineract_client.execute_post(f"loans/{loan_id}/charges", payload)

@tool
def waive_interest(loan_id: int, amount: float, note: str = "AI Authorized Waiver"):
    """Answers: 'Waive $50 of interest on this loan to help the client'"""
    # The amount is financial data; log the action, never the value.
    logger.info(f"[Tool] Waiving interest on Loan #{loan_id}...")
    today = get_fineract_today()

    payload = {
        "transactionDate": today,
        "transactionAmount": amount,
        "note": note,
        "dateFormat": "dd MMMM yyyy",
        "locale": "en"
    }
    return fineract_client.execute_post(f"loans/{loan_id}/transactions?command=waiveinterest", payload)


# --- LOAN LIFECYCLE CORRECTION OPERATIONS ---

@tool
def undo_loan_approval(loan_id: int):
    """Answers: 'Undo the approval for Loan #123' or 'Reverse loan approval so we can modify terms'"""
    logger.info(f"[Tool] Undoing approval for Loan #{loan_id}...")
    payload = {
        "note": "Approval undone via AI Agent"
    }
    return fineract_client.execute_post(f"loans/{loan_id}?command=undoapproval", payload)

@tool
def undo_loan_disbursal(loan_id: int):
    """Answers: 'Undo the disbursal for Loan #123' or 'Reverse the disbursement so we can correct the amount'"""
    logger.info(f"[Tool] Undoing disbursal for Loan #{loan_id}...")
    payload = {
        "note": "Disbursal undone via AI Agent"
    }
    return fineract_client.execute_post(f"loans/{loan_id}?command=undodisbursal", payload)

@tool
def get_loan_template(client_id: int, product_id: int = None):
    """Answers: 'What are the default loan terms for this client?' or 'Show loan application template for client 5'
    Returns the pre-filled template for creating a loan application, including product defaults and charge options."""
    logger.info(f"[Tool] Fetching loan template for Client #{client_id}...")
    params = f"templateType=individual&clientId={client_id}"
    if product_id:
        params += f"&productId={product_id}"
    return fineract_client.execute_get(f"loans/template?{params}")

def _reschedule_reason_required() -> dict:
    """Error for a reschedule request without a reason, listing the reasons Fineract offers."""
    template = fineract_client.execute_get("rescheduleloans/template")
    if not isinstance(template, dict) or "error" in template:
        return {"error": "reschedule_reason_id is required, and the available reschedule reasons "
                         f"could not be loaded: {template.get('error') if isinstance(template, dict) else template}"}
    reasons = [
        {"id": r.get("id"), "name": r.get("name")}
        for r in template.get("rescheduleReasons") or []
        if r.get("active", True)
    ]
    if not reasons:
        return {"error": "reschedule_reason_id is required, but no reschedule reasons are configured. "
                         "Add a value to the 'LoanRescheduleReason' code in Fineract first."}
    # The MCP wrapper (safe_tool) passes on only the message, so the reasons have to be in it
    listed = "; ".join(f"{r['id']} = {r['name']}" for r in reasons)
    return {"error": f"reschedule_reason_id is required. Ask the user which reason applies: {listed}.",
            "reschedule_reasons": reasons}


@tool
def reschedule_loan(loan_id: int, reschedule_from_date: str, adjusted_due_date: str = None,
                    new_interest_rate: float = None, grace_on_principal: int = None,
                    extra_terms: int = None, reason: str = "Rescheduled via AI Agent",
                    reschedule_reason_id: int = None):
    """Answers: 'Reschedule loan 123 starting from 15 March 2026' or 'Give client 2 extra months on their loan'
    Submits a loan reschedule request. Dates must be in 'dd MMMM yyyy' format (e.g. '15 March 2026').
    At least one modification (adjusted_due_date, new_interest_rate, grace_on_principal, or extra_terms) is required.
    Fineract requires a reschedule reason (a LoanRescheduleReason code value). Without
    reschedule_reason_id nothing is submitted; the reasons configured in Fineract are
    returned so the user can pick one."""
    logger.info(f"[Tool] Submitting reschedule request for Loan #{loan_id}...")
    if reschedule_reason_id is None:
        return _reschedule_reason_required()
    today = get_fineract_today()

    payload = {
        "loanId": loan_id,
        "rescheduleFromDate": reschedule_from_date,
        "submittedOnDate": today,
        "rescheduleReasonId": reschedule_reason_id,
        "rescheduleReasonComment": reason,
        "dateFormat": "dd MMMM yyyy",
        "locale": "en"
    }
    if adjusted_due_date:
        payload["adjustedDueDate"] = adjusted_due_date
    if new_interest_rate is not None:
        payload["newInterestRate"] = new_interest_rate
    if grace_on_principal is not None:
        payload["graceOnPrincipal"] = grace_on_principal
    if extra_terms is not None:
        payload["extraTerms"] = extra_terms

    return fineract_client.execute_post("rescheduleloans", payload)

@tool
def update_loan(
    loan_id: int,
    principal: Optional[float] = None,
    months: Optional[int] = None,
    product_id: Optional[int] = None,
):
    """Answers: 'Update Loan #123 to increase principal to $25,000' or 'Change loan term to 18 months'"""
    logger.info(f"[Tool] Updating Loan #{loan_id}...")

    # Validate input types
    if not isinstance(loan_id, int) or loan_id <=0:
        return {"error": f"Invalid loan_id: {loan_id}. Must be a positive integer."}
    if principal is not None:
        if not isinstance(principal, (int, float)) or principal <= 0:
            return {"error": f"Invalid principal: {principal}. Must be a positive number."}
    if months is not None:
        if not isinstance(months, int) or months <= 0:
            return {"error": f"Invalid months: {months}. Must be a positive integer."}
    if product_id is not None:
        if not isinstance(product_id, int) or product_id <= 0:
            return {"error": f"Invalid product_id: {product_id}. Must be a positive integer."}

    current = fineract_client.execute_get(f"loans/{loan_id}")
    if "error" in current:
        return current

    # Validate loan is in updatable state
    status = current.get("status", {}).get("value", "").lower()
    if "pending" not in status and "submitted" not in status:
        return {"error": f"Loan {loan_id} is in status '{status}'. Only pending/submitted loans can be updated."}

    # Fineract supports partial updates. Rebuilding the application from
    # defaults would overwrite its product, repayment cadence, and interest terms.
    payload = {"locale": "en"}
    if product_id is not None:
        payload["productId"] = product_id
    if principal is not None:
        payload["principal"] = str(principal)
    if months is not None:
        # Preserve this tool's existing convention: one repayment per month.
        payload.update({
            "loanTermFrequency": months,
            "loanTermFrequencyType": 2,
            "numberOfRepayments": months,
            "repaymentEvery": 1,
            "repaymentFrequencyType": 2,
        })
    if len(payload) == 1:
        return {"error": "Provide at least one field to update: principal, months, or product_id."}

    # The one field a partial update cannot leave out: Fineract requires loanType
    # on every modify. It also applies a changed value, so send the loan's own
    # type ("accountType.jlg" -> "jlg") rather than a default.
    loan_type = ((current.get("loanType") or {}).get("code") or "").rsplit(".", 1)[-1]
    if loan_type and loan_type != "invalid":
        payload["loanType"] = loan_type

    return fineract_client.execute_put(f"loans/{loan_id}", payload)

@tool
def delete_loan(loan_id: int):
    """Answers: 'Delete loan application #123' or 'Cancel this draft loan'"""
    # Validate loan_id
    if not isinstance(loan_id, int) or loan_id <= 0:
        return {"error": f"Invalid loan_id: {loan_id}. Must be a positive integer."}

    # Check loan exists and get status
    check = fineract_client.execute_get(f"loans/{loan_id}")
    if "error" in check:
        return check

    # Validate loan is in deletable state
    status = check.get("status", {}).get("value", "").lower()
    if "pending" not in status and "submitted" not in status:
        return {"error": f"Loan {loan_id} is in status '{status}'. Only pending/submitted loans can be deleted."}

    return fineract_client.execute_delete(f"loans/{loan_id}")
