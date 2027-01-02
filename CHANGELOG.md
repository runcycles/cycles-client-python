# Changelog

All notable changes to this project will be documented in this file.

The format is based on [Keep a Changelog 1.1.0](https://keepachangelog.com/en/1.1.0/),
and this project adheres to [Semantic Versioning](https://semver.org/spec/v2.0.0.html).

## [0.5.5] - 2027-01-02

### Fixed

- **Server errors that carry `trace_id` or `cycles_evidence` can be read again**
  (#102). Since 0.5.1 the client rejected error bodies with these spec-defined
  fields, and current servers send `trace_id` on every error:
  - `CyclesResponse.get_error_response()` returned `None`.
  - Exceptions such as `BudgetExceededError` had no `request_id` or `details`.
  - A refused commit was logged as "unclassifiable" and sent again. If the
    reservation expired in between, the client tried to record the refused spend
    as an event instead.
- `ErrorResponse` ignores fields it does not know, and leaves `trace_id` or
  `cycles_evidence` empty when it cannot read them, instead of failing.
- `ReservationSummary`, `ReservationDetail`, `ReleaseResponse` and
  `DecisionResponse` accept every field in the current spec. Parsing a
  reservation list failed when a row had `finalized_at_ms`, which current
  servers send for committed and released reservations.
- An error response whose JSON body is a string, number or array now gives the
  usual protocol exception. It could raise `TypeError` instead, also from a
  streaming reservation whose commit had failed.

### Changed

- `CyclesProtocolError.error_code` always holds the code as the server sent it.
  A code this client does not know became `"UNKNOWN"` whenever the client could
  read the error body, and `is_retryable()` then returned `True` even for a 4xx.
- A redirect (3xx) response to a commit is always scheduled for a retry with the
  same key, even if its body looks like a refusal.

### Added

- `trace_id` and `cycles_evidence` on `ErrorResponse`, `cycles_evidence` on
  `ReleaseResponse` and `DecisionResponse`, `committed_metadata` and `evidence`
  on `ReservationDetail` and `ReservationSummary`, and `committed`,
  `finalized_at_ms` and `metadata` on `ReservationSummary`.
- `ReservationEvidence`, the type of the `evidence` field.

## [0.5.4] - 2026-12-09

### Fixed

- **Expired-commit fallback events send `overage_policy=ALLOW_IF_AVAILABLE`.**
  When a commit finds its reservation expired, the client records the spend
  with `POST /v1/events`. That body omitted the policy, relying on the old
  spec default. Since cycles-protocol runtime 0.1.25.19 (cycles-server
  0.1.25.64) an omitted policy inherits the budget's
  `commit_overage_policy` or the tenant's `default_commit_overage_policy`, so a `REJECT` setting with insufficient funds
  refused spend that had already happened. New fallback bodies now send the
  policy explicitly.
- Fallback events already journaled by 0.5.3 or earlier are replayed exactly
  as stored. Adding the field to them could turn a same-key replay of an event
  that already applied into `409 IDEMPOTENCY_MISMATCH`.

## [0.5.3] - 2026-08-06

### Added

- `stream_reservation()` accepts an optional caller-supplied
  `idempotency_key`, enabling framework adapters to preserve stable upstream
  call identities. Commit and release keys are derived from it.
- `raise_on_commit_failure=True` surfaces a `CyclesProtocolError` only after
  known spend has been persisted and recovery queued. `settlement_error` and
  `release_error` expose the corresponding best-effort outcome when callers
  keep the default non-raising behavior.

### Fixed

- Lifecycle and streaming paths no longer release a reservation after a
  recognized commit rejection. The guarded action already spent the resource;
  releasing at that point returned budget for known spend.
- Sync and async decorator lifecycles now release only when the guarded
  function itself fails. Missing required `actual` configuration fails before
  reservation, post-action settlement/setup errors never release known spend,
  and a failing or invalid `actual` callback commits the estimate with
  `metadata.actual_source="estimate"`.
- Async cancellation while the guarded function is running now follows the
  same best-effort release path as ordinary function exceptions.
- The shared `CR-BOUNDARY-001` conformance binding follows the strengthened
  missing-actual preflight regression, keeping the 12-scenario durable profile
  executable after the test was renamed.
- Stream first-attempt requests use the typed SDK request models while durable
  retries retain their schema-equivalent journal dictionaries.
- The LangChain callback example now uses the managed reservation lifecycle,
  normalized `AIMessage.usage_metadata`, cached-input pricing, a stable run key,
  and concurrent run tracking. It enables callback error propagation so reserve
  denial cannot be swallowed, and it no longer drops failed commit responses.

## [0.5.2] - 2026-07-29

### Added

- Bind all shared durable-recovery and guarantee-boundary scenarios from the
  protocol repository into pull-request and release CI.
- Expose `cycles_evidence` on `CommitResponse`.

### Fixed

- Persist known actual usage before the first commit request, recover expired
  commits through `/v1/events`, and accept only exact HTTP 200/201
  schema-valid commit/event responses as terminal success.
- Use `v2-<sha256(exact UTF-8 reservation id)>.json` journal filenames, safely
  migrate matching legacy records, and preserve collision-free cross-SDK
  replay.
- Retain durable settlement records for contradictory retryable 4xx envelopes,
  and report heartbeat transport failures with their same-key retry or stop
  disposition.
- Quarantine unsupported or structurally invalid journal records without
  aborting replay, keep serialization failures best-effort, and report exact
  native test evidence to the shared conformance runner.

## [0.5.1] - 2026-07-27

### Fixed

- **Final lease-response and timing conformance (supersedes the older fallback wording below).** Both server-authoritative and fieldless fallback scheduling count only a complete, schema-valid HTTP 200 create/extend response as success; malformed or non-200 2xx responses remain ambiguous and are recovered with the same idempotency key. Create performs one same-key recovery attempt, the enforced timeout covers the whole attempt, post-receipt setup time is deducted from the first delay, and reliable RTT samples gathered before a rolling-upgrade server starts sending `remaining_ttl_ms` remain part of the safety budget.
- **Heartbeat redesign (conservative lead lower bound, immediate prime, regime-aware cadence)**: four adversarial review rounds refined the design. The heartbeat maintains `lead_min = Σ measured grants − monotonic elapsed` (grants = differences of successive returned `expires_at_ms` — the same server frame; no cross-clock arithmetic anywhere), starting at 0, so the FIRST extension fires immediately: any bounded first delay could outlive a tenant-policy-capped lease (a 24h request silently capped to seconds would expire before a delayed first beat), and priming costs one extension without changing total protected runtime. Cadence then splits by regime, detected from the measured grant: when the grant tracks the requested lease, cadence = `clamp(grant/2, 500ms, ttl/2)` — per-extend policy clamps automatically tighten the beat; when the grant merely mirrors elapsed time (maximum-lead clamping: `grant ≤ 0`, or `grant < 0.9×ttl` with `grant` inside `[0.75, 1.25]×elapsed-since-last-success`), no cadence signal exists on the wire — the loop holds `min(ttl/2, 30s)` and warns once that the extension budget will deplete, instead of collapsing to the floor and burning `max_extensions` in seconds. The band's lower edge makes misclassification non-sticky: a real per-extend grant seen across a skip-doubled gap (where grant ≈ elapsed exactly) lands in the hold once, but at the held cadence its grant/elapsed ratio falls below 0.75 and cadence re-tightens — with an upper bound alone the hold would stick and a clamped-grant lease would decay to a lapse. A transient failure on the primed (delay-0) beat backs off to the held cadence — never a hot loop. Skip when `lead_min ≥ 1.5×last_grant`. The HTTP `Date` header plays no role in the heartbeat (RFC 9110 §6.6.1: best-effort, whole-second, and possibly a different clock than the one stamping `expires_at_ms` — Redis TIME in the reference server); `CyclesResponse.server_date_ms` remains as a general accessor. Failed extends retry with the same idempotency key; permanent codes (`RESERVATION_EXPIRED`/`RESERVATION_FINALIZED`/`MAX_EXTENSIONS_EXCEEDED`/`TENANT_CLOSED`/`NOT_FOUND`, raw 404/410) stop the heartbeat; no interval floor. Spec guidance: cycles-protocol#148.
- **Heartbeat (superseded intermediate designs, kept for history)**: the initial alternate-beat fix traded outward drift for inward-drift liveness hazards (single-failure lead-0 retry, guaranteed lapse for ttl < 2s under the old 1s interval floor, RTT slippage) found by adversarial self-review. The heartbeat now estimates its remaining lead from the authoritative `expires_at_ms` the server returns — compared clock-skew-free (server-frame differences + client-monotonic elapsed only) — and extends when lead < 1.5×ttl. It also: derives the **effective TTL** from `expires_at_ms − Date` header (tenant policy `max_reservation_ttl_ms`, default 1h, silently caps grants — a 24h request would otherwise heartbeat 12h late); reuses the same idempotency key when retrying a failed extend (a lost response cannot double-extend); stops permanently on `RESERVATION_EXPIRED`/`RESERVATION_FINALIZED`/`MAX_EXTENSIONS_EXCEEDED`/`TENANT_CLOSED`/`NOT_FOUND`; and drops the 1s interval floor. Spec guidance: cycles-protocol#148.
- **Heartbeat extend drift** (superseded by the redesign above, kept for history): `extend_by_ms` is relative to the reservation's *current* `expires_at_ms` (spec), but the heartbeat extended by the full `ttl_ms` on every `ttl/2` beat — drifting expiry outward by `ttl/2` per beat. A killed process left its reserved budget locked until the drifted expiry (a zombie-reservation window scaling with runtime, bounded only by `max_extensions`), and long runs burned the `max_extensions` budget twice as fast as needed, losing heartbeat protection mid-flight. All four heartbeats (both lifecycles, both streaming context managers) now use alternate-beat extension: extend on the first beat and every second beat after a success, retrying immediately after a failure. Expiry lead stays within `[ttl/2, 1.5×ttl]`; extension consumption is halved. Fleet-wide fix (TS/Java/Rust ship the same change); spec guidance added in cycles-protocol#148.

### Added

- **Server-authoritative heartbeat scheduling via `remaining_ttl_ms`** (spec v0.1.25.16, cycles-protocol#148): when a create or extend response carries `remaining_ttl_ms` — the server's own statement of the live lease, measured on the clock that stamps `expires_at_ms` — the heartbeat runs the spec's NORMATIVE algorithm: per-attempt monotonic rtt (max tracked), `lead_floor = max(0, remaining − rtt)`, `attempt_budget = max(request_timeout_budget, 1s, 2×max rtt)` (the SDK's enforced httpx timeouts: connect + read + write), `safety_margin = max(1s, 2×max rtt)`, `retry_reserve = 2×attempt_budget + safety_margin`, next beat at `lead_floor − retry_reserve` after response receipt, recomputed on every field-bearing schema-valid HTTP 200 — never accumulated from expiry differences; the heuristic `lead_min` skip is bypassed and no primed first extension is spent (the create response's field drives the first delay). Only a schema-valid 200 counts as an observed success: an ambiguous non-200 2xx is recovered with the SAME idempotency key. Transient failures (timeout/connection/5xx/429/ambiguous 2xx) recover while the freshly recomputed `retry_window = lead_estimate − attempt_budget − safety_margin` stays positive (progress-guarded against zero-time loops; window < 0 stops and surfaces); a 429's `Retry-After` (delta-seconds) is honored only inside the window, never re-invented earlier; other 4xx stop without key rotation. A success whose lease cannot hold the retry reserve permits ONE immediate fresh attempt, then the heartbeat stops and surfaces that the lease is shorter than the retry-safety budget. Grants/lead bookkeeping keeps running in both modes, so the heuristic below takes over seamlessly if the field disappears; fieldless servers see unchanged fallback behavior. The heuristic (conservative lead lower bound + regime band) is now explicitly a **best-effort fallback**: spec review round 5 proved regime detection from `(grant, elapsed)` observables undecidable in general — the band's sticky window `grant ∈ [0.75×min(ttl/2, 30s), 0.9×ttl)` misclassifies permanently — which is precisely why the wire field exists.
- `metadata.actual_source: "estimate"` is stamped on commits whose actual was structurally defaulted from the estimate (`@cycles` without an `actual` expression; streams with no recorded cost or a raised `cost_fn`), so audit evidence distinguishes measured spend from assumed spend. Defaults are unchanged; the marker flows into `/v1/events` recovery bodies via the shared metadata.

## [0.5.0] - 2026-07-27

Durable commit retries. Previously a commit that failed transiently lived only in an in-memory daemon thread (or an unreferenced asyncio task): a process exit — even a clean one — dropped it, and once the reservation's grace period elapsed the server's expiry sweep returned the reserved budget to the pool, permanently under-counting spend that had already happened. Pending commits are now journaled to disk before retry, replayed on the next run, flushed (bounded) at interpreter exit, and — when the reservation has already expired — recovered via `POST /v1/events`, the spec's post-hoc direct-debit endpoint.

### Added

- `runcycles.journal`: file-per-commit `CommitJournal` (atomic write, idempotent replay). Config: `journal_enabled` (default `True`), `journal_dir` (default `~/.runcycles/commit-journal`), `retry_flush_timeout` (default 10 s); env `CYCLES_JOURNAL_ENABLED`, `CYCLES_JOURNAL_DIR`, `CYCLES_RETRY_FLUSH_TIMEOUT`. Records are partitioned into per-identity subdirectories (directories `0700`, files `0600` where supported) keyed by a non-secret PBKDF2-HMAC-SHA256 fingerprint of the server plus principal — the configured `tenant` when set (rotation-safe: any same-tenant credential can settle the records), else the API key — so clients with different servers or principals sharing a journal directory never replay each other's records, and one identity's replay claim cannot starve another's. The first engine created per identity replays surviving entries; corrupt files are renamed `*.corrupt` for operator triage.
- Event fallback: when a commit (first attempt or retry) returns `RESERVATION_EXPIRED`, the SDK posts the spend to `/v1/events` reusing the commit's idempotency key, with `metadata.recovered_reservation_id` / `metadata.recovery_reason` markers and no `overage_policy` (spec default `ALLOW_IF_AVAILABLE` never rejects). Applies to the `@cycles` lifecycles and both streaming context managers. `RESERVATION_FINALIZED` is still treated as settled.
- `flush()` on both retry engines; a process-wide `atexit` hook flushes sync engines under one shared `retry_flush_timeout` deadline (not per engine) so daemon retry threads aren't killed mid-backoff on clean exit and shutdown time stays bounded regardless of engine count.
- Rate-limit awareness end to end: HTTP 429 / `LIMIT_EXCEEDED` on the *first* commit attempt schedules a retry instead of releasing the reservation (a release would return budget for spend that already happened) in all four lifecycle variants, passing the server's `Retry-After` into the engine; on retried commit/event attempts the journal entry is retained and the next attempt waits at least `Retry-After` (consistent with `ErrorCode.is_retryable`). The `Retry-After` floor is persisted in the journal record as an absolute `not_before_ms`, so a restart during a long server-mandated wait does not replay into the window early.
- Authentication failures (401/403) on any commit attempt — first or retried — and on event fallbacks journal the spend instead of releasing or discarding it, so spend recorded during a key misconfiguration or rotation window replays once credentials are fixed.

### Fixed

- Self-review hardening (fleet-wide adversarial review): filename sanitization is ASCII-explicit, matching the TS/Java SDKs, so sibling SDKs sharing a tenant identity directory can always discard records this SDK wrote (and vice versa); the two cross-SDK PBKDF2 fingerprint vectors are now pinned in this suite; a whitespace-only `tenant` falls back to the key principal (matching Java); honored `Retry-After` values and restored journal floors are clamped to 1 hour; HTTP 410 triggers the expired/event-fallback path even when the response body was mangled in transit; a 4xx with no recognizable protocol error code (proxy error pages, forward-compat future codes) is no longer treated as a genuine rejection — the journal entry is retained and the reservation is never released; the base journal directory is also permission-tightened and stale temp files from crashed writers are reaped after 1 hour.
- With `retry_enabled=False`, failed commits were dropped with only a warning; they are now journaled for replay (the old drop behavior remains only when the journal is also disabled).
- `AsyncCommitRetryEngine` created retry tasks without holding a reference, so a pending retry could be garbage-collected mid-flight; task references are now held until completion.
- Commit retries exhausting, or landing after expiry, no longer lose the spend record silently: the journal entry is retained (transient exhaustion) or the event fallback records it (expiry).

---

`TENANT_CLOSED` + `LIMIT_EXCEEDED` error-code support. `TENANT_CLOSED` implements the runtime spec v0.1.25.13 revision of `cycles-protocol-v0.yaml` ([runcycles/cycles-protocol#125](https://github.com/runcycles/cycles-protocol/pull/125)): servers return HTTP 409 `error=TENANT_CLOSED` on reservation create/commit/release/extend when the owning tenant is CLOSED (mirrors governance spec Rule 2). `LIMIT_EXCEEDED` closes the same class of gap for the runtime spec v0.1.25.12 revision (2026-07-04): HTTP 429 rate-limit responses carry `error=LIMIT_EXCEEDED` plus `Retry-After` / `X-RateLimit-Reset` headers.

### Added

- `ErrorCode.TENANT_CLOSED` enum member.
- `TenantClosedError` (subclass of `CyclesProtocolError`), raised at reservation-creation time by the `@cycles` decorator, `CyclesLifecycle`, and streaming reserve paths (the `_build_protocol_exception` surfaces) when the server returns `TENANT_CLOSED`; exported from `runcycles`. Commit/release-time `TENANT_CLOSED` responses follow the existing commit-failure policy (handled/released internally, not raised as typed exceptions); the programmatic client surfaces the code on `CyclesResponse` as usual.
- `CyclesProtocolError.is_tenant_closed()` helper.
- `ErrorCode.LIMIT_EXCEEDED` enum member (spec order, after `MAX_EXTENSIONS_EXCEEDED`), classified retryable by `ErrorCode.is_retryable` and `CyclesProtocolError.is_retryable()` — a 429 rate limit is transient and the spec instructs clients to retry after the indicated delay. Enum-only by design, matching the `BUDGET_FROZEN`/`BUDGET_CLOSED` pattern: it is not a reservation-lifecycle denial, so no exception subclass or lifecycle mapping is warranted.
- `Retry-After` header exposure: the client now captures the HTTP `Retry-After` header (how 429 rate-limit responses carry the delay per the spec) and exposes it as `CyclesResponse.retry_after_ms_header` (seconds → ms; non-integer forms ignored gracefully). `_build_protocol_exception` falls back to it for `retry_after_ms` when the body carries no `retry_after_ms` field (body wins when both are present). No auto-retry behavior change — the delay is surfaced, not consumed.

### Notes

- Purely additive; no wire-format change. Before this release, servers returning `TENANT_CLOSED` were handled via the existing forward-compat path: `ErrorCode.from_string` mapped the unrecognized string to `ErrorCode.UNKNOWN`, so the reservation-creation surfaces raised plain `CyclesProtocolError` with `error_code == "UNKNOWN"` — which `is_retryable()` treats as retryable. With this release the code is recognized, surfaces as `TenantClosedError` with `error_code == "TENANT_CLOSED"`, and is correctly non-retryable.
- `LIMIT_EXCEEDED` previously also fell through to `ErrorCode.UNKNOWN`, which happened to be retryable — so its retry semantics are unchanged; it is now typed instead of accidental. `TENANT_CLOSED` moved to sit after `LIMIT_EXCEEDED` in the enum to mirror the spec's declaration order exactly.

## [0.4.3] - 2026-05-22

Wire-passthrough verification for `expires_from`/`expires_to` and `finalized_from`/`finalized_to` query params on `list_reservations`. Implements `cycles-protocol-v0.yaml` revision 2026-05-22 ([runcycles/cycles-protocol#98](https://github.com/runcycles/cycles-protocol/pull/98)) on the client side; runcycles/cycles-server#163 ships the server impl.

### Added

- Sync + async regression tests confirming `list_reservations` forwards the four new ISO-8601 window params to the URL query string byte-exactly. Unlike `from` (a Python keyword), the new param names are plain kwargs:
  ```python
  client.list_reservations(
      expires_from="2026-05-22T00:00:00Z",
      expires_to="2026-05-23T00:00:00Z",
      finalized_from="2026-05-15T00:00:00Z",
      finalized_to="2026-05-22T00:00:00Z",
  )
  ```

### Notes

- No protocol or wire-format change. Servers older than v0.1.25.21 will silently ignore the params per the additive-parameter guarantee in `cycles-protocol-v0.yaml`.
- 393 tests pass at 100% coverage (gate ≥95%).

## [0.4.2] - 2026-05-21

Wire-passthrough verification for the new `from` / `to` query params on `list_reservations`. Implements `cycles-protocol-v0.yaml` revision 2026-05-21 ([runcycles/cycles-protocol#97](https://github.com/runcycles/cycles-protocol/pull/97)) on the client side; runcycles/cycles-server#160 ships the server impl.

### Added

- Sync + async regression tests confirming `list_reservations` forwards `from` / `to` ISO-8601 date-time values to the URL query string byte-exactly. The client's `**query_params` signature already accepted these — the tests lock that in so future tightening cannot drop the params silently.

### Notes

- **`from` is a Python reserved keyword.** Callers cannot write `client.list_reservations(from="...", to="...")` directly. The supported pattern is the dict-unpack form:
  ```python
  client.list_reservations(**{"from": "2026-05-21T00:00:00Z", "to": "2026-05-22T00:00:00Z"})
  ```
  The wire format is identical; only the Python call-site syntax differs.
- No protocol or wire-format change. Servers older than v0.1.25.20 will silently ignore the params per the additive-parameter guarantee in `cycles-protocol-v0.yaml`.
- 391 tests pass at 100% coverage (gate ≥95%).

## [0.4.1] - 2026-05-08

PyPI metadata refresh for category-search discovery. No code changes; package wire format and API are identical to 0.4.0.

### Changed

- `pyproject.toml`: rewrote `description` to lead with the literal category-search phrase ("Python AI agent budget control — enforce LLM cost limits, tool permissions, and multi-tenant policies before agent actions execute"). Expanded `keywords` from 12 to 21, organized into category-search terms, framework targeting (`langgraph`, `crewai`, `autogen`, `openai-agents`, `mcp`, etc.), and brand. Added `Topic :: Scientific/Engineering :: Artificial Intelligence` classifier for PyPI browse-by-category surfacing.

## [0.4.0] - 2026-04-27

Dynamic subject and action fields on the `@cycles` decorator.

### Added

- Subject fields (`tenant`, `workspace`, `app`, `workflow`, `agent`, `toolset`), action fields (`action_kind`, `action_name`, `action_tags`), and `dimensions` now accept callables in addition to constants. Callables are invoked with the decorated function's `*args, **kwargs` at reservation time, enabling per-call budget routing and dynamic action labeling. Mirrors the Java client's SpEL behavior. (#45)

### Changed

- `_build_reservation_body` signature widened to thread `args` / `kwargs` through to the new `_resolve_value` helper. Internal API only; no protocol or wire-format changes.

## [0.3.0] - 2026-04-08

Add streaming support.

### Added

- Claude settings and git workflow guidelines (#22)
- `CLAUDE.md`, `settings.json`, and SessionStart hook (#24)
- Coverage badge reflecting actual coverage (#32)
- Project URLs for PyPI sidebar links (#34)
- Real integration tests for nightly pipeline (#36)
- `StreamReservation` context manager for streaming DX (#39)

### Changed

- Standardize `CLAUDE.md` and `settings.json`: fix typo, add schema, add gitignore entries (#23)
- Refactor CI workflow to use shared workflow from `.github` repository (#25)
- Analyze codebase metrics (#26)
- Improve package metadata and discoverability (#33)
- Bump `actions/upload-artifact` from 4 to 7 (#31)
- Bump `actions/checkout` from 4 to 6 (#30)
- Bump `actions/setup-python` from 5 to 6 (#29)
- Bump `actions/download-artifact` from 4 to 8 (#28)

### Fixed

- Contract test UTF-8 encoding for Windows compatibility (#27)
- API response codes and parameter names in integration tests (#37)
- Guard `requests` import so CI collection doesn't fail (#38)

## [0.2.0] - 2026-03-24

Bug fixes, support for 0.1.24 spec, more tests.

### Added

- Comprehensive integration examples for Cycles Python client (#9)
- API key creation instructions to README (#13)
- Badges to README for PyPI, CI, and License (#15)
- Documentation links to README (#16)
- Documentation for nested `@cycles` decorator behavior and best practices (#17)
- Budget state and extension error codes, charged amount to response (#20)

### Changed

- Raise test coverage threshold from unconfigured to 95% (#10)
- Move coverage config to `[tool.coverage]` so pytest works without pytest-cov (#12)
- Analyze spring issue (#18)
- Default overage policy from `REJECT` to `ALLOW_IF_AVAILABLE` (#19)
- Bump version to 0.2.0 for protocol v0.1.24 (#21)

### Removed

- Redundant `--cov-fail-under=85` from CI workflow (#11)

### Fixed

- Broken docs URLs and add API key comment to examples (#14)

## [0.1.3] - 2026-03-15

Minor updates, bug fixes, test coverage.

### Added

- Comprehensive audit report and code quality improvements (#7)
- Enforce 85% pytest coverage threshold in CI (#8)

### Changed

- Review Python cycles client (#5)

### Fixed

- Close all coverage gaps, achieve 100% coverage (#6)

## [0.1.2] - 2026-03-13

Cleanup, bug fixes, spec alignment, test coverage.

### Added

- Comprehensive test coverage and input validation (#2)
- Validate Python client (#4)

### Fixed

- Enforce spec-required fields and fix estimate validation (#3)

## [0.1.1] - 2026-03-12

### Changed

- Minor doc updates.

## [0.1.0] - 2026-03-12

Initial public release.

### Added

- Comprehensive error handling and improved API model validation (#1)

[0.4.1]: https://github.com/runcycles/cycles-client-python/compare/v0.4.0...v0.4.1
[0.4.0]: https://github.com/runcycles/cycles-client-python/compare/v0.3.0...v0.4.0
[0.3.0]: https://github.com/runcycles/cycles-client-python/compare/v0.2.0...v0.3.0
[0.2.0]: https://github.com/runcycles/cycles-client-python/compare/v0.1.3...v0.2.0
[0.1.3]: https://github.com/runcycles/cycles-client-python/compare/v0.1.2...v0.1.3
[0.1.2]: https://github.com/runcycles/cycles-client-python/compare/v0.1.1...v0.1.2
[0.1.1]: https://github.com/runcycles/cycles-client-python/compare/v0.1.0...v0.1.1
[0.1.0]: https://github.com/runcycles/cycles-client-python/releases/tag/v0.1.0
