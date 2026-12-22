"""Unit tests for :mod:`agentic_app_bootstrap.bootstrap.verify` (U7 / R5 / R8).

``verify_deployment`` is the final gate: it polls the deployed ``/health``
until 200 (bounded). Health never 200 within the bound, or a network error,
is TRANSIENT (KTD6). There is no auth probe: Google sign-in is set up by the
operator after the deploy, so ``auth_checked`` is always False.

The module is kept pure/injectable: an HTTP client (``.get`` seam) is
injected so these tests never touch the network.
"""

from __future__ import annotations

import inspect

from agentic_app_bootstrap.bootstrap import verify


# ---------------------------------------------------------------------------
# Injectable fakes
# ---------------------------------------------------------------------------


class FakeResp:
    def __init__(self, status_code: int):
        self.status_code = status_code


class FakeClient:
    """A minimal httpx.Client stand-in with a scripted response queue."""

    def __init__(self, get_responses=None):
        # Each entry is a FakeResp or an Exception (raised to simulate a
        # network error). Consumed in order across GET calls.
        self._get = list(get_responses or [])
        self.get_calls: list[tuple] = []
        self.closed = False

    def get(self, url, headers=None):
        self.get_calls.append((url, headers))
        item = self._get.pop(0)
        if isinstance(item, Exception):
            raise item
        return item

    def close(self):
        self.closed = True


def _no_sleep(_seconds):  # deterministic, instant tests
    return None


# ---------------------------------------------------------------------------
# Success: /health 200, health only
# ---------------------------------------------------------------------------


def test_health_200_is_success_and_reports_auth_not_checked():
    client = FakeClient(get_responses=[FakeResp(200)])
    result = verify.verify_deployment(
        "https://foo.up.railway.app/", http_client=client, sleep=_no_sleep
    )
    assert result == {"status": verify.SUCCESS, "auth_checked": False}
    # Exactly one unauthenticated GET to /health; no other route is probed.
    assert client.get_calls == [("https://foo.up.railway.app/health", None)]
    # An injected client belongs to the caller and is not closed.
    assert client.closed is False


def test_verify_has_no_token_minter():
    """The Logto app-token probe was removed with Logto sign-in."""
    assert "mint_token" not in inspect.signature(verify.verify_deployment).parameters
    assert not hasattr(verify, "make_m2m_token_minter")


# ---------------------------------------------------------------------------
# Transient: health 200 only after a couple polls (still succeeds in bound)
# ---------------------------------------------------------------------------


def test_health_becomes_200_after_polls_still_succeeds():
    slept: list[float] = []
    client = FakeClient(get_responses=[FakeResp(503), FakeResp(500), FakeResp(200)])
    result = verify.verify_deployment(
        "https://foo.up.railway.app",
        http_client=client,
        max_health_attempts=5,
        backoff_base=1.0,
        backoff_max=30.0,
        sleep=slept.append,
    )
    assert result["status"] == verify.SUCCESS
    assert len(client.get_calls) == 3
    # Exponential backoff between the polls.
    assert slept == [1.0, 2.0]


# ---------------------------------------------------------------------------
# Transient: health never 200 within the bound → TRANSIENT (retryable upstream)
# ---------------------------------------------------------------------------


def test_health_never_200_within_bound_is_transient():
    client = FakeClient(get_responses=[FakeResp(500), FakeResp(500), FakeResp(500)])
    result = verify.verify_deployment(
        "https://foo.up.railway.app",
        http_client=client,
        max_health_attempts=3,
        sleep=_no_sleep,
    )
    assert result["status"] == verify.TRANSIENT
    assert result["error_code"] == "VERIFY_HEALTH_UNAVAILABLE"
    assert "last: HTTP 500" in result["message"]
    # Exactly the bounded number of polls.
    assert len(client.get_calls) == 3


def test_default_health_budget_tolerates_multi_minute_rollout():
    """Finding 4b: ``railway up -d`` is DETACHED and a Dockerfile build+rollout
    takes several minutes, so the DEFAULT health-poll budget must span roughly
    ~5 minutes of bounded wait (health-exhausted is retryable, so over-waiting
    only costs time). Uses an injected sleep to keep the test instant."""
    slept: list[float] = []
    client = FakeClient(
        get_responses=[FakeResp(500)] * verify.DEFAULT_MAX_HEALTH_ATTEMPTS
    )
    result = verify.verify_deployment(
        "https://foo.up.railway.app",
        http_client=client,
        sleep=lambda s: slept.append(s),
    )
    assert result["status"] == verify.TRANSIENT
    assert result["error_code"] == "VERIFY_HEALTH_UNAVAILABLE"
    # Generous default: enough polls and cumulative backoff for a real rollout.
    assert verify.DEFAULT_MAX_HEALTH_ATTEMPTS >= 15
    assert sum(slept) >= 250, (
        f"default bounded wait {sum(slept)}s is too short for a detached "
        "multi-minute Railway rollout"
    )


def test_health_network_error_within_bound_is_transient():
    client = FakeClient(
        get_responses=[ConnectionError("refused"), ConnectionError("refused")]
    )
    result = verify.verify_deployment(
        "https://foo.up.railway.app",
        http_client=client,
        max_health_attempts=2,
        sleep=_no_sleep,
    )
    assert result["status"] == verify.TRANSIENT
    assert result["error_code"] == "VERIFY_HEALTH_UNAVAILABLE"
    assert "network error" in result["message"]
