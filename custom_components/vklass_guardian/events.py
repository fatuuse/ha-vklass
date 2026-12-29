"""Changes between two Vklass updates, as events for the event entities.

Pure functions: no Home Assistant, no network. The coordinator takes a snapshot before an update,
another one after it, and sends the difference to the event entities. Only data that is fetched
anyway is compared, so events cost no extra requests.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from datetime import date, datetime, timedelta
from enum import StrEnum
from typing import Any

from . import clock
from .const import ASSIGNMENT_EVENT_TEXT_MAX, CALENDAR_DAYS
from .files import file_ref, media_content_id
from .models import Assignment, ChildData, VklassData
from .summaries import Attendance, parse_attendance


class AccountEvent(StrEnum):
    """Event types of the Vklass account's event entity."""

    NEW_ARTICLE = "new_article"


class ChildEvent(StrEnum):
    """Event types of a child's event entity."""

    ATTENDANCE_CHANGED = "attendance_changed"
    CHECKED_IN = "checked_in"
    CHECKED_OUT = "checked_out"
    LESSON_CANCELLED = "lesson_cancelled"
    ABSENCE_REPORTED = "absence_reported"
    LEAVE_STATUS_CHANGED = "leave_status_changed"
    CARE_TIME_CHANGED = "care_time_changed"
    NEW_ASSIGNMENT = "new_assignment"
    NEW_GRADE = "new_grade"
    COURSE_JUDGEMENT = "course_judgement"


@dataclass(frozen=True, slots=True)
class VklassEvent:
    """One change. child_key is None for account events."""

    type: str
    data: dict[str, Any]
    child_key: str | None = None


type _CareKey = tuple[str | None, str | None, bool, bool]


@dataclass(slots=True)
class _ChildSnapshot:
    name: str
    check: str | None
    cancelled: dict[tuple[str, str], dict[str, Any]]
    # None when the page could not be read: then nothing is compared, so the next refresh that
    # reads it does not announce everything on it as new
    absences: dict[tuple[str, str], dict[str, Any]] | None
    care: dict[str, _CareKey]
    grade_term: str | None
    grades: dict[str, str] | None
    judgements: dict[str, tuple[str | None, str | None]] | None
    assignments: dict[str, dict[str, Any]]
    # Leave applications by id: (start, end, status). None when they could not be read.
    leave: dict[str, tuple[str, str, str | None]] | None


@dataclass(slots=True)
class Snapshot:
    """What the events compare, copied so later in-place updates do not change it."""

    news: dict[int, dict[str, Any]] = field(default_factory=dict)
    children: dict[str, _ChildSnapshot] = field(default_factory=dict)
    # Last day of the calendar window when the snapshot was taken. Assignments after it
    # were not visible yet, so they are not new when the window moves on.
    horizon: date = field(
        default_factory=lambda: clock.today() + timedelta(days=CALENDAR_DAYS)
    )


def _cut(text: str, limit: int) -> str:
    return text if len(text) <= limit else text[:limit].rstrip() + "\u2026"


def _assignment_key(assignment: Assignment) -> str:
    if assignment.get("id") is not None:
        return str(assignment["id"])
    return f"{assignment['start']}|{assignment.get('title')}"


def _child_snapshot(child: ChildData) -> _ChildSnapshot:
    now = clock.now()
    # Only lessons still to come: the calendar also holds the past days of this week
    cancelled = {
        (str(e.get("start")), str(e.get("title") or "")): {
            "title": e.get("title"),
            "start": e.get("start"),
            "end": e.get("end"),
            "location": e.get("location"),
            "code": e.get("code") or None,
        }
        for e in child.calendar_events
        if e.get("cancelled")
        and e.get("category") == "lecture"
        and (_start_datetime(e.get("start")) or now) > now
    }
    absences = (
        None
        if child.absence_reports is None
        else {
            (str(r.get("start")), str(r.get("end"))): {
                "start": r.get("start"),
                "end": r.get("end"),
                "type": r.get("type"),
            }
            for r in child.absence_reports
        }
    )
    care: dict[str, _CareKey] = {}
    if child.care_raw is not None:
        for day, entry in child.care_raw.get("schedule", {}).items():
            care[day] = (
                entry.get("start"),
                entry.get("end"),
                bool(entry.get("on_leave")),
                bool(entry.get("closed")),
            )
    judgements = (
        {
            str(c.get("subject")): (c.get("judgement"), c.get("judgement_date"))
            for c in child.courses
            if c.get("subject") and c.get("published") and c.get("judgement")
        }
        if child.courses_read
        else None
    )
    assignments = {
        _assignment_key(a): {
            # For vklass_guardian.get_assignment
            "id": a.get("id"),
            "title": a.get("title"),
            "start": a.get("start"),
            "description": _cut(a.get("description") or "", ASSIGNMENT_EVENT_TEXT_MAX),
            "url": a.get("url"),
            "kind": a.get("kind"),
            "subject": a.get("subject"),
            "assessment": a.get("assessment"),
            # Attachments as media selector values, ready for AI Task
            "attachments": [
                {
                    "media_content_id": f["media_content_id"],
                    "media_content_type": f.get("media_content_type", ""),
                    "metadata": {"title": f.get("name")},
                }
                for f in a.get("files") or []
                if "media_content_id" in f
            ],
        }
        for a in child.assignments
        # Announced once its page has been read, so the event carries kind and attachments
        if a.get("details_read", True)
    }
    return _ChildSnapshot(
        name=child.name,
        check=(child.check or "").strip() or None,
        cancelled=cancelled,
        absences=absences,
        care=care,
        grade_term=child.grade_term,
        grades=dict(child.grades_current) if child.grades_read else None,
        judgements=judgements,
        assignments=assignments,
        leave=None
        if child.leave_applications is None
        else {
            str(a["id"]): (a["start"], a["end"], a.get("status"))
            for a in child.leave_applications
            if a.get("id") is not None
        },
    )


def _attachments(article: dict[str, Any], entry_id: str) -> list[dict[str, Any]]:
    """Attachments as media selector values: they can be given to AI Task as they are."""
    found = []
    for file in article.get("files") or []:
        ref = file_ref(file.get("url"), file.get("name"))
        if ref is not None:
            found.append(
                {
                    "media_content_id": media_content_id(entry_id, ref.key),
                    "media_content_type": ref.mime_type,
                    "metadata": {"title": ref.name},
                }
            )
    return found


def snapshot(data: VklassData, entry_id: str = "") -> Snapshot:
    news = {
        article_id: {
            "id": article["id"],
            "title": article.get("title"),
            "publish_date": article.get("publish_date"),
            "children": list(article.get("children") or []),
            "url": article.get("url"),
            "attachments": _attachments(dict(article), entry_id),
        }
        for article in data.news
        if isinstance(article_id := article.get("id"), int)
    }
    return Snapshot(
        news=news,
        children={key: _child_snapshot(c) for key, c in data.children.items()},
    )


def _start_datetime(value: Any) -> datetime | None:
    try:
        return datetime.fromisoformat(str(value))
    except ValueError:
        return None


def _start_date(value: Any) -> date | None:
    try:
        return datetime.fromisoformat(str(value)).date()
    except ValueError:
        return None


def _child_events(
    key: str, old: _ChildSnapshot, new: _ChildSnapshot, horizon: date
) -> list[VklassEvent]:
    events: list[VklassEvent] = []

    def add(event_type: ChildEvent, data: dict[str, Any]) -> None:
        events.append(VklassEvent(event_type, {"child": new.name, **data}, key))

    if new.check != old.check and new.check is not None:
        add(ChildEvent.ATTENDANCE_CHANGED, {"status": new.check, "previous": old.check})
        state, shown_time = parse_attendance(new.check)
        if state is not parse_attendance(old.check)[0]:
            if state is Attendance.CHECKED_IN:
                add(ChildEvent.CHECKED_IN, {"time": shown_time})
            elif state is Attendance.CHECKED_OUT:
                add(ChildEvent.CHECKED_OUT, {"time": shown_time})

    for lesson in new.cancelled.keys() - old.cancelled.keys():
        add(
            ChildEvent.LESSON_CANCELLED,
            new.cancelled[lesson],
        )

    for assignment in sorted(new.assignments.keys() - old.assignments.keys()):
        data = new.assignments[assignment]
        starts_on = _start_date(data["start"])
        # Beyond the old window it was not visible before: not new, the window moved on
        if starts_on is not None and starts_on <= horizon:
            add(ChildEvent.NEW_ASSIGNMENT, data)

    if old.leave is not None and new.leave is not None:
        for application, (first, last, status) in sorted(new.leave.items()):
            before = old.leave.get(application)
            if before is not None and before[2] != status:
                add(
                    ChildEvent.LEAVE_STATUS_CHANGED,
                    {
                        "start": first,
                        "end": last,
                        "status": status,
                        "previous": before[2],
                    },
                )

    if old.absences is not None and new.absences is not None:
        for report in new.absences.keys() - old.absences.keys():
            add(ChildEvent.ABSENCE_REPORTED, new.absences[report])

    # Only days in both: a day that enters or leaves the fetched window is not a change
    for day in sorted(new.care.keys() & old.care.keys()):
        if new.care[day] != old.care[day]:
            start, end, on_leave, closed = new.care[day]
            add(
                ChildEvent.CARE_TIME_CHANGED,
                {
                    "date": day,
                    "start": start,
                    "end": end,
                    "on_leave": on_leave,
                    "closed": closed,
                    "previous_start": old.care[day][0],
                    "previous_end": old.care[day][1],
                },
            )

    if old.grades is not None and new.grades is not None:
        for subject, grade in sorted(new.grades.items()):
            if old.grades.get(subject) != grade:
                add(
                    ChildEvent.NEW_GRADE,
                    {"subject": subject, "grade": grade, "term": new.grade_term},
                )

    if old.judgements is not None and new.judgements is not None:
        for subject, (judgement, judged) in sorted(new.judgements.items()):
            if old.judgements.get(subject) != (judgement, judged):
                add(
                    ChildEvent.COURSE_JUDGEMENT,
                    {"subject": subject, "judgement": judgement, "date": judged},
                )
    return events


def diff(old: Snapshot, new: Snapshot) -> list[VklassEvent]:
    """Events for what changed from old to new. Children only in one of them give no events."""
    events = [
        VklassEvent(AccountEvent.NEW_ARTICLE, new.news[article_id])
        for article_id in sorted(new.news.keys() - old.news.keys())
    ]
    for key in new.children.keys() & old.children.keys():
        events += _child_events(key, old.children[key], new.children[key], old.horizon)
    return events
