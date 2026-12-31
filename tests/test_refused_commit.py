"""A refused commit must be recognised on the first response, on every commit path."""

from __future__ import annotations

import asyncio
import time
from typing import Any
from unittest.mock import AsyncMock, MagicMock

import pytest

from runcycles.client import AsyncCyclesClient, CyclesClient
from runcycles.config import CyclesConfig
from runcycles.exceptions import CyclesProtocolError
from runcycles.lifecycle import AsyncCyclesLifecycle, CyclesLifecycle, DecoratorConfig
from runcycles.models import Action, Amount, Subject, Unit
from runcycles.response import CyclesResponse
from runcycles.retry import AsyncCommitRetryEngine, CommitRetryEngine
from runcycles.streaming import AsyncStreamReservation, StreamReservation

RESERVATION_ID = "rsv_refused"
TRACE_ID = "4bf92f3577b34da6a3ce929d0e0e4736"

# Extra error-body content that must not stop the client reading the error code.
EXTRAS = {
    "trace_id": {"trace_id": TRACE_ID},
    "evidence": {
        "trace_id": TRACE_ID,
        "cycles_evidence": {
            "evidence_id": "a" * 64,
            "cycles_evidence_url": f"https://cycles.example.com/v1/evidence/{'a' * 64}",
        },
    },
    "field-from-newer-server": {"trace_id": TRACE_ID, "added_later": True},
    "unreadable-evidence": {"trace_id": TRACE_ID, "cycles_evidence": {"evidence_id": "short"}},
}


def _reserved() -> CyclesResponse:
    return CyclesResponse.success(
        200,
        {
            "decision": "ALLOW",
            "reservation_id": RESERVATION_ID,
            "expires_at_ms": int(time.time() * 1000) + 600_000,
            "affected_scopes": ["tenant:acme"],
        },
    )


def _refused(code: str, extra: dict[str, Any]) -> CyclesResponse:
    return CyclesResponse.http_error(
        409, "Conflict", body={"error": code, "message": "refused", "request_id": "req-1", **extra}
    )


def _stream_args() -> dict[str, Any]:
    return {
        "subject": Subject(tenant="acme"),
        "action": Action(kind="llm.completion", name="gpt-4o"),
        "estimate": Amount(unit=Unit.USD_MICROCENTS, amount=1000),
        "ttl_ms": 60_000,
    }


def _commit(path: str, refusal: CyclesResponse) -> tuple[MagicMock, MagicMock, CyclesProtocolError | None]:
    """Run one guarded call whose commit is refused; return client, engine, settlement error."""
    config = CyclesConfig(base_url="http://localhost:7878", api_key="k", tenant="acme", retry_enabled=False)
    is_async = path.startswith("async")
    client = MagicMock(spec=AsyncCyclesClient if is_async else CyclesClient)
    client._config = config
    for name, response in (("create_reservation", _reserved()), ("commit_reservation", refusal)):
        setattr(client, name, (AsyncMock if is_async else MagicMock)(return_value=response))
    client.release_reservation = AsyncMock() if is_async else MagicMock()
    engine = MagicMock(spec=AsyncCommitRetryEngine if is_async else CommitRetryEngine)
    decorated = DecoratorConfig(estimate=1000, tenant="acme", ttl_ms=60_000)
    error = None

    if path == "decorator":
        CyclesLifecycle(client, engine, {"tenant": "acme"}).execute(lambda: "ok", (), {}, decorated)
    elif path == "async-decorator":

        async def call() -> str:
            return "ok"

        asyncio.run(AsyncCyclesLifecycle(client, engine, {"tenant": "acme"}).execute(call, (), {}, decorated))
    elif path == "stream":
        stream = StreamReservation(client, **_stream_args())
        stream._retry_engine = engine
        with stream:
            pass
        error = stream.settlement_error
    else:

        async def run() -> CyclesProtocolError | None:
            stream = AsyncStreamReservation(client, **_stream_args())
            stream._retry_engine = engine
            async with stream:
                pass
            return stream.settlement_error

        error = asyncio.run(run())
    return client, engine, error


@pytest.mark.parametrize("extra", EXTRAS.values(), ids=EXTRAS.keys())
@pytest.mark.parametrize("code", ["BUDGET_EXCEEDED", "RESERVATION_FINALIZED", "IDEMPOTENCY_MISMATCH"])
@pytest.mark.parametrize("path", ["decorator", "async-decorator", "stream", "async-stream"])
def test_refused_commit_is_final_on_the_first_response(path: str, code: str, extra: dict[str, Any]) -> None:
    client, engine, error = _commit(path, _refused(code, extra))

    client.commit_reservation.assert_called_once()
    engine.discard_pending.assert_called_once_with(RESERVATION_ID)
    engine.schedule.assert_not_called()
    engine.schedule_event.assert_not_called()
    client.release_reservation.assert_not_called()
    if "stream" in path:
        assert error is not None
        assert error.error_code == code


@pytest.mark.parametrize("path", ["decorator", "async-decorator", "stream", "async-stream"])
def test_expired_commit_with_trace_id_is_recorded_as_an_event(path: str) -> None:
    _, engine, _ = _commit(path, _refused("RESERVATION_EXPIRED", EXTRAS["trace_id"]))

    engine.schedule_event.assert_called_once()
    engine.schedule.assert_not_called()


@pytest.mark.parametrize(
    ("status", "body"),
    [
        (404, {"error": "NOT_FOUND"}),
        (307, {"error": "RESERVATION_FINALIZED"}),
        (409, {"error": "BUDGET_EXCEEDED", "trace_id": TRACE_ID}),
    ],
)
@pytest.mark.parametrize("path", ["decorator", "async-decorator", "stream", "async-stream"])
def test_incomplete_error_body_keeps_the_spend_record(path: str, status: int, body: dict[str, Any]) -> None:
    """Something other than a Cycles server may have answered: hand over to the retry engine."""
    _, engine, _ = _commit(path, CyclesResponse.http_error(status, "Refused", body=body))

    engine.schedule.assert_called_once()
    engine.discard_pending.assert_not_called()


@pytest.mark.parametrize("code", ["RESERVATION_FINALIZED", "IDEMPOTENCY_MISMATCH", "RESERVATION_EXPIRED"])
@pytest.mark.parametrize("path", ["decorator", "async-decorator", "stream", "async-stream"])
def test_redirect_is_never_a_refusal(path: str, code: str) -> None:
    body = {"error": code, "message": "m", "request_id": "r", "trace_id": TRACE_ID}
    _, engine, _ = _commit(path, CyclesResponse.http_error(307, "Temporary Redirect", body=body))

    engine.schedule.assert_called_once()
    engine.schedule_event.assert_not_called()
    engine.discard_pending.assert_not_called()


@pytest.mark.parametrize("body", ["error", 5, ["error"]])
@pytest.mark.parametrize("path", ["decorator", "async-decorator", "stream", "async-stream"])
def test_status_is_enough_when_the_body_is_not_an_object(path: str, body: Any) -> None:
    _, engine, _ = _commit(path, CyclesResponse.http_error(410, "Gone", body=body))
    engine.schedule_event.assert_called_once()

    limited = CyclesResponse.http_error(429, "Slow down", body=body, headers={"retry-after": "7"})
    _, engine, _ = _commit(path, limited)
    engine.schedule.assert_called_once()
    assert engine.schedule.call_args.kwargs["retry_after_ms"] == 7000


@pytest.mark.parametrize("path", ["decorator", "async-decorator", "stream", "async-stream"])
def test_unknown_error_code_keeps_the_spend_record(path: str) -> None:
    _, engine, _ = _commit(path, _refused("ADDED_LATER", EXTRAS["trace_id"]))

    engine.schedule.assert_called_once()
    engine.discard_pending.assert_not_called()
