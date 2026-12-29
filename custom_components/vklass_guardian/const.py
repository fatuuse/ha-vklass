"""Constants for the Vklass integration."""

from datetime import time, timedelta
from typing import Final

DOMAIN: Final = "vklass_guardian"

LOGIN_PAGE: Final = "https://auth.vklass.se/credentials"
LOGIN_SIGNIN: Final = f"{LOGIN_PAGE}/signin"
BASE_URL: Final = "https://custodian.vklass.se"
HOME_URL: Final = f"{BASE_URL}/Home/Welcome"
NEWS_URL: Final = f"{BASE_URL}/Home/News/"
# Lists every child with student id and full name, also on holidays. Only ids and names are read from it.
ACCOUNT_SETTINGS_URL: Final = f"{BASE_URL}/Account/Settings/"
# Where Vklass sends a guardian to confirm their contact details (about every three months)
CONTACT_CONFIRM_URL: Final = f"{BASE_URL}/#/Account/Settings"
CALENDAR_URL: Final = f"{BASE_URL}/Events/FullCalendar"
CARE_URL: Final = f"{BASE_URL}/CareSchedule/Overview/"
SCOREBOARD_URL: Final = f"{BASE_URL}/Account/Scoreboard"
ABSENCE_URL: Final = f"{BASE_URL}/Absence/Notify/"
LEAVE_URL: Final = f"{BASE_URL}/Absence/Apply/"

# Full refresh. Vklass is called only this often, plus the presence refresh below.
# Full refresh at these local hours (and once at start-up)
FULL_REFRESH_HOURS: Final = (7, 17)
# A Repairs issue is shown when the care schedule has been unreadable this long
CARE_ISSUE_AFTER: Final = timedelta(days=2)
# Grades and courses are fetched at the first full refresh on this weekday (4 = Friday)
SCHOOL_DATA_WEEKDAY: Final = 4
# A child missing from this many full refreshes in a row has its device removed
STALE_DEVICE_REFRESHES: Final = 2
# A rejected sign-in this soon after a successful one with the same username counts as a temporary
# block, not as a wrong password (Vklass answers quick repeated sign-ins the same way)
LOGIN_BLOCK_WINDOW: Final = timedelta(minutes=15)
# Sign-in pacing for background sign-ins (not the setup and reauth forms, which the user starts):
# at least this long between two attempts with the same username
LOGIN_MIN_GAP: Final = timedelta(minutes=2)
# after a refused sign-in, wait this long, doubling for each refusal in a row, up to LOGIN_BACKOFF_MAX
LOGIN_BACKOFF_START: Final = timedelta(minutes=15)
LOGIN_BACKOFF_MAX: Final = timedelta(hours=3)
# Names of children seen before, by student id. Lets a welcome card without an id be matched by name
DATA_KNOWN_CHILDREN: Final = "known_children"
# Discovered school ids, kept in the config entry data so they are not looked up at every start
DATA_SCHOOL_IDS: Final = "discovered_school_ids"
# When the care schedule started failing, kept over restarts so the Repairs issue can still appear
DATA_CARE_FAILING_SINCE: Final = "care_failing_since"
# Presence (attendance and care times) during school start, on weekdays only
PRESENCE_INTERVAL: Final = timedelta(minutes=15)
PRESENCE_START: Final = time(7, 0)
PRESENCE_END: Final = time(8, 30)
# Check-in in the afternoon, the same refresh
PRESENCE_AFTERNOON_START: Final = time(15, 30)
PRESENCE_AFTERNOON_END: Final = time(17, 0)
# Recompute time-dependent values from stored data. No network calls.
RECOMPUTE_INTERVAL: Final = timedelta(hours=1)
# Days of calendar fetched per child in one request. Two weeks, so upcoming assignments are
# seen in time. Vklass answers about four weeks per request.
CALENDAR_DAYS: Final = 14
# Descriptions of assignments are cut to this length in attributes and events
ASSIGNMENT_TEXT_MAX: Final = 1000
ASSIGNMENT_EVENT_TEXT_MAX: Final = 300

# Attachments are downloaded on demand and kept on disk this long, or until the cache is full.
# Both can be changed in the options (OPTION_ATTACHMENT_DAYS, OPTION_ATTACHMENT_CACHE_MB).
ATTACHMENT_MAX_AGE: Final = timedelta(days=30)
ATTACHMENT_CACHE_MAX_BYTES: Final = 100 * 1024 * 1024
# Larger files are not downloaded
ATTACHMENT_MAX_BYTES: Final = 25 * 1024 * 1024
# Pages of new assignments read per full refresh, for their attachments and assessment type.
# Each assignment's page is read once and kept in memory.
ASSIGNMENT_DETAILS_PER_REFRESH: Final = 5
# Calendar ranges outside the fetched window, asked for by the calendar view, are kept this long
CALENDAR_RANGE_CACHE_TTL: Final = timedelta(minutes=10)
REQUEST_TIMEOUT: Final = 20
IDROTT_CODE: Final = "idh"
LESSON_EVENT_TYPE: Final = 1
# Days of news shown. Can be changed in the options (OPTION_NEWS_DAYS).
NEWS_DAYS: Final = 7

# Options with limits: (default, min, max)
OPTION_NEWS_DAYS: Final = "news_days"
NEWS_DAYS_RANGE: Final = (NEWS_DAYS, 1, 30)
OPTION_ATTACHMENT_DAYS: Final = "attachment_days"
ATTACHMENT_DAYS_RANGE: Final = (ATTACHMENT_MAX_AGE.days, 1, 365)
OPTION_ATTACHMENT_CACHE_MB: Final = "attachment_cache_mb"
ATTACHMENT_CACHE_MB_RANGE: Final = (ATTACHMENT_CACHE_MAX_BYTES // 1_048_576, 10, 2000)
# An article or assignment fetched online by a service is reused this long
ONLINE_LOOKUP_TTL: Final = timedelta(minutes=10)

# Options key: {"<student id>": <elementary school id>}
OPTION_SCHOOL_IDS: Final = "school_ids"
# The zone each child's school is in, for the device tracker: student id -> zone entity id
OPTION_SCHOOL_ZONES: Final = "school_zones"

# Calendar categories, derived from the CSS class Vklass puts on each event.
CATEGORY_BY_CLASS = {
    "vk-cl-event-lecture": "lecture",
    "vk-cl-event-assignment": "assignment",
    "vk-cl-event-event": "event",
    "vk-cl-event-plan": "plan",
    "vk-cl-event-vacantday": "vacantday",
}
CATEGORY_BY_EVENT_TYPE = {
    1: "lecture",
    2: "assignment",
    4: "event",
    8: "vacantday",
    16: "plan",
}
CALENDAR_CATEGORIES: Final = (
    "lecture",
    "event",
    "assignment",
    "plan",
    "vacantday",
    "absence",
    "leave",
    "other",
)
# Reported absences shown in the calendar. Vklass is Swedish only, and the title is its word.
ABSENCE_CATEGORY: Final = "absence"
ABSENCE_TITLE: Final = "Fr\u00e5nvaro"
# Leave applications (ledighetsans\u00f6kningar) in the calendar, titled with their status
LEAVE_CATEGORY: Final = "leave"
LEAVE_TITLE: Final = "Ledighet"

# Event type 4 (calendar event) is treated as a lesson, but never as idrott.
LESSON_CATEGORIES: Final = ("lecture", "event")
IDROTT_CATEGORY: Final = "lecture"
SESSION_SEPARATOR: Final = " | "

OPTION_CALENDAR_CATEGORIES: Final = "calendar_categories"

# Config entry data keys. Same strings as Home Assistant's CONF_USERNAME and CONF_PASSWORD.
DATA_USERNAME: Final = "username"
DATA_PASSWORD: Final = "password"
DATA_COOKIE: Final = "cookie"
# The session cookie of a password entry, kept so a restart does not sign in again
DATA_SESSION: Final = "session"
CONF_AUTH_METHOD: Final = "auth_method"

AUTH_PASSWORD: Final = "password"
AUTH_COOKIE: Final = "cookie"
# e-ID logins: they end with the same session cookie as AUTH_COOKIE, renewed with the e-ID
# Vklass' own page about outages and planned maintenance
STATUS_URL: Final = "https://support.vklass.se/driftinformation/"
AUTH_BANKID: Final = "bankid"
AUTH_FREJA: Final = "freja"
COOKIE_AUTH_METHODS: Final = (AUTH_COOKIE, AUTH_BANKID, AUTH_FREJA)
# The organisation chosen in the config flow (for the e-ID login page)
DATA_ORGANISATION_ID: Final = "organisation_id"
# How long an e-ID login may wait for the user, and how often its status is asked
EID_TIMEOUT: Final = timedelta(minutes=3)
# As the Vklass login page: status every 4 s, the first after 4 s; the QR code every second
EID_POLL_INTERVAL: Final = {AUTH_BANKID: 4.0, AUTH_FREJA: 4.0}
# Failed status calls in a row before giving up: 10 tries, 4 s apart
EID_MAX_ERRORS: Final = 10
EID_QR_INTERVAL: Final = 1.0

# The Vklass session cookie. It is set on the parent domain so every Vklass host receives it.
COOKIE_NAME: Final = "se.vklass.authentication"
COOKIE_DOMAIN: Final = ".vklass.se"

# Light refresh: unread messages, notifications and news every hour.
# It also keeps the session alive (a session has been seen to last over 8 hours idle).
KEEPALIVE_INTERVAL: Final = timedelta(hours=1)
# Minutes between light refreshes (messages, notifications, news), an option since 0.5.2
OPTION_LIGHT_REFRESH: Final = "light_refresh_minutes"
LIGHT_REFRESH_RANGE: Final = (int(KEEPALIVE_INTERVAL.total_seconds() // 60), 15, 240)
# The number entity that held it before
LEGACY_LIGHT_REFRESH_KEY: Final = "keepalive_interval"
# After a full refresh failed with a connection error, try again this often until one works
FAILED_REFRESH_RETRY: Final = timedelta(hours=1)
# Password logins skip the light refresh between these hours (local time). Cookie logins never skip.
KEEPALIVE_QUIET_START_HOUR: Final = 22
KEEPALIVE_QUIET_END_HOUR: Final = 6
# On Saturdays and Sundays the light refresh runs once, at the first tick from this hour.
# The full refreshes at 07 and 17 also fetch messages and news.
WEEKEND_LIGHT_REFRESH_HOUR: Final = 12

# Hide all-day events that span several days (for example a term or a plan) from the calendar.
OPTION_HIDE_MULTIDAY_ALLDAY: Final = "hide_multiday_all_day"

USER_AGENT = (
    "Mozilla/5.0 (Windows NT 10.0; Win64; x64) "
    "AppleWebKit/537.36 (KHTML, like Gecko) "
    "Chrome/124.0 Safari/537.36"
)

# Recalculate this long after a lesson starts (lets arrivals show up before the sensor updates)
LESSON_START_RECALC_DELAY: Final = timedelta(minutes=10)
