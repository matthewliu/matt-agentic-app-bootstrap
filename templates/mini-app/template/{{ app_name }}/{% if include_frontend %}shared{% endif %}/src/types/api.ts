/**
 * Shared TypeScript types mirroring backend Pydantic models.
 * Keep in sync with app/models/ — see AGENTS.md, "Type sync contract", for the 3-place update rule.
 */

/** GET and PATCH /api/me (app/models/user_profile.py, UserProfileResponse). */
export interface UserProfile {
  user_id: string;
  timezone: string;
  created_at: string;
  updated_at: string;
}
