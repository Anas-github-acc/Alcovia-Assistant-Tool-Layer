from __future__ import annotations

from typing import Any

ERROR_CODES_GUIDE = (
    "Error codes: "
    "'forbidden' = caller is not authenticated or not authorised for this student/session (do not retry with other IDs); "
    "'not_found' = the requested student_id, session_id, or roadmap does not exist (inform the user); "
    "'invalid_request' = missing/malformed arguments or a business policy rule prevents the action (fix arguments or explain the refusal); "
    "'needs_clarification' = multiple students are in the caller's scope or match the query (ask the user which student_id they mean)."
)

TOOLS_METADATA: list[dict[str, Any]] = [
    {
        "name": "list_students",
        "description": (
            "List the students this caller is authorised to access, optionally filtered by name. "
            "Call this first when a parent or coach refers to a student by name or when you need to discover valid student_id values in the caller's scope. "
            "Do NOT use this to look up students outside the caller's account. "
            + ERROR_CODES_GUIDE
        ),
        "input_schema": {
            "type": "object",
            "properties": {
                "name": {
                    "type": "string",
                    "description": "Optional partial or full student name filter (case-insensitive, whitespace-normalised). Filters only within the caller's authorised students.",
                }
            },
            "required": [],
            "additionalProperties": False,
        },
    },
    {
        "name": "get_roadmap",
        "description": (
            "Fetch a student's personal roadmap of goals and milestones with statuses and due dates. "
            "Call this when asked about goals, milestones, or what is left on a student's roadmap. "
            "Do NOT use this for dated weekly check-in notes (use get_progress) or session schedules (use list_sessions). "
            "If student_id is omitted and the caller has exactly one accessible student, that student is used automatically; otherwise needs_clarification is returned. "
            + ERROR_CODES_GUIDE
        ),
        "input_schema": {
            "type": "object",
            "properties": {
                "student_id": {
                    "type": "string",
                    "description": "Optional student ID (e.g. 'ST001'). Required if the caller has access to multiple students.",
                }
            },
            "required": [],
            "additionalProperties": False,
        },
    },
    {
        "name": "list_sessions",
        "description": (
            "List mentor sessions for a student, sorted earliest first, with timestamps in IST (+05:30). "
            "Call this when asked about upcoming sessions, past sessions, or to look up a session_id before rescheduling. "
            "Use status='upcoming' for future scheduled sessions, status='past' for past/completed sessions, or omit status for all sessions. "
            "If student_id is omitted and the caller has exactly one accessible student, that student is used automatically. "
            + ERROR_CODES_GUIDE
        ),
        "input_schema": {
            "type": "object",
            "properties": {
                "student_id": {
                    "type": "string",
                    "description": "Optional student ID (e.g. 'ST001'). Required if the caller has access to multiple students.",
                },
                "status": {
                    "type": "string",
                    "enum": ["upcoming", "past"],
                    "description": "Optional filter: 'upcoming' (scheduled and not yet started), 'past' (already started or completed), or omit for all sessions.",
                },
            },
            "required": [],
            "additionalProperties": False,
        },
    },
    {
        "name": "get_progress",
        "description": (
            "Retrieve dated progress log entries for a student, sorted earliest first. "
            "Call this when asked how a student has been doing over a period or for recent coach check-in updates. "
            "Do NOT use this for roadmap milestones (use get_roadmap). "
            "Dates 'from' and 'to' are optional, inclusive, and must use YYYY-MM-DD format. "
            "If student_id is omitted and the caller has exactly one accessible student, that student is used automatically. "
            + ERROR_CODES_GUIDE
        ),
        "input_schema": {
            "type": "object",
            "properties": {
                "student_id": {
                    "type": "string",
                    "description": "Optional student ID (e.g. 'ST012'). Required if the caller has access to multiple students.",
                },
                "from": {
                    "type": "string",
                    "description": "Optional inclusive start date in YYYY-MM-DD format.",
                },
                "to": {
                    "type": "string",
                    "description": "Optional inclusive end date in YYYY-MM-DD format (must not be earlier than 'from').",
                },
            },
            "required": [],
            "additionalProperties": False,
        },
    },
    {
        "name": "search_faqs",
        "description": (
            "Search Alcovia program FAQs for policy and general program questions (e.g. rescheduling rules, refunds, workshops, winter break). "
            "Call this before answering policy questions so you cite current rules rather than guessing. "
            "Do NOT call this with an empty query; off-topic queries return an empty list. "
            + ERROR_CODES_GUIDE
        ),
        "input_schema": {
            "type": "object",
            "properties": {
                "query": {
                    "type": "string",
                    "description": "Non-empty natural-language search query or keywords.",
                }
            },
            "required": ["query"],
            "additionalProperties": False,
        },
    },
    {
        "name": "reschedule_session",
        "description": (
            "Move an upcoming scheduled session to a new date and time. "
            "Call list_sessions first to confirm the exact session_id if unknown. "
            "Policy rules enforced automatically: student must be active (not paused); session must be upcoming and scheduled; "
            "must give at least 12 hours' notice before the current session start; new_datetime must be in the future, different from the current start, "
            "include an explicit timezone offset (e.g. '+05:30' or 'Z'), not fall during the winter break (30 Dec to 3 Jan inclusive), "
            "not overlap another non-cancelled session for the student or mentor, and respect the cap of 3 reschedules per student per calendar month. "
            "Do NOT use this to cancel a session or change mentors (use escalate_to_coach for mentor changes). "
            + ERROR_CODES_GUIDE
        ),
        "input_schema": {
            "type": "object",
            "properties": {
                "session_id": {
                    "type": "string",
                    "description": "ID of the scheduled upcoming session to move (e.g. 'S005').",
                },
                "new_datetime": {
                    "type": "string",
                    "description": "Target start date and time as ISO-8601 WITH explicit timezone offset (e.g. '2026-12-28T17:30:00+05:30'). Naive datetimes are rejected.",
                },
            },
            "required": ["session_id", "new_datetime"],
            "additionalProperties": False,
        },
    },
    {
        "name": "escalate_to_coach",
        "description": (
            "Create an escalation task for the student's assigned guidance coach (for example: mentor change requests, programme pause requests, urgent family issues). "
            "The coach is always resolved automatically from the student's record. "
            "Do NOT use this for simple session time changes that meet reschedule rules (use reschedule_session) or general feedback (use log_feedback). "
            "If student_id is omitted and the caller has exactly one accessible student, that student is used automatically. "
            + ERROR_CODES_GUIDE
        ),
        "input_schema": {
            "type": "object",
            "properties": {
                "student_id": {
                    "type": "string",
                    "description": "Optional student ID (e.g. 'ST009'). Required if the caller has access to multiple students.",
                },
                "reason": {
                    "type": "string",
                    "description": "Short reason label or category (1-100 characters, e.g. 'mentor_change').",
                },
                "summary": {
                    "type": "string",
                    "description": "Clear, non-empty summary for the coach (1-1000 characters).",
                },
            },
            "required": ["reason", "summary"],
            "additionalProperties": False,
        },
    },
    {
        "name": "log_feedback",
        "description": (
            "Record feedback, praise, or a complaint about a session, workshop, or the programme on behalf of a student. "
            "Do NOT use this when a coach task or action is needed (use escalate_to_coach) or to move a session (use reschedule_session). "
            "If student_id is omitted and the caller has exactly one accessible student, that student is used automatically. "
            + ERROR_CODES_GUIDE
        ),
        "input_schema": {
            "type": "object",
            "properties": {
                "student_id": {
                    "type": "string",
                    "description": "Optional student ID (e.g. 'ST010'). Required if the caller has access to multiple students.",
                },
                "text": {
                    "type": "string",
                    "description": "Non-empty feedback text (1-2000 characters). Stored verbatim.",
                },
            },
            "required": ["text"],
            "additionalProperties": False,
        },
    },
]
