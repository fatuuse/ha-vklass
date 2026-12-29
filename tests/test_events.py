"""Events from the difference between two updates. Invented data only."""

from __future__ import annotations

import importlib
import pathlib
import sys
import types
from typing import Any

ROOT = pathlib.Path(__file__).resolve().parents[1]
PKG = "vklass_under_test"
if PKG not in sys.modules:
    _pkg = types.ModuleType(PKG)
    _pkg.__path__ = [str(ROOT / "custom_components" / "vklass_guardian")]
    sys.modules[PKG] = _pkg
events = importlib.import_module(f"{PKG}.events")
models = importlib.import_module(f"{PKG}.models")


def _data(children: dict[str, Any], news: list[dict[str, Any]] | None = None) -> Any:
    return models.VklassData(
        children=children,
        news=news or [],
        news_summary=models.NewsSummary(count=0, articles=[], latest_text=""),
        scoreboard={},
    )


def _child(**fields: Any) -> Any:
    # Grades and courses read, unless a test says otherwise
    fields.setdefault("grades_read", True)
    fields.setdefault("courses_read", True)
    return models.ChildData(id=111111, name="Alex", **fields)


def _diff(before: Any, after: Any) -> list[Any]:
    return events.diff(events.snapshot(before), events.snapshot(after))


def test_no_change_gives_no_events() -> None:
    data = _data({"1": _child(check="Ej närvarande ")})
    assert _diff(data, data) == []


def test_new_article_is_an_account_event_with_short_data() -> None:
    article = {
        "id": 42,
        "title": "Test letter",
        "publish_date": "2026-12-18",
        "author": "Test Author",
        "intro": "Long intro",
        "text": "Long text",
        "tags": [],
        "files": [{"name": "a.pdf", "url": "https://files.example.invalid/a.pdf"}],
        "children": ["Alex"],
        "url": "https://custodian.vklass.se/Home/News/42",
    }
    (event,) = _diff(_data({}), _data({}, [article]))
    assert event.type == "new_article"
    assert event.child_key is None
    assert event.data == {
        "id": 42,
        "title": "Test letter",
        "publish_date": "2026-12-18",
        "children": ["Alex"],
        "url": "https://custodian.vklass.se/Home/News/42",
        "attachments": [],
    }


def test_attendance_change() -> None:
    (event,) = _diff(
        _data({"1": _child(check="Ej närvarande ")}),
        _data({"1": _child(check="Närvarande")}),
    )
    assert event.type == "attendance_changed"
    assert event.child_key == "1"
    assert event.data == {
        "child": "Alex",
        "status": "Närvarande",
        "previous": "Ej närvarande",
    }


def test_cancelled_lesson_and_new_absence() -> None:
    lesson = {
        "title": "Math",
        "start": "2099-12-21T08:00:00",
        "category": "lecture",
        "cancelled": False,
    }
    report = {
        "id": 5,
        "start": "2026-12-21 08:00",
        "end": "2026-12-21 23:59",
        "type": "Sjuk",
        "created": None,
        "created_by": "Test Guardian",
    }
    before = _data({"1": _child(calendar_events=[lesson], absence_reports=[])})
    after = _data(
        {
            "1": _child(
                calendar_events=[{**lesson, "cancelled": True}],
                absence_reports=[report],
            )
        }
    )
    found = {e.type: e.data for e in _diff(before, after)}
    assert found["lesson_cancelled"] == {
        "child": "Alex",
        "title": "Math",
        "start": "2099-12-21T08:00:00",
        "end": None,
        "location": None,
        "code": None,
    }
    # No names of who reported it
    assert found["absence_reported"] == {
        "child": "Alex",
        "start": "2026-12-21 08:00",
        "end": "2026-12-21 23:59",
        "type": "Sjuk",
    }


def test_care_change_only_for_days_in_both_updates() -> None:
    def care(days: dict[str, tuple[str, str]]) -> Any:
        return {
            "holidays": [],
            "schedule": {
                d: {
                    "start": s,
                    "end": e,
                    "on_leave": False,
                    "closed": False,
                    "message": None,
                }
                for d, (s, e) in days.items()
            },
        }

    before = _data({"1": _child(care_raw=care({"2026-12-21": ("07:30", "16:00")}))})
    after = _data(
        {
            "1": _child(
                care_raw=care(
                    {"2026-12-21": ("08:00", "16:00"), "2026-12-22": ("07:30", "16:00")}
                )
            )
        }
    )
    (event,) = _diff(before, after)
    assert event.type == "care_time_changed"
    assert event.data["date"] == "2026-12-21"
    assert (event.data["start"], event.data["previous_start"]) == ("08:00", "07:30")


def test_new_grade_and_course_judgement() -> None:
    course = {
        "subject": "Subject A",
        "active": True,
        "judgement": "Good",
        "judgement_date": "2026-12-18",
        "judgement_author": "Test Teacher",
        "published": True,
        "attendance_percent": None,
        "criteria_achieved": None,
        "criteria_total": None,
    }
    before = _data({"1": _child(grade_term="HT 26", grades_current={"Subject A": "C"})})
    after = _data(
        {
            "1": _child(
                grade_term="HT 26",
                grades_current={"Subject A": "B", "Subject B": "A"},
                courses=[course],
            )
        }
    )
    found = [
        (e.type, e.data.get("subject"), e.data.get("grade"))
        for e in _diff(before, after)
    ]
    assert ("new_grade", "Subject A", "B") in found
    assert ("new_grade", "Subject B", "A") in found
    assert ("course_judgement", "Subject A", None) in found


def test_a_child_that_appears_gives_no_events() -> None:
    after = _data({"1": _child(check="Närvarande")})
    assert _diff(_data({}), after) == []


def test_snapshot_is_a_copy() -> None:
    child = _child(check="Ej närvarande ")
    data = _data({"1": child})
    before = events.snapshot(data)
    child.check = "Närvarande"
    assert [e.type for e in events.diff(before, events.snapshot(data))] == [
        "attendance_changed"
    ]


def _assignment(assignment_id: int, start: str, **extra: Any) -> dict[str, Any]:
    return {
        "id": assignment_id,
        "title": f"Test assignment {assignment_id}",
        "start": start,
        "end": None,
        "all_day": True,
        "description": "Read chapter 3",
        "url": f"https://custodian.vklass.se/Calendar/Assignment/{assignment_id}",
        **extra,
    }


def test_new_assignment_inside_the_old_window() -> None:
    from datetime import date, timedelta

    soon = (date.today() + timedelta(days=2)).isoformat() + "T00:00:00"
    (event,) = _diff(
        _data({"1": _child(assignments=[])}),
        _data({"1": _child(assignments=[_assignment(9, soon)])}),
    )
    assert event.type == "new_assignment"
    assert event.data == {
        "child": "Alex",
        "id": 9,
        "title": "Test assignment 9",
        "start": soon,
        "description": "Read chapter 3",
        "url": "https://custodian.vklass.se/Calendar/Assignment/9",
        "kind": None,
        "subject": None,
        "assessment": None,
        "attachments": [],
    }


def test_assignment_entering_the_window_as_days_pass_is_not_new() -> None:
    from datetime import date, timedelta

    before = events.snapshot(_data({"1": _child(assignments=[])}))
    # The window was taken yesterday: it ended a day earlier than today's
    before.horizon = date.today() + timedelta(days=13)
    far = (date.today() + timedelta(days=14)).isoformat() + "T00:00:00"
    after = events.snapshot(_data({"1": _child(assignments=[_assignment(10, far)])}))
    assert events.diff(before, after) == []


def test_long_assignment_text_is_cut_in_the_event() -> None:
    from datetime import date

    today = date.today().isoformat() + "T00:00:00"
    (event,) = _diff(
        _data({"1": _child(assignments=[])}),
        _data(
            {"1": _child(assignments=[_assignment(11, today, description="x" * 500)])}
        ),
    )
    assert len(event.data["description"]) <= 301


def test_new_article_lists_attachments_as_media_sources() -> None:
    article = {
        "id": 43,
        "title": "Letter",
        "publish_date": "2026-12-18",
        "children": [],
        "url": None,
        "files": [
            {
                "name": "Letter.pdf",
                "url": "https://files.vklass.se/DED21CA3-709F-42F7-9373-6C5DC15AD576.pdf",
            },
            {"name": "Elsewhere", "url": "https://example.invalid/x.pdf"},
        ],
    }
    before = events.snapshot(_data({}), "entry1")
    after = events.snapshot(_data({}, [article]), "entry1")
    (event,) = events.diff(before, after)
    assert event.data["attachments"] == [
        {
            "media_content_id": "media-source://vklass_guardian/entry1/ded21ca3-709f-42f7-9373-6c5dc15ad576.pdf",
            "media_content_type": "application/pdf",
            "metadata": {"title": "Letter.pdf"},
        }
    ]


def test_cancelled_lesson_in_the_past_gives_no_event() -> None:
    """The calendar also holds the past days of the week: no event for those."""
    lesson = {
        "title": "Math",
        "start": "2000-01-03T08:00:00",
        "category": "lecture",
        "cancelled": False,
    }
    before = _data({"1": _child(calendar_events=[lesson])})
    after = _data({"1": _child(calendar_events=[{**lesson, "cancelled": True}])})
    assert _diff(before, after) == []


def test_checking_in_and_out_give_their_own_events() -> None:
    """The welcome page shows "Ej närvarande", then "Incheckad (08:37)"."""
    not_there = _data({"1": _child(check="Ej närvarande ")})
    checked_in = _data({"1": _child(check="Incheckad (08:37)")})
    checked_out = _data({"1": _child(check="Utcheckad (15:30)")})

    found = {e.type: e.data for e in _diff(not_there, checked_in)}
    assert found["checked_in"] == {"child": "Alex", "time": "08:37"}
    assert found["attendance_changed"]["status"] == "Incheckad (08:37)"

    found = {e.type: e.data for e in _diff(checked_in, checked_out)}
    assert found["checked_out"] == {"child": "Alex", "time": "15:30"}
    assert "checked_in" not in found


def test_attendance_texts() -> None:
    summaries = importlib.import_module(f"{PKG}.summaries")
    parse = summaries.parse_attendance
    assert parse("Incheckad (08:37)") == ("checked_in", "08:37")
    assert parse("Utcheckad (15.30)") == ("checked_out", "15:30")
    assert parse("Ej närvarande ") == ("not_present", None)
    assert parse("Something new") == (None, None)
    assert parse(None) == (None, None)


def test_leave_application_decision_gives_an_event() -> None:
    pending = [
        {
            "id": 7,
            "start": "2026-05-04",
            "end": "2026-05-06",
            "status": "Ej beslutad",
            "decided": False,
        }
    ]
    granted = [{**pending[0], "status": "Beviljad", "decided": True}]
    (event,) = _diff(
        _data({"1": _child(leave_applications=pending)}),
        _data({"1": _child(leave_applications=granted)}),
    )
    assert event.type == "leave_status_changed"
    assert event.data == {
        "child": "Alex",
        "start": "2026-05-04",
        "end": "2026-05-06",
        "status": "Beviljad",
        "previous": "Ej beslutad",
    }
    # A new application, or one that could not be read, gives no event
    assert (
        _diff(
            _data({"1": _child(leave_applications=[])}),
            _data({"1": _child(leave_applications=granted)}),
        )
        == []
    )
    assert (
        _diff(
            _data({"1": _child(leave_applications=None)}),
            _data({"1": _child(leave_applications=granted)}),
        )
        == []
    )


def test_grades_that_could_not_be_read_are_not_all_new_when_they_come_back() -> None:
    """A failed fetch gives no grades; the next good one must not announce every grade."""
    grades = {"Subject A": "C", "Subject B": "A"}
    good = _data({"1": _child(grade_term="HT 26", grades_current=grades)})
    failed = _data({"1": _child(grades_read=False, courses_read=False)})
    assert _diff(good, failed) == []
    assert _diff(failed, good) == []


def test_absences_that_could_not_be_read_are_not_all_new_when_they_come_back() -> None:
    report = {"id": 1, "start": "2026-12-14T08:00:00", "end": "2026-12-14T23:59:00"}
    good = _data({"1": _child(absence_reports=[report])})
    failed = _data({"1": _child(absence_reports=None)})
    assert _diff(failed, good) == []
    later = _data(
        {
            "1": _child(
                absence_reports=[
                    report,
                    {**report, "id": 2, "start": "2026-12-15T08:00:00"},
                ]
            )
        }
    )
    assert [e.type for e in _diff(good, later)] == ["absence_reported"]
