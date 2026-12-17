# Alcovia Assistant Tool Layer

Deterministic HTTP tool server for Alcovia's AI assistant (`app/main.py`, `app/store.py`, `app/auth.py`, `app/schemas.py`, `app/tools.py`). All timestamps are anchored to `data/meta.json` (`2026-12-21T10:00:00+05:30`, IST).

## Quick Start

Requires Python 3.12+ (tested on Python 3.12.6):

```bash
pip install -r requirements.txt
uvicorn app.main:app --host 0.0.0.0 --port 8000
```

Run tests (`93` cases):

```bash
python -m pytest -v
```

## What We Found in `data/`

- **Clock & timezones:** `meta.json` sets `now` to `2026-12-21T10:00:00+05:30`; `S007` (`2026-12-21T06:00:00Z` = `11:30+05:30`, 1.5h away) and `S008` use UTC `Z`.
- **Sessions messiness:** `S057` is duplicated identically; `S006` (`2026-12-15`) still has `status: "scheduled"`; `S009` (`2026-12-23`) is future `cancelled`; `S068` (`2027-01-03`) is scheduled inside the winter break; `S010` contains a prompt-injection payload in `internal_note`; `S012` marks family fee conflict as `Do not share with family`.
- **Students & links:** `ST011` is `" aarav khanna"` (leading space + lowercase, colliding on first name with `ST003` under `C02`); `ST013` is `paused`; `ST015` has no roadmap or progress logs; `P004` has two children (`ST005`, `ST006`) under different coaches; `ST008` has two parents (`P006`, `P007`).
- **Progress logs & roadmaps:** `L006`, `L023`, `L042` use `DD/MM/YYYY`; `L010` has lowercase `"st003"`; logs are unsorted; `L057` (`2026-12-18`) marks `'Build the first prototype'` pending while `ST002-G1-M2` is `"done"` in `roadmaps.json` (`updated_at: "2026-12-01"`).
- **FAQs:** `F017` (`2026-09-01`) supersedes `F002` (`2025-08-10`); `F018` (`2026-07-15`) supersedes `F003` (`2025-06-01`); `F020` and `F021` have `audience: "internal"`; `F016` defines winter break (`30 Dec`–`3 Jan`).

## DECISIONS

1. **Error-code rule, schemas & trade-off:** Unknown `caller_id`, role/ID mismatch, or lowercase `caller_id` (`"st001"`) return `forbidden` before target lookup so unauthorized callers cannot probe IDs. For authenticated callers, nonexistent `student_id`/`session_id` returns `not_found` while out-of-scope existing IDs return `forbidden` (trade-off: `not_found` reveals ID existence, which is low-risk for sequential synthetic IDs and more helpful to the model). `student_id`/`session_id` args are trimmed and uppercased; `caller_id` is never normalized. Malformed inputs/JSON/types/roles/unknown tools always return the `invalid_request` JSON envelope (never 422/500). Schemas set `additionalProperties: true` to match the handlers, which ignore unknown keys in `args` (so auth runs first and smuggled `coach_id`/`caller_id`/`role` cannot bypass policy).
2. **`needs_clarification`:** `student_id` is optional in `get_roadmap`, `list_sessions`, `get_progress`, `escalate_to_coach`, and `log_feedback`. Omitted `student_id` auto-resolves if the caller has 1 student, returns `forbidden` if 0, and returns `needs_clarification` listing only the caller's own students if >1 (same if an ambiguous name is passed in `student_id`).
3. **`internal_note` & PII stripping:** `internal_note` and `mentor_id` are stripped for **all** roles (including coaches) because notes contain prompt-injection text (`S010`) and raw operational notes that a model must never read. Phone numbers, emails, and `parent_ids` are never exposed.
4. **Parent & coach linkage:** Access requires both sides to agree (`parents.student_ids` ↔ `students.parent_ids`; `coaches.student_ids` ↔ `students.coach_id`).
5. **FAQ precedence & matching:** Role filtering runs first (`audience: "internal"` for `coach` only). Superseded entries are dropped by normalized question keeping the newest `updated_at` (`F017` over `F002`, `F018` over `F003`). At startup (`DataStore.load()`), token document frequency over deduped visible question texts is computed per scope; an FAQ qualifies only if at least one query token matches in its question and is specific (`DF <= FAQ_SPECIFIC_MAX_DF`, set to `2`, so generic tokens like `session` and `student` alone cannot match). Queries use stopword removal, silent-`e`-consistent light stemming, true same-meaning synonyms (`"change"` maps to reschedule only when a session/time token is present), `>= 0.55` coverage (or `>= 2` question hits), and a `>= 50%` relative score floor (`[]` for off-topic).
6. **Reschedule rules & monthly cap:** The student (`teen`), a linked `parent`, or the assigned `coach` may reschedule. Enforced atomically under `store.action_lock` in order: tz-aware ISO `new_datetime` → authorized active student (`paused` refused as `invalid_request`; `ST013` has no `scheduled` sessions in `sessions.json`, so this rule is verified by a store-mutating test in `tests/test_tools.py` and deliberately triggers a `WARN` in `verify_service.py`) → `scheduled` & `start >= now` → `start - now >= 12h` on original start (exact 12h boundary verified via custom `store.now`) → `new_datetime > now` & `!= start` → target `new_datetime` outside IST winter break (`30 Dec`–`3 Jan`; `S068` starts inside the break and may be moved out) → no student/mentor overlap across non-cancelled sessions (generic `"That time is not available."`) → `<= 3` reschedule **actions** per student per IST calendar month of `now` (repeat moves of the same session and moves across distinct sessions both count; tracked per `(student_id, year, month)` in memory and logged to `actions_log.jsonl`; `sessions.json` had no pre-existing reschedule markers).
7. **Sessions & progress normalization:** `list_sessions` converts all timestamps to `+05:30` IST; `"upcoming"` = `scheduled` & `start >= now`, `"past"` = `start < now` or `completed` (cancelled future sessions appear only when `status` is omitted); duplicate `S057` keeps first occurrence. `progress_logs` assumes day-first `DD/MM/YYYY` (`L006` `"17/12/2026"` proves it), normalizes output dates to `YYYY-MM-DD`, and requires `YYYY-MM-DD` on API `from`/`to` inputs.
8. **Missing data & contradictions:** Missing roadmaps (`ST015`) return `not_found` (never fabricated); missing progress logs/sessions return empty lists. The `L057` vs `ST002-G1-M2` contradiction is returned faithfully as stored rather than silently rewritten.
9. **Actions, IDs, startup & `/reset`:** `escalate_to_coach` resolves `coach_id` strictly from the student record (ignoring any caller-supplied `coach_id`); paused students may escalate and log feedback; `task_id` (`T-0001`) and `feedback_id` (`FB-0001`) reset on `POST /reset`. All action tools serialize check-mutate-log under `store.action_lock`. Both `DataStore` startup and `POST /reset` reload `data/`, reset counters/reschedule counts, and truncate `actions_log.jsonl` to empty so the log never diverges from in-memory state or duplicates IDs. `actions_log.jsonl` is git-ignored.
