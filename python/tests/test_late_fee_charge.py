# Copyright since 2026 Mifos Initiative
# This Source Code Form is subject to the terms of the Mozilla Public
# License, v. 2.0. If a copy of the MPL was not distributed with this
# file, You can obtain one at http://mozilla.org/MPL/2.0/.

"""apply_late_fee defaulted charge_id to 2, so an omitted id posted that charge."""

from unittest.mock import patch

from tools.domains.loans import apply_late_fee
from tools.mcp_adapter import fineract_client

REQUIRED = "charge_id is required to apply a late fee"


def test_omitted_charge_is_not_posted() -> None:
    with patch.object(fineract_client, "execute_post") as post:
        result = apply_late_fee.func(9, 25)
    assert result["error"].startswith(REQUIRED)
    post.assert_not_called()


def test_boolean_and_non_positive_ids_are_rejected() -> None:
    with patch.object(fineract_client, "execute_post") as post:
        assert "error" in apply_late_fee.func(9, 25, charge_id=True)
        assert "error" in apply_late_fee.func(9, 25, charge_id=0)
        assert "error" in apply_late_fee.func(9, 25, charge_id=-3)
    post.assert_not_called()


def test_an_explicit_charge_is_the_one_sent() -> None:
    with patch.object(fineract_client, "execute_post", return_value={"resourceId": 4}) as post:
        assert apply_late_fee.func(9, 25, charge_id=11) == {"resourceId": 4}
    endpoint, payload = post.call_args.args
    assert endpoint == "loans/9/charges"
    assert payload["chargeId"] == 11
    assert payload["amount"] == 25
