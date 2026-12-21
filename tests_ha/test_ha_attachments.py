"""Attachments in a real Home Assistant: media source, file view and cache."""

from __future__ import annotations

from datetime import date

from homeassistant.components import media_source
from homeassistant.core import HomeAssistant
from homeassistant.setup import async_setup_component
from pytest_homeassistant_custom_component.common import MockConfigEntry
from pytest_homeassistant_custom_component.typing import ClientSessionGenerator

from .conftest import FakeVklassClient

GUID = "ded21ca3-709f-42f7-9373-6c5dc15ad576"


def _article() -> dict:
    return {
        "id": 42,
        "title": "Test letter",
        "publish_date": date.today().isoformat(),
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

    media_id = f"media-source://vklass/{loaded_entry.entry_id}/{GUID}.pdf"
    # One folder per news article, named by the article
    browse = await media_source.async_browse_media(hass, "media-source://vklass")
    (folder,) = browse.children
    assert folder.title == "Test letter"
    files = await media_source.async_browse_media(hass, folder.media_content_id)
    assert [child.media_content_id for child in files.children] == [media_id]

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
            hass, f"media-source://vklass/{loaded_entry.entry_id}/{GUID}.pdf", None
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
        hass, f"media-source://vklass/{loaded_entry.entry_id}/{GUID}.pdf", None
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
        "vklass",
        "get_attachment_url",
        {
            "media_content_id": f"media-source://vklass/{loaded_entry.entry_id}/{GUID}.pdf",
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
