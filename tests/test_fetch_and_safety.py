"""No children is an error, not an empty list. Idrott by title, day off, id from attributes, news fallback
and attachments. Invented data only."""

from __future__ import annotations

import html
import importlib
import json
import logging
import pathlib
import sys
import types
from datetime import date, timedelta

ROOT = pathlib.Path(__file__).resolve().parents[1]
PKG = "vklass_under_test_fetch"
_pkg = types.ModuleType(PKG)
_pkg.__path__ = [str(ROOT / "custom_components" / "vklass_guardian")]
sys.modules[PKG] = _pkg

api = importlib.import_module(f"{PKG}.api")
summaries = importlib.import_module(f"{PKG}.summaries")

sys.path.insert(0, str(pathlib.Path(__file__).resolve().parent))
from _fakeaio import FakeResp, FakeSession, run_tests


def _client(pages: dict[str, str]):
    client = api.VklassClient(FakeSession(), "test-user", "test-pass")

    async def fake_request(method, url, **kw):
        return FakeResp(status=200, text=pages.get(url, "[]"))

    client._request = fake_request
    return client


async def test_welcome_page_without_children_raises_no_children_error():
    try:
        await _client({api.HOME_URL: "<html>changed</html>"}).get_children()
    except api.VklassNoChildrenError as err:
        assert isinstance(err, api.VklassConnectionError)
        return
    raise AssertionError("expected VklassNoChildrenError")


async def test_child_id_is_read_from_a_data_attribute_when_there_is_no_calendar_link():
    card = (
        '<div class="vk-student-card">'
        '<h2 class="vk-student-card-header__text">Test Child C</h2>'
        '<div data-student-id="333333"></div></div>\r\n\t\t\t\t\t\r\n\r\n'
    )
    children = await _client({api.HOME_URL: card}).get_children()
    assert children["333333"]["name"] == "Test Child C"


def test_gym_is_recognised_by_title_as_well_as_code():
    assert summaries.is_idrott({"title": "Idrott och hälsa", "code": ""}) is True
    assert summaries.is_idrott({"title": "Test lesson", "code": "IDH"}) is True
    assert summaries.is_idrott({"title": "Gympa utomhus", "code": ""}) is True
    assert summaries.is_idrott({"title": "Matematik", "code": "MA"}) is False


async def test_calendar_event_type_8_is_a_day_off():
    payload = [
        {
            "title": "Test day off",
            "start": "2026-11-09 00:00",
            "end": None,
            "eventType": 8,
            "className": "",
            "cancelled": False,
            "allDay": True,
        }
    ]
    client = api.VklassClient(FakeSession(), "test-user", "test-pass")

    async def fake_request(method, url, **kw):
        return FakeResp(status=200, text=json.dumps(payload))

    client._request = fake_request
    events = await client.get_calendar(111111)
    assert events[0]["category"] == "vacantday"


async def test_news_falls_back_to_the_welcome_page_when_the_news_data_is_missing():
    today = date.today()
    article = {
        "id": 4444,
        "title": "Test news",
        "publishDate": (today - timedelta(days=1)).isoformat(),
        "introText": "Intro",
        "text": "Body",
        "tags": [],
        "files": [],
        "children": [],
    }
    escaped = html.escape(json.dumps(article), quote=True)
    welcome = f'<div><vkau-news-article article.bind="{escaped}" teaser-mode.bind="true"></vkau-news-article></div>'
    pages = {api.NEWS_URL: "<html>no data here</html>", api.HOME_URL: welcome}
    news = await _client(pages).get_news()
    assert [a["title"] for a in news] == ["Test news"]
    assert news[0]["url"].endswith("/Home/News/4444")


async def test_news_attachments_are_kept_as_absolute_links():
    today = date.today()
    article = {
        "id": 5555,
        "title": "Test news with file",
        "publishDate": (today - timedelta(days=1)).isoformat(),
        "introText": "",
        "text": "",
        "tags": [],
        "children": [],
        "files": [
            {
                "nameWithExtension": "Test letter.pdf",
                "url": "https://files.example.invalid/letter.pdf",
            },
            {"name": "Relative", "url": "/Files/relative.pdf"},
        ],
    }
    data = {"newsArticles": [article]}
    page = (
        "<script>enhanceServerHtml('x', 'common/views/shared/display-templates/news-feed-model/news-feed-model', '"
        + json.dumps(data)
        + "', '', '', null)</script>"
    )
    news = await _client({api.NEWS_URL: page}).get_news()
    files = news[0]["files"]
    assert files[0] == {
        "name": "Test letter.pdf",
        "url": "https://files.example.invalid/letter.pdf",
    }
    assert files[1]["url"].startswith("https://custodian.vklass.se/")


HOLIDAY_CARD = (
    '<div class="vk-student-card">'
    '<h2 class="vk-student-card-header__text">Test Child D</h2>'
    "<p>Lov</p></div>\r\n\t\t\t\t\t\r\n\r\n"
)


async def test_card_without_id_is_matched_to_a_known_child_by_name():
    # On holidays the schedule link with the student id is missing
    children = await _client({api.HOME_URL: HOLIDAY_CARD}).get_children(
        {444444: "test child d"}
    )
    assert children["444444"]["name"] == "Test Child D"


async def test_card_without_id_and_unknown_name_is_skipped():
    try:
        await _client({api.HOME_URL: HOLIDAY_CARD}).get_children({555555: "Other"})
    except api.VklassNoChildrenError:
        return
    raise AssertionError("expected VklassNoChildrenError")


# Read as bytes: the page uses \r\n line endings, which read_text() would turn into \n
HOLIDAY_PAGE = (
    (pathlib.Path(__file__).parent / "fixtures_welcome_holiday.html")
    .read_bytes()
    .decode("utf-8")
)


async def test_real_holiday_welcome_page_finds_known_children_by_name():
    """The welcome page from a holiday week: three cards with names, no student id anywhere."""
    known = {111111: "Test Child A", 222222: "Test Child B", 333333: "Test Child C"}
    children = await _client({api.HOME_URL: HOLIDAY_PAGE}).get_children(known)
    assert sorted(children) == ["111111", "222222", "333333"]
    assert children["111111"]["caretime"] == "08:00-15:30"
    assert children["333333"]["caretime"] is None


async def test_real_holiday_welcome_page_without_known_children_finds_none():
    try:
        await _client({api.HOME_URL: HOLIDAY_PAGE}).get_children()
    except api.VklassNoChildrenError:
        return
    raise AssertionError("expected VklassNoChildrenError")


def _settings_section(index: int, student_id: int, name: str) -> str:
    """One child in the account settings page, shortened. Invented data only."""
    return (
        '<section class="content-padding"><div class="content-container">\r\n'
        f'<input type="hidden" data-val="true" id="Children_{index}__StudentId" '
        f'name="Children[{index}].StudentId" value="{student_id}" />\r\n'
        '<h2 class="vk-flex vk-flex--v-align-center">\r\n'
        f'<vkau-icon-badge containerless text="{name}" entity="person"></vkau-icon-badge>\r\n'
        f'<span class="text-hard">{name}</span>\r\n</h2>\r\n'
        '<input type="tel" name="Children[0].PhoneNumbers.MobilePhone" value="0700000000" />\r\n'
        "</div></section>\r\n"
    )


SETTINGS_PAGE = (
    '<span class="text-hard">Test Parent</span>\r\n'
    + _settings_section(0, 111111, "Test Child A Testsson")
    + _settings_section(1, 222222, "Test Child B Testsson")
    + _settings_section(2, 333333, "Test Child C Testsson")
)


async def test_account_settings_give_ids_and_full_names_only():
    children = await _client(
        {api.ACCOUNT_SETTINGS_URL: SETTINGS_PAGE}
    ).get_account_children()
    assert children == {
        111111: "Test Child A Testsson",
        222222: "Test Child B Testsson",
        333333: "Test Child C Testsson",
    }


async def test_holiday_page_uses_account_settings_when_nothing_is_known():
    pages = {api.HOME_URL: HOLIDAY_PAGE, api.ACCOUNT_SETTINGS_URL: SETTINGS_PAGE}
    children = await _client(pages).get_children()
    assert sorted(children) == ["111111", "222222", "333333"]
    # The card's name is kept, not the full name from the settings
    assert children["222222"]["name"] == "Test Child B"


def test_first_names_are_only_used_when_unique():
    by_name = api._ids_by_name({1: "Alex One", 2: "Alex Two", 3: "Sam Three"})
    assert "alex" not in by_name
    assert by_name["sam"] == 3
    assert by_name["alex two"] == 2
    assert api._id_by_name_prefix({1: "Alex One", 2: "Alexandra Two"}, "Alex") == 1
    assert api._id_by_name_prefix({1: "Alex One", 2: "Alex Two"}, "Alex") is None


if __name__ == "__main__":
    run_tests(globals())


async def test_news_page_data_with_js_escaped_json_is_read():
    """Vklass writes the JSON into a JavaScript string: quotes as \\" and \\r\\n as \\\\r\\\\n."""
    today = date.today()
    article = {
        "id": 6666,
        "title": 'Test "quoted" news',
        "publishDate": (today - timedelta(days=1)).isoformat(),
        "introText": "Intro",
        "text": "<p>Line one</p><p>Line <b>two</b></p>",
        "tags": [],
        "children": [],
        "files": [],
    }
    encoded = json.dumps({"newsArticles": [article]})
    # The JavaScript string literal: backslashes and quotes escaped once more
    js = encoded.replace("\\", "\\\\").replace('"', '\\"').replace("'", "\\'")
    page = (
        "<script>enhanceServerHtml('x', 'common/views/shared/display-templates/news-feed-model/news-feed-model', '"
        + js
        + "', '', '', null)</script>"
    )
    # An empty welcome page: the articles can only come from the news page data
    news = await _client({api.NEWS_URL: page, api.HOME_URL: ""}).get_news()
    assert [n["title"] for n in news] == ['Test "quoted" news']
    # Paragraphs become lines, not one run-on line
    assert news[0]["text"] == "Line one\nLine two"


def _news_page(articles: list[dict]) -> str:
    encoded = json.dumps({"newsArticles": articles})
    js = encoded.replace("\\", "\\\\").replace('"', '\\"').replace("'", "\\'")
    return (
        "<script>enhanceServerHtml('x', 'common/views/shared/display-templates/news-feed-model/news-feed-model', '"
        + js
        + "', '', '', null)</script>"
    )


async def test_news_days_and_one_older_article():
    today = date.today()
    articles = [
        {"id": 1, "title": "New", "publishDate": today.isoformat(), "text": "<p>A</p>"},
        {
            "id": 2,
            "title": "Old",
            "publishDate": (today - timedelta(days=20)).isoformat(),
            "text": "<p>Whole old text</p>",
        },
    ]
    pages = {api.NEWS_URL: _news_page(articles), api.HOME_URL: ""}
    assert [n["id"] for n in await _client(pages).get_news()] == [1]
    assert [n["id"] for n in await _client(pages).get_news(30)] == [1, 2]
    old = await _client(pages).get_article(2)
    assert old is not None
    assert old["text"] == "Whole old text"
    assert await _client(pages).get_article(3) is None


async def test_news_page_line_breaks_escaped_for_javascript_become_real_line_breaks():
    """Vklass escapes the JSON's \\r\\n once more. The text must get line breaks, not backslashes."""
    today = date.today()
    article = {
        "id": 7777,
        "title": "Test letter",
        "publishDate": (today - timedelta(days=1)).isoformat(),
        "introText": "Hello,\r\nWe attach the letter.\r\n\r\nRegards",
        "text": "",
        "tags": [],
        "children": [],
        "files": [],
    }
    # Only the backslashes are escaped for JavaScript, the quotes are left as they are
    js = json.dumps({"newsArticles": [article]}).replace("\\", "\\\\")
    page = (
        "<script>enhanceServerHtml('x', 'common/views/shared/display-templates/news-feed-model/news-feed-model', '"
        + js
        + "', '', '', null)</script>"
    )
    news = await _client({api.NEWS_URL: page, api.HOME_URL: ""}).get_news()
    assert news[0]["intro"] == "Hello,\nWe attach the letter.\n\nRegards"
    assert "\\r" not in news[0]["intro"]
    # No body: the newest article's intro is the latest text
    assert summaries.summarize_news(news).latest_text == news[0]["intro"]


async def test_calendar_descriptions_for_events_but_not_lessons():
    payload = [
        {
            "title": "Test trip",
            "start": "2026-11-09 08:00",
            "end": "2026-11-09 15:00",
            "eventType": 4,
            "className": "vk-cl-event-event",
            "text": "<p>Bring lunch.</p><p>Meet at <b>the gate</b>.</p>",
            "cancelled": False,
            "allDay": False,
        },
        {
            "title": "Math",
            "start": "2026-11-09 09:00",
            "end": "2026-11-09 10:00",
            "eventType": 1,
            "className": "vk-cl-event-lecture",
            "text": "B12",
            "cancelled": False,
            "allDay": False,
        },
    ]
    client = api.VklassClient(FakeSession(), "test-user", "test-pass")

    async def fake_request(method, url, **kw):
        return FakeResp(status=200, text=json.dumps(payload))

    client._request = fake_request
    trip, lesson = await client.get_calendar(111111)
    assert trip["description"] == "Bring lunch.\nMeet at the gate."
    # For lessons the text is the room code, not a description
    assert lesson["description"] == ""
    assert lesson["code"] == "B12"


def test_upcoming_assignments_from_the_calendar():
    from datetime import datetime

    now = datetime(2026, 11, 9, 12, 0)
    calendar = [
        {
            "title": "Old homework",
            "code": "SV",
            "start": "2026-11-06T00:00:00",
            "end": None,
            "event_type": 2,
            "class_name": "vk-cl-event-assignment",
            "category": "assignment",
            "location": None,
            "cancelled": False,
            "all_day": True,
            "description": "",
        },
        {
            "title": "Test week 46",
            "code": "MA",
            "start": "2026-11-12T00:00:00",
            "end": None,
            "event_type": 2,
            "class_name": "vk-cl-event-assignment",
            "category": "assignment",
            "location": None,
            "cancelled": False,
            "all_day": True,
            "description": "Chapter 3",
            "id": 4945392,
            "url": "https://custodian.vklass.se/Calendar/Assignment/4945392",
        },
        {
            "title": "Cancelled homework",
            "code": "EN",
            "start": "2026-11-10T00:00:00",
            "end": None,
            "event_type": 2,
            "class_name": "vk-cl-event-assignment",
            "category": "assignment",
            "location": None,
            "cancelled": True,
            "all_day": True,
            "description": "",
        },
    ]
    (assignment,) = summaries.summarize_assignments(calendar, now)["assignments"]
    assert assignment == {
        "id": 4945392,
        "title": "Test week 46",
        "start": "2026-11-12T00:00:00",
        "end": None,
        "all_day": True,
        "description": "Chapter 3",
        "url": "https://custodian.vklass.se/Calendar/Assignment/4945392",
        "kind": None,
        "subject": None,
        "assessment": None,
        "files": [],
        # Its page has not been read yet
        "details_read": False,
    }


async def test_calendar_item_gets_id_and_link_from_its_detail_url():
    payload = [
        {
            "title": "Test homework",
            "start": "2026-11-12 00:00",
            "end": None,
            "eventType": 2,
            "className": "vk-cl-event-assignment",
            "text": "Read",
            "detailUrl": "/Calendar/Assignment/4945392",
            "cancelled": False,
            "allDay": True,
        }
    ]
    client = api.VklassClient(FakeSession(), "test-user", "test-pass")

    async def fake_request(method, url, **kw):
        return FakeResp(status=200, text=json.dumps(payload))

    client._request = fake_request
    (item,) = await client.get_calendar(111111)
    assert item["id"] == 4945392
    assert item["url"] == "https://custodian.vklass.se/Calendar/Assignment/4945392"


def test_news_picture_is_listed_as_a_file():
    """A news article's picture is in imagePath, not among its files."""
    article = {
        "id": 8888,
        "title": "Important dates",
        "publishDate": "2026-11-11",
        "imagePath": "https://files.vklass.se/E26DF6C5-CD26-4A1B-9C2D-D8DA0BB012A4.png",
        "files": [
            {"nameWithExtension": "Letter.pdf", "url": "https://files.vklass.se/x.pdf"}
        ],
    }
    entry = api._news_entry(article)
    assert entry["files"][0] == {
        "name": "Important dates (bild).png",
        "url": "https://files.vklass.se/E26DF6C5-CD26-4A1B-9C2D-D8DA0BB012A4.png",
    }
    assert entry["files"][1]["name"] == "Letter.pdf"
    assert api._news_entry({"id": 1, "imagePath": ""})["files"] == []


def _leave_page(applications):
    """The leave application page carries its data in a JavaScript string, like the real one."""
    model = {
        "studentOptions": [{"value": "111111", "fullName": "Alex"}],
        "existingAbsenceApplications": applications,
    }
    js = json.dumps(model).replace("\\", "\\\\").replace("'", "\\'")
    return (
        "<script>enhanceServerHtml('ABCDEF', 'common/views/absence/absence-apply', '"
        + js
        + "', '', '', null)</script>"
    )


def test_leave_applications_are_read_without_reason_or_names():
    page = _leave_page(
        [
            {
                "applicationId": 1,
                "userId": 111111,
                "studentName": "Alex Testsson",
                "startDate": "2026-05-04",
                "endDate": "2026-05-06",
                "reasonForAbsence": "Private reason",
                "status": 2,
                "statusText": "Beviljad",
                "statusGivenByFullName": "Test Principal",
                "decided": "2026-04-20",
            },
            {"applicationId": 2, "userId": 111111, "startDate": "bad", "endDate": "x"},
        ]
    )
    parsed = api.parse_leave_applications(page)
    assert parsed == {
        111111: [
            {
                "id": 1,
                "start": "2026-05-04",
                "end": "2026-05-06",
                "status": "Beviljad",
                "decided": True,
            }
        ]
    }
    assert "Private reason" not in repr(parsed)
    assert "Test Principal" not in repr(parsed)

    (item,) = summaries.leave_calendar_items(parsed[111111])
    assert item["title"] == "Ledighet (Beviljad)"
    assert item["all_day"] is True
    # The last day is included: the event ends the day after
    assert (item["start"], item["end"]) == (
        "2026-05-04T00:00:00",
        "2026-05-07T00:00:00",
    )


def test_missing_leave_data_is_an_error():
    try:
        api.parse_leave_applications("<html></html>")
    except api.VklassConnectionError:
        return
    raise AssertionError("expected VklassConnectionError")


def test_news_picture_name_has_no_double_space():
    """Titles can end with a space ("Tack för hösttermin! ")."""
    entry = api._news_entry(
        {
            "id": 1,
            "title": "Thanks! ",
            "imagePath": "https://files.vklass.se/E26DF6C5-CD26-4A1B-9C2D-D8DA0BB012A4.gif",
        }
    )
    assert entry["files"][0]["name"] == "Thanks! (bild).gif"


def test_repeating_debug_lines_are_written_once(caplog):
    """Lines such as the care model keys would repeat every 15 minutes."""
    api._LOGGED_ONCE.clear()
    with caplog.at_level(logging.DEBUG, logger=api.__name__):
        for _ in range(3):
            api._debug_once("Care schedule model keys: %s", ["a", "b"])
        api._debug_once("Care schedule model keys: %s", ["a", "c"])
    lines = [r.getMessage() for r in caplog.records]
    assert lines == [
        "Care schedule model keys: ['a', 'b'] (shown once)",
        "Care schedule model keys: ['a', 'c'] (shown once)",
    ]
