"""Attachments: links, download and the cache on disk. Invented data only."""

from __future__ import annotations

import importlib
import os
import pathlib
import sys
import time
import types
from datetime import timedelta

import pytest

ROOT = pathlib.Path(__file__).resolve().parents[1]
PKG = "vklass_under_test"
if PKG not in sys.modules:
    _pkg = types.ModuleType(PKG)
    _pkg.__path__ = [str(ROOT / "custom_components" / "vklass")]
    sys.modules[PKG] = _pkg
api = importlib.import_module(f"{PKG}.api")
files = importlib.import_module(f"{PKG}.files")

sys.path.insert(0, str(pathlib.Path(__file__).resolve().parent))
from _fakeaio import FakeResp, FakeSession

GUID = "ded21ca3-709f-42f7-9373-6c5dc15ad576"
URL = f"https://files.vklass.se/{GUID.upper()}.pdf"
PDF = b"%PDF-1.7\n...\n%%EOF\n"


def test_file_ref_accepts_only_vklass_file_links() -> None:
    ref = files.file_ref(URL, "Test letter.pdf")
    assert ref is not None
    assert ref.key == f"{GUID}.pdf"
    assert ref.mime_type == "application/pdf"
    assert ref.name == "Test letter.pdf"
    for bad in (
        "https://evil.example/x.pdf",
        f"https://files.vklass.se/{GUID}.pdf/../../etc",
        f"http://files.vklass.se/{GUID}.pdf",
        "https://files.vklass.se/not-a-guid.pdf",
        None,
    ):
        assert files.file_ref(bad, "x") is None


def test_cache_stores_reuses_and_knows_links(tmp_path: pathlib.Path) -> None:
    cache = files.AttachmentCache(tmp_path)
    ref = files.file_ref(URL, "Test letter.pdf")
    assert cache.get(ref) is None
    path = cache.store(ref, b"%PDF-test")
    assert path.read_bytes() == b"%PDF-test"
    assert cache.get(ref) == path
    # The link is kept, so the file can be downloaded again after it is removed
    path.unlink()
    assert cache.lookup(ref.key) == ref
    assert cache.lookup("../index.json") is None


def test_cleanup_by_age_and_size(tmp_path: pathlib.Path) -> None:
    cache = files.AttachmentCache(tmp_path, max_age=timedelta(days=7), max_bytes=10)
    refs = [
        files.file_ref(f"https://files.vklass.se/{GUID[:-1]}{n}.pdf", f"f{n}")
        for n in range(3)
    ]
    paths = [cache.store(ref, b"123456") for ref in refs]
    now = time.time()
    # Oldest first: 8 days (too old), 2 days and 1 day
    for path, days in zip(paths, (8, 2, 1), strict=True):
        os.utime(path, (now - days * 86400, now - days * 86400))
    (tmp_path / "half.pdf.part").write_bytes(b"x")
    stats = cache.cleanup()
    # The 8-day-old file, the partial file, and the 2-day-old one to fit 10 bytes
    assert stats.removed == 3
    assert (stats.files, stats.bytes, stats.links) == (1, 6, 3)
    assert [p.exists() for p in paths] == [False, False, True]


def test_old_links_are_forgotten(tmp_path: pathlib.Path) -> None:
    cache = files.AttachmentCache(tmp_path, max_age=timedelta(seconds=0))
    ref = files.file_ref(URL, "x.pdf")
    cache.remember([ref])
    time.sleep(0.01)
    cache.cleanup()
    assert cache.lookup(ref.key) is None


def _session(statuses: list[int], body: bytes = b"%PDF\n%%EOF") -> FakeSession:
    replies = iter(statuses)
    return FakeSession(
        lambda method, url, **kw: FakeResp(status=next(replies), body=body)
    )


async def test_download_with_cookie() -> None:
    session = _session([200])
    client = api.VklassClient(session, cookie="test-cookie")  # type: ignore[arg-type]
    assert await client.download_file(URL, 1000) == b"%PDF\n%%EOF"
    assert session.calls[0]["allow_redirects"] is False
    # Without a Referer from a Vklass page, files.vklass.se answers HTTP 403
    assert session.calls[0]["headers"]["Referer"] == "https://custodian.vklass.se/"


async def test_refused_file_is_not_an_auth_error() -> None:
    client = api.VklassClient(_session([403]), cookie="test-cookie")  # type: ignore[arg-type]
    with pytest.raises(api.VklassNotAvailableError):
        await client.download_file(URL, 1000)


async def test_too_large_file_is_not_downloaded() -> None:
    client = api.VklassClient(_session([200], b"x" * 200_000), cookie="c")  # type: ignore[arg-type]
    with pytest.raises(api.VklassFileTooLargeError):
        await client.download_file(URL, 100_000)


async def test_only_vklass_file_links_are_downloaded() -> None:
    session = _session([200])
    client = api.VklassClient(session, cookie="c")  # type: ignore[arg-type]
    with pytest.raises(api.VklassNotAvailableError):
        await client.download_file("https://evil.example/x.pdf", 1000)
    assert session.calls == []


class _Hass:
    """Enough of Home Assistant for VklassAttachments: runs executor jobs in a thread."""

    async def async_add_executor_job(self, func, *args):
        import asyncio

        return await asyncio.get_running_loop().run_in_executor(None, func, *args)


class _Client:
    def __init__(self) -> None:
        self.downloads = 0

    async def download_file(self, url: str, max_bytes: int) -> bytes:
        import asyncio

        self.downloads += 1
        await asyncio.sleep(0.01)
        return b"%PDF-test"


def _data_with_file() -> object:
    models = importlib.import_module(f"{PKG}.models")
    return models.VklassData(
        children={},
        news=[{"id": 1, "files": [{"name": "Letter.pdf", "url": URL}]}],
        news_summary=models.NewsSummary(count=1, articles=[], latest_text=""),
        scoreboard={},
    )


def _data_without_files() -> object:
    models = importlib.import_module(f"{PKG}.models")
    return models.VklassData(
        children={},
        news=[],
        news_summary=models.NewsSummary(count=0, articles=[], latest_text=""),
        scoreboard={},
    )


async def test_cache_is_used_and_opened_twice_at_once_downloads_once(
    tmp_path: pathlib.Path,
) -> None:
    import asyncio

    client = _Client()
    attachments = files.VklassAttachments(
        _Hass(), client, files.AttachmentCache(tmp_path)
    )
    await attachments.async_update(_data_with_file())
    key = f"{GUID}.pdf"
    (ref, first), (_, second) = await asyncio.gather(
        attachments.async_path(key), attachments.async_path(key)
    )
    assert first == second == tmp_path / key
    assert first.read_bytes() == b"%PDF-test"
    # Opened again later: from the cache
    await attachments.async_path(key)
    assert client.downloads == 1
    assert ref.name == "Letter.pdf"


async def test_removed_file_is_downloaded_again_after_the_news_is_gone(
    tmp_path: pathlib.Path,
) -> None:
    client = _Client()
    attachments = files.VklassAttachments(
        _Hass(), client, files.AttachmentCache(tmp_path)
    )
    await attachments.async_update(_data_with_file())
    key = f"{GUID}.pdf"
    _, path = await attachments.async_path(key)
    # The article left the news window and the cache removed the file
    await attachments.async_update(_data_without_files())
    path.unlink()
    _, again = await attachments.async_path(key)
    assert again.read_bytes() == b"%PDF-test"
    assert client.downloads == 2


async def test_expired_file_is_downloaded_again(tmp_path: pathlib.Path) -> None:
    client = _Client()
    cache = files.AttachmentCache(tmp_path, max_age=timedelta(days=7))
    attachments = files.VklassAttachments(_Hass(), client, cache)
    await attachments.async_update(_data_with_file())
    key = f"{GUID}.pdf"
    _, path = await attachments.async_path(key)
    old = time.time() - 8 * 86400
    os.utime(path, (old, old))
    await attachments.async_path(key)
    assert client.downloads == 2


async def test_unknown_file_is_never_downloaded(tmp_path: pathlib.Path) -> None:
    client = _Client()
    attachments = files.VklassAttachments(
        _Hass(), client, files.AttachmentCache(tmp_path)
    )
    for key in (f"{GUID}.pdf", "../../secrets.yaml", "index.json"):
        with pytest.raises(files.FileNotKnownError):
            await attachments.async_path(key)
    assert client.downloads == 0


def test_remove_all_deletes_the_cache(tmp_path: pathlib.Path) -> None:
    directory = tmp_path / "entry1"
    cache = files.AttachmentCache(directory)
    cache.store(files.file_ref(URL, "x.pdf"), b"x")
    cache.remove_all()
    assert not directory.exists()


async def test_debug_log_names_no_file(tmp_path: pathlib.Path, caplog) -> None:
    import logging

    caplog.set_level(logging.DEBUG)
    client = _Client()
    attachments = files.VklassAttachments(
        _Hass(), client, files.AttachmentCache(tmp_path)
    )
    await attachments.async_update(_data_with_file())
    await attachments.async_path(f"{GUID}.pdf")
    await attachments.async_path(f"{GUID}.pdf")
    await attachments.async_cleanup()
    text = caplog.text
    assert "not in the cache, downloading" in text
    assert "served from the cache" in text
    assert "1 file(s)" in text
    # Only the start of the file id: no file name, no full link
    assert "ded21ca3\u2026.pdf" in text
    assert "Letter" not in text
    assert GUID not in text
    assert "files.vklass.se" not in text


filetypes = importlib.import_module(f"{PKG}.filetypes")
pages = importlib.import_module(f"{PKG}.pages")


def _replies(*replies: tuple[int, bytes, str | None]) -> FakeSession:
    it = iter(replies)

    def respond(method, url, **kw):
        status, body, content_type = next(it)
        headers = {"Content-Type": content_type} if content_type else {}
        return FakeResp(status=status, body=body, headers=headers)

    return FakeSession(respond)


def _password_client(
    session: FakeSession, *, file_cookie: bool = True
) -> tuple[object, list[int]]:
    client = api.VklassClient(session, "test-user", "test-pass")  # type: ignore[arg-type]
    if file_cookie:
        session.cookie_jar.update_cookies({api.FILE_AUTH_COOKIE: "test"})
    logins: list[int] = []

    async def login() -> None:
        logins.append(1)

    client._login = login
    # No sign-in just before: other tests may have left one for the same test user
    client._last_login = float("-inf")
    return client, logins


async def test_lost_session_signs_in_again_once_with_a_password() -> None:
    session = _replies((302, b"", None), (200, PDF, "application/pdf"))
    client, logins = _password_client(session)
    assert await client.download_file(URL, 1000) == PDF
    assert logins == [1]


async def test_still_refused_after_sign_in_is_not_available() -> None:
    client, logins = _password_client(_replies((302, b"", None), (403, b"", None)))
    with pytest.raises(api.VklassNotAvailableError):
        await client.download_file(URL, 1000)
    assert logins == [1]


async def test_refused_file_does_not_sign_in_again() -> None:
    """HTTP 403 is the file being refused: a new sign-in would not help, and costs pacing."""
    client, logins = _password_client(_replies((403, b"", None)))
    with pytest.raises(api.VklassNotAvailableError):
        await client.download_file(URL, 1000)
    assert logins == []


REDIRECT = "https://auth.vklass.se/process"


def _signing_session(*file_replies: tuple[int, bytes, str | None]) -> FakeSession:
    """The sign-in redirect sets the file cookie, like auth.vklass.se/process does."""
    replies = iter(file_replies)
    session: FakeSession

    def respond(method, url, **kw):
        if url == REDIRECT:
            session.cookie_jar.update_cookies({api.FILE_AUTH_COOKIE: "test"})
            return FakeResp(status=200, body=b"<html></html>")
        status, body, content_type = next(replies)
        headers = {"Content-Type": content_type} if content_type else {}
        return FakeResp(status=status, body=body, headers=headers)

    session = FakeSession(respond)
    return session


async def test_sign_in_redirect_gives_the_file_cookie_before_a_download() -> None:
    """files.vklass.se needs vhvklass.ASPXAUTH, which only the sign-in redirect sets."""
    session = _signing_session((200, PDF, "application/pdf"))
    client, logins = _password_client(session, file_cookie=False)
    client._signin_redirect = REDIRECT
    client._pending_redirect = REDIRECT
    assert await client.download_file(URL, 1000) == PDF
    assert logins == []
    assert [c["url"] for c in session.calls] == [REDIRECT, URL]
    assert client._pending_redirect is None


async def test_expired_file_cookie_signs_in_again() -> None:
    session = _signing_session((200, PDF, "application/pdf"))
    client, logins = _password_client(session, file_cookie=False)

    async def login() -> None:
        logins.append(1)
        client._signin_redirect = REDIRECT
        client._signin_redirect_followed = False

    client._login = login
    client._signin_redirect = REDIRECT
    client._signin_redirect_followed = True
    assert await client.download_file(URL, 1000) == PDF
    assert logins == [1]


async def test_sign_in_redirect_is_sent_like_a_navigation() -> None:
    session = _signing_session((200, PDF, "application/pdf"))
    client, _ = _password_client(session, file_cookie=False)
    client._signin_redirect = REDIRECT
    await client.download_file(URL, 1000)
    first = session.calls[0]
    assert first["allow_redirects"] is False
    assert first["headers"]["Sec-Fetch-Mode"] == "navigate"
    assert first["headers"]["Referer"] == "https://auth.vklass.se/"


async def test_failed_redirect_does_not_sign_in_again_for_an_hour() -> None:
    def respond(method, url, **kw):
        return FakeResp(status=403, body=b"")

    session = FakeSession(respond)
    client, logins = _password_client(session, file_cookie=False)
    client._signin_redirect = REDIRECT
    with pytest.raises(api.VklassNotAvailableError):
        await client.download_file(URL, 1000)
    with pytest.raises(api.VklassNotAvailableError):
        await client.download_file(URL, 1000)
    assert logins == []
    assert [c["url"] for c in session.calls] == [REDIRECT, URL, URL]


async def test_no_file_cookie_and_signed_in_moments_ago_does_not_sign_in() -> None:
    session = _signing_session((403, b"", None))
    client, logins = _password_client(session, file_cookie=False)
    client._signin_redirect_followed = True
    client._last_login = time.monotonic()
    with pytest.raises(api.VklassNotAvailableError):
        await client.download_file(URL, 1000)
    assert logins == []


async def test_no_sign_in_soon_after_the_last_one() -> None:
    """The download never waits for the sign-in pacing."""
    client, logins = _password_client(_replies((302, b"", None)))
    client._last_login = time.monotonic()
    with pytest.raises(api.VklassNotAvailableError):
        await client.download_file(URL, 1000)
    assert logins == []


async def test_session_cookies_of_the_site_are_sent_to_files() -> None:
    """A cookie kept for custodian.vklass.se only is sent to files.vklass.se too, like a browser."""
    session = _replies((200, PDF, "application/pdf"))
    client = api.VklassClient(session, "test-user", "test-pass")  # type: ignore[arg-type]
    session.cookie_jar.update_cookies({api.FILE_AUTH_COOKIE: "test"})
    session.cookie_jar.update_cookies({"se.vklass.authentication": "secret"})
    session.cookie_jar.host_only["se.vklass.authentication"] = "custodian.vklass.se"
    await client.download_file(URL, 1000)
    assert session.calls[0]["cookies"] == {"se.vklass.authentication": "secret"}


async def test_html_page_answered_with_200_is_not_saved() -> None:
    page = b"<!DOCTYPE html><html><body>Sign in</body></html>"
    client = api.VklassClient(  # type: ignore[arg-type]
        _replies((200, page, "text/html; charset=utf-8")), cookie="c"
    )
    with pytest.raises(api.VklassNotAvailableError):
        await client.download_file(URL, 100_000)


async def test_html_page_with_a_password_signs_in_and_tries_again() -> None:
    session = _replies(
        (200, b"<html>Sign in</html>", "text/html"),
        (200, PDF, "application/pdf"),
    )
    client, logins = _password_client(session)
    assert await client.download_file(URL, 100_000) == PDF
    assert logins == [1]


def test_content_checks() -> None:
    check = filetypes.content_problem
    # A real PDF with a generic or wrong type is accepted by its first bytes
    assert check("pdf", "application/octet-stream", b"%PDF-1.4 ...") is None
    assert check("pdf", None, b"%PDF-1.4") is None
    assert (
        check("pdf", "application/pdf", b"not a pdf")
        == "does not look like a .pdf file"
    )
    assert check("png", "image/png", b"\x89PNG\r\n\x1a\nrest") is None
    assert check("docx", None, b"PK\x03\x04rest") is None
    assert check("doc", None, b"\xd0\xcf\x11\xe0\xa1\xb1\x1a\xe1rest") is None
    # A page instead of a file, whatever the type says
    assert check("pdf", "text/html", b"%PDF") == "got text/html instead of a file"
    assert check("xyz", None, b"  <html><body>") == "got an HTML page instead of a file"
    # Unknown types pass, text files may be text
    assert check("xyz", "application/octet-stream", b"\x00\x01") is None
    assert check("txt", "text/plain", b"hello") is None


async def test_full_disk_gives_a_store_error(tmp_path: pathlib.Path) -> None:
    class _FullCache(files.AttachmentCache):
        def store(self, ref, content):
            raise OSError(28, "No space left on device")

    attachments = files.VklassAttachments(_Hass(), _Client(), _FullCache(tmp_path))
    await attachments.async_update(_data_with_file())
    with pytest.raises(files.AttachmentStoreError):
        await attachments.async_path(f"{GUID}.pdf")
    # A store error is a connection-type error: the view and media source handle it
    assert issubclass(files.AttachmentStoreError, api.VklassConnectionError)


def _assignment_page(tags: str, files_bind: str = "") -> str:
    """The structure of a real assignment page (from a browser recording), with invented text."""
    files = f'<vk-files files.bind="{files_bind}"></vk-files>' if files_bind else ""
    return f"""<div id="REZKQJDG" class="razor-load-area"><div class="render-body">
<div class="vk-event-detail" id="QQEZFGIX">
  <vkau-backlink></vkau-backlink>
  <section class="content-padding"><div class="content-container">
    <header>
      <div class="text-tags">{tags}</div>
      <h1 class="margin-bottom-xs">Test assignment</h1>
    </header>
    <div class="vk-field vk-display-string vk-display" vkau-avoid-fouc="true">
      <span class="vk-field__label vk-display-string__label">
        <span class="vk-field__label__text" aria-hidden="true">N\u00e4r</span>
        <span class="sr-only">N\u00e4r.</span></span>
      <div class="vk-field__value vk-display-string__value" lang="sv">
        <div class="inline keep-newlines" innerhtml.bind="&#x27;3 november 10:00&#x27; || &#x27;-&#x27; | removeHTML | linkify"></div>
      </div>
    </div>
    <div class="vk-field vk-display-string vk-display" vkau-avoid-fouc="true">
      <span class="vk-field__label vk-display-string__label">
        <span class="vk-field__label__text" aria-hidden="true">Bed\u00f6mningstyp</span>
        <span class="sr-only">Bed\u00f6mningstyp.</span></span>
      <div class="vk-field__value vk-display-string__value" lang="sv">
        <div class="inline keep-newlines" innerhtml.bind="&#x27;Ingen bed\u00f6mning&#x27; || &#x27;-&#x27; | removeHTML | linkify"></div>
      </div>
    </div>
    {files}
  </div></section>
</div></div></div>"""


def test_assignment_page_gives_kind_subject_and_assessment() -> None:
    details = pages.assignment_details(_assignment_page("Prov, Samh\u00e4llskunskap"))
    assert details == {
        "kind": "Prov",
        "subject": "Samh\u00e4llskunskap",
        "assessment": "Ingen bed\u00f6mning",
        "files": [],
    }
    assert pages.assignment_details("<p></p>") == {
        "kind": None,
        "subject": None,
        "assessment": None,
        "files": [],
    }


def test_assignment_page_files_are_read_when_there_are_any() -> None:
    """Not seen in a real page yet: the format is the one Vklass uses for other files."""
    import json

    files_json = json.dumps(
        [
            {"nameWithExtension": "Glosor v.52.pdf", "url": URL, "isFolder": False},
            {"name": "A folder", "url": "x", "isFolder": True},
        ]
    ).replace('"', "&quot;")
    details = pages.assignment_details(
        _assignment_page("\u00d6vrigt, Svenska", files_json)
    )
    assert details["files"] == [{"name": "Glosor v.52.pdf", "url": URL}]
    assert (details["kind"], details["subject"]) == ("\u00d6vrigt", "Svenska")


def test_known_files_include_assignments_and_media_ids_are_added() -> None:
    models = importlib.import_module(f"{PKG}.models")
    assignment_file = {"name": "Glosor.pdf", "url": URL.replace("DED21CA3", "AAAAAAAA")}
    child = models.ChildData(
        id=1,
        name="Alex",
        calendar_events=[{"id": 7, "title": "Glosor", "files": [assignment_file]}],
    )
    data = models.VklassData(
        children={"1": child},
        news=[{"id": 1, "title": "Letter", "files": [{"name": "L.pdf", "url": URL}]}],
        news_summary=models.NewsSummary(count=1, articles=[], latest_text=""),
        scoreboard={},
    )
    known = files.known_files(data)
    assert {ref.source for ref in known.values()} == {"news-1", "assignment-7"}
    assert {ref.source_title for ref in known.values()} == {"Letter", "Glosor"}

    news_file = {"name": "L.pdf", "url": URL}
    other = {"name": "x", "url": "https://example.invalid/x.pdf"}
    files.add_media_ids([news_file, other], "entry1")
    assert news_file["media_content_id"] == f"media-source://vklass/entry1/{GUID}.pdf"
    assert news_file["media_content_type"] == "application/pdf"
    assert "media_content_id" not in other


def test_index_lists_files_newest_first_with_their_source(
    tmp_path: pathlib.Path,
) -> None:
    cache = files.AttachmentCache(tmp_path)
    older = files.file_ref(URL, "Old.pdf", "news-1", "Old letter")
    newer = files.file_ref(
        URL.replace("DED21CA3", "BBBBBBBB"), "New.pdf", "assignment-2", "Glosor"
    )
    cache.remember([older])
    time.sleep(0.01)
    cache.remember([newer])
    assert [(r.name, r.source, r.source_title) for r in cache.entries()] == [
        ("New.pdf", "assignment-2", "Glosor"),
        ("Old.pdf", "news-1", "Old letter"),
    ]


def test_vklass_images_may_be_another_image_type() -> None:
    """files.vklass.se answers .jpeg and .gif links with PNG files."""
    png = b"\x89PNG\r\n\x1a\nrest"
    assert filetypes.content_problem("jpeg", "image/jpeg", png) is None
    assert filetypes.content_problem("gif", "image/gif", png) is None
    assert filetypes.actual_mime_type("jpeg", png) == "image/png"
    assert filetypes.actual_mime_type("jpg", b"\xff\xd8\xffrest") == "image/jpeg"
    assert filetypes.actual_mime_type("pdf", b"%PDF") == "application/pdf"
    # A page is still refused
    assert filetypes.content_problem("jpeg", "text/html", b"<html>") is not None
    assert filetypes.content_problem("png", None, b"%PDF") is not None


def test_cached_file_reports_its_real_type(tmp_path: pathlib.Path) -> None:
    cache = files.AttachmentCache(tmp_path)
    ref = files.file_ref(URL.replace(".pdf", ".jpeg"), "Photo.jpeg")
    cache.store(ref, b"\x89PNG\r\n\x1a\nrest")
    assert ref.mime_type == "image/jpeg"
    assert cache.content_type(ref) == "image/png"


def test_bound_string_is_fast_on_long_runs_of_backslashes() -> None:
    """CodeQL: the old pattern could backtrack exponentially on '"' followed by many '\\a'."""
    started = time.monotonic()
    assert pages._bound_string('"' + "\\a" * 50_000) is None
    assert time.monotonic() - started < 1
    assert (
        pages._bound_string("'Ingen bedömning' || '-' | removeHTML")
        == "Ingen bedömning"
    )
    assert pages._bound_string("'it\\'s'") == "it's"


async def test_refusal_that_sets_a_client_cookie_is_tried_again() -> None:
    """files.vklass.se may set bbn_client_id on a refusal: the next request carries it."""
    replies = iter(
        [
            FakeResp(status=403, body=b""),
            FakeResp(
                status=200,
                body=PDF,
                headers={"Content-Type": "application/pdf"},
            ),
        ]
    )
    first = True

    def respond(method, url, **kw):
        nonlocal first
        resp = next(replies)
        if first:
            resp.cookies = {"bbn_client_id": types.SimpleNamespace(key="bbn_client_id")}
            first = False
        return resp

    session = FakeSession(respond)
    client, logins = _password_client(session)
    assert await client.download_file(URL, 1000) == PDF
    assert logins == []
    assert len(session.calls) == 2


async def test_cut_off_downloads_are_not_saved() -> None:
    """A PDF without its end marker, or fewer bytes than Content-Length, is not kept."""
    client = api.VklassClient(  # type: ignore[arg-type]
        _replies((200, b"%PDF-1.7\nhalf a file", "application/pdf")), cookie="c"
    )
    with pytest.raises(api.VklassIncompleteFileError):
        await client.download_file(URL, 100_000)

    resp = FakeResp(status=200, body=PDF, headers={"Content-Type": "application/pdf"})
    resp.content_length = len(PDF) + 100
    client = api.VklassClient(FakeSession(lambda m, u, **kw: resp), cookie="c")  # type: ignore[arg-type]
    with pytest.raises(api.VklassIncompleteFileError):
        await client.download_file(URL, 100_000)

    # A compressed answer counts other bytes: not compared
    resp = FakeResp(
        status=200,
        body=PDF,
        headers={"Content-Type": "application/pdf", "Content-Encoding": "gzip"},
    )
    resp.content_length = 10
    client = api.VklassClient(FakeSession(lambda m, u, **kw: resp), cookie="c")  # type: ignore[arg-type]
    assert await client.download_file(URL, 100_000) == PDF


def test_pdf_end_marker() -> None:
    assert filetypes.incomplete("pdf", b"%PDF-1.7 half")
    assert not filetypes.incomplete("pdf", b"%PDF-1.7 ... %%EOF\r\n")
    assert not filetypes.incomplete("png", b"\x89PNG")
