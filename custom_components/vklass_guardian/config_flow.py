"""Config flow and options flow for Vklass.

First the organisation (municipality or school organiser) from the Vklass login page, which
shows the login methods it offers. Then one of four ways to log in: username and password,
BankID, Freja eID, or the Vklass session cookie copied from a browser (works with every login
method, also the municipality's own). BankID and Freja eID end with the same session cookie:
they are renewed with the e-ID when the session expires.

The same settings form is shown during setup and under Configure: school ids (found
automatically, choose when several are found), calendar categories and hiding
multi-day all-day events.
"""

from __future__ import annotations

import asyncio
import logging
import time
from typing import Any

import aiohttp
import homeassistant.helpers.config_validation as cv
import voluptuous as vol
from homeassistant.config_entries import (
    SOURCE_REAUTH,
    ConfigEntry,
    ConfigFlow,
    ConfigFlowResult,
    OptionsFlow,
)
from homeassistant.core import callback
from homeassistant.helpers.selector import (
    BooleanSelector,
    EntitySelector,
    EntitySelectorConfig,
    NumberSelector,
    NumberSelectorConfig,
    NumberSelectorMode,
    SelectOptionDict,
    SelectSelector,
    SelectSelectorConfig,
    SelectSelectorMode,
    TextSelector,
    TextSelectorConfig,
    TextSelectorType,
)

from . import cookies, eid
from .api import (
    VklassAuthError,
    VklassClient,
    VklassConnectionError,
    VklassNoChildrenError,
)
from .const import (
    ATTACHMENT_CACHE_MB_RANGE,
    ATTACHMENT_DAYS_RANGE,
    AUTH_BANKID,
    AUTH_COOKIE,
    AUTH_FREJA,
    AUTH_PASSWORD,
    CALENDAR_CATEGORIES,
    CONF_AUTH_METHOD,
    DATA_COOKIE,
    DATA_ORGANISATION_ID,
    DATA_PASSWORD,
    DATA_USERNAME,
    DOMAIN,
    EID_MAX_ERRORS,
    EID_POLL_INTERVAL,
    EID_QR_INTERVAL,
    EID_TIMEOUT,
    LIGHT_REFRESH_RANGE,
    NEWS_DAYS_RANGE,
    OPTION_ATTACHMENT_CACHE_MB,
    OPTION_ATTACHMENT_DAYS,
    OPTION_CALENDAR_CATEGORIES,
    OPTION_HIDE_MULTIDAY_ALLDAY,
    OPTION_LIGHT_REFRESH,
    OPTION_NEWS_DAYS,
    OPTION_SCHOOL_IDS,
    OPTION_SCHOOL_ZONES,
)
from .eid_view import qr_image_path, register_qr, set_qr, unregister_qr
from .models import RawChild
from .settings import bounded_option

_LOGGER = logging.getLogger(__name__)

PASSWORD_SELECTOR = TextSelector(TextSelectorConfig(type=TextSelectorType.PASSWORD))

ALL_METHODS: tuple[str, ...] = (AUTH_PASSWORD, AUTH_BANKID, AUTH_FREJA, AUTH_COOKIE)
EID_METHODS: dict[str, eid.EidMethod] = {
    AUTH_BANKID: eid.EidMethod.BANKID,
    AUTH_FREJA: eid.EidMethod.FREJA,
}
# The organisation step's choice when the organisation is not in the list
OTHER_ORGANISATION = "other"
DATA_SSN = "ssn"
SSN_SCHEMA = vol.Schema({vol.Required(DATA_SSN): str})


def method_schema(methods: tuple[str, ...]) -> vol.Schema:
    """The login methods to choose from; the first is preselected."""
    return vol.Schema(
        {
            vol.Required(CONF_AUTH_METHOD, default=methods[0]): SelectSelector(
                SelectSelectorConfig(
                    options=list(methods),
                    mode=SelectSelectorMode.LIST,
                    translation_key="auth_method",
                )
            ),
        }
    )


def methods_for(offered: set[eid.LoginMethod] | None) -> tuple[str, ...]:
    """The integration's login methods for what an organisation offers. The cookie always works."""
    if offered is None:
        return ALL_METHODS
    usable = {
        eid.LoginMethod.PASSWORD: AUTH_PASSWORD,
        eid.LoginMethod.BANKID: AUTH_BANKID,
        eid.LoginMethod.FREJA: AUTH_FREJA,
    }
    chosen = {usable[m] for m in offered if m in usable} | {AUTH_COOKIE}
    return tuple(m for m in ALL_METHODS if m in chosen)


PASSWORD_SCHEMA = vol.Schema(
    {
        vol.Required(DATA_USERNAME): str,
        vol.Required(DATA_PASSWORD): PASSWORD_SELECTOR,
    }
)
COOKIE_SCHEMA = vol.Schema(
    {
        vol.Required(DATA_COOKIE): PASSWORD_SELECTOR,
    }
)
REAUTH_PASSWORD_SCHEMA = vol.Schema(
    {
        vol.Required(DATA_PASSWORD): PASSWORD_SELECTOR,
    }
)


async def _prepare_children(client: VklassClient) -> dict[str, RawChild]:
    """Children on the account, with school ids found, as the settings form needs them."""
    children = await client.get_children()
    for child in children.values():
        if child["id"] is None:
            child["school_candidates"] = []
            continue
        found = set(await client.discover_school_ids(child["id"]))
        if child["school_id"] is not None:
            found.add(child["school_id"])
        child["school_candidates"] = sorted(found)
        if child["school_id"] is None and found:
            child["school_id"] = min(found)
    return children


async def _children_for_password(username: str, password: str) -> dict[str, RawChild]:
    # A short-lived session, just for this one validation call.
    async with cookies.new_session() as session:
        client = VklassClient(session, username, password, paced=False)
        await client.login()
        return await _prepare_children(client)


async def _children_for_cookie(cookie: str) -> dict[str, RawChild]:
    """Raises if the cookie is not valid."""
    async with cookies.new_session() as session:
        return await _prepare_children(VklassClient(session, cookie=cookie))


async def _validate_password(username: str, password: str) -> None:
    async with cookies.new_session() as session:
        await VklassClient(session, username, password, paced=False).login()


def child_fields(
    children: dict[str, RawChild],
) -> list[tuple[str, RawChild]]:
    """One form field per child, labelled with the child's name. Duplicate names get a number."""
    counts: dict[str, int] = {}
    fields: list[tuple[str, RawChild]] = []
    for child in children.values():
        if child["id"] is None:
            continue
        name = child["name"]
        counts[name] = counts.get(name, 0) + 1
        field = name if counts[name] == 1 else f"{name} ({counts[name]})"
        fields.append((field, child))
    return fields


def zone_field(field: str, language: str) -> str:
    """The zone field next to a child's school id field. Labelled in the user's language, since a
    field named after a child cannot be translated."""
    return f"{field} – {'skolzon' if language.startswith('sv') else 'school zone'}"


def same_account(unique_id: str | None, children: dict[str, RawChild]) -> bool:
    """True when a renewed login is for the account of a cookie or e-ID entry.

    Their unique id is "cookie-<student ids>". Children can come and go, so one child in
    common is enough. Another unique id (a password entry) is not checked here.
    """
    if not unique_id or not unique_id.startswith("cookie-"):
        return True
    known = set(unique_id.removeprefix("cookie-").split("-"))
    found = {str(c["id"]) for c in children.values() if c["id"] is not None}
    return bool(known & found)


def _entry_title(data: dict[str, Any]) -> str:
    """Config entry title: "Vklass <username>". A cookie login has no username, so it is just "Vklass"."""
    username = data.get(DATA_USERNAME)
    return f"Vklass {username}" if username else "Vklass"


def settings_schema(
    children: dict[str, RawChild], current: dict[str, Any], language: str = ""
) -> vol.Schema:
    """The settings form, used during setup and under Configure."""
    current_ids: dict[str, int] = current.get(OPTION_SCHOOL_IDS, {})
    current_zones: dict[str, str] = current.get(OPTION_SCHOOL_ZONES, {})
    current_categories = current.get(
        OPTION_CALENDAR_CATEGORIES, list(CALENDAR_CATEGORIES)
    )
    current_hide = current.get(OPTION_HIDE_MULTIDAY_ALLDAY, False)

    schema: dict[vol.Marker, object] = {}
    for field, child in child_fields(children):
        candidates = [str(c) for c in child.get("school_candidates") or []]
        chosen = current_ids.get(str(child["id"])) or child.get("school_id")
        suggested = str(chosen) if len(candidates) > 1 and chosen else chosen
        if len(candidates) > 1:
            selector: object = SelectSelector(
                SelectSelectorConfig(
                    options=candidates, mode=SelectSelectorMode.DROPDOWN
                )
            )
        else:
            selector = cv.positive_int
        schema[vol.Optional(field, description={"suggested_value": suggested})] = (
            selector
        )
        # Where the device tracker puts the child while checked in
        schema[
            vol.Optional(
                zone_field(field, language),
                description={"suggested_value": current_zones.get(str(child["id"]))},
            )
        ] = EntitySelector(EntitySelectorConfig(domain="zone"))

    schema[vol.Optional(OPTION_CALENDAR_CATEGORIES, default=current_categories)] = (
        SelectSelector(
            SelectSelectorConfig(
                options=list(CALENDAR_CATEGORIES),
                multiple=True,
                mode=SelectSelectorMode.DROPDOWN,
                translation_key=OPTION_CALENDAR_CATEGORIES,
            )
        )
    )
    schema[vol.Optional(OPTION_HIDE_MULTIDAY_ALLDAY, default=current_hide)] = (
        BooleanSelector()
    )
    for key, limits, unit in NUMBER_OPTIONS:
        _, low, high = limits
        schema[vol.Optional(key, default=bounded_option(current, key, limits))] = (
            NumberSelector(
                NumberSelectorConfig(
                    min=low,
                    max=high,
                    step=1,
                    mode=NumberSelectorMode.BOX,
                    unit_of_measurement=unit,
                )
            )
        )
    return vol.Schema(schema)


# Number options: key, (default, min, max), unit
NUMBER_OPTIONS: tuple[tuple[str, tuple[int, int, int], str], ...] = (
    (OPTION_NEWS_DAYS, NEWS_DAYS_RANGE, "d"),
    (OPTION_ATTACHMENT_DAYS, ATTACHMENT_DAYS_RANGE, "d"),
    (OPTION_ATTACHMENT_CACHE_MB, ATTACHMENT_CACHE_MB_RANGE, "MB"),
    (OPTION_LIGHT_REFRESH, LIGHT_REFRESH_RANGE, "min"),
)


def settings_from_input(
    children: dict[str, RawChild], user_input: dict[str, Any], language: str = ""
) -> dict[str, Any]:
    """Turn submitted settings into config entry options."""
    school_ids: dict[str, int] = {}
    school_zones: dict[str, str] = {}
    for field, child in child_fields(children):
        value = user_input.get(field)
        if value not in (None, "", 0):
            school_ids[str(child["id"])] = int(value)
        zone = user_input.get(zone_field(field, language))
        if isinstance(zone, str) and zone.startswith("zone."):
            school_zones[str(child["id"])] = zone
    return {
        OPTION_SCHOOL_IDS: school_ids,
        OPTION_SCHOOL_ZONES: school_zones,
        OPTION_CALENDAR_CATEGORIES: user_input.get(
            OPTION_CALENDAR_CATEGORIES, list(CALENDAR_CATEGORIES)
        ),
        OPTION_HIDE_MULTIDAY_ALLDAY: bool(
            user_input.get(OPTION_HIDE_MULTIDAY_ALLDAY, False)
        ),
        # Kept within the limits, also if the form is bypassed
        **{
            key: bounded_option(user_input, key, limits)
            for key, limits, _ in NUMBER_OPTIONS
        },
    }


class VklassConfigFlow(ConfigFlow, domain=DOMAIN):  # type: ignore[call-arg, unused-ignore]
    VERSION = 1
    # 2: the calendar categories got "absence". 3: and "leave".
    MINOR_VERSION = 4

    def __init__(self) -> None:
        self._data: dict[str, Any] = {}
        self._children: dict[str, RawChild] = {}
        self._organisations: list[eid.Organisation] = []
        self._organisation_id: int | None = None
        self._methods: tuple[str, ...] = ALL_METHODS
        # The e-ID login in progress
        self._eid_method: str | None = None
        self._eid_session: aiohttp.ClientSession | None = None
        self._eid_login: eid.EidLogin | None = None
        self._eid_task: asyncio.Task[str] | None = None
        self._eid_error: str | None = None
        # Vklass' own text when it ended the login, shown once in the failed step
        self._eid_failure: str = ""
        self._eid_cookie: str | None = None
        self._qr_token: str | None = None

    async def async_step_user(
        self, user_input: dict[str, Any] | None = None
    ) -> ConfigFlowResult:
        """The organisation, from the Vklass login page. If it cannot be read, all methods."""
        if user_input is not None:
            choice = user_input.get(DATA_ORGANISATION_ID)
            if not choice or choice == OTHER_ORGANISATION:
                # Not listed: every method, the e-IDs start without an organisation
                self._methods = ALL_METHODS
            else:
                self._organisation_id = int(choice)
                try:
                    async with cookies.new_session() as session:
                        offered = await eid.fetch_login_methods(
                            session, self._organisation_id
                        )
                except (aiohttp.ClientError, TimeoutError, eid.EidError) as err:
                    _LOGGER.debug("Organisation login methods not read: %s", err)
                    offered = None
                self._methods = methods_for(offered)
            return await self.async_step_method()

        if not self._organisations:
            try:
                async with cookies.new_session() as session:
                    self._organisations = await eid.fetch_organisations(session)
            except (aiohttp.ClientError, TimeoutError, eid.EidError) as err:
                _LOGGER.debug("Organisation list not read: %s", err)
        if not self._organisations:
            return await self.async_step_method()

        options = [
            SelectOptionDict(value=str(o.id), label=o.name) for o in self._organisations
        ]
        return self.async_show_form(
            step_id="user",
            data_schema=vol.Schema(
                {
                    vol.Optional(DATA_ORGANISATION_ID): SelectSelector(
                        SelectSelectorConfig(
                            options=[
                                *options,
                                SelectOptionDict(value=OTHER_ORGANISATION, label="–"),
                            ],
                            mode=SelectSelectorMode.DROPDOWN,
                        )
                    )
                }
            ),
        )

    async def async_step_method(
        self, user_input: dict[str, Any] | None = None
    ) -> ConfigFlowResult:
        """The login methods the organisation offers, and the cookie."""
        if user_input is not None:
            method = user_input[CONF_AUTH_METHOD]
            if method == AUTH_COOKIE:
                return await self.async_step_cookie()
            if method in EID_METHODS:
                self._eid_method = method
                return await self.async_step_eid()
            return await self.async_step_password()
        return self.async_show_form(
            step_id="method", data_schema=method_schema(self._methods)
        )

    async def async_step_password(
        self, user_input: dict[str, Any] | None = None
    ) -> ConfigFlowResult:
        errors: dict[str, str] = {}

        if user_input is not None:
            username = user_input[DATA_USERNAME].strip()
            password = user_input[DATA_PASSWORD].strip()

            await self.async_set_unique_id(username.lower())
            self._abort_if_unique_id_configured()

            try:
                children = await _children_for_password(username, password)
            except VklassAuthError:
                errors["base"] = "invalid_auth"
            except VklassNoChildrenError:
                errors["base"] = "no_children"
            except VklassConnectionError:
                errors["base"] = "cannot_connect"
            else:
                self._data = {
                    CONF_AUTH_METHOD: AUTH_PASSWORD,
                    DATA_USERNAME: username,
                    DATA_PASSWORD: password,
                }
                self._children = children
                return await self.async_step_settings()

        return self.async_show_form(
            step_id="password", data_schema=PASSWORD_SCHEMA, errors=errors
        )

    async def async_step_cookie(
        self, user_input: dict[str, Any] | None = None
    ) -> ConfigFlowResult:
        errors: dict[str, str] = {}

        if user_input is not None:
            cookie = user_input[DATA_COOKIE].strip()
            try:
                children = await _children_for_cookie(cookie)
            except VklassAuthError:
                errors["base"] = "invalid_cookie"
            except VklassNoChildrenError:
                errors["base"] = "no_children"
            except VklassConnectionError:
                errors["base"] = "cannot_connect"
            else:
                # The student ids identify the account, so the same account cannot be added twice.
                ids = sorted(
                    str(c["id"]) for c in children.values() if c["id"] is not None
                )
                if not ids:
                    errors["base"] = "no_children"
                else:
                    await self.async_set_unique_id("cookie-" + "-".join(ids))
                    self._abort_if_unique_id_configured()
                    self._data = {CONF_AUTH_METHOD: AUTH_COOKIE, DATA_COOKIE: cookie}
                    self._children = children
                    return await self.async_step_settings()

        return self.async_show_form(
            step_id="cookie", data_schema=COOKIE_SCHEMA, errors=errors
        )

    async def async_step_eid(
        self, user_input: dict[str, Any] | None = None
    ) -> ConfigFlowResult:
        """The personal identity number. It is only sent to Vklass, never stored."""
        errors: dict[str, str] = {}
        if user_input is not None:
            ssn = eid.normalize_ssn(user_input[DATA_SSN])
            if ssn is None:
                errors[DATA_SSN] = "invalid_ssn"
            else:
                try:
                    await self._async_start_eid(ssn)
                except (aiohttp.ClientError, TimeoutError, eid.EidError) as err:
                    _LOGGER.debug("e-ID login did not start: %s", err)
                    await self._async_end_eid()
                    errors["base"] = "eid_failed"
                else:
                    return await self.async_step_eid_wait()
        return self.async_show_form(
            step_id="eid",
            data_schema=SSN_SCHEMA,
            errors=errors,
            description_placeholders={"method": self._eid_label()},
        )

    def _eid_label(self) -> str:
        return "Freja eID" if self._eid_method == AUTH_FREJA else "BankID"

    async def _async_start_eid(self, ssn: str) -> None:
        await self._async_end_eid()
        assert self._eid_method is not None
        self._eid_session = eid.new_session()
        self._eid_login = eid.EidLogin(
            self._eid_session, EID_METHODS[self._eid_method], self._organisation_id
        )
        await self._eid_login.start(ssn)
        if self._eid_method == AUTH_BANKID:
            self._qr_token = register_qr(self.hass)

    async def _async_wait_for_eid(self) -> str:
        """Ask for the status until done; for BankID also fetch the QR code every second."""
        login = self._eid_login
        assert login is not None and self._eid_method is not None
        interval = EID_POLL_INTERVAL[self._eid_method]
        deadline = time.monotonic() + EID_TIMEOUT.total_seconds()
        # The first status call too early answers HTTP 403: wait as the login page does
        next_status = time.monotonic() + interval
        errors = 0
        while time.monotonic() < deadline:
            await asyncio.sleep(EID_QR_INTERVAL)
            if self._qr_token is not None:
                try:
                    set_qr(self.hass, self._qr_token, await login.qr_code())
                except (aiohttp.ClientError, TimeoutError, eid.EidError) as err:
                    _LOGGER.debug("BankID QR code not read: %s", err)
            if time.monotonic() >= next_status:
                next_status = time.monotonic() + interval
                try:
                    status = await login.poll()
                except (aiohttp.ClientError, TimeoutError, eid.EidHttpError) as err:
                    # A slow answer is retried too: TimeoutError out of the loop means "too late"
                    errors += 1
                    if errors >= EID_MAX_ERRORS:
                        raise
                    _LOGGER.debug("e-ID status not read (%d): %s", errors, err)
                    continue
                errors = 0
                if status.done:
                    cookie = login.session_cookie()
                    if cookie is None:
                        raise eid.EidError("No session cookie after the e-ID login")
                    return cookie
        raise TimeoutError

    def _autostart_url(self) -> str:
        """The link that opens the BankID app on this device; empty when Vklass gave none."""
        pending = self._eid_login.pending if self._eid_login is not None else None
        if pending is None or pending.autostart_url is None:
            return ""
        return pending.autostart_url

    async def _async_end_eid(self) -> None:
        if self._eid_task is not None and not self._eid_task.done():
            self._eid_task.cancel()
        self._eid_task = None
        unregister_qr(self.hass, self._qr_token)
        self._qr_token = None
        if self._eid_session is not None:
            await self._eid_session.close()
        self._eid_session = None
        self._eid_login = None

    async def async_step_eid_wait(
        self, user_input: dict[str, Any] | None = None
    ) -> ConfigFlowResult:
        """Wait for the user to confirm in the app."""
        if self._eid_task is None:
            # Not eager: the progress is always shown before the login can finish
            self._eid_task = self.hass.async_create_task(
                self._async_wait_for_eid(), eager_start=False
            )
        if not self._eid_task.done():
            return self.async_show_progress(
                step_id="eid_wait",
                progress_action=self._eid_method or AUTH_BANKID,
                progress_task=self._eid_task,
                description_placeholders={
                    "qr_url": qr_image_path(self._qr_token) if self._qr_token else "",
                    "autostart_url": self._autostart_url(),
                },
            )
        try:
            self._eid_cookie = self._eid_task.result()
            next_step = "eid_finish"
        except TimeoutError:
            self._eid_error = "eid_timeout"
            next_step = "eid_failed"
        except (aiohttp.ClientError, eid.EidError) as err:
            _LOGGER.debug("e-ID login failed: %s", err)
            self._eid_error = "eid_failed"
            # Vklass' own words ("BankID-appen verkar inte finnas...") help the user most
            if isinstance(err, eid.EidRefusedError):
                self._eid_failure = str(err)
            next_step = "eid_failed"
        finally:
            self._eid_task = None
            await self._async_end_eid()
        return self.async_show_progress_done(next_step_id=next_step)

    async def async_step_eid_failed(
        self, user_input: dict[str, Any] | None = None
    ) -> ConfigFlowResult:
        """The e-ID login failed or timed out: try again."""
        if user_input is not None:
            return await self.async_step_eid()
        message, self._eid_failure = self._eid_failure, ""
        return self.async_show_form(
            step_id="eid_failed",
            data_schema=vol.Schema({}),
            errors={"base": self._eid_error or "eid_failed"},
            description_placeholders={"method": self._eid_label(), "message": message},
        )

    async def async_step_eid_finish(
        self, user_input: dict[str, Any] | None = None
    ) -> ConfigFlowResult:
        """Logged in: the children, then the settings (or the renewed cookie on re-auth)."""
        cookie = self._eid_cookie
        assert cookie is not None and self._eid_method is not None
        try:
            children = await _children_for_cookie(cookie)
        except VklassNoChildrenError:
            return self.async_abort(reason="no_children")
        except (VklassAuthError, VklassConnectionError):
            self._eid_error = "cannot_connect"
            return await self.async_step_eid_failed()
        if self.source == SOURCE_REAUTH:
            entry = self._get_reauth_entry()
            if not same_account(entry.unique_id, children):
                return self.async_abort(reason="wrong_account")
            return self.async_update_reload_and_abort(
                entry, data_updates={DATA_COOKIE: cookie}
            )
        ids = sorted(str(c["id"]) for c in children.values() if c["id"] is not None)
        if not ids:
            return self.async_abort(reason="no_children")
        await self.async_set_unique_id("cookie-" + "-".join(ids))
        self._abort_if_unique_id_configured()
        self._data = {CONF_AUTH_METHOD: self._eid_method, DATA_COOKIE: cookie}
        if self._organisation_id is not None:
            self._data[DATA_ORGANISATION_ID] = self._organisation_id
        self._children = children
        return await self.async_step_settings()

    def async_remove(self) -> None:
        """The flow was closed: stop a waiting e-ID login."""
        if self._eid_task is not None and not self._eid_task.done():
            self._eid_task.cancel()
        unregister_qr(self.hass, self._qr_token)
        if self._eid_session is not None:
            self.hass.async_create_task(self._eid_session.close())

    async def async_step_settings(
        self, user_input: dict[str, Any] | None = None
    ) -> ConfigFlowResult:
        if user_input is not None:
            return self.async_create_entry(
                title=_entry_title(self._data),
                data=self._data,
                options=settings_from_input(
                    self._children, user_input, self.hass.config.language
                ),
            )
        return self.async_show_form(
            step_id="settings",
            data_schema=settings_schema(self._children, {}, self.hass.config.language),
        )

    async def async_step_reauth(self, entry_data: dict[str, Any]) -> ConfigFlowResult:
        return await self.async_step_reauth_confirm()

    async def async_step_reauth_confirm(
        self, user_input: dict[str, Any] | None = None
    ) -> ConfigFlowResult:
        errors: dict[str, str] = {}
        entry = self._get_reauth_entry()
        method = entry.data.get(CONF_AUTH_METHOD)
        if method in EID_METHODS:
            # Renewed with the same e-ID
            self._eid_method = method
            self._organisation_id = entry.data.get(DATA_ORGANISATION_ID)
            return await self.async_step_eid()
        is_cookie = method == AUTH_COOKIE

        if user_input is not None:
            try:
                if is_cookie:
                    cookie = user_input[DATA_COOKIE].strip()
                    children = await _children_for_cookie(cookie)
                    if not same_account(entry.unique_id, children):
                        return self.async_abort(reason="wrong_account")
                    updates: dict[str, Any] = {DATA_COOKIE: cookie}
                else:
                    password = user_input[DATA_PASSWORD].strip()
                    await _validate_password(entry.data[DATA_USERNAME], password)
                    updates = {DATA_PASSWORD: password}
            except VklassAuthError:
                errors["base"] = "invalid_cookie" if is_cookie else "invalid_auth"
            except VklassConnectionError:
                errors["base"] = "cannot_connect"
            else:
                return self.async_update_reload_and_abort(entry, data_updates=updates)

        return self.async_show_form(
            step_id="reauth_confirm",
            data_schema=COOKIE_SCHEMA if is_cookie else REAUTH_PASSWORD_SCHEMA,
            errors=errors,
            description_placeholders={"username": entry.data.get(DATA_USERNAME, "")},
        )

    @staticmethod
    @callback
    def async_get_options_flow(config_entry: ConfigEntry) -> OptionsFlow:
        return VklassOptionsFlow()


class VklassOptionsFlow(OptionsFlow):
    """The same settings as during setup, changed later under Configure."""

    def _children(self) -> dict[str, RawChild]:
        """Children of the loaded integration. Empty if setup failed, so the flow still opens."""
        runtime = getattr(self.config_entry, "runtime_data", None)
        if runtime is None or not runtime.data:
            return {}
        # The flow works on the same plain dicts as during setup
        return {
            key: {
                "id": child.id,
                "name": child.name,
                "school_id": child.school_id,
                "caretime": child.caretime,
                "check": child.check,
                "food": child.food,
                "school_candidates": list(child.school_candidates),
            }
            for key, child in runtime.data.children.items()
            # Children always have an id here. The check keeps the type exact.
            if child.id is not None
        }

    async def async_step_init(
        self, user_input: dict[str, Any] | None = None
    ) -> ConfigFlowResult:
        children = self._children()
        if user_input is not None:
            options = settings_from_input(
                children, user_input, self.hass.config.language
            )
            if not children:
                # No child fields were shown, so keep the school ids and zones already stored.
                for key in (OPTION_SCHOOL_IDS, OPTION_SCHOOL_ZONES):
                    options[key] = dict(self.config_entry.options.get(key, {}))
            return self.async_create_entry(title="", data=options)
        return self.async_show_form(
            step_id="init",
            data_schema=settings_schema(
                children, dict(self.config_entry.options), self.hass.config.language
            ),
        )
