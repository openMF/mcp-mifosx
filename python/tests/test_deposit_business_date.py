# Copyright since 2026 Mifos Initiative
# This Source Code Form is subject to the terms of the Mozilla Public
# License, v. 2.0. If a copy of the MPL was not distributed with this
# file, You can obtain one at http://mozilla.org/MPL/2.0/.

"""Implicit deposits use a tenant's validated business date or make no write."""

import datetime
import json
from collections.abc import Callable, Iterator
from contextlib import contextmanager
from typing import Any, Final, Self, cast
from unittest.mock import patch
from urllib.parse import urlsplit

import pytest
import requests

from tools.domains.savings import deposit_savings
from tools.mcp_adapter import fineract_client

_DEFAULT_CONFIGURATION: Final[object] = object()
# LangChain types the decorator as BaseTool; this synchronous tool exposes func.
_deposit = cast(Callable[..., dict[str, Any]], getattr(deposit_savings, "func"))


@contextmanager
def _transport(
    business_date: object,
    status: int | None = 200,
    configuration: object = _DEFAULT_CONFIGURATION,
    configuration_status: int = 200,
    tenant: str = "tenant-a",
    post_status: int = 200,
    template: object = None,
    template_status: int | None = 200,
) -> Iterator[list[requests.PreparedRequest]]:
    """Intercept all prepared HTTP requests and supply date/configuration fixtures.

    A null status simulates a transport timeout. Yield captured requests so tests
    can verify ordering, tenant/auth headers, date serialization and absent writes.
    """
    captured: list[requests.PreparedRequest] = []

    def send(session: requests.Session, request: requests.PreparedRequest, **kwargs: object) -> requests.Response:
        """Return a synthetic HTTP response without opening a connection."""
        captured.append(request)
        assert request.url is not None
        path = urlsplit(request.url).path
        body: object
        response = requests.Response()
        response.request = request
        if request.method == "GET" and path.endswith("/businessdate/BUSINESS_DATE"):
            if status is None:
                raise requests.exceptions.Timeout("Synthetic lookup timeout")
            response.status_code = status
            body = business_date if status == 200 else {"developerMessage": "Lookup failed"}
        elif request.method == "GET" and path.endswith("/configurations/name/enable-business-date"):
            response.status_code = configuration_status
            body = {"enabled": True} if configuration is _DEFAULT_CONFIGURATION else configuration
            if configuration_status != 200:
                body = {"developerMessage": "Configuration lookup failed"}
        elif request.method == "GET" and path.endswith("/savingsaccounts/8/transactions/template"):
            if template_status is None:
                raise requests.exceptions.Timeout("Synthetic template timeout")
            response.status_code = template_status
            body = template if template_status == 200 else {"developerMessage": "Template lookup failed"}
        else:
            assert request.method == "POST"
            assert path.endswith("/savingsaccounts/8/transactions")
            response.status_code = post_status
            body = {"resourceId": 123} if post_status == 200 else {"developerMessage": "Deposit failed"}
        response._content = json.dumps(body).encode()
        return response

    with patch.object(fineract_client, "base_url", "https://example.test/api/v1"), patch.object(
        fineract_client, "tenant_id", tenant
    ), patch.object(fineract_client, "username", "synthetic-user"), patch.object(
        fineract_client, "password", "synthetic-password"
    ), patch.object(requests.Session, "send", send):
        yield captured


def test_deposit_uses_business_date_when_host_has_rolled_over() -> None:
    """Host December 8 must not date a December 7 banking deposit December 8."""
    class HostClock(datetime.datetime):
        """A host clock one day ahead of the mocked business date."""

        @classmethod
        def now(cls: type[Self], tz: datetime.tzinfo | None = None) -> Self:
            """Return the fixed host instant for the divergent-date regression."""
            return cls(2026, 12, 8, 0, 30)

    with _transport({"date": [2026, 12, 7]}) as captured, patch("tools.utils.datetime.datetime", HostClock):
        result = _deposit(8, 10.25, payment_type_id=4)

    assert result == {"resourceId": 123}
    assert [r.method for r in captured] == ["GET", "GET", "POST"]
    assert captured[0].url is not None
    assert captured[0].url.endswith("/businessdate/BUSINESS_DATE")
    assert isinstance(captured[-1].body, (str, bytes))
    assert json.loads(captured[-1].body) == {
        "transactionDate": "2026-12-07", "transactionAmount": 10.25,
        "dateFormat": "yyyy-MM-dd", "locale": "en", "paymentTypeId": 4,
    }
    assert all(r.headers["Fineract-Platform-TenantId"] == "tenant-a" for r in captured)
    assert all(r.headers["Authorization"] == captured[0].headers["Authorization"] for r in captured)


def test_deposit_accepts_iso_business_date() -> None:
    """Fineract's ISO string representation carries the same date as its array."""
    with _transport({"date": "2026-12-07"}) as captured:
        assert _deposit(8, 10.25, payment_type_id=4) == {"resourceId": 123}
    assert isinstance(captured[-1].body, (str, bytes))
    assert json.loads(captured[-1].body)["transactionDate"] == "2026-12-07"


def test_deposit_dates_are_not_shared_across_tenants() -> None:
    """Each lookup uses the deposit's configured tenant without a shared cache."""
    for tenant, day in (("tenant-a", "2026-12-07"), ("tenant-b", "2026-12-06")):
        with _transport({"date": day}, tenant=tenant) as captured:
            _deposit(8, 10.25, payment_type_id=4)
        assert [r.method for r in captured] == ["GET", "GET", "POST"]
        assert all(r.headers["Fineract-Platform-TenantId"] == tenant for r in captured)
        assert isinstance(captured[-1].body, (str, bytes))
        assert json.loads(captured[-1].body)["transactionDate"] == day


@pytest.mark.parametrize("template_date", ([2026, 12, 7], "2026-12-07"))
@pytest.mark.parametrize("lookup_status", (200, 404))
def test_confirmed_disabled_business_dates_use_fineract_template_date(template_date: list[int] | str, lookup_status: int) -> None:
    """Disabled tenants use Fineract's date, preserving payment type and tenant/auth."""
    with _transport(
        {"date": [2026, 12, 1]}, status=lookup_status, configuration={"enabled": False}, template={"date": template_date}
    ) as captured, patch(
        "tools.domains.savings.get_fineract_today", side_effect=AssertionError("Host clock used")
    ):
        result = _deposit(8, 10.25, payment_type_id=4)
    assert result == {"resourceId": 123}
    assert [r.method for r in captured] == ["GET", "GET", "GET", "POST"]
    assert captured[2].url is not None
    assert captured[2].url.endswith("/savingsaccounts/8/transactions/template")
    assert all(r.headers["Fineract-Platform-TenantId"] == "tenant-a" for r in captured)
    assert all(r.headers["Authorization"] == captured[-1].headers["Authorization"] for r in captured)
    assert isinstance(captured[-1].body, (str, bytes))
    assert json.loads(captured[-1].body) == {
        "transactionDate": "2026-12-07", "transactionAmount": 10.25,
        "dateFormat": "yyyy-MM-dd", "locale": "en", "paymentTypeId": 4,
    }


@pytest.mark.parametrize("lookup_status", (200, 404))
def test_disabled_mode_dates_are_read_fresh_for_each_tenant(lookup_status: int) -> None:
    """Neither another tenant's date nor a previous date for this tenant is reused."""
    for tenant, day in (("tenant-a", "2026-12-07"), ("tenant-b", "2026-12-06"), ("tenant-a", "2026-12-08")):
        with _transport(
            {"date": [2026, 12, 1]}, status=lookup_status, configuration={"enabled": False}, template={"date": day}, tenant=tenant
        ) as captured:
            assert _deposit(8, 10.25, payment_type_id=4) == {"resourceId": 123}
        assert [r.method for r in captured] == ["GET", "GET", "GET", "POST"]
        assert all(r.headers["Fineract-Platform-TenantId"] == tenant for r in captured)
        assert isinstance(captured[-1].body, (str, bytes))
        assert json.loads(captured[-1].body)["transactionDate"] == day


@pytest.mark.parametrize("template_status", (401, 403, 404, 429, 503, None))
@pytest.mark.parametrize("lookup_status", (200, 404))
def test_disabled_mode_template_lookup_failure_makes_no_deposit(template_status: int | None, lookup_status: int) -> None:
    """A template failure is returned without a write or another fallback."""
    with _transport({"date": [2026, 12, 1]}, status=lookup_status, configuration={"enabled": False}, template_status=template_status) as captured:
        result = _deposit(8, 10.25, payment_type_id=4)
    assert [r.method for r in captured] == ["GET", "GET", "GET"]
    if template_status is None:
        assert "timeout" in result["error"].lower()
    else:
        assert result == {"error": "Fineract Error: Template lookup failed", "status_code": template_status}


@pytest.mark.parametrize("template", ({}, {"date": None}, {"date": "2026-02-30"}, {"date": [True, 12, 7]},
                                     {"date": [10**100, 12, 7]}, {"date": [2026, 13, 7]}, [], {"date": "invalid"}))
@pytest.mark.parametrize("lookup_status", (200, 404))
def test_disabled_mode_invalid_template_date_makes_no_deposit(template: object, lookup_status: int) -> None:
    """The same date validation applies to the disabled-mode fallback."""
    with _transport({"date": [2026, 12, 1]}, status=lookup_status, configuration={"enabled": False}, template=template) as captured:
        result = _deposit(8, 10.25, payment_type_id=4)
    assert [r.method for r in captured] == ["GET", "GET", "GET"]
    assert "invalid business date" in result["error"]


@pytest.mark.parametrize("lookup_status", (200, 404))
def test_disabled_mode_deposit_failure_is_not_retried_or_hidden(lookup_status: int) -> None:
    """Even after a template fallback, a failed write is never retried."""
    with _transport(
        {"date": [2026, 12, 1]}, status=lookup_status, configuration={"enabled": False}, template={"date": [2026, 12, 7]}, post_status=503
    ) as captured:
        result = _deposit(8, 10.25, payment_type_id=4)
    assert [r.method for r in captured] == ["GET", "GET", "GET", "POST"]
    assert result == {"error": "Fineract Error: Deposit failed", "status_code": 503}


def test_unconfirmed_404_remains_lookup_failure() -> None:
    """Not found alone is not proof that business dates are disabled."""
    for configuration in ({"enabled": True}, {}, None, {"enabled": False, "error": "Configuration failed"}):
        with _transport(None, status=404, configuration=configuration) as captured:
            result = _deposit(8, 10.25, payment_type_id=4)
        assert [r.method for r in captured] == ["GET", "GET"]
        assert result == {"error": "Fineract Error: Lookup failed", "status_code": 404}


def test_failed_configuration_check_does_not_confirm_disabled_mode() -> None:
    """An inaccessible configuration cannot turn a missing endpoint into a fallback."""
    with _transport(None, status=404, configuration_status=403) as captured:
        result = _deposit(8, 10.25, payment_type_id=4)
    assert [r.method for r in captured] == ["GET", "GET"]
    assert result == {"error": "Fineract Error: Lookup failed", "status_code": 404}


def test_business_date_lookup_failures_make_no_deposit() -> None:
    """Authentication, rate-limit, server and transport failures never use the host date."""
    for status in (401, 403, 429, 503, None):
        with _transport(None, status=status) as captured:
            result = _deposit(8, 10.25, payment_type_id=4)
        assert [r.method for r in captured] == ["GET"]
        assert "error" in result
        if status is not None:
            assert result["status_code"] == status
        else:
            assert "timeout" in result["error"].lower()


def test_invalid_business_date_makes_no_deposit() -> None:
    """Missing, malformed and impossible dates never become host-date writes."""
    body: object
    for body in ({}, {"date": None}, {"date": [2026, 13, 7]}, {"date": [True, 12, 7]}, {"date": [10**100, 12, 7]},
                 {"date": "not a date"}, {"date": "2026-02-30"}, []):
        with _transport(body) as captured:
            result = _deposit(8, 10.25, payment_type_id=4)
        assert [r.method for r in captured] == ["GET", "GET"]
        assert "error" in result


def test_deposit_failure_is_not_retried_or_hidden() -> None:
    """A correctly dated deposit still preserves a backend failure and is not retried."""
    with _transport({"date": "2026-12-07"}, post_status=503) as captured:
        result = _deposit(8, 10.25, payment_type_id=4)
    assert [r.method for r in captured] == ["GET", "GET", "POST"]
    assert result == {"error": "Fineract Error: Deposit failed", "status_code": 503}


@pytest.mark.parametrize("configuration_status", (401, 403, 404, 429, 503))
def test_successful_date_lookup_with_failed_configuration_makes_no_deposit(configuration_status: int) -> None:
    """A stored date is not safe to use without knowing whether it is enabled."""
    with _transport({"date": [2026, 12, 1]}, configuration_status=configuration_status) as captured:
        result = _deposit(8, 10.25, payment_type_id=4)
    assert [r.method for r in captured] == ["GET", "GET"]
    assert result == {"error": "Fineract Error: Configuration lookup failed", "status_code": configuration_status}


@pytest.mark.parametrize("configuration", ({}, None, [], {"enabled": None}, {"enabled": "false"}, {"enabled": 0}))
def test_successful_date_lookup_with_invalid_configuration_makes_no_deposit(configuration: object) -> None:
    """Only an explicit boolean can identify which Fineract date is effective."""
    with _transport({"date": [2026, 12, 1]}, configuration=configuration) as captured:
        result = _deposit(8, 10.25, payment_type_id=4)
    assert [r.method for r in captured] == ["GET", "GET"]
    assert "invalid business-date configuration" in result["error"]
