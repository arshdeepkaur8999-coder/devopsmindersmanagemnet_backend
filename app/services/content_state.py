from app.core.exceptions import AppError

DRAFT = "draft"
AWAITING = "awaiting_approval"
APPROVED = "approved"
SCHEDULED = "scheduled"
PUBLISHED = "published"
FAILED = "failed"

# Phase 2 uses draft/awaiting_approval/approved. Scheduling and publishing transitions are enforced here
# now so Phase 3/4 code cannot bypass approval.
ALLOWED_TRANSITIONS: dict[str, set[str]] = {
    DRAFT: {AWAITING},
    AWAITING: {APPROVED, DRAFT},
    APPROVED: {DRAFT, SCHEDULED, PUBLISHED, FAILED},
    SCHEDULED: {APPROVED, PUBLISHED, FAILED},
    PUBLISHED: set(),
    FAILED: {DRAFT, APPROVED},
}

EDITABLE = {DRAFT, APPROVED, FAILED}  # editing approved/failed content sends it back to draft (needs re-approval)
REVIEW_PENDING = {DRAFT, AWAITING}


def ensure_transition(current: str, target: str) -> None:
    if target not in ALLOWED_TRANSITIONS.get(current, set()):
        raise AppError(
            "INVALID_STATE_TRANSITION",
            f"Content cannot move from '{current}' to '{target}'.",
            409,
        )
