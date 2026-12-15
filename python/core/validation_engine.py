import math
from typing import Any, Dict


class ValidationError(Exception):
    pass


def _require_positive_int(params: Dict[str, Any], name: str) -> None:
    value = params.get(name)
    # bool subclasses int, so True would otherwise pass as 1
    if isinstance(value, bool) or not isinstance(value, int) or value <= 0:
        raise ValidationError(f"{name} must be a positive integer")


def _require_positive_number(params: Dict[str, Any], name: str) -> None:
    value = params.get(name)
    if (
        isinstance(value, bool)
        or not isinstance(value, (int, float))
        or value <= 0
    ):
        raise ValidationError(f"{name} must be positive")

    try:
        if not math.isfinite(value):
            raise ValidationError(f"{name} must be positive")
    except OverflowError:
        raise ValidationError(f"{name} must be positive")


def _require_non_blank_str(params: Dict[str, Any], name: str) -> None:
    value = params.get(name)
    if not isinstance(value, str) or not value.strip():
        raise ValidationError(f"{name} is required and cannot be blank")


def _require_journal_entry_items(params: Dict[str, Any], name: str) -> None:
    value = params.get(name)
    if not isinstance(value, list) or len(value) == 0:
        raise ValidationError(f"{name} must be a non-empty list")
    for item in value:
        if not isinstance(item, dict):
            raise ValidationError(f"each item in {name} must be a dict with glAccountId and amount")
        gl_account_id = item.get("glAccountId")
        if isinstance(gl_account_id, bool) or not isinstance(gl_account_id, int) or gl_account_id <= 0:
            raise ValidationError(f"glAccountId in {name} must be a positive integer")
        _require_positive_number({f"amount in {name}": item.get("amount")}, f"amount in {name}")


def _require_positive_resource_ids(params: Dict[str, Any]) -> None:
    """Reject non-positive Fineract resource IDs before any request.

    Resource IDs are always positive in Fineract, so a value like
    ``clientId=-5`` is certain to fail. Checking it here avoids a request
    that cannot succeed — and, for wrappers that pre-fetch the record to
    confirm it exists, avoids reporting "not found" when the real cause
    was a bad argument.

    Only values that are already integers are checked: optional IDs are
    either absent from ``params`` or ``None``, strings such as
    ``externalId`` are left to the schema, and ``bool`` is excluded
    because it subclasses ``int``.

    Parameters
    ----------
    params : Dict[str, Any]
        Bound arguments for the tool, including defaults.
    """
    for name, value in params.items():
        if isinstance(value, bool) or not isinstance(value, int):
            continue
        if (name == "id" or name.endswith("Id")) and value <= 0:
            raise ValidationError(f"{name} must be a positive integer")


def validate_input(tool_name: str, params: Dict[str, Any]) -> None:
    # Applies to every tool: covers the ones with no specific rules below
    _require_positive_resource_ids(params)

    if tool_name == "get_loan":
        _require_positive_int(params, "loanId")

    if tool_name == "make_repayment":
        _require_positive_int(params, "loanId")
        _require_positive_number(params, "amount")

    if tool_name == "validate_capture_quality":
        _require_non_blank_str(params, "imagePath")

    if tool_name == "record_journal_entry":
        _require_positive_int(params, "officeId")
        _require_non_blank_str(params, "currencyCode")
        _require_journal_entry_items(params, "credits")
        _require_journal_entry_items(params, "debits")

    if tool_name == "deposit":
        _require_positive_number(params, "amount")

    if tool_name == "withdraw":
        _require_positive_number(params, "amount")

    if tool_name in ("apply_client_fee", "apply_savings_fee", "waive_loan_interest"):
        _require_positive_number(params, "amount")

    if tool_name == "apply_loan_fee":
        _require_positive_number(params, "feeAmount")

    if tool_name in ("create_new_loan", "create_group_loan_app"):
        _require_positive_number(params, "principal")
        _require_positive_int(params, "months")

    # amount is optional here: without it the approved principal is disbursed
    if tool_name == "approve_disburse_loan" and params.get("amount") is not None:
        _require_positive_number(params, "amount")

    if tool_name == "create_new_center":
        _require_non_blank_str(params, "name")
        _require_positive_int(params, "officeId")

    if tool_name == "update_existing_loan":
        _require_positive_int(params, "loanId")

        if params.get("principal") is not None:
            _require_positive_number(params, "principal")

        if params.get("months") is not None:
            _require_positive_int(params, "months")

        if params.get("productId") is not None:
            _require_positive_int(params, "productId")

    if tool_name == "create_new_charge":
        _require_positive_number(params, "amount")
        _require_non_blank_str(params, "name")

    if tool_name == "update_existing_charge":
        _require_positive_int(params, "chargeId")

        if params.get("amount") is not None:
            _require_positive_number(params, "amount")

        if params.get("name") is not None:
            _require_non_blank_str(params, "name")


