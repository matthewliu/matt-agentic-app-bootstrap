"""Final ``verify()`` step for the bootstrap orchestrator (U7 / R5 / R8).

After ``STEP_RAILWAY_DEPLOY`` the orchestrator must confirm the deployed app
actually serves traffic BEFORE declaring the run a success (R5) — the
pipeline previously reported success while producing a broken app.
:func:`verify_deployment` polls ``GET <base_url>/health`` until HTTP 200,
bounded to ``max_health_attempts`` with exponential backoff (default budget
~5 minutes of bounded wait). Health not yet up within the bound (or a network
error) is **TRANSIENT** — the Railway deploy is async and DETACHED
(``railway up -d`` returns as soon as the build is accepted and does NOT wait
for health), so a multi-minute Dockerfile build + rollout can legitimately
exhaust the poll.

There is no auth probe. Google sign-in needs a person in a browser, and the
operator sets the Google settings after the deploy, so every protected route
returns 503 ``auth_not_configured`` at this point. That 503 is the expected
state, not a failure.

The orchestrator maps TRANSIENT → ``_fail(retryable=True)`` (resume re-checks
later once the rollout settles). STRUCTURAL stays as a discriminant for
callers that branch on it (KTD6); the health poll itself never returns it.

Purity / injectability: the HTTP client (a ``.get`` seam, e.g.
``httpx.Client``) is injected so tests never touch the network. Tests may
instead patch :data:`httpx`.
"""

from __future__ import annotations

import time
from collections.abc import Callable
from typing import Any

import httpx

#: Structured outcome discriminants returned in ``result["status"]``.
SUCCESS = "success"
TRANSIENT = "transient"
STRUCTURAL = "structural"

#: Health-poll bound + backoff defaults. ``railway up -d`` is DETACHED — per
#: the CLI's own help it "does not wait for the deployment to become healthy" —
#: so a first-run Dockerfile build + rollout legitimately takes SEVERAL minutes
#: before ``/health`` answers 200. The old 10-attempt / 8s-cap budget (~1 min
#: total) routinely exhausted before the app came up, flaking verify to
#: TRANSIENT on every first run. These defaults give ~5 minutes of bounded
#: wait: 15 attempts with backoff 1,2,4,8,16 then capped at 30s each ⇒ the 14
#: inter-poll sleeps sum to ~301s. Health-exhausted is already retryable, so
#: over-waiting only costs time, never correctness (the poll is still finite —
#: never an infinite loop). All three remain overridable per call.
DEFAULT_MAX_HEALTH_ATTEMPTS = 15
DEFAULT_BACKOFF_BASE_SECONDS = 1.0
DEFAULT_BACKOFF_MAX_SECONDS = 30.0

#: HTTP timeout (seconds) for the injected/default client.
DEFAULT_TIMEOUT_SECONDS = 10.0

def _backoff(attempt: int, base: float, cap: float) -> float:
    """Exponential backoff (no jitter — the sleep fn is injectable in tests)."""
    return min(base * (2**attempt), cap)


def verify_deployment(
    base_url: str,
    *,
    health_path: str = "/health",
    http_client: Any | None = None,
    max_health_attempts: int = DEFAULT_MAX_HEALTH_ATTEMPTS,
    backoff_base: float = DEFAULT_BACKOFF_BASE_SECONDS,
    backoff_max: float = DEFAULT_BACKOFF_MAX_SECONDS,
    sleep: Callable[[float], None] = time.sleep,
    timeout: float = DEFAULT_TIMEOUT_SECONDS,
) -> dict[str, Any]:
    """Verify a deployed app with a bounded ``/health`` poll.

    Args:
      base_url: Prod origin, e.g. ``https://<slug>-production.up.railway.app``
        (the orchestrator sources this from ``resource_ids['railway_domain']``).
      health_path: Unauthenticated health route. Default ``/health``.
      http_client: Injected ``.get`` client (e.g. ``httpx.Client``).
        ``None`` ⇒ a short-lived :class:`httpx.Client` is created and closed.
      max_health_attempts: Bound on health polls (>= 1).
      backoff_base / backoff_max: Exponential backoff between polls.
      sleep: Injectable sleep (tests pass a no-op).
      timeout: HTTP timeout for the default client.

    Returns:
      ``{"status": SUCCESS, "auth_checked": False}`` on success, or
      ``{"status": TRANSIENT, "error_code": ..., "message": ...}``.
      ``auth_checked`` is always False: verify does not check sign-in.
    """
    base = base_url.rstrip("/")
    health_url = base + health_path

    owns_client = http_client is None
    client = http_client if http_client is not None else httpx.Client(timeout=timeout)
    try:
        # ------------------------------------------------------------------
        # Bounded /health poll — never-200-within-bound is TRANSIENT.
        # ------------------------------------------------------------------
        healthy = False
        last_detail = ""
        attempts = max(1, max_health_attempts)
        for attempt in range(attempts):
            try:
                resp = client.get(health_url)
            except Exception as exc:  # noqa: BLE001 — network error = transient
                last_detail = f"network error: {exc}"
            else:
                if resp.status_code == 200:
                    healthy = True
                    break
                last_detail = f"HTTP {resp.status_code}"
            if attempt < attempts - 1:
                sleep(_backoff(attempt, backoff_base, backoff_max))

        if not healthy:
            # Slow rollout / app never came up within the bound. Transient so a
            # later --resume re-checks — a genuinely-dead app then needs
            # operator attention, but resume is operator-invoked, not automatic,
            # so this can never infinite-loop on its own.
            return {
                "status": TRANSIENT,
                "error_code": "VERIFY_HEALTH_UNAVAILABLE",
                "message": (
                    f"{health_url} never returned 200 within "
                    f"{attempts} attempts (last: {last_detail})"
                ),
            }

        return {"status": SUCCESS, "auth_checked": False}
    finally:
        if owns_client:
            try:
                client.close()
            except Exception:  # noqa: BLE001
                pass
