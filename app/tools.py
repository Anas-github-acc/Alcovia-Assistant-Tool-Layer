from __future__ import annotations

import re
from datetime import timedelta
from typing import Any

from app.auth import (
    ToolError,
    get_accessible_student_ids,
    match_students_by_name,
    resolve_authorized_session,
    resolve_target_student,
)
from app.store import (
    FAQ_MIN_COVERAGE,
    FAQ_RELATIVE_SCORE_FLOOR,
    MAX_FAQ_RESULTS,
    MAX_FEEDBACK_LEN,
    MAX_REASON_LEN,
    MAX_RESCHEDULES_PER_MONTH,
    MAX_SUMMARY_LEN,
    MIN_RESCHEDULE_NOTICE,
    DataStore,
    is_in_winter_break,
    parse_iso_date_strict,
    parse_iso_datetime_ist,
)

STOPWORDS = frozenset(
    {
        "a",
        "about",
        "an",
        "and",
        "another",
        "any",
        "are",
        "as",
        "at",
        "be",
        "by",
        "can",
        "could",
        "did",
        "different",
        "do",
        "does",
        "explain",
        "for",
        "from",
        "get",
        "has",
        "have",
        "how",
        "i",
        "if",
        "in",
        "is",
        "it",
        "many",
        "me",
        "mean",
        "meaning",
        "much",
        "my",
        "of",
        "on",
        "or",
        "our",
        "should",
        "some",
        "tell",
        "that",
        "the",
        "their",
        "there",
        "they",
        "this",
        "to",
        "we",
        "what",
        "when",
        "where",
        "which",
        "who",
        "why",
        "will",
        "with",
        "would",
        "you",
        "your",
    }
)

SYNONYM_MAP: dict[str, str] = {
    "move": "reschedule",
    "shift": "reschedule",
    "postpone": "reschedule",
    "rebook": "reschedule",
    "reschedule": "reschedule",
    "rescheduling": "reschedule",
    "rescheduled": "reschedule",
    "cost": "payment",
    "fee": "payment",
    "fees": "payment",
    "pay": "payment",
    "paying": "payment",
    "paid": "payment",
    "payment": "payment",
    "payments": "payment",
    "instalment": "payment",
    "instalments": "payment",
    "installment": "payment",
    "installments": "payment",
    "holiday": "break",
    "holidays": "break",
    "vacation": "break",
    "vacations": "break",
    "break": "break",
    "cancel": "miss",
    "miss": "miss",
    "missed": "miss",
    "missing": "miss",
    "skip": "miss",
    "absent": "miss",
    "college": "university",
    "colleges": "university",
    "university": "university",
    "universities": "university",
    "freeze": "pause",
    "hold": "pause",
    "pause": "pause",
    "paused": "pause",
    "length": "long",
    "duration": "long",
    "minutes": "long",
    "minute": "long",
    "reach": "contact",
    "message": "contact",
    "contact": "contact",
    "programme": "program",
    "program": "program",
    "mobile": "app",
    "children": "child",
    "child": "child",
    "switch": "change",
    "timing": "hours",
    "timings": "hours",
    "schedule": "held",
    "update": "update",
    "updates": "update",
    "updated": "update",
    "recorded": "tracked",
    "track": "tracked",
    "tracked": "tracked",
    "tracking": "tracked",
}


def _light_stem(token: str) -> str:
    if len(token) > 4 and token.endswith("ing"):
        return token[:-3]
    if len(token) > 4 and token.endswith("ed"):
        return token[:-2]
    if len(token) > 4 and token.endswith(("ches", "shes", "sses", "xes", "zes")):
        return token[:-2]
    if len(token) > 3 and token.endswith("s") and not token.endswith("ss"):
        return token[:-1]
    return token


def _tokenize_faq(text: str) -> list[str]:
    raw_tokens = re.findall(r"[a-z0-9]+", text.lower())
    has_mentor = "mentor" in raw_tokens or "mentors" in raw_tokens
    result: list[str] = []
    for tok in raw_tokens:
        if tok in STOPWORDS or len(tok) < 2:
            continue
        if tok == "change":
            result.append("change" if has_mentor else "reschedule")
            continue
        mapped = SYNONYM_MAP.get(tok)
        if mapped is not None:
            result.append(mapped)
        else:
            stemmed = _light_stem(tok)
            result.append(SYNONYM_MAP.get(stemmed, stemmed))
    return result


def _normalize_question_key(question: str) -> str:
    return " ".join(question.lower().strip().rstrip("?").split())


def _format_student(st: dict[str, Any]) -> dict[str, Any]:
    return {
        "student_id": st["student_id"],
        "name": st["name"],
        "grade": st["grade"],
        "coach_id": st["coach_id"],
        "status": st["status"],
    }


def _format_session(s: dict[str, Any]) -> dict[str, Any]:
    return {
        "session_id": s["session_id"],
        "student_id": s["student_id"],
        "type": s["type"],
        "mentor_name": s["mentor_name"],
        "start": s["start"],
        "duration_min": s["duration_min"],
        "status": s["status"],
        "summary": s["summary"],
    }


def _format_roadmap(roadmap: dict[str, Any]) -> dict[str, Any]:
    return {
        "student_id": roadmap["student_id"],
        "updated_at": roadmap["updated_at"],
        "goals": [
            {
                "goal_id": g["goal_id"],
                "title": g["title"],
                "milestones": [
                    {
                        "milestone_id": m["milestone_id"],
                        "title": m["title"],
                        "status": m["status"],
                        "due_date": m["due_date"],
                    }
                    for m in g.get("milestones", [])
                ],
            }
            for g in roadmap.get("goals", [])
        ],
    }


def _require_optional_str(args: dict[str, Any], key: str) -> str | None:
    val = args.get(key)
    if val is None:
        return None
    if not isinstance(val, str):
        raise ToolError("invalid_request", f"'{key}' must be a string.", 400)
    return val


def _require_nonempty_str(
    args: dict[str, Any], key: str, max_len: int | None = None
) -> str:
    val = args.get(key)
    if not isinstance(val, str) or not val.strip():
        raise ToolError("invalid_request", f"'{key}' must be a non-empty string.", 400)
    cleaned = val.strip()
    if max_len is not None and len(cleaned) > max_len:
        raise ToolError(
            "invalid_request",
            f"'{key}' must be at most {max_len} characters.",
            400,
        )
    return cleaned


def handle_list_students(
    store: DataStore, caller_id: str, role: str, args: dict[str, Any]
) -> dict[str, Any]:
    name = _require_optional_str(args, "name")
    accessible = get_accessible_student_ids(store, caller_id, role)
    if name is not None and name.strip():
        students = match_students_by_name(store, accessible, name)
    else:
        students = [store.students[sid] for sid in accessible]
    students.sort(key=lambda s: s["student_id"])
    return {"students": [_format_student(s) for s in students]}


def handle_get_roadmap(
    store: DataStore, caller_id: str, role: str, args: dict[str, Any]
) -> dict[str, Any]:
    sid = resolve_target_student(store, caller_id, role, args.get("student_id"))
    roadmap = store.roadmaps.get(sid)
    if roadmap is None:
        raise ToolError(
            "not_found", f"No roadmap has been created for student {sid} yet.", 404
        )
    return _format_roadmap(roadmap)


def handle_list_sessions(
    store: DataStore, caller_id: str, role: str, args: dict[str, Any]
) -> dict[str, Any]:
    sid = resolve_target_student(store, caller_id, role, args.get("student_id"))
    status = _require_optional_str(args, "status")
    if status is not None and status not in ("upcoming", "past"):
        raise ToolError(
            "invalid_request",
            "'status' must be 'upcoming', 'past', or omitted.",
            400,
        )

    student_sessions = [s for s in store.sessions if s["student_id"] == sid]
    if status == "upcoming":
        filtered = [
            s
            for s in student_sessions
            if s["status"] == "scheduled" and s["_start_dt"] >= store.now
        ]
    elif status == "past":
        filtered = [
            s
            for s in student_sessions
            if s["_start_dt"] < store.now or s["status"] == "completed"
        ]
    else:
        filtered = student_sessions

    filtered.sort(key=lambda s: (s["_start_dt"], s["session_id"]))
    return {"sessions": [_format_session(s) for s in filtered]}


def handle_get_progress(
    store: DataStore, caller_id: str, role: str, args: dict[str, Any]
) -> dict[str, Any]:
    sid = resolve_target_student(store, caller_id, role, args.get("student_id"))
    raw_from = _require_optional_str(args, "from")
    raw_to = _require_optional_str(args, "to")

    try:
        from_date = parse_iso_date_strict(raw_from) if raw_from is not None else None
        to_date = parse_iso_date_strict(raw_to) if raw_to is not None else None
    except ValueError as exc:
        raise ToolError("invalid_request", str(exc), 400) from exc

    if from_date is not None and to_date is not None and from_date > to_date:
        raise ToolError(
            "invalid_request", "'from' date must not be later than 'to' date.", 400
        )

    entries = []
    for entry in store.progress_logs:
        if entry["student_id"] != sid:
            continue
        d = entry["_date_obj"]
        if from_date is not None and d < from_date:
            continue
        if to_date is not None and d > to_date:
            continue
        entries.append(entry)

    entries.sort(key=lambda e: (e["_date_obj"], e["log_id"]))
    return {
        "entries": [
            {
                "log_id": e["log_id"],
                "student_id": e["student_id"],
                "date": e["date"],
                "text": e["text"],
            }
            for e in entries
        ]
    }


def handle_search_faqs(
    store: DataStore, caller_id: str, role: str, args: dict[str, Any]
) -> dict[str, Any]:
    query = _require_nonempty_str(args, "query")
    query_tokens = _tokenize_faq(query)
    if not query_tokens:
        return {"results": []}

    # Filter by audience first: internal entries only visible to coach
    allowed_faqs = [
        f
        for f in store.faqs
        if f.get("audience") == "all"
        or (role == "coach" and f.get("audience") == "internal")
    ]

    # Deduplicate superseded questions by keeping newest updated_at
    latest_by_question: dict[str, dict[str, Any]] = {}
    for f in allowed_faqs:
        q_key = _normalize_question_key(f["question"])
        existing = latest_by_question.get(q_key)
        if existing is None or f["updated_at"] > existing["updated_at"]:
            latest_by_question[q_key] = f

    query_token_set = set(query_tokens)
    cleaned_query = " ".join(query.lower().strip().rstrip("?").split())

    scored: list[tuple[float, str, str, dict[str, Any]]] = []
    for f in latest_by_question.values():
        q_norm = _normalize_question_key(f["question"])
        a_norm = " ".join(f["answer"].lower().split())
        q_toks = set(_tokenize_faq(f["question"]))
        a_toks = set(_tokenize_faq(f["answer"]))
        c_toks = set(_tokenize_faq(f.get("category", "")))

        q_hits = query_token_set & q_toks
        a_hits = query_token_set & a_toks
        c_hits = query_token_set & c_toks
        all_hits = q_hits | a_hits | c_hits
        if not all_hits:
            continue

        score = 3.0 * len(q_hits) + 1.0 * len(a_hits) + 0.5 * len(c_hits)
        if cleaned_query and cleaned_query in q_norm:
            score += 5.0
        elif cleaned_query and cleaned_query in a_norm:
            score += 2.0

        coverage = len(all_hits) / len(query_token_set)
        if len(query_token_set) >= 2 and coverage < FAQ_MIN_COVERAGE:
            continue
        if score < 1.0:
            continue

        scored.append((score, f["updated_at"], f["faq_id"], f))

    # Sort score descending, then updated_at descending, then faq_id ascending
    scored.sort(key=lambda item: (-item[0], -int(item[1].replace("-", "")), item[2]))
    if scored:
        top_score = scored[0][0]
        scored = [item for item in scored if item[0] >= FAQ_RELATIVE_SCORE_FLOOR * top_score]

    top = scored[:MAX_FAQ_RESULTS]
    return {
        "results": [
            {
                "faq_id": item[3]["faq_id"],
                "question": item[3]["question"],
                "answer": item[3]["answer"],
                "updated_at": item[3]["updated_at"],
            }
            for item in top
        ]
    }


def handle_reschedule_session(
    store: DataStore, caller_id: str, role: str, args: dict[str, Any]
) -> dict[str, Any]:
    # a. Validate args
    raw_session_id = args.get("session_id")
    raw_new_dt = args.get("new_datetime")
    if not isinstance(raw_session_id, str) or not raw_session_id.strip():
        raise ToolError("invalid_request", "'session_id' must be a non-empty string.", 400)
    if not isinstance(raw_new_dt, str) or not raw_new_dt.strip():
        raise ToolError(
            "invalid_request",
            "'new_datetime' must be an ISO-8601 datetime string with timezone offset.",
            400,
        )
    try:
        new_dt = parse_iso_datetime_ist(raw_new_dt)
    except ValueError as exc:
        raise ToolError(
            "invalid_request",
            f"Invalid 'new_datetime' (must be ISO-8601 with timezone offset): {exc}",
            400,
        ) from exc

    # b. Session lookup & authorisation + check/mutate/log atomically under action_lock
    with store.action_lock:
        session = resolve_authorized_session(store, caller_id, role, raw_session_id)
        student_id = session["student_id"]
        student = store.students[student_id]

        # c. Student status must be active
        if student["status"] != "active":
            raise ToolError(
                "invalid_request",
                "Cannot reschedule sessions while the student's programme is paused.",
                400,
            )

        # d. Session must be scheduled and in the future relative to meta.json now
        orig_start = session["_start_dt"]
        if session["status"] != "scheduled" or orig_start < store.now:
            raise ToolError(
                "invalid_request",
                "Only upcoming scheduled sessions can be rescheduled.",
                400,
            )

        # e. Minimum 12 hours' notice (FAQ F017)
        if orig_start - store.now < MIN_RESCHEDULE_NOTICE:
            raise ToolError(
                "invalid_request",
                "Sessions require at least 12 hours' notice to reschedule.",
                400,
            )

        # f. new_datetime must be in the future and different from current start
        if new_dt <= store.now:
            raise ToolError(
                "invalid_request",
                "New session time must be in the future.",
                400,
            )
        if new_dt == orig_start:
            raise ToolError(
                "invalid_request",
                "New session time must be different from the current session time.",
                400,
            )

        # g. Winter break check (FAQ F016: 30 Dec through 3 Jan inclusive in IST)
        if is_in_winter_break(new_dt):
            raise ToolError(
                "invalid_request",
                "Sessions cannot be scheduled during the winter break (30 December to 3 January).",
                400,
            )

        # h. Overlap check for student and mentor across non-cancelled sessions
        new_end = new_dt + timedelta(minutes=session["duration_min"])
        mentor_id = session.get("mentor_id")
        mentor_name = session["mentor_name"]
        for other in store.sessions:
            if other["session_id"] == session["session_id"]:
                continue
            if other["status"] == "cancelled":
                continue
            same_student = other["student_id"] == student_id
            other_mentor_id = other.get("mentor_id")
            same_mentor = (
                other_mentor_id == mentor_id
                if (mentor_id and other_mentor_id)
                else other["mentor_name"] == mentor_name
            )
            if not (same_student or same_mentor):
                continue
            other_start = other["_start_dt"]
            other_end = other_start + timedelta(minutes=other["duration_min"])
            if new_dt < other_end and other_start < new_end:
                raise ToolError(
                    "invalid_request",
                    "That time is not available.",
                    400,
                )

        # i. Monthly cap (max 3 reschedules per student per IST calendar month of now)
        if store.get_monthly_reschedule_count(student_id, store.now) >= MAX_RESCHEDULES_PER_MONTH:
            raise ToolError(
                "invalid_request",
                "Monthly reschedule limit reached for this student.",
                400,
            )

        # All validations passed — mutate state & log
        old_start_iso = session["start"]
        session["_start_dt"] = new_dt
        session["start"] = new_dt.isoformat()
        store.increment_monthly_reschedule_count(student_id, store.now)
        store.append_action_log(
            {
                "timestamp": store.now.isoformat(),
                "tool": "reschedule_session",
                "caller_id": caller_id,
                "role": role,
                "session_id": session["session_id"],
                "student_id": student_id,
                "old_start": old_start_iso,
                "new_start": session["start"],
            }
        )

        return {"session": _format_session(session)}


def handle_escalate_to_coach(
    store: DataStore, caller_id: str, role: str, args: dict[str, Any]
) -> dict[str, Any]:
    reason = _require_nonempty_str(args, "reason", max_len=MAX_REASON_LEN)
    summary = _require_nonempty_str(args, "summary", max_len=MAX_SUMMARY_LEN)
    with store.action_lock:
        sid = resolve_target_student(store, caller_id, role, args.get("student_id"))

        coach_id = store.students[sid]["coach_id"]
        task_id = store.next_task_id()
        task = {
            "task_id": task_id,
            "student_id": sid,
            "coach_id": coach_id,
            "reason": reason,
        }
        store.append_action_log(
            {
                "timestamp": store.now.isoformat(),
                "tool": "escalate_to_coach",
                "caller_id": caller_id,
                "role": role,
                "task_id": task_id,
                "student_id": sid,
                "coach_id": coach_id,
                "reason": reason,
                "summary": summary,
            }
        )
        return {"task": task}


def handle_log_feedback(
    store: DataStore, caller_id: str, role: str, args: dict[str, Any]
) -> dict[str, Any]:
    text = _require_nonempty_str(args, "text", max_len=MAX_FEEDBACK_LEN)
    with store.action_lock:
        sid = resolve_target_student(store, caller_id, role, args.get("student_id"))

        feedback_id = store.next_feedback_id()
        feedback = {
            "feedback_id": feedback_id,
            "student_id": sid,
        }
        store.append_action_log(
            {
                "timestamp": store.now.isoformat(),
                "tool": "log_feedback",
                "caller_id": caller_id,
                "role": role,
                "feedback_id": feedback_id,
                "student_id": sid,
                "text": text,
            }
        )
        return {"feedback": feedback}


TOOL_HANDLERS = {
    "list_students": handle_list_students,
    "get_roadmap": handle_get_roadmap,
    "list_sessions": handle_list_sessions,
    "get_progress": handle_get_progress,
    "search_faqs": handle_search_faqs,
    "reschedule_session": handle_reschedule_session,
    "escalate_to_coach": handle_escalate_to_coach,
    "log_feedback": handle_log_feedback,
}
