from __future__ import annotations

import json
import re
import threading
from collections import Counter
from copy import deepcopy
from datetime import date, datetime, timedelta, timezone
from pathlib import Path
from typing import Any

IST = timezone(timedelta(hours=5, minutes=30))

# Centralised policy & validation constants (from FAQs F016 & F017)
MIN_RESCHEDULE_NOTICE = timedelta(hours=12)
MAX_RESCHEDULES_PER_MONTH = 3
WINTER_BREAK_MONTH_DAYS: tuple[tuple[int, int], ...] = (
    (12, 30),
    (12, 31),
    (1, 1),
    (1, 2),
    (1, 3),
)
MAX_REASON_LEN = 100
MAX_SUMMARY_LEN = 1000
MAX_FEEDBACK_LEN = 2000
MAX_FAQ_RESULTS = 5
FAQ_MIN_COVERAGE = 0.55
FAQ_RELATIVE_SCORE_FLOOR = 0.5
FAQ_SPECIFIC_MAX_DF = 2

FAQ_STOPWORDS = frozenset(
    {
        "a",
        "about",
        "actually",
        "am",
        "an",
        "and",
        "another",
        "any",
        "are",
        "as",
        "at",
        "be",
        "been",
        "being",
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
        "had",
        "has",
        "have",
        "hello",
        "hey",
        "hi",
        "how",
        "i",
        "if",
        "in",
        "is",
        "it",
        "just",
        "many",
        "maybe",
        "me",
        "mean",
        "meaning",
        "much",
        "my",
        "of",
        "on",
        "or",
        "our",
        "please",
        "possibly",
        "really",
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
        "was",
        "we",
        "were",
        "what",
        "when",
        "where",
        "which",
        "who",
        "why",
        "will",
        "with",
        "wonder",
        "wondering",
        "would",
        "you",
        "your",
    }
)

FAQ_SYNONYM_MAP: dict[str, str] = {
    "move": "reschedul",
    "shift": "reschedul",
    "postpone": "reschedul",
    "rebook": "reschedul",
    "reschedule": "reschedul",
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
    "skip": "miss",
    "absent": "miss",
    "college": "university",
    "colleges": "university",
    "university": "university",
    "universities": "university",
    "freeze": "paus",
    "hold": "paus",
    "pause": "paus",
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
    "switch": "chang",
    "recorded": "track",
}

FAQ_SESSION_CONTEXT_TOKENS = frozenset(
    {"session", "sessions", "time", "times", "date", "dates", "slot", "slots", "timing", "timings"}
)


def light_stem_faq(token: str) -> str:
    if len(token) > 4 and token.endswith("ing"):
        stem = token[:-3]
    elif len(token) > 4 and token.endswith("ed"):
        stem = token[:-2]
    elif len(token) > 4 and token.endswith(("ches", "shes", "sses", "xes", "zes")):
        stem = token[:-2]
    elif len(token) > 3 and token.endswith("s") and not token.endswith("ss"):
        stem = token[:-1]
    else:
        stem = token
    if len(stem) > 4 and stem.endswith("e") and not stem.endswith(("ee", "ie")):
        stem = stem[:-1]
    return stem


def tokenize_faq(text: str) -> list[str]:
    raw_tokens = re.findall(r"[a-z0-9]+", text.lower())
    has_session_context = bool(FAQ_SESSION_CONTEXT_TOKENS & set(raw_tokens))
    result: list[str] = []
    for tok in raw_tokens:
        if tok in FAQ_STOPWORDS or len(tok) < 2:
            continue
        if tok in ("change", "changes", "changing", "changed"):
            result.append("reschedul" if has_session_context else "chang")
            continue
        mapped = FAQ_SYNONYM_MAP.get(tok)
        if mapped is not None:
            result.append(mapped)
        else:
            stemmed = light_stem_faq(tok)
            result.append(FAQ_SYNONYM_MAP.get(stemmed, stemmed))
    return result


def normalize_question_key(question: str) -> str:
    return " ".join(question.lower().strip().rstrip("?").split())


def filter_and_dedupe_faqs(faqs: list[dict[str, Any]], role: str) -> list[dict[str, Any]]:
    allowed = [
        f
        for f in faqs
        if f.get("audience") == "all"
        or (role == "coach" and f.get("audience") == "internal")
    ]
    latest_by_question: dict[str, dict[str, Any]] = {}
    for f in allowed:
        q_key = normalize_question_key(f["question"])
        existing = latest_by_question.get(q_key)
        if existing is None or f["updated_at"] > existing["updated_at"]:
            latest_by_question[q_key] = f
    return list(latest_by_question.values())

BASE_DIR = Path(__file__).resolve().parent.parent
DEFAULT_DATA_DIR = BASE_DIR / "data"
DEFAULT_LOG_PATH = BASE_DIR / "actions_log.jsonl"


def normalize_id(value: str) -> str:
    return value.strip().upper()


def normalize_student_name(name: str) -> str:
    """Collapse extra whitespace and title-case all-lowercase names without mangling D'Souza."""
    cleaned = " ".join(name.split())
    if not cleaned:
        return ""
    words = []
    for w in cleaned.split(" "):
        if any(ch.isupper() for ch in w):
            words.append(w)
        else:
            words.append(w[0].upper() + w[1:].lower() if len(w) > 1 else w.upper())
    return " ".join(words)


def parse_iso_datetime_ist(raw: str) -> datetime:
    """Parse an ISO-8601 string with explicit timezone offset and convert to IST."""
    if not isinstance(raw, str):
        raise ValueError("Datetime must be a string")
    text = raw.strip()
    if "T" not in text and "t" not in text and " " not in text:
        raise ValueError("Datetime must include time component")
    dt = datetime.fromisoformat(text)
    if dt.tzinfo is None:
        raise ValueError("Datetime must include a timezone offset")
    return dt.astimezone(IST)


def parse_flexible_date(raw: str) -> date:
    """Parse YYYY-MM-DD or DD/MM/YYYY into a date object."""
    if not isinstance(raw, str):
        raise ValueError("Date must be a string")
    text = raw.strip()
    if re.fullmatch(r"\d{4}-\d{2}-\d{2}", text):
        return date.fromisoformat(text)
    if re.fullmatch(r"\d{2}/\d{2}/\d{4}", text):
        day, month, year = map(int, text.split("/"))
        return date(year, month, day)
    raise ValueError(f"Unsupported date format: {raw!r}")


def parse_iso_date_strict(raw: str) -> date:
    """Parse strict YYYY-MM-DD date string for API query arguments."""
    if not isinstance(raw, str):
        raise ValueError("Date must be a string")
    text = raw.strip()
    if not re.fullmatch(r"\d{4}-\d{2}-\d{2}", text):
        raise ValueError("Date must be in YYYY-MM-DD format")
    return date.fromisoformat(text)


def is_in_winter_break(dt_ist: datetime) -> bool:
    """Return True if the IST date falls on 30 Dec through 3 Jan inclusive."""
    return (dt_ist.month, dt_ist.day) in WINTER_BREAK_MONTH_DAYS


class DataStore:
    """In-memory operational store loaded from data/ with append-only action logging."""

    def __init__(
        self,
        data_dir: Path = DEFAULT_DATA_DIR,
        log_path: Path = DEFAULT_LOG_PATH,
    ) -> None:
        self.data_dir = Path(data_dir)
        self.log_path = Path(log_path)
        self.now: datetime = datetime.now(IST)
        self.students: dict[str, dict[str, Any]] = {}
        self.parents: dict[str, dict[str, Any]] = {}
        self.coaches: dict[str, dict[str, Any]] = {}
        self.roadmaps: dict[str, dict[str, Any]] = {}
        self.sessions: list[dict[str, Any]] = []
        self.sessions_by_id: dict[str, dict[str, Any]] = {}
        self.progress_logs: list[dict[str, Any]] = []
        self.faqs: list[dict[str, Any]] = []
        self.faq_question_df: dict[str, Counter[str]] = {}
        self.task_counter: int = 0
        self.feedback_counter: int = 0
        self.reschedule_counts: dict[tuple[str, int, int], int] = {}
        self.action_lock = threading.RLock()
        self.load()
        self._clear_action_log()

    def _clear_action_log(self) -> None:
        self.log_path.parent.mkdir(parents=True, exist_ok=True)
        self.log_path.write_text("", encoding="utf-8")

    def _read_json(self, filename: str) -> Any:
        return json.loads((self.data_dir / filename).read_text(encoding="utf-8"))

    def load(self) -> None:
        meta = self._read_json("meta.json")
        self.now = parse_iso_datetime_ist(meta["now"])

        raw_students = self._read_json("students.json")
        self.students = {}
        for st in raw_students:
            item = deepcopy(st)
            sid = normalize_id(item["student_id"])
            item["student_id"] = sid
            item["name"] = normalize_student_name(item["name"])
            item["parent_ids"] = [pid.strip() for pid in item.get("parent_ids", [])]
            item["coach_id"] = item["coach_id"].strip()
            self.students[sid] = item

        raw_parents = self._read_json("parents.json")
        self.parents = {}
        for p in raw_parents:
            item = deepcopy(p)
            pid = item["parent_id"].strip()
            item["parent_id"] = pid
            item["student_ids"] = [normalize_id(s) for s in item.get("student_ids", [])]
            self.parents[pid] = item

        raw_coaches = self._read_json("coaches.json")
        self.coaches = {}
        for c in raw_coaches:
            item = deepcopy(c)
            cid = item["coach_id"].strip()
            item["coach_id"] = cid
            item["student_ids"] = [normalize_id(s) for s in item.get("student_ids", [])]
            self.coaches[cid] = item

        raw_roadmaps = self._read_json("roadmaps.json")
        self.roadmaps = {}
        for rm in raw_roadmaps:
            item = deepcopy(rm)
            sid = normalize_id(item["student_id"])
            item["student_id"] = sid
            self.roadmaps[sid] = item

        # Deduplicate sessions by session_id (keep first occurrence if conflicting)
        raw_sessions = self._read_json("sessions.json")
        self.sessions = []
        self.sessions_by_id = {}
        for s in raw_sessions:
            sid = normalize_id(s["session_id"])
            if sid in self.sessions_by_id:
                continue
            item = deepcopy(s)
            item["session_id"] = sid
            item["student_id"] = normalize_id(item["student_id"])
            start_dt = parse_iso_datetime_ist(item["start"])
            item["_start_dt"] = start_dt
            item["start"] = start_dt.isoformat()
            raw_summary = item.get("summary_for_family")
            item["summary"] = raw_summary.strip() if isinstance(raw_summary, str) and raw_summary.strip() else None
            self.sessions.append(item)
            self.sessions_by_id[sid] = item

        raw_logs = self._read_json("progress_logs.json")
        self.progress_logs = []
        for entry in raw_logs:
            item = deepcopy(entry)
            item["student_id"] = normalize_id(item["student_id"])
            parsed_date = parse_flexible_date(item["date"])
            item["_date_obj"] = parsed_date
            item["date"] = parsed_date.isoformat()
            self.progress_logs.append(item)

        self.faqs = deepcopy(self._read_json("faqs.json"))
        self.faq_question_df = {}
        for scope_key, role_name in (("public", "teen"), ("coach", "coach")):
            df: Counter[str] = Counter()
            for faq in filter_and_dedupe_faqs(self.faqs, role_name):
                for tok in set(tokenize_faq(faq["question"])):
                    df[tok] += 1
            self.faq_question_df[scope_key] = df

        self.task_counter = 0
        self.feedback_counter = 0
        self.reschedule_counts = {}

    def reset(self) -> None:
        with self.action_lock:
            self.load()
            self._clear_action_log()

    def next_task_id(self) -> str:
        self.task_counter += 1
        return f"T-{self.task_counter:04d}"

    def next_feedback_id(self) -> str:
        self.feedback_counter += 1
        return f"FB-{self.feedback_counter:04d}"

    def get_monthly_reschedule_count(self, student_id: str, dt_ist: datetime) -> int:
        return self.reschedule_counts.get((student_id, dt_ist.year, dt_ist.month), 0)

    def increment_monthly_reschedule_count(self, student_id: str, dt_ist: datetime) -> None:
        key = (student_id, dt_ist.year, dt_ist.month)
        self.reschedule_counts[key] = self.reschedule_counts.get(key, 0) + 1

    def append_action_log(self, record: dict[str, Any]) -> None:
        self.log_path.parent.mkdir(parents=True, exist_ok=True)
        with self.log_path.open("a", encoding="utf-8") as fh:
            fh.write(json.dumps(record, ensure_ascii=False) + "\n")
