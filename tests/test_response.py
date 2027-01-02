"""Tests for CyclesResponse."""

from typing import Any

import pytest

from runcycles.response import CyclesResponse


class TestCyclesResponse:
    def test_success(self) -> None:
        r = CyclesResponse.success(200, {"decision": "ALLOW"})
        assert r.is_success
        assert not r.is_client_error
        assert not r.is_server_error
        assert not r.is_transport_error
        assert r.get_body_attribute("decision") == "ALLOW"

    def test_http_error(self) -> None:
        r = CyclesResponse.http_error(409, "Budget exceeded", {"error": "BUDGET_EXCEEDED"})
        assert not r.is_success
        assert r.is_client_error
        assert not r.is_server_error
        assert r.error_message == "Budget exceeded"

    def test_server_error(self) -> None:
        r = CyclesResponse.http_error(500, "Internal error")
        assert r.is_server_error
        assert not r.is_client_error

    def test_transport_error(self) -> None:
        r = CyclesResponse.transport_error(ConnectionError("Connection refused"))
        assert r.is_transport_error
        assert r.status == -1
        assert "Connection refused" in (r.error_message or "")

    def test_get_error_response(self) -> None:
        r = CyclesResponse.http_error(
            409,
            "Budget exceeded",
            {"error": "BUDGET_EXCEEDED", "message": "Insufficient budget", "request_id": "req-1"},
        )
        err = r.get_error_response()
        assert err is not None
        assert err.error == "BUDGET_EXCEEDED"
        assert err.message == "Insufficient budget"

    def test_get_body_attribute_missing(self) -> None:
        r = CyclesResponse.success(200, {"foo": "bar"})
        assert r.get_body_attribute("missing") is None

    @pytest.mark.parametrize("body", [["error"], "error", 5])
    def test_json_body_that_is_not_an_object(self, body: Any) -> None:
        r = CyclesResponse.http_error(410, "Gone", body)
        assert r.get_body_attribute("error") is None
        assert r.get_error_response() is None

    def test_get_body_attribute_no_body(self) -> None:
        r = CyclesResponse.transport_error(Exception("fail"))
        assert r.get_body_attribute("anything") is None


class TestResponseHeaders:
    def test_success_with_headers(self) -> None:
        resp = CyclesResponse.success(
            200,
            {"status": "ok"},
            headers={"x-request-id": "req-123", "x-ratelimit-remaining": "99"},
        )
        assert resp.request_id == "req-123"
        assert resp.rate_limit_remaining == 99

    def test_http_error_with_headers(self) -> None:
        resp = CyclesResponse.http_error(
            409,
            "Budget exceeded",
            headers={"x-request-id": "req-456", "x-ratelimit-reset": "1700000000"},
        )
        assert resp.request_id == "req-456"
        assert resp.rate_limit_reset == 1700000000

    def test_retry_after_header_seconds_to_ms(self) -> None:
        # Runtime spec v0.1.25.12: 429 LIMIT_EXCEEDED carries Retry-After
        # in seconds; expose it as milliseconds.
        resp = CyclesResponse.http_error(429, "Rate limited", headers={"retry-after": "3"})
        assert resp.retry_after_ms_header == 3000

    def test_retry_after_header_non_numeric_ignored(self) -> None:
        for value in (
            "Wed, 21 Oct 2026 07:28:00 GMT",
            "-1",
            "+1",
            "1e2",
            "1.5",
            "9223372036854775808",
        ):
            resp = CyclesResponse.http_error(
                429,
                "Rate limited",
                headers={"retry-after": value},
            )
            assert resp.retry_after_ms_header is None

    def test_retry_after_header_allows_ows(self) -> None:
        resp = CyclesResponse.http_error(
            429,
            "Rate limited",
            headers={"retry-after": " 0 "},
        )
        assert resp.retry_after_ms_header == 0

    def test_retry_after_header_checks_millisecond_overflow(self) -> None:
        max_seconds = 9_223_372_036_854_775_807 // 1000
        accepted = CyclesResponse.http_error(
            429,
            "Rate limited",
            headers={"retry-after": str(max_seconds)},
        )
        overflow = CyclesResponse.http_error(
            429,
            "Rate limited",
            headers={"retry-after": str(max_seconds + 1)},
        )
        assert accepted.retry_after_ms_header == max_seconds * 1000
        assert overflow.retry_after_ms_header is None

    def test_missing_headers_return_none(self) -> None:
        resp = CyclesResponse.success(200, {})
        assert resp.request_id is None
        assert resp.rate_limit_remaining is None
        assert resp.rate_limit_reset is None
        assert resp.cycles_tenant is None
        assert resp.retry_after_ms_header is None

    def test_transport_error_no_headers(self) -> None:
        resp = CyclesResponse.transport_error(ConnectionError("fail"))
        assert resp.request_id is None
        assert resp.headers == {}

    def test_cycles_tenant_header(self) -> None:
        resp = CyclesResponse.success(200, {}, headers={"x-cycles-tenant": "acme"})
        assert resp.cycles_tenant == "acme"
