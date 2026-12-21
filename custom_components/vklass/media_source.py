"""Media source for Vklass attachments: browsable in the media browser, usable in AI Task.

media-source://vklass/<entry_id>/<file key> resolves to the file on disk (AI Task needs a local
path) and to the file view's URL. The file is downloaded the first time it is opened.

Browsing shows the attachments of the last 30 days, one folder per news article or assignment:
media-source://vklass/<entry_id>/source/<news-42 or assignment-7>.
"""

from __future__ import annotations

import logging
from typing import Final

from homeassistant.components.media_player.const import MediaClass
from homeassistant.components.media_source import (
    BrowseMediaSource,
    MediaSource,
    MediaSourceItem,
    PlayMedia,
    Unresolvable,
)
from homeassistant.config_entries import ConfigEntryState
from homeassistant.core import HomeAssistant

from .api import VklassConnectionError, short_file_key
from .const import DOMAIN
from .coordinator import VklassConfigEntry
from .files import FileNotKnownError, FileRef, file_view_path

_LOGGER = logging.getLogger(__name__)

SOURCE_FOLDER: Final = "source"


async def async_get_media_source(hass: HomeAssistant) -> VklassMediaSource:
    return VklassMediaSource(hass)


def _media_class(ref: FileRef) -> MediaClass:
    return MediaClass.IMAGE if ref.mime_type.startswith("image/") else MediaClass.APP


def _folder(
    identifier: str | None, title: str, children: list[BrowseMediaSource] | None
) -> BrowseMediaSource:
    return BrowseMediaSource(
        domain=DOMAIN,
        identifier=identifier,
        media_class=MediaClass.DIRECTORY,
        media_content_type="",
        title=title,
        can_play=False,
        can_expand=True,
        children_media_class=MediaClass.DIRECTORY if children is None else None,
        children=children,
    )


class VklassMediaSource(MediaSource):
    """Attachments of the last 30 days, per Vklass account and news article or assignment."""

    name = "Vklass"

    def __init__(self, hass: HomeAssistant) -> None:
        super().__init__(DOMAIN)
        self.hass = hass

    def _entry(self, entry_id: str) -> VklassConfigEntry:
        entry = self.hass.config_entries.async_get_entry(entry_id)
        if (
            entry is None
            or entry.domain != DOMAIN
            or entry.state is not ConfigEntryState.LOADED
        ):
            raise Unresolvable(
                translation_domain=DOMAIN, translation_key="attachment_not_found"
            )
        return entry

    async def async_resolve_media(self, item: MediaSourceItem) -> PlayMedia:
        entry_id, _, key = item.identifier.partition("/")
        _LOGGER.debug("Media source: attachment %s requested", short_file_key(key))
        entry = self._entry(entry_id)
        try:
            _, path, mime = await entry.runtime_data.attachments.async_file(key)
        except FileNotKnownError as err:
            raise Unresolvable(
                translation_domain=DOMAIN, translation_key="attachment_not_found"
            ) from err
        except VklassConnectionError as err:
            raise Unresolvable(
                translation_domain=DOMAIN, translation_key="attachment_unavailable"
            ) from err
        return PlayMedia(file_view_path(entry_id, key), mime, path=path)

    async def async_browse_media(self, item: MediaSourceItem) -> BrowseMediaSource:
        if not item.identifier:
            entries = [
                entry
                for entry in self.hass.config_entries.async_entries(DOMAIN)
                if entry.state is ConfigEntryState.LOADED
            ]
            if len(entries) == 1:
                return await self._browse_entry(entries[0])
            return _folder(
                None,
                self.name,
                [_folder(entry.entry_id, entry.title, None) for entry in entries],
            )
        entry_id, _, rest = item.identifier.partition("/")
        entry = self._entry(entry_id)
        if rest.startswith(f"{SOURCE_FOLDER}/"):
            return await self._browse_source(
                entry, rest.removeprefix(f"{SOURCE_FOLDER}/")
            )
        return await self._browse_entry(entry)

    async def _browse_entry(self, entry: VklassConfigEntry) -> BrowseMediaSource:
        """One folder per news article or assignment, newest first."""
        refs = await entry.runtime_data.attachments.async_entries()
        _LOGGER.debug("Media source: browsing %d attachment(s)", len(refs))
        sources: dict[str, str] = {}
        for ref in refs:
            sources.setdefault(ref.source, ref.source_title or ref.name)
        return _folder(
            entry.entry_id,
            entry.title,
            [
                _folder(f"{entry.entry_id}/{SOURCE_FOLDER}/{source}", title, None)
                for source, title in sources.items()
            ],
        )

    async def _browse_source(
        self, entry: VklassConfigEntry, source: str
    ) -> BrowseMediaSource:
        refs = [
            ref
            for ref in await entry.runtime_data.attachments.async_entries()
            if ref.source == source
        ]
        title = refs[0].source_title if refs and refs[0].source_title else entry.title
        return _folder(
            f"{entry.entry_id}/{SOURCE_FOLDER}/{source}",
            title,
            [
                BrowseMediaSource(
                    domain=DOMAIN,
                    identifier=f"{entry.entry_id}/{ref.key}",
                    media_class=_media_class(ref),
                    media_content_type=ref.mime_type,
                    title=ref.name,
                    can_play=True,
                    can_expand=False,
                )
                for ref in sorted(refs, key=lambda r: r.name.casefold())
            ],
        )
