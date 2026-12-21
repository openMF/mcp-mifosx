# Copyright since 2026 Mifos Initiative
# This Source Code Form is subject to the terms of the Mozilla Public
# License, v. 2.0. If a copy of the MPL was not distributed with this
# file, You can obtain one at http://mozilla.org/MPL/2.0/.

from unittest.mock import patch

import pytest

from tools.domains.loans import get_overdue_loans
from tools.mcp_adapter import fineract_client


def test_overdue_loans_pages_by_records_scanned_including_current_loans():
    pages = [
        {"totalFilteredRecords": 201, "pageItems": [{"id": i} for i in range(1, 201)]},
        {"totalFilteredRecords": 201, "pageItems": [{"id": 201, "inArrears": True}]},
    ]
    with patch.object(fineract_client, "execute_get", side_effect=pages) as get:
        result = get_overdue_loans.func(7)

    assert result["count"] == 1
    assert result["overdueLoans"][0]["loanId"] == 201
    assert [call.kwargs["params"]["offset"] for call in get.call_args_list] == [0, 200]
    for call in get.call_args_list:
        assert call.kwargs["params"]["clientId"] == 7
        assert call.kwargs["params"]["limit"] == 200


@pytest.mark.parametrize("response", [[], {"pageItems": []}, {"pageItems": [], "totalFilteredRecords": 0}])
def test_empty_collection(response):
    with patch.object(fineract_client, "execute_get", return_value=response) as get:
        assert get_overdue_loans.func(7) == {"overdueLoans": [], "count": 0}
    get.assert_called_once()


def test_unpaginated_loans_keep_summary_and_filter():
    loans = [{"id": 1}, {"id": 2, "summary": {"totalOverdue": 5}}]
    with patch.object(fineract_client, "execute_get", return_value=loans) as get:
        result = get_overdue_loans.func(7)
    assert result["count"] == 1
    assert result["overdueLoans"][0]["totalOverdue"] == 5
    get.assert_called_once()


@pytest.mark.parametrize("second", [
    {"error": "Unavailable", "status_code": 503},
    {"pageItems": [], "totalFilteredRecords": 2},
    {"pageItems": None},
])
def test_incomplete_pages_never_return_partial_results(second):
    first = {"pageItems": [{"id": 1, "inArrears": True}], "totalFilteredRecords": 2}
    with patch.object(fineract_client, "execute_get", side_effect=[first, second]) as get:
        result = get_overdue_loans.func(7)
    assert "error" in result
    assert "overdueLoans" not in result
    if "error" in second:
        assert result == second
    assert get.call_args.kwargs["params"]["offset"] == 1


def test_short_pages_preserve_overdue_loans_from_each_page():
    pages = [
        {"totalFilteredRecords": 3, "pageItems": [{"id": 1, "inArrears": True}, {"id": 2}]},
        {"totalFilteredRecords": 3, "pageItems": [{"id": 3, "summary": {"totalOverdue": 50}}]},
    ]
    with patch.object(fineract_client, "execute_get", side_effect=pages) as get:
        result = get_overdue_loans.func(7)
    assert result["count"] == 2
    assert [loan["loanId"] for loan in result["overdueLoans"]] == [1, 3]
    assert get.call_args.kwargs["params"]["offset"] == 2


@pytest.mark.parametrize("total", [-1, "3", True])
def test_invalid_record_count_returns_error(total):
    response = {"pageItems": [], "totalFilteredRecords": total}
    with patch.object(fineract_client, "execute_get", return_value=response):
        assert "error" in get_overdue_loans.func(7)


@pytest.mark.parametrize("in_arrears", [True, False])
def test_repeated_page_is_an_error_even_for_filtered_loans(in_arrears):
    page = {"totalFilteredRecords": 2, "pageItems": [{"id": 1, "inArrears": in_arrears}]}
    with patch.object(fineract_client, "execute_get", side_effect=[page, page]):
        result = get_overdue_loans.func(7)
    assert "duplicate" in result["error"].lower()
    assert "overdueLoans" not in result


@pytest.mark.parametrize("summary", [None, {"totalOverdue": None}])
def test_nullable_fields_preserve_arrears_flag_and_unknown_values(summary):
    loans = [
        {"id": 1, "summary": summary, "status": None, "inArrears": True},
        {"id": 2, "summary": summary, "inArrears": None},
    ]
    with patch.object(fineract_client, "execute_get", return_value=loans):
        result = get_overdue_loans.func(7)
    assert result == {"count": 1, "overdueLoans": [
        {"loanId": 1, "accountNo": None, "principal": None, "totalOverdue": None, "status": None}
    ]}


@pytest.mark.parametrize("record", [None, {}, {"id": None}])
def test_invalid_record_on_later_page_returns_error(record):
    pages = [
        {"totalFilteredRecords": 2, "pageItems": [{"id": 1, "inArrears": True}]},
        {"totalFilteredRecords": 2, "pageItems": [record]},
    ]
    with patch.object(fineract_client, "execute_get", side_effect=pages):
        result = get_overdue_loans.func(7)
    assert "error" in result
    assert "overdueLoans" not in result


@pytest.mark.parametrize("total", [1, 3])
def test_changed_total_returns_error(total):
    pages = [
        {"totalFilteredRecords": 2, "pageItems": [{"id": 1}]},
        {"totalFilteredRecords": total, "pageItems": [{"id": 2}]},
    ]
    with patch.object(fineract_client, "execute_get", side_effect=pages):
        assert "error" in get_overdue_loans.func(7)


def test_exact_page_boundary_needs_no_extra_request():
    page = {"totalFilteredRecords": 200, "pageItems": [{"id": i} for i in range(1, 201)]}
    with patch.object(fineract_client, "execute_get", return_value=page) as get:
        assert get_overdue_loans.func(7) == {"count": 0, "overdueLoans": []}
    get.assert_called_once()
