from typing import Any, Dict, List, Optional, Union

from core.action_mapper import get_actions_for_status


def _target_id(record: Dict[str, Any], field: str) -> Optional[str]:
    """Return a positive MCP or Fineract record ID as text, or None for unusable records."""
    if "error" in record:
        return None
    value = record.get(field) or record.get("id")
    if isinstance(value, int) and not isinstance(value, bool) and value > 0:
        return str(value)
    if isinstance(value, str) and value.isascii() and value.isdigit() and value.strip("0"):
        return value
    return None


def _status_value(record: Dict[str, Any]) -> str:
    """Read a summary status string or Fineract status.value, defaulting to no status."""
    status = record.get("status")
    if isinstance(status, dict):
        status = status.get("value")
    return status if isinstance(status, str) else ""


def generate_suggestions(intent: str, data: Union[Dict[str, Any], List[Any], None]) -> List[str]:
    """
    Return suggested actions for MCP summaries or raw Fineract detail records.
    Ignore error payloads and records without a usable target identifier.

    Supports:
    - Loans
    - Clients
    - Savings (basic)
    """

    suggestions: List[str] = []

    if not data or (isinstance(data, dict) and "error" in data):
        return suggestions

    # 🔹 Case 1: Overdue Loans
    if intent == "get_overdue_loans":
        loans = data.get("overdueLoans", []) if isinstance(data, dict) else data

        if not isinstance(loans, list):
            return suggestions

        for loan in loans:
            if not isinstance(loan, dict):
                continue

            loan_id = _target_id(loan, "loanId")
            if loan_id is None:
                continue

            suggestions.append(f"Apply a late fee to loan {loan_id}")
            suggestions.append(f"View repayment schedule for loan {loan_id}")
            suggestions.append(f"Send a repayment reminder for loan {loan_id}")

    # 🔹 Case 2: Loan Details
    elif intent == "get_loan_details":
        if not isinstance(data, dict):
            return suggestions

        loan_id = _target_id(data, "loanId")
        if loan_id is None:
            return suggestions
        actions = get_actions_for_status("loan", _status_value(data))

        if "repay" in actions:
            suggestions.append(f"Make a repayment for loan {loan_id}")
            suggestions.append(f"View repayment schedule for loan {loan_id}")

        if "approve" in actions:
            suggestions.append(f"Approve loan {loan_id}")
            suggestions.append(f"Reject loan {loan_id}")

    # 🔹 Case 3: Client Details (NEW)
    elif intent == "get_client_details":
        if not isinstance(data, dict):
            return suggestions

        client_id = _target_id(data, "clientId")
        if client_id is None:
            return suggestions
        actions = get_actions_for_status("client", _status_value(data))

        if "activate" in actions:
            suggestions.append(f"Activate client {client_id}")

        suggestions.append(f"View accounts for client {client_id}")

    # 🔹 Case 4: Savings Account (NEW)
    elif intent == "get_savings_account":
        if not isinstance(data, dict):
            return suggestions

        acc_id = _target_id(data, "savingsId")
        if acc_id is None:
            return suggestions

        suggestions.append(f"Deposit money into account {acc_id}")
        suggestions.append(f"Withdraw money from account {acc_id}")
        suggestions.append(f"View transactions for account {acc_id}")

    return suggestions
