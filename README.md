# Alcovia Assistant Tool Layer

A small HTTP service with the eight tools the Alcovia assistant will call. I put every rule (who can see what, what can be rescheduled) in code, so nothing depends on a model behaving well. "Now" always comes from `data/meta.json` (21 Dec 2026, 10:00 IST), never from the system clock.

## Run it

Needs Python 3.12 or newer.

```bash
pip install -r requirements.txt
uvicorn app.main:app --host 0.0.0.0 --port 8000
python -m pytest -v        # my tests
```

Access rules live in `app/auth.py`, policy constants in `app/store.py`, and the text a model reads from `GET /tools` in `app/schemas.py`.

## What I found in the data

- **Times:** S007 and S008 are stored in UTC. S007 is 11:30 IST today, only 1.5 hours away.
- **Sessions:** S057 appears twice (identical). S006 is still "scheduled" but happened on 15 Dec. S009 is cancelled but in the future. S068 (ST015) falls inside the winter break.
- **Notes:** S010's internal note contains a prompt-injection attempt. S012's note says not to share it with the family.
- **People:** ST011's name is `" aarav khanna"` and clashes with ST003 on first name. ST013 is paused. ST015 joined recently and has no roadmap or logs. P004 has two children with different coaches. ST008 has two parents.
- **Logs and roadmaps:** L006, L023 and L042 use `DD/MM/YYYY`. L010 has a lowercase `st003`. Logs are unsorted. L057 says ST002's prototype is still pending, but the roadmap says it is done.
- **FAQs:** F017 replaces F002 (reschedule policy) and F018 replaces F003 (refunds). F020 and F021 are internal only. F016 sets the winter break (30 Dec to 3 Jan).

## Decisions I made

1. **Error codes.** An unknown caller, a role that doesn't match the ID, or a lowercase caller ID is `forbidden`. For a valid caller, an ID that doesn't exist is `not_found` and one that exists but isn't theirs is `forbidden`. The trade-off is that `not_found` shows an ID exists. I accepted that because the IDs are sequential and low-value, and the distinction helps the model. Student and session IDs are trimmed and uppercased; caller IDs never are. Bad JSON, wrong types and unknown tools always return the normal error envelope, never a 422 or 500.
2. **Missing `student_id`.** It is optional where it makes sense. One accessible student is used automatically, none is `forbidden`, and several returns `needs_clarification` listing only the caller's own students.
3. **Hidden fields.** `internal_note` and `mentor_id` are removed for everyone, coaches included, because of the injection text in S010. Phones, emails and parent IDs are never returned. Every response is built from an explicit list of allowed fields.
4. **Linking.** A parent or coach gets access only if both files agree (`parents.json` with `students.json`, and `coaches.json` with `students.json`). Extra keys in `args` are ignored, so nobody can pass an identity inside them.
5. **FAQs.** Internal FAQs are filtered out first, then older duplicates are dropped, keeping the newest. A match must include at least one specific word from the FAQ's question, since answer text alone can't decide it. Unrelated queries return an empty list, never a guess.
6. **Rescheduling.** The student, a linked parent or the assigned coach can do it. Checks run in this order, all under one lock: valid timezone-aware date, then an authorised and active student (paused is refused as `invalid_request`), then a scheduled session that hasn't started, then at least 12 hours before the original start (exactly 12 is allowed), then a new time that is in the future and different, then a new time outside the winter break (judged in IST), then no overlap with the student's or the mentor's other sessions (back-to-back is fine), then at most 3 reschedules per student per IST month. The cap counts reschedule actions, so moving one session three times counts the same as moving three sessions once. A refused call writes nothing to the log.
7. **Sessions and progress.** Times are returned in `+05:30`. "Upcoming" means scheduled and not yet started, so S006 and S009 are excluded. "Past" means already started or completed. The duplicate S057 keeps its first copy. Log dates are read as day-first (L006 `17/12/2026` proves it), returned as `YYYY-MM-DD`, and the `from`/`to` arguments use that format too.
8. **Missing data.** ST015 has no roadmap, so that call returns `not_found` and nothing is made up. Empty logs or sessions return an empty list. The L057 contradiction is returned as stored, because I can't tell which source is right.
9. **Actions and reset.** The coach for an escalation always comes from the student record. Paused students can still escalate and leave feedback. IDs run `T-0001` and `FB-0001`. Startup and `POST /reset` both reload `data/`, reset the counters and empty `actions_log.jsonl`, so the log never disagrees with memory. The log file is git-ignored.

## Known limits

- The dataset has no scheduled session for the paused student, so I test that rule by changing the store in my own tests.
- A personal question that contains a policy word (for example "who is my mentor") can return loosely related FAQs. The tool descriptions send such questions to the data tools instead.
- The monthly cap counts only reschedules made since startup, because the data has no earlier markers.
- I did not connect a live model. I checked the tool descriptions by reading `GET /tools` against sample requests.

