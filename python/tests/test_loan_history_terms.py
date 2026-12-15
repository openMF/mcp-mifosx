# Copyright since 2026 Mifos Initiative
# This Source Code Form is subject to the terms of the Mozilla Public
# License, v. 2.0. If a copy of the MPL was not distributed with this
# file, You can obtain one at http://mozilla.org/MPL/2.0/.

"""Loan history preserves Fineract's term count and unit without guessing months."""

from unittest.mock import patch

from tools.domains.loans import get_loan_history
from tools.mcp_adapter import fineract_client


def test_weekly_history_does_not_report_months():
    """An eight-week term retains its unit and has no monthly alias value."""
    period = {"id": 1, "code": "loanTermFrequency.weeks", "value": "Weeks"}
    with patch.object(fineract_client, "execute_get", return_value={"termFrequency": 8, "termPeriodFrequencyType": period}) as get:
        history = get_loan_history.func(9)

    assert history["termMonths"] is None
    assert history["termFrequency"] == 8
    assert history["termPeriodFrequencyType"] == period
    get.assert_called_once_with("loans/9?associations=transactions,repaymentSchedule,charges,notes")


def test_monthly_history_keeps_legacy_months_value():
    """The stable monthly enum ID determines the alias, not its display label."""
    period = {"id": 2, "code": "loanTermFrequency.months", "value": "Meses"}
    with patch.object(fineract_client, "execute_get", return_value={"termFrequency": 8, "termPeriodFrequencyType": period}):
        history = get_loan_history.func(9)

    assert history["termMonths"] == 8
    assert history["termFrequency"] == 8
    assert history["termPeriodFrequencyType"] == period


def test_history_does_not_guess_missing_unit_metadata():
    """Omitted, null, empty and ID-less unit metadata never imply months."""
    for metadata in ({}, {"termPeriodFrequencyType": None}, {"termPeriodFrequencyType": {}},
                     {"termPeriodFrequencyType": {"value": "Months"}}):
        with patch.object(fineract_client, "execute_get", return_value={"termFrequency": 8, **metadata}):
            history = get_loan_history.func(9)

        assert history["termMonths"] is None, metadata
        assert history["termFrequency"] == 8
        assert history["termPeriodFrequencyType"] == metadata.get("termPeriodFrequencyType")


def test_history_preserves_nonmonthly_units_without_conversion():
    """Days, years and unknown future units remain in their original units."""
    for period in ({"id": 0, "value": "Days"}, {"id": 3, "value": "Years"}, {"id": 99, "value": "Unknown"}):
        with patch.object(fineract_client, "execute_get", return_value={"termFrequency": 8, "termPeriodFrequencyType": period}):
            history = get_loan_history.func(9)

        assert history["termMonths"] is None, period
        assert history["termFrequency"] == 8
        assert history["termPeriodFrequencyType"] == period


def test_history_preserves_missing_term_frequency():
    """A missing term count remains null even when the unit is monthly."""
    period = {"id": 2, "value": "Months"}
    with patch.object(fineract_client, "execute_get", return_value={"termPeriodFrequencyType": period}):
        history = get_loan_history.func(9)

    assert history["termMonths"] is None
    assert history["termFrequency"] is None
    assert history["termPeriodFrequencyType"] == period


def test_history_term_mapping_preserves_backend_errors():
    """A backend failure remains an error instead of becoming empty metadata."""
    error = {"error": "Service unavailable", "status_code": 503}
    with patch.object(fineract_client, "execute_get", return_value=error):
        assert get_loan_history.func(9) == error
