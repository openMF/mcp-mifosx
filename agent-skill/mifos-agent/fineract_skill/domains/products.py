# Copyright since 2025 Mifos Initiative
# SPDX-License-Identifier: MPL-2.0

"""
Products domain — loan products and savings products.
"""

from __future__ import annotations

from typing import Any

from fineract_skill.client import FineractClient, FineractError
from fineract_skill.helpers import safe_result


def list_loan_products(client: FineractClient) -> dict[str, Any]:
    """List all loan products with principal ranges, interest rates, and terms."""
    try:
        return safe_result(client.get("loanproducts"))
    except FineractError as exc:
        return safe_result(None, error=str(exc))


def get_loan_product(client: FineractClient, product_id: int) -> dict[str, Any]:
    """Get full details for a loan product.

    Parameters
    ----------
    product_id : int
        Loan product ID.
    """
    try:
        return safe_result(client.get(f"loanproducts/{product_id}"))
    except FineractError as exc:
        return safe_result(None, error=str(exc))


def list_savings_products(client: FineractClient) -> dict[str, Any]:
    """List all savings products with interest rates and minimums."""
    try:
        return safe_result(client.get("savingsproducts"))
    except FineractError as exc:
        return safe_result(None, error=str(exc))


def get_savings_product(client: FineractClient, product_id: int) -> dict[str, Any]:
    """Get full details for a savings product.

    Parameters
    ----------
    product_id : int
        Savings product ID.
    """
    try:
        return safe_result(client.get(f"savingsproducts/{product_id}"))
    except FineractError as exc:
        return safe_result(None, error=str(exc))


_PRODUCT_ENDPOINTS = {"loan": "loanproducts", "savings": "savingsproducts"}


def product_required(client: FineractClient, kind: str) -> dict[str, Any]:
    """Error for a new loan or savings account with no product, listing the products Fineract has.

    Fineract has no default product: ``LoanApplicationValidator`` and
    ``SavingsAccountDataValidator`` check ``productId`` with ``notNull()``. Product ids
    are tenant data (the order products were created in), so no id is right
    everywhere, and guessing one opens the account on a product nobody chose, with
    that product's interest, terms and currency. The configured products are
    returned instead so the agent can ask the user which one applies.

    Parameters
    ----------
    client : FineractClient
        Client used to read the tenant's products.
    kind : str
        ``"loan"`` or ``"savings"``: which products to list, also used in the message.

    Returns
    -------
    dict
        Always a failure envelope, ``{"ok": False, "error": ...}``. When products are
        configured it also has ``"<kind>_products"``: a list of ``{"id", "name"}``. The
        message spells the products out too, since some agents only see the message.
    """
    try:
        products = client.get(_PRODUCT_ENDPOINTS[kind])
    except FineractError as exc:
        return safe_result(None, error=f"product_id is required for a new {kind} account, and the {kind} products could not be loaded: {exc}")
    # FineractClient hands back the raw text when a response is not JSON (an HTML error
    # page from a proxy, say). That is a failed load, not a tenant without products.
    if not isinstance(products, list):
        reason = (
            f"product_id is required for a new {kind} account, and the {kind} products could "
            "not be loaded: Fineract did not return a list of products."
        )
        return safe_result(None, error=reason)
    options = [
        {"id": p.get("id"), "name": p.get("name")}
        for p in products
        if isinstance(p, dict) and p.get("id") is not None
    ]
    if not options:
        reason = (
            f"product_id is required for a new {kind} account, but no {kind} products are "
            f"configured. Add a {kind} product in Fineract first."
        )
        return safe_result(None, error=reason)
    listed = "; ".join(f"{option['id']} = {option['name']}" for option in options)
    return {
        "ok": False,
        "error": f"product_id is required for a new {kind} account. Ask the user which {kind} product applies: {listed}.",
        f"{kind}_products": options,
    }
