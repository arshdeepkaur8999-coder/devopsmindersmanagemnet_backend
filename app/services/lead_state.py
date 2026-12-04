from app.core.exceptions import AppError

NEW, RESEARCHED, CONTACT_DRAFTED, CONTACTED = "new", "researched", "contact_drafted", "contacted"
REPLIED, QUALIFIED, PROPOSAL, WON, LOST = "replied", "qualified", "proposal", "won", "lost"
TERMINAL = {WON, LOST}

ALLOWED_TRANSITIONS: dict[str, set[str]] = {
    NEW: {RESEARCHED, CONTACT_DRAFTED, CONTACTED, LOST},
    RESEARCHED: {CONTACT_DRAFTED, CONTACTED, LOST},
    CONTACT_DRAFTED: {RESEARCHED, CONTACTED, LOST},
    CONTACTED: {CONTACT_DRAFTED, REPLIED, LOST},
    REPLIED: {CONTACTED, QUALIFIED, LOST},
    QUALIFIED: {REPLIED, PROPOSAL, LOST},
    PROPOSAL: {QUALIFIED, WON, LOST},
    WON: set(),
    LOST: {NEW, RESEARCHED},  # reopen
}


def ensure_transition(current: str, target: str) -> None:
    if target not in ALLOWED_TRANSITIONS.get(current, set()):
        raise AppError("INVALID_STATE_TRANSITION", f"Lead cannot move from '{current}' to '{target}'.", 409)
