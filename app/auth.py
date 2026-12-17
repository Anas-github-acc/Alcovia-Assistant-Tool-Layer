from __future__ import annotations

from typing import Any

from app.store import DataStore, normalize_id

VALID_ROLES = frozenset({"teen", "parent", "coach"})


class ToolError(Exception):
    """Domain error mapped directly to the standard JSON error envelope."""

    def __init__(self, code: str, message: str, status_code: int = 400) -> None:
        super().__init__(message)
        self.code = code
        self.message = message
        self.status_code = status_code


def verify_caller(store: DataStore, caller_id: str, role: str) -> None:
    """Verify caller_id exists for the claimed role without normalising caller_id casing."""
    if role == "teen":
        if caller_id not in store.students:
            raise ToolError("forbidden", "Caller identity is not authorised.", 403)
    elif role == "parent":
        if caller_id not in store.parents:
            raise ToolError("forbidden", "Caller identity is not authorised.", 403)
    elif role == "coach":
        if caller_id not in store.coaches:
            raise ToolError("forbidden", "Caller identity is not authorised.", 403)
    else:
        raise ToolError("invalid_request", f"Unsupported role: {role!r}.", 400)


def get_accessible_student_ids(store: DataStore, caller_id: str, role: str) -> list[str]:
    """Return sorted list of student_ids the verified caller is authorised to access."""
    if role == "teen":
        return [caller_id] if caller_id in store.students else []

    if role == "parent":
        parent = store.parents.get(caller_id)
        if not parent:
            return []
        # Both parents.student_ids and students.parent_ids must agree
        allowed = [
            sid
            for sid in parent["student_ids"]
            if sid in store.students and caller_id in store.students[sid]["parent_ids"]
        ]
        return sorted(set(allowed))

    if role == "coach":
        coach = store.coaches.get(caller_id)
        if not coach:
            return []
        # Both coaches.student_ids and students.coach_id must agree
        allowed = [
            sid
            for sid in coach["student_ids"]
            if sid in store.students and store.students[sid]["coach_id"] == caller_id
        ]
        return sorted(set(allowed))

    return []


def is_authorized_for_student(
    store: DataStore, caller_id: str, role: str, student_id: str
) -> bool:
    return student_id in get_accessible_student_ids(store, caller_id, role)


def match_students_by_name(
    store: DataStore, student_ids: list[str], query: str
) -> list[dict[str, Any]]:
    """Filter a list of accessible student_ids by case-insensitive whitespace-normalised name."""
    cleaned = " ".join(query.strip().lower().split())
    if not cleaned:
        return [store.students[sid] for sid in student_ids]
    tokens = cleaned.split(" ")
    matches: list[dict[str, Any]] = []
    for sid in student_ids:
        st = store.students[sid]
        name_lower = st["name"].lower()
        name_tokens = name_lower.split(" ")
        if cleaned in name_lower or all(
            any(tok in nt for nt in name_tokens) for tok in tokens
        ):
            matches.append(st)
    return matches


def resolve_target_student(
    store: DataStore, caller_id: str, role: str, raw_student_id: Any
) -> str:
    """Resolve and authorise a single target student_id (optional in single-student tools)."""
    accessible = get_accessible_student_ids(store, caller_id, role)

    if raw_student_id is None:
        if len(accessible) == 0:
            raise ToolError("forbidden", "You do not have access to any students.", 403)
        if len(accessible) == 1:
            return accessible[0]
        options = ", ".join(
            f"{sid} ({store.students[sid]['name']})" for sid in accessible
        )
        raise ToolError(
            "needs_clarification",
            f"Multiple students are in your scope: {options}. Please specify student_id.",
            400,
        )

    if not isinstance(raw_student_id, str) or not raw_student_id.strip():
        raise ToolError("invalid_request", "student_id must be a non-empty string.", 400)

    sid = normalize_id(raw_student_id)
    if sid in store.students:
        if sid not in accessible:
            raise ToolError("forbidden", "You do not have access to this student.", 403)
        return sid

    # If the caller passed a name rather than an ID, only search within their own scope
    name_matches = match_students_by_name(store, accessible, raw_student_id)
    if len(name_matches) > 1:
        options = ", ".join(f"{st['student_id']} ({st['name']})" for st in name_matches)
        raise ToolError(
            "needs_clarification",
            f"Multiple students match that name: {options}. Please specify student_id.",
            400,
        )

    raise ToolError("not_found", f"Student {sid!r} was not found.", 404)


def resolve_authorized_session(
    store: DataStore, caller_id: str, role: str, raw_session_id: Any
) -> dict[str, Any]:
    """Look up a session by ID and authorise caller against its student."""
    if not isinstance(raw_session_id, str) or not raw_session_id.strip():
        raise ToolError("invalid_request", "session_id must be a non-empty string.", 400)

    sess_id = normalize_id(raw_session_id)
    session = store.sessions_by_id.get(sess_id)
    if session is None:
        raise ToolError("not_found", f"Session {sess_id!r} was not found.", 404)

    if not is_authorized_for_student(store, caller_id, role, session["student_id"]):
        raise ToolError("forbidden", "You do not have access to this session.", 403)

    return session
