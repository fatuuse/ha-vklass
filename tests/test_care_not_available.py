"""Pages not every account or child has answer HTTP 403. That is not an expired session.

The care schedule (no care), grades and courses (a younger child) and the absence page.
"""

from __future__ import annotations

import importlib
import pathlib
import sys
import types

import pytest

ROOT = pathlib.Path(__file__).resolve().parents[1]
PKG = "vklass_under_test"
if PKG not in sys.modules:
    _pkg = types.ModuleType(PKG)
    _pkg.__path__ = [str(ROOT / "custom_components" / "vklass_guardian")]
    sys.modules[PKG] = _pkg
api = importlib.import_module(f"{PKG}.api")

sys.path.insert(0, str(pathlib.Path(__file__).resolve().parent))
from _fakeaio import FakeResp, FakeSession


def _session(status_by_path: dict[str, int]) -> FakeSession:
    def respond(method: str, url: str, **kw: object) -> FakeResp:
        for path, status in status_by_path.items():
            if path in url:
                return FakeResp(status=status, text="")
        return FakeResp(status=200, text="[]")

    return FakeSession(respond)


async def test_cookie_account_without_care_is_not_an_auth_error() -> None:
    session = _session({"/CareSchedule/": 403})
    client = api.VklassClient(session, cookie="test-cookie")  # type: ignore[arg-type]
    with pytest.raises(api.VklassNotAvailableError):
        await client.get_care_schedule()
    with pytest.raises(api.VklassNotAvailableError):
        await client.get_care_days(api.date(2026, 12, 14))


async def test_password_account_without_care_does_not_sign_in_again() -> None:
    session = _session({"/CareSchedule/": 403})
    client = api.VklassClient(session, "test-user", "test-pass")  # type: ignore[arg-type]
    client._authenticated = True
    with pytest.raises(api.VklassNotAvailableError):
        await client.get_care_schedule()
    assert len(session.calls) == 1


async def test_expired_cookie_elsewhere_still_needs_reauth() -> None:
    session = _session({"/Home/Welcome": 403})
    client = api.VklassClient(session, cookie="test-cookie")  # type: ignore[arg-type]
    with pytest.raises(api.VklassAuthError):
        await client._request("GET", api.HOME_URL)


async def test_redirect_on_care_page_is_still_a_session_problem() -> None:
    session = _session({"/CareSchedule/": 302})
    client = api.VklassClient(session, cookie="test-cookie")  # type: ignore[arg-type]
    with pytest.raises(api.VklassAuthError):
        await client.get_care_schedule()


async def test_cookie_child_without_grades_or_courses_is_not_an_auth_error() -> None:
    """A younger child gets HTTP 403 on the grades page, also with a good cookie."""
    session = _session({"/StudyOverview/Grades/": 403, "/StudyOverview/Courses/": 403})
    client = api.VklassClient(session, cookie="test-cookie")  # type: ignore[arg-type]
    with pytest.raises(api.VklassNotAvailableError):
        await client.get_grades(222, 1)
    with pytest.raises(api.VklassNotAvailableError):
        await client.get_courses(222, 1)


async def test_password_child_without_grades_does_not_sign_in_again() -> None:
    session = _session({"/StudyOverview/Grades/": 403})
    client = api.VklassClient(session, "test-user", "test-pass")  # type: ignore[arg-type]
    client._authenticated = True
    with pytest.raises(api.VklassNotAvailableError):
        await client.get_grades(222, 1)
    assert len(session.calls) == 1


async def test_cookie_account_without_the_absence_page_is_not_an_auth_error() -> None:
    session = _session({"/Absence/Notify/": 403})
    client = api.VklassClient(session, cookie="test-cookie")  # type: ignore[arg-type]
    with pytest.raises(api.VklassNotAvailableError):
        await client.get_absences()


async def test_cookie_child_without_a_calendar_is_not_an_auth_error() -> None:
    session = _session({"/Events/FullCalendar": 403})
    client = api.VklassClient(session, cookie="test-cookie")  # type: ignore[arg-type]
    with pytest.raises(api.VklassNotAvailableError):
        await client.get_calendar(222)


async def test_cookie_absence_report_refused_is_not_an_auth_error() -> None:
    session = _session({"/Absence/Notify": 403})
    client = api.VklassClient(session, cookie="test-cookie")  # type: ignore[arg-type]
    with pytest.raises(api.VklassNotAvailableError):
        await client.report_absence_today(222, api.datetime(2026, 12, 14, 8))


async def test_cookie_school_discovery_refused_finds_nothing() -> None:
    session = _session({"/StudyOverview/Student/": 403})
    client = api.VklassClient(session, cookie="test-cookie")  # type: ignore[arg-type]
    assert await client.discover_school_ids(222) == []
