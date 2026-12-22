"""GET and PATCH /api/me: the caller's own profile.

The auth dependency is replaced with fixed claims (tests/conftest.py), so
these tests check the route itself. Auth, scope, CSRF, and native rules for
the same routes are in test_google_auth.py, test_agent_keys.py,
test_cli_login.py, and test_native_auth.py.
"""

import pytest
from httpx import AsyncClient

from app.db.models import UserProfile
from app.services import user_profile_service
from tests.conftest import TEST_USER_ID, TestSessionLocal


async def test_first_get_creates_the_profile_in_utc(async_client: AsyncClient, db_session):
    assert await db_session.get(UserProfile, TEST_USER_ID) is None
    reply = await async_client.get("/api/me")
    assert reply.status_code == 200
    body = reply.json()
    assert set(body) == {"user_id", "timezone", "created_at", "updated_at"}
    assert (body["user_id"], body["timezone"]) == (TEST_USER_ID, "UTC")
    assert await db_session.get(UserProfile, TEST_USER_ID) is not None


class TestBrowserTimezoneSync:
    """The client sends X-Timezone on every call. The server uses it only while
    the profile still has the "UTC" default, so a person's own choice stays."""

    async def test_first_request_stores_the_browser_timezone(self, async_client: AsyncClient):
        reply = await async_client.get("/api/me", headers={"X-Timezone": "Europe/Paris"})
        assert reply.json()["timezone"] == "Europe/Paris"

    async def test_a_utc_profile_takes_the_browser_timezone_once(self, async_client: AsyncClient):
        assert (await async_client.get("/api/me")).json()["timezone"] == "UTC"
        synced = await async_client.get("/api/me", headers={"X-Timezone": "Asia/Tokyo"})
        assert synced.json()["timezone"] == "Asia/Tokyo"
        kept = await async_client.get("/api/me", headers={"X-Timezone": "Europe/Paris"})
        assert kept.json()["timezone"] == "Asia/Tokyo"

    async def test_a_zone_other_than_utc_is_never_replaced(self, async_client: AsyncClient):
        # Known limit: a stored "UTC" counts as "not set", so a person who
        # chooses UTC gets the browser zone on the next signed-in page load.
        await async_client.patch("/api/me", json={"timezone": "America/New_York"})
        reply = await async_client.get("/api/me", headers={"X-Timezone": "Asia/Tokyo"})
        assert reply.json()["timezone"] == "America/New_York"

    async def test_a_stale_utc_read_never_replaces_a_newer_choice(self, test_user, db_session):
        # The race: a page load reads the profile as "UTC". Before it writes
        # the browser zone, a PATCH from the same person commits a choice.
        stale = await db_session.get(UserProfile, TEST_USER_ID)
        assert stale.timezone == "UTC"
        async with TestSessionLocal() as other:
            row = await other.get(UserProfile, TEST_USER_ID)
            row.timezone = "Asia/Tokyo"
            await other.commit()
        profile = await user_profile_service.get_or_create_profile(
            db_session, TEST_USER_ID, default_timezone="Europe/Paris"
        )
        assert profile.timezone == "Asia/Tokyo"
        async with TestSessionLocal() as check:
            assert (await check.get(UserProfile, TEST_USER_ID)).timezone == "Asia/Tokyo"

    @pytest.mark.parametrize(
        "header", ["Not/AZone", "../etc/passwd", "/etc/localtime", "", "x" * 200]
    )
    async def test_a_bad_header_is_ignored(self, async_client: AsyncClient, header):
        reply = await async_client.get("/api/me", headers={"X-Timezone": header})
        assert reply.status_code == 200
        assert reply.json()["timezone"] == "UTC"


class TestUpdate:
    async def test_patch_changes_only_the_fields_sent(self, async_client: AsyncClient):
        reply = await async_client.patch("/api/me", json={"timezone": "Europe/Paris"})
        assert reply.status_code == 200
        assert reply.json()["timezone"] == "Europe/Paris"
        unchanged = await async_client.patch("/api/me", json={})
        assert unchanged.status_code == 200
        assert unchanged.json()["timezone"] == "Europe/Paris"

    @pytest.mark.parametrize(
        "body",
        [
            {"timezone": "Not/AZone"},
            {"timezone": "../etc/passwd"},
            {"timezone": None},
            {"timezone": "x" * 51},
            {"user_id": "google:someone-else"},
            {"timezone": "UTC", "user_id": "google:someone-else"},
        ],
    )
    async def test_a_bad_body_is_refused_and_changes_nothing(self, async_client: AsyncClient, body):
        await async_client.patch("/api/me", json={"timezone": "Europe/Paris"})
        reply = await async_client.patch("/api/me", json=body)
        assert reply.status_code == 422
        mine = (await async_client.get("/api/me")).json()
        assert (mine["user_id"], mine["timezone"]) == (TEST_USER_ID, "Europe/Paris")


# The `profile_updated` event needs a real credential, so test_agent_keys.py
# and test_native_auth.py check it.
