"""Attachments in a real Home Assistant: media source, file view and cache."""

from __future__ import annotations

from homeassistant.components import media_source
from homeassistant.core import HomeAssistant
from homeassistant.exceptions import HomeAssistantError
from homeassistant.setup import async_setup_component
from pytest_homeassistant_custom_component.common import MockConfigEntry
from pytest_homeassistant_custom_component.typing import ClientSessionGenerator

from .conftest import FakeVklassClient, today

GUID = "ded21ca3-709f-42f7-9373-6c5dc15ad576"


def _article() -> dict:
    return {
        "id": 42,
        "title": "Test letter",
        "publish_date": today().isoformat(),
        "author": None,
        "intro": "",
        "text": "",
        "tags": [],
        "files": [
            {
                "name": "Test letter.pdf",
                "url": f"https://files.vklass.se/{GUID.upper()}.pdf",
            }
        ],
        "children": [],
        "url": None,
    }


async def test_attachment_resolves_to_a_local_file_downloaded_once(
    hass: HomeAssistant,
    hass_client: ClientSessionGenerator,
    fake_client: FakeVklassClient,
    loaded_entry: MockConfigEntry,
) -> None:
    assert await async_setup_component(hass, "media_source", {})
    fake_client.news = [_article()]
    await loaded_entry.runtime_data.async_refresh()
    await hass.async_block_till_done()

    media_id = f"media-source://vklass_guardian/{loaded_entry.entry_id}/{GUID}.pdf"
    # One folder per month, the files named after their article
    browse = await media_source.async_browse_media(
        hass, "media-source://vklass_guardian"
    )
    (folder,) = browse.children
    assert folder.title == today().strftime("%Y-%m")
    files = await media_source.async_browse_media(hass, folder.media_content_id)
    assert [child.media_content_id for child in files.children] == [media_id]
    # The day of the article, then the file's name
    assert files.children[0].title == f"{today():%d}_Test letter.pdf"

    # The news sensor's attributes carry the media source id too
    state = next(
        s for s in hass.states.async_all("sensor") if "articles" in s.attributes
    )
    assert state.attributes["articles"][0]["files"][0]["media_content_id"] == media_id

    resolved = await media_source.async_resolve_media(hass, media_id, None)
    # AI Task needs a local file
    assert resolved.path is not None
    assert resolved.path.read_bytes() == b"%PDF-test\n%%EOF"
    assert resolved.mime_type == "application/pdf"

    # The view serves the cached file, without downloading it again
    client = await hass_client()
    response = await client.get(resolved.url)
    assert response.status == 200
    assert await response.read() == b"%PDF-test\n%%EOF"
    assert fake_client.calls.count("download") == 1


async def test_unknown_attachment_is_not_resolved(
    hass: HomeAssistant, fake_client: FakeVklassClient, loaded_entry: MockConfigEntry
) -> None:
    assert await async_setup_component(hass, "media_source", {})
    try:
        await media_source.async_resolve_media(
            hass,
            f"media-source://vklass_guardian/{loaded_entry.entry_id}/{GUID}.pdf",
            None,
        )
    except media_source.Unresolvable:
        pass
    else:
        raise AssertionError("expected Unresolvable")
    assert "download" not in fake_client.calls


async def test_removing_the_integration_deletes_its_cache(
    hass: HomeAssistant, fake_client: FakeVklassClient, loaded_entry: MockConfigEntry
) -> None:
    assert await async_setup_component(hass, "media_source", {})
    fake_client.news = [_article()]
    await loaded_entry.runtime_data.async_refresh()
    await hass.async_block_till_done()
    resolved = await media_source.async_resolve_media(
        hass, f"media-source://vklass_guardian/{loaded_entry.entry_id}/{GUID}.pdf", None
    )
    directory = resolved.path.parent
    assert directory.is_dir()

    assert await hass.config_entries.async_remove(loaded_entry.entry_id)
    await hass.async_block_till_done()
    assert not directory.exists()


async def test_attachment_url_service_gives_a_signed_link(
    hass: HomeAssistant,
    hass_client_no_auth: ClientSessionGenerator,
    fake_client: FakeVklassClient,
    loaded_entry: MockConfigEntry,
) -> None:
    # Signing needs HTTP. The file view is registered when HTTP loads after the integration.
    assert await async_setup_component(hass, "http", {})
    await hass.async_block_till_done()
    client = await hass_client_no_auth()
    fake_client.news = [_article()]
    await loaded_entry.runtime_data.async_refresh()
    await hass.async_block_till_done()
    result = await hass.services.async_call(
        "vklass_guardian",
        "get_attachment_url",
        {
            "media_content_id": f"media-source://vklass_guardian/{loaded_entry.entry_id}/{GUID}.pdf",
            "expires": 5,
        },
        blocking=True,
        return_response=True,
    )
    assert "authSig=" in result["path"]
    # Opens without signing in, and downloads the file then
    response = await client.get(result["path"])
    assert response.status == 200
    assert await response.read() == b"%PDF-test\n%%EOF"
    # Without the signature it is refused
    response = await client.get(result["path"].split("?")[0])
    assert response.status == 401


async def test_get_article_gives_the_full_text_from_the_data(
    hass: HomeAssistant, fake_client: FakeVklassClient, loaded_entry: MockConfigEntry
) -> None:
    article = _article()
    article["text"] = "The whole letter."
    fake_client.news = [article]
    await loaded_entry.runtime_data.async_refresh()
    await hass.async_block_till_done()
    result = await hass.services.async_call(
        "vklass_guardian",
        "get_article",
        {"id": 42},
        blocking=True,
        return_response=True,
    )
    assert result["text"] == "The whole letter."
    assert result["files"][0]["media_content_id"].endswith(f"{GUID}.pdf")
    # Ready for AI Task, never the Vklass link
    assert result["files"][0]["metadata"] == {"title": "Test letter.pdf"}
    assert "url" not in result["files"][0]
    assert "article" not in fake_client.calls


async def test_get_article_fetches_an_older_article_once(
    hass: HomeAssistant, fake_client: FakeVklassClient, loaded_entry: MockConfigEntry
) -> None:
    old = _article()
    old.update(id=7, title="Old letter", publish_date="2026-01-05", text="Old text.")
    fake_client.old_news = [old]
    for _ in range(2):
        result = await hass.services.async_call(
            "vklass_guardian",
            "get_article",
            {"id": 7},
            blocking=True,
            return_response=True,
        )
        assert result["text"] == "Old text."
    assert fake_client.calls.count("article") == 1
    # Its attachment can be opened, in its own month's folder
    await loaded_entry.runtime_data.attachments.async_ref(f"{GUID}.pdf")
    (ref,) = await loaded_entry.runtime_data.attachments.async_entries()
    assert ref.month == "2026-01"


async def test_get_article_unknown_id_is_a_translated_error(
    hass: HomeAssistant, fake_client: FakeVklassClient, loaded_entry: MockConfigEntry
) -> None:
    try:
        await hass.services.async_call(
            "vklass_guardian",
            "get_article",
            {"id": 99},
            blocking=True,
            return_response=True,
        )
    except HomeAssistantError as err:
        assert err.translation_key == "article_not_found"
    else:
        raise AssertionError("expected HomeAssistantError")


async def test_get_assignment_reads_its_page_when_not_in_the_calendar(
    hass: HomeAssistant, fake_client: FakeVklassClient, loaded_entry: MockConfigEntry
) -> None:
    result = await hass.services.async_call(
        "vklass_guardian",
        "get_assignment",
        {"id": 7},
        blocking=True,
        return_response=True,
    )
    assert result["kind"] == "Prov"
    assert result["subject"] == "Matematik"
    assert result["title"] is None
    try:
        await hass.services.async_call(
            "vklass_guardian",
            "get_assignment",
            {"id": 8},
            blocking=True,
            return_response=True,
        )
    except HomeAssistantError as err:
        assert err.translation_key == "assignment_not_found"
    else:
        raise AssertionError("expected HomeAssistantError")
