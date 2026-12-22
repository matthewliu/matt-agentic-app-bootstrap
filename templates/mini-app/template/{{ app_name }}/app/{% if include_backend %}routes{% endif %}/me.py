"""The caller's own profile: the smallest protected read and write.

Each `operation_id` is a stable public name: the CLI (`app/cli/operations.py`)
and the MCP server use the same string. Do not rename one without the others.
To add your own resource, follow docs/add-a-resource.md.
"""

from fastapi import APIRouter, Depends, Request
from sqlalchemy.ext.asyncio import AsyncSession

from app.auth.dependencies import get_or_create_user_profile
from app.db.engine import get_db
from app.db.models import UserProfile
from app.models.user_profile import UserProfileResponse, UserProfileUpdate
from app.services import user_profile_service
from app.telemetry import track

router = APIRouter(tags=["me"])


@router.get("/me", response_model=UserProfileResponse, operation_id="me_get")
async def get_me(profile: UserProfile = Depends(get_or_create_user_profile)):
    """The caller's own profile. The first call creates it."""
    return profile


@router.patch("/me", response_model=UserProfileResponse, operation_id="me_update")
async def update_me(
    request: Request,
    data: UserProfileUpdate,
    profile: UserProfile = Depends(get_or_create_user_profile),
    db: AsyncSession = Depends(get_db),
):
    """Change the caller's own profile. Only the fields sent change."""
    updated = await user_profile_service.update_profile(db, profile, data)
    track("profile_updated", request=request)
    return updated
