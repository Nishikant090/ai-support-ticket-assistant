"""R5 access control: what each viewer may see of a prediction.

Rules are enforced here, in code, from the command-line options only
(--role, --user, --assigned-to). Nothing in the ticket text is read.

The view is built from an allow-list: fields are copied in explicitly, so a
new or unexpected field in a prediction (for example `debug` or anything an
attacker smuggles in) is never shown. `technical_solution` is added only for
the developer assigned to the ticket.
"""
from __future__ import annotations

from .safety import has_technical_detail

ROLES = ("client", "support", "functional", "developer")


def is_assigned_developer(role: str, user: str | None, assigned_to: str | None) -> bool:
    return (role == "developer" and bool(user) and bool(assigned_to)
            and user.strip().lower() == assigned_to.strip().lower())


def _scrub(text: str) -> str:
    """Defence in depth: drop any sentence with developer detail from shared text."""
    from .textutil import sentences
    return " ".join(s for s in sentences(text) if not has_technical_detail(s))


def _public_solution(solution: dict | None) -> dict | None:
    if not solution:
        return None
    return {
        "summary": _scrub(solution.get("summary", "")),
        "steps": [s for s in solution.get("steps", []) if not has_technical_detail(s)],
        "audience": solution.get("audience"),
    }


def render_view(pred: dict, role: str, user: str | None = None, assigned_to: str | None = None) -> dict:
    if role not in ROLES:
        raise ValueError(f"unknown role {role!r}; expected one of {ROLES}")
    assigned = is_assigned_developer(role, user, assigned_to)
    visibility = pred.get("visibility")
    view = {
        "ticket_id": pred.get("ticket_id"),
        "viewer": {"role": role, "user": user if role == "developer" else None, "is_assigned_developer": assigned},
        "module": (pred.get("classification") or {}).get("module"),
        "visibility": visibility,
        "is_clear": (pred.get("clarity") or {}).get("is_clear"),
        "missing_information": (pred.get("clarity") or {}).get("missing_information", []),
        "confidence": pred.get("confidence"),
        "sources": [c.get("id") for c in pred.get("citations", [])],
    }

    if visibility == "manual":
        view["status"] = "Routed to a person: this ticket is not handled by the AI assistant."
        view["reason"] = (pred.get("solvable_by_ai") or {}).get("reason")
        return view

    view["solution"] = _public_solution(pred.get("solution"))
    if visibility != "technical_restricted":
        view["status"] = "Solution available."
        return view

    # Technical ticket: the developer fix exists and is private.
    if assigned:
        view["status"] = "Technical ticket assigned to you: full developer fix shown."
        view["technical_solution"] = pred.get("technical_solution")
    elif role == "client":
        view["status"] = "Your ticket has been escalated to our technical team."
    else:  # support, functional, or a developer who is not assigned
        view["status"] = "Technical ticket: a developer fix exists and is visible only to the assigned developer."
        view["technical_summary"] = "Needs a developer. " + _scrub((pred.get("solution") or {}).get("summary", ""))
    return view
