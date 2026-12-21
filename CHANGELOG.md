## 0.5.0

- The attachment cache is in `<config>/.cache/vklass/<entry>`, built without `Config.cache_path`, which older Home Assistant versions lack. HTTP is an after-dependency: the file view is registered when HTTP is set up.
- Leave applications (ledighetsansökningar) show in each child's calendar as all-day events, "Ledighet (<status>)", such as "Ledighet (Beviljad)". They are a calendar category of their own. One more request per full refresh (the leave application page), skipped for accounts without it. The reason written in the application and who decided are not read.
- New event type `leave_status_changed` (with `start`, `end`, `status`, `previous`) when a leave application is decided or changes status.
- Reported absences show in each child's calendar as "Frånvaro", from the absence page that is already fetched (no extra request). They are a calendar category of their own, "Absences", which can be turned off in the options. Saved category choices get it on update (config entry 1.2). The name of who reported it is not shown.
- The news sensor shows the last 7 days instead of 3. Its name changes to "News (last 7 days)"; the entity id of an existing sensor stays as it is.
- A news article's picture (Vklass keeps it apart from the files, in `imagePath`) is listed first among its attachments, named "<title> (bild)". It can then be opened in the media browser and given to AI Task, such as a picture of important dates.
- New event types `checked_in` and `checked_out` (with `time`) on each child's event entity, from the attendance text on the welcome page ("Incheckad (08:37)"). `attendance_changed` stays for every change. The attendance sensor gets `state` (checked_in, checked_out, not_present) and `time`. "Utcheckad" is assumed by analogy and not yet seen on a real page.
- The calendar is fetched from Monday this week (two weeks ahead, as before), in the same request. Week views in the calendar are then answered without a request. Cancelled lessons earlier in the week give no event.
- Attachments: Vklass answers some .jpeg and .gif links with PNG files. Any image is accepted for an image link, and the file is served and given to AI Task with its real type.
- Upcoming assignments get `kind` (such as Prov, Inlämningsuppgift, Övrigt) and `subject` from their own page, where the tags read "<kind>, <subject>". `subject` used to be the description's text: the calendar has no subject for assignments.
- The assessment type is read correctly: Vklass writes it as an expression (`'Ingen bedömning' || '-' | …`), not a plain string.
- `new_assignment` fires once the assignment's page has been read, so it carries `kind`, `subject` and the attachments. With many new assignments at once, some are announced a refresh later.
- The calendar view no longer asks Vklass every time it is opened. A range within the window fetched at the last full refresh is answered from that data. Other ranges are fetched once and kept for 10 minutes.
- Fix: right after the host started (less than 30 s), a client that had not signed in yet counted as just signed in. A refused page or file could then fail instead of signing in.
- Swedish: "Autentiseringsmetod" instead of "Autentisering metod" in the setup.
- Attachments: a download that is a web page instead of the file (a sign-in or error page, by its type or first bytes) is never saved. With a password the integration signs in once and tries again.
- Attachments: a full or read-only disk no longer gives an unknown error. The file is reported as not available, and the reason is in the debug log.
- The news sensor's attachments carry `media_content_id` and `media_content_type`, so cards and automations can open them.
- New action `vklass.get_attachment_url`: a signed link to an attachment for a chosen number of minutes, for notifications. It is made on request and never stored in a state or attribute.
- The media browser shows the attachments of the last 30 days, one folder per news article or assignment.
- Diagnostics show the attachment cache (counts and size only) and how many assignment pages have been read.
- Upcoming assignments get their attachments and assessment type from their own page. At most 5 new pages are read per full refresh, each one once. `new_assignment` events carry `assessment` and `attachments`.
- New: attachments of the news in the media browser (**Vklass**) and for AI Task. They are downloaded through the integration's Vklass session the first time they are opened, and kept in Home Assistant's cache folder (`.cache/vklass/<entry>`), named by Vklass' file id, for 30 days or until the cache passes 100 MB. A removed file is downloaded again when it is opened, as long as its link was seen in the last 30 days. Files over 25 MB are not downloaded. A refused file never asks for re-authentication. The cache is deleted when the integration is removed.
- `new_article` events carry `attachments` as media selector values (`media_content_id`, `media_content_type`, the file name in `metadata.title`), so they can be given to AI Task as they are.
- An HTTP view (`/api/vklass/file/...`) serves the files behind Home Assistant's sign-in.
- Debug log for attachments: where the link came from (news or index), cache or download and why, size and time, the cache's size after clean-up, unknown files and files over the limit. Files are named by the start of their Vklass id only, never by file name or link.
- Fix: a page that is optional for an account (such as the care schedule) kept that after a new sign-in.
- New sensor per child: **Upcoming assignments** (homework, tests), from today and two weeks ahead. The state is the number, the `assignments` attribute lists title, start, description and link. The attribute is kept out of the recorder.
- New event type `new_assignment` on each child's event entity, for assignments that were not there at the last update. Assignments that only come into the window as days pass do not fire it.
- The calendar is fetched two weeks ahead instead of one, in the same request, so assignments are seen in time. Calendar items get the id and link of their page on Vklass.
- Calendar events and assignments get their own text as a description (plain text, with paragraphs kept). The calendar entity shows it instead of the category. Lessons keep only their room code. The calendar response is now parsed in the executor.
- `lesson_cancelled` events also carry `end`, `location` and `code` (room).
- New: event entities. One for the account (`new_article`) and one per child (`attendance_changed`, `lesson_cancelled`, `absence_reported`, `care_time_changed`, `new_grade`, `course_judgement`). They compare each update with the one before, so they cost no extra requests, and the first update after start-up only records the state. The event data is kept short: no student ids, no long texts and no names of who reported an absence.
- Fix: news intros showed `\r\n` as text instead of line breaks. JSON embedded in a JavaScript string is now unescaped as JavaScript first and then read as JSON, so line breaks escaped once more by Vklass become real line breaks. The intro is also turned into text like the body.
- `latest_text` on the news sensor uses the newest article's intro when it has no body. Short articles have all their text in the intro.

## 0.4.9

- Fix: the data on the news page was never read. Vklass writes it as JSON inside a JavaScript string, so the JSON's quotes and backslashes are escaped once more (`\"`, `\\r\\n`), and the old decoding failed silently. The integration then fell back to the welcome page, where the text of an article is always empty and the intro is cut short. The news page data is now decoded like the care schedule, grades and courses, so all articles with their full text are read.
- News text keeps its paragraphs, line breaks and list items. It used to be one run-on line, with the HTML tags just removed. HTML is turned into text with BeautifulSoup.
- Courses data is decoded the same way, so escaped quotes or line breaks in a judgement no longer stop the courses from being read.
- The news page, care schedule and courses are parsed in the executor too, not in the event loop.

## 0.4.8

- The notifications sensor shows whether the data is current: attributes `data_current`, `updated_at` (last time data was fetched) and `failing_since` (since when no new data could be fetched). The hourly check also marks the data as old when Vklass cannot be reached.
- CI: monthly live check against vklass.se (`live.yml`, `scripts/live_check.py`, runs on the 1st of each month only): the sign-in form still has the token and the fields the integration posts, and protected pages still redirect to sign-in without a session. No sign-in and no secrets.
- CI: HACS validation runs in its own workflow (`hacs.yml`). Hassfest (own workflow, `hassfest.yml`) and the tests (`tests.yml`) also run once a month, so changes in new Home Assistant versions are caught. The other workflows run only on push and pull requests.
- Without network (or with Vklass down) at a full refresh, the data from the last refresh that worked is kept and the entities stay available. The full refresh is tried again every hour until it works, instead of waiting for the next fixed time (07:00 or 17:00). A warning is logged once, and an info line when Vklass is reachable again. An expired session is still reported as before.
- Fix: accounts where no child has care no longer fail setup with "The Vklass session cookie has expired". Vklass answers HTTP 403 on the care schedule for them. That answer now means "no care" and not an expired session: no re-authentication with a cookie, and no new sign-in with a password. The care entities stay empty, no Repairs issue is raised, and presence refreshes read only the welcome page. The care schedule is checked again at each full refresh. A redirect to the sign-in page still counts as an expired session.
- HTML is parsed with BeautifulSoup (`beautifulsoup4`, new requirement, stdlib `html.parser`) instead of regular expressions. Child cards, account settings, form tokens, the school selector, grade headers and merit values, absences and welcome-page news are found by class names, ids and attributes, so changes in whitespace, line breaks or attribute order no longer break them. JSON inside JavaScript strings is still read with regular expressions. New module `pages.py`.
- Parsing runs in Home Assistant's executor (`hass.async_add_executor_job`), not in the event loop.
- Typing: the API client returns typed data (`TypedDict`s in `models.py`): `RawChild`, `CalendarItem`, `NewsItem`, `CareChild`/`CareDay`/`Holiday`, `Grades`, `Courses`/`Course`, `AbsenceReport` and `Scoreboard`. `ChildData`, `VklassData`, the summaries and the config flow use them, so mypy checks keys and value types end to end. The data stays plain dicts at runtime, since it is also shown as entity attributes.
- The scoreboard keeps only the `messages` and `notifications` counters, and only when they are numbers.
- Internal: the `_Response` wrapper is gone. The API client works on aiohttp responses directly: the body is read while the connection is open and then taken from the response with `await resp.text()`. No change in behaviour.

## 0.4.7

- The release zip never includes `.ruff_cache`, `.mypy_cache`, `.pytest_cache` or `.pyc` files. `.mypy_cache` is in `.gitignore`.
- If the welcome page has a child card without an id and no known name, the student ids and full names are read from the account settings page (`/Account/Settings/`), which lists every child also on holidays. A card name matches a full name that starts with it ("Alex" -> "Alex Testsson"). Only ids and names are read from that page, and it is fetched only when needed.
- Sign-ins are paced: at least 2 minutes between attempts with the same username, and after a refused sign-in 15 minutes, then 30, 60 and at most 120 between attempts. Applies to background sign-ins only, not the setup and reauth forms.
- A sign-in refused with HTTP 200 within 15 minutes of a successful sign-in with the same username counts as a temporary block, so Home Assistant retries instead of asking for the password again. Vklass refuses quick repeated sign-ins this way, for example when a failed setup is retried after 5 seconds.
- Fixed: on holidays the welcome page cards have no link with the student id (confirmed with the real holiday page, now a test fixture), so no children were found and every refresh failed. A card without an id is now matched by name to a child seen before (the children's devices, and a list kept in the entry data). The debug log says what a skipped card lacked.
- `hacs.json`: `"country": "SE"`, since Vklass is only used in Sweden, and `"hide_default_branch": true`, so HACS only offers releases.
- The hourly check logs "Hourly check done: unread messages, notifications and N news articles updated" instead of Home Assistant's "Manually updated vklass data".

## 0.4.6

- Typing: `VklassConfigEntry` is defined in `coordinator.py`, and the coordinator's `config_entry` is never `None`. The absence button and the calendar handle a child without an id. Fixes the `mypy --strict` errors against Home Assistant.
- Attendance and care times are checked 07:00–08:30 and 15:30–17:00 on weekdays (was 07:00–09:30 and 15:00–17:00).
- Messages and news are checked once a day on weekends, at 12:00. The full refreshes at 07 and 17 also fetch them.
- Platforms set `PARALLEL_UPDATES`: 0 for entities that only read data, 1 for buttons, so only one press at a time talks to Vklass.
- The `set_care_day` action is registered in `async_setup`, so it exists even before an entry is loaded. Setup is UI only (`CONFIG_SCHEMA`).
- Icons are in `icons.json` instead of the code. Holiday confirmation shows a different icon when nothing is needed.
- The update button is a configuration entity.
- A child who appears on the account gets its entities without reloading. A missing child's entities show as unavailable. After two full refreshes without the child, its device and entities are removed. Such a device can also be deleted in the UI.
- The start of a care schedule failure is kept over restarts, so the Repairs issue still appears after 2 days.
- README: documents the `vklass.set_care_day` action and how to remove the integration, and the setup steps mention the cookie.
- CI: all workflows use `actions/checkout@v6`. Tests in a real Home Assistant cover the cookie, reauth and options flows, new and removed children, and measure coverage. A non-blocking job runs `mypy --strict` against Home Assistant.
- New workflow "Cleanup". When a release is deleted on GitHub, it deletes the tag and the workflow runs for that release. Started by hand, it deletes a chosen release and its tag, then the runs for it, failed/cancelled runs or all but the latest run per workflow.
- `quality_scale.yaml` updated: test-before-configure, test-before-setup, unique-config-entry, entity-event-setup, log-when-unavailable, docs-installation-parameters, docs-data-update and docs-examples are done. Remaining todos have a comment saying what is missing.
- `render_readme` removed from `hacs.json`. HACS 2 always shows the README.
- README: the section on keeping the session alive described the old 10-minute keepalive.
- Tests in a real Home Assistant confirm that `vklass.set_care_day` refuses non-admin users (CWE-862). Automations and scripts without a user may still call it.
- Error messages for failed requests show the path with ids masked (`/StudyOverview/Grades/<id>`), not the full URL with the student id (CWE-532).
- The debug log shows the integration version at start: "Vklass 0.4.5 starting".
- The sign-in redirect (to auth.vklass.se/process, which answers HTTP 403) is only followed if the next request is refused. Saves one request per sign-in if it is not needed. The debug log says which: "the sign-in redirect was not needed" or "was needed".
- Diagnostics no longer include the saved school ids, which are keyed by student id. Only their number is shown.
- The 10-minute keepalive is replaced by an hourly light refresh of unread messages, notifications and news. Sensors for these now update every hour instead of only at the full refresh. It also keeps the session alive (a session has been seen to last over 8 hours idle). About 32 requests a day instead of about 96 (password login), 48 instead of 144 (cookie).
- New number entity "Messages and news interval" (disabled by default) on the Vklass device: 15–240 minutes, kept over restarts. Disabling it goes back to 60 minutes.
- Removed `info.md`. HACS shows README.md (`render_readme`).

## 0.4.5

- Each child's data is a dataclass (`ChildData` in `models.py`) instead of a dict. Unknown fields raise an error instead of passing silently.
- A Repairs issue appears when the care schedule has been unreadable for 2 days, and disappears when it can be read again.
- The debug log no longer writes student ids when grades or courses are missing, or when a child's entities are removed.
- Tests in a real Home Assistant (`tests_ha/`, pytest-homeassistant-custom-component): config flow, setup, entities, unload, diagnostics, saved school ids and daily grades. They run in CI as a separate job.
- Fewer requests: grades and courses are fetched at the first refresh on Fridays (and after a restart) and reused until the next Friday.
- Fewer requests: discovered school ids are kept in the config entry, so they are not looked up at every start.
- Fewer requests: the attendance and care refresh is skipped on days when no child has care (on leave, closed or not scheduled). It still runs when the care schedule is unknown.
- Fixed: the care schedule could not be read when the page's embedded data used JavaScript escapes that JSON does not allow (for example `\x27` or `\&`). The same decoding is used for grades. If decoding still fails, the debug log names the escape at fault (never the content).
- The debug log no longer writes student ids for the care status of each child.
- The full refresh runs at 07:00 and 17:00 (local time) and at start-up, instead of every 8 hours.
- Code review against the project rules:
  - `__init__.py` is thin. Timers and the options listener moved to `VklassCoordinator.async_start`.
  - The `set_care_day` service no longer calls the API client itself. It goes through `VklassCoordinator.async_set_care_day`.
  - The news sensor's properties only return data. The count and attributes are built once per refresh (`news_summary`).
  - Constants use `Final`.
  - `UpdateFailed` and `ConfigEntryAuthFailed` messages are translatable (`update_failed`, `login_failed`).
  - The "session has expired" warning is logged once, not on every keepalive until the user logs in again.
  - Failing care, absence and scoreboard fetches warn once, then log at debug until they recover.
  - The coordinator's data is a dataclass (`VklassData`), the news summary is `NewsSummary`, and the absence result is the `AbsenceReportResult` StrEnum (`models.py`).
  - The news sensor uses an entity description like the other sensors. Its entity id and unique id are unchanged.
  - The calendar entity's `event` property only converts data. The coordinator computes the next event (`next_calendar_event`).
- Tests: the coordinator, its translated errors, the one-time warning, the Repairs issue and the options listener are tested without Home Assistant.

- Added `ORGANISATIONS.md`: the organisations in the drop-down list on the Vklass login page, with their ids. Linked from both READMEs.

## 0.4.4

- Tests: `pytest.ini` sets `asyncio_default_fixture_loop_scope = function`, which removes the pytest-asyncio deprecation warning.
- Added a Swedish README, `README.sv.md`, linked from `README.md`.
- README: removed "(alpha)" from the title and the alpha status note.
- Care time states now use a plain hyphen (`08:00-15:30`) instead of an en dash.
- The absence button is now named "Anmäl frånvaro Vklass" (Swedish) and "Report absence Vklass" (English). The child's name comes from the device, so it appears once.
- New workflow `tag.yml`: when `manifest.json` changes on `main`, it creates the tag `v<version>` if it does not exist and then calls `release.yml`, which builds `vklass.zip` and publishes the release.
- `release.yml` can now be called by `tag.yml` (`workflow_call`) as well as run on a published release. It creates the release with generated notes if none exists.
- Fix: the release workflow produced no zip. The job name used the `steps` context (not allowed there), and the version check used `\"` inside an f-string in a single-quoted `python3 -c`, which is a syntax error. The Python steps are now heredocs, the job name is fixed, and `actions/checkout` is `v6`.
- The zip leaves out `__pycache__`.
- `hacs.json`: `zip_release` and `filename` added, so HACS installs the release asset `vklass.zip`.

## 0.4.3

- Repairs: when the Vklass login has expired, Home Assistant now shows a Repairs issue ("Vklass login has expired") in addition to starting re-authentication. The issue is removed when the next refresh works.
- Translations: the `set_care_day` service name, description and fields now come from `strings.json` and the translation files (English and Swedish). The names and descriptions were removed from `services.yaml`, which now only holds the selectors.
- Typing: fewer `Any`. Time callbacks take `datetime`, sensor values use Home Assistant's `StateType`, and the options form is typed.
- Added `quality_scale.yaml`: a cautious first self-assessment against the Integration Quality Scale. Items not clearly in place are marked `todo`.

## 0.4.2

- Errors shown to the user (absence button, `set_care_day` service) are now translatable, in English and Swedish, through an `exceptions` section in `strings.json` and the translation files.
- Code: Python 3.13 is now the single supported version (Home Assistant requires it). CI runs on 3.13, `requires-python` is `>=3.13`, and `hacs.json` asks for Home Assistant 2024.12.0.
- Code: mypy passes. `summarize_absences` handles a missing student id, the absent-now sensor may be unknown, and the menu day list is typed.
- Lint: the whole repository is formatted with `ruff format`, and `ruff check` is clean.
- Removed the stray `config_flow.py` and `sensor.py` copies from the repository root.
- Tests: new offline tests for diagnostics (no names, ids or credentials), the `set_care_day` service (admin check, unknown student, connection error) and both buttons. Translation tests now also check the `exceptions` keys and that `strings.json` equals `en.json`.

## 0.4.1

- Fix: setup failed with `AttributeError: 'mappingproxy' object has no attribute 'update'`. aiohttp's session headers are read-only, so the User-Agent is now sent with each request.
- Lint: Ruff passes. Naive local datetimes are intentional and documented in `pyproject.toml`.
- Tests: the test suite now matches the aiohttp client (async tests, `_fakeaio.py`, read-only session headers like aiohttp), with a regression test for the setup crash. `pytest-asyncio` and `aiohttp` added to the test dependency group.

## 0.4.0

- Security: the set_care_day service now requires an administrator when called by a user (CWE-862). Automations and scripts are still allowed.
- Keepalive is paused between 22:00 and 06:00 for username/password logins, which sign in again on demand. Cookie logins keep alive around the clock.
- Care schedule: added fallback JSON decoding (handles extra escape sequences); debug logging now reports only byte length and error type, never raw content (CWE-532 fix).
- Debug log now shows HTTP method (GET/POST) alongside each request.
- The absence button is named "Anmäl frånvaro {child}" ("Report absence {child}" in English).
- Internal: the Vklass client now uses aiohttp instead of requests, so network calls run directly on the event loop instead of in the executor. Each account gets its own aiohttp session, so cookies stay isolated between accounts.
- Internal: the absence button and the calendar platform now go through the coordinator instead of calling the Vklass client directly. The `set_care_day` service moved out of `__init__.py` into `services.py`.

## 0.3.0

- Grade and course sensors are enabled by default only for a child that has grades or courses. Sensors that are
  already registered keep their setting.
- Attendance and care times are also refreshed every 15 minutes on weekdays from 15:00 to 17:00, to see check-in
  in the afternoon.

## 0.2.12

- The week shown in the care schedule is loaded from the week view when the overview page does not cover it, so holiday weeks show their times.
- School ids are read from the school selector on the student's study overview page. The selected school is
  used automatically. If several schools are listed, you choose under Configure.
- The grade and course sensors are always created. They show unknown until a school id is known.
- Gym was renamed to idrott (entities `idrott_today` and `idrott_tomorrow`). Existing gym entities keep their old ids.
- Next lesson shows the start time (hh:mm) in front of each lesson.

## 0.2.11

- Renamed gym to idrott everywhere the integration names it: the entities `idrott_today` and `idrott_tomorrow`
  (names "Idrott idag / imorgon" in Swedish, "Idrott today / tomorrow" in English), and the code and docs.
  Gympa and idr are still recognised in lesson titles, since that is what Vklass writes.
- Entity ids are created when an entity is first added. Existing gym entities keep their old ids. Rename them in
  Home Assistant if you want the new ids, or delete the old entities.

## 0.2.10

- A welcome page without children is an error (`VklassNoChildrenError`), not an empty list. Before, an empty list
  could make every child's entities be removed. The config flow shows "no children" for it.
- Gym lessons are also recognised by title (idrott, gympa, idr), not only by the code IDH.
- Event type 8 (day off) is a vacant day.
- A child without a calendar link is found by a student id on its card, for children without lessons.
- If the news data is missing on the news page, the articles are read from the welcome page.
- News attachments (PDF and similar) are listed per article, with absolute links, at most five per article.

## 0.2.9

- The news sensor has an attribute `latest_text` with the body of the newest article (capped at 4000 characters).
  The body is in the news feed already, so no extra request is made. The article list still has no body text.
- Example automation in `examples/automation_news_to_calendar.yaml`. It asks an AI Task to propose an event from a
  new article, and creates it in a local calendar only after you tap Create.

## 0.2.8

- The recalculation after a lesson starts runs 10 minutes after the start, not right at the start.
  The recalculation after a lesson ends still runs just after the end.

## 0.2.7

- The next lesson sensor changes right after each lesson starts or ends, instead of waiting for the hourly
  recalculation. The integration wakes up at the next lesson boundary. No calls to Vklass are made.

## 0.2.6

- Clock-dependent values are recalculated once an hour (was every 5 minutes). Still no calls to Vklass.

## 0.2.5

- Full refresh every 8 hours (was 30 minutes). Vklass is called much less often.
- During school start, on weekdays 07:00 to 09:30, attendance and care times refresh every 15 minutes. Only the
  welcome page and the care schedule are read then.
- Keepalive is unchanged, every 10 minutes, and keeps the session alive.
- Values that depend on the clock (today, the lunch switch at 15:00, the week shown from Saturday, the next lesson)
  are recalculated every 5 minutes from stored data, without calling Vklass.
- `homeassistant.update_entity` on any Vklass entity starts a full refresh.

## 0.2.4

- On Saturdays and Sundays the `week` attribute of `Omsorgstid` shows the coming week (Monday to Friday), so the
  family can prepare for it. The school week ends on Friday.

## 0.2.3

- Removed the sensor `Omsorgstid idag`. The `Omsorgstid` sensor shows today's care times.
- On Saturdays the `week` attribute of `Omsorgstid` shows the coming week (Monday to Friday) instead of the current one.

## 0.2.2

- Fixed: school id discovery asked the courses page without a school id. Vklass answers that with HTTP 403,
  which was treated as an expired session. The integration then signed in again, and that sign-in was rejected.
  Discovery now makes a single request and never signs in again. If Vklass refuses it, no school id is set and
  it can be entered under Configure.

## 0.2.1

- Fixed: after a successful sign-in with username and password, the redirect is now followed, as a browser does.
  Before, the site session could be incomplete, the next request was redirected to sign-in again, and a second
  sign-in was started right away. That second sign-in cleared the working session and was rejected, which made
  Home Assistant ask for re-authentication.
- A sign-in is not repeated within 30 seconds of a successful one. The failure is reported as a connection error
  and the debug log says why.

## 0.2.0

First release on the new version line. It contains all changes from the 0.1.0 alpha series:

- Login with username and password, or with the Vklass session cookie (works with BankID).
- Keepalive against the scoreboard every 10 minutes, saving of a rotated cookie.
- Children found automatically from the welcome page, keyed by student id.
- School ids found automatically, with a choice in setup and under Configure when several are found.
- One calendar per child, with category filter and option to hide multi-day all-day events.
- Sensors: Omsorgstid with a Monday-to-Friday week list, Lunch (today until 15:00, then the next menu day),
  attendance, next lesson with overlapping lessons, merit value, current grades, active courses,
  course attendance, upcoming absences, news, unread messages and notifications.
- Binary sensors: gym today and tomorrow, holiday confirmation needed, absent now.
- Button per child to report an absence for today (disabled by default).
- Entities that cannot have data for a child start disabled.
- Translated entity names and setup/options labels in Swedish and English.
- Diagnostics download without names, ids or credentials.
- Debug logging for logins, session checks and every page fetch, without credentials or ids.

# Changelog

## 0.1.0-alpha.18

- The Omsorgstid sensor has an attribute `week` with Monday to Friday of the current week, each day with
  its date, its times, and whether the child is on leave or the school is closed.
- Debug logs for every page fetch: the path (ids masked), HTTP status and size, plus what was found on the page
  (for example number of children, subjects, absences or calendar events).
- Debug logs for every login outcome: which method was used, why a sign-in failed (including HTTP 200,
  which often means a blocked request), and when a session check triggers a new login. Credentials and
  cookie values are never logged.
- A debug log line per child says whether the care schedule was found, to help diagnose Unknown care states.

## 0.1.0-alpha.17

Seven changes from a code review:

1. Credentials are stripped of surrounding whitespace before validation and storage.
   A pasted trailing newline or space no longer causes "Wrong username or password".
2. A realistic browser User-Agent is sent on every request, so WAF rules that block
   the default python-requests UA do not silently look like wrong credentials.
3. Unexpected parse errors (ValueError / IndexError / AttributeError / KeyError) in
   get_children, parse_care_schedule, parse_grades, parse_courses and parse_absences
   are caught and re-raised as VklassConnectionError with a clear message.
4. _fetch() measures its own wall time and logs it at debug level. A warning is emitted
   if a refresh takes longer than 60 seconds.
5. Per-child entities are removed when a child disappears from the account.
   async_track_child_removal() in entity.py is called by all four platforms.
6. The news sensor's extra_state_attributes caps articles at 10 and truncates intro
   text to 200 characters. A count key is added.
7. async_migrate_entry() stub added so future config schema changes have a home.

## 0.1.0-alpha.16

Found and fixed during a full code review, no new features:

- Fixed: the calendar's `async_get_events` sent Home Assistant's requested date range straight to
  Vklass. Home Assistant can pass this in UTC, which could land on the wrong day near local midnight.
  The range is now converted to local time first.
- Removed dead code in `get_children()` that looked for a grade link on the welcome page. Real welcome
  pages do not contain that link (confirmed against an actual page earlier), so it always matched
  nothing. School ids come entirely from the automatic discovery added in 0.1.0-alpha.7/0.1.0-alpha.8.
- Cosmetic: a formatting defect from an earlier patch glued two entity descriptions together on one
  line in `binary_sensor.py`. It was valid Python and did not change behaviour, but has been cleaned up.
- Removed an unused import in `sensor.py`.

## 0.1.0-alpha.15

- Fixed: the coordinator crashed on every update with `AttributeError: _discovered` (the attribute was set at
  the wrong place). Every update failed, so entities became unavailable.
- Fixed: the Configure dialog returned a 500 error when the integration had not loaded. It now opens, and
  saving keeps the stored school ids.
- Password login starts from an empty cookie jar, so an old session cannot make the login fail.
- Clearer labels: "Auth. method" / "Autentisering metod", calendar categories and multi-day hiding in both languages.

## 0.1.0-alpha.14

- The Lunch state shows today's lunch until 15:00, then the next day that has a menu. The attribute `date`
  tells which day is shown.

## 0.1.0-alpha.13

- The menu sensor is now `Lunch` (was `Menu days`). Its state is today's lunch, and its attribute `days`
  lists every day with its date, label and items.

## 0.1.0-alpha.12

- Grade entities (merit value and current grades) are always enabled from the start, like holiday,
  gym and course entities.

## 0.1.0-alpha.11

- Holiday confirmation, gym and course entities are always enabled from the start. Their data can appear
  later, so starting them disabled would make them switch from inactive to active over time.

## 0.1.0-alpha.10

- Entities that cannot have data for a child start disabled when they are first created. For example
  attendance for a child without care, grades for a child without a school id, gym for a child without
  gym lessons. Users can enable them. Entities that already exist keep their state.

## 0.1.0-alpha.9

- The config entry is titled "Vklass <username>" for username and password logins.

## 0.1.0-alpha.8

- The settings from Configure are also shown during setup: school ids, calendar categories and hiding
  multi-day all-day events. The school ids are found while setting up, so the choice can be made directly.

## 0.1.0-alpha.7

- New option, off by default: hide all-day events that span several days from the calendar.
  Lessons and gym are not affected.

## 0.1.0-alpha.6

- Entity names are translated. Swedish Home Assistant shows Swedish names, other languages show English.
  Entity ids are created from the name when the entity is first added, so they keep their language later.
- Brand images (icon and logo) added to `custom_components/vklass/brand/`.

## 0.1.0-alpha.5

- Keepalive: the scoreboard is requested every 10 minutes to keep the Vklass session alive.
- A rotated session cookie is saved to the config entry, so it survives restarts.
- An expired session during keepalive starts re-authentication.
- Saving a rotated cookie no longer reloads the integration; only option changes do.

## 0.1.0-alpha.4

- Log in with the Vklass session cookie (`se.vklass.authentication`) as an alternative to username and
  password. The cookie works with BankID and other login methods, because it is copied from a browser.
- The integration no longer logs in on every update. It logs in once and renews the session when it expires.
- Diagnostics also redact the session cookie.

## 0.1.0-alpha.3

- New button per child, `Report absence today`. It is disabled by default and must be enabled
  in the entity settings. It reports an absence from now until 23:59 and checks that Vklass
  shows the report afterwards. It does nothing if an absence already covers the current time.

## 0.1.0-alpha.2

- School ids are discovered automatically. If several are found, the options flow lets you choose.
- One calendar entity per child (`calendar`), with categories selectable in the options flow.
- Calendar events (type 4) count as lessons for the next-lesson sensor, but never as gym.
- Overlapping lessons are shown in the next-lesson sensor, joined with ` | `.
- Calendar requests take a time window, so Home Assistant can ask for any date range.
- Shared client access is locked, so the calendar and the coordinator can run at the same time.

## 0.1.0-alpha.1

First alpha release.

- Config flow with login validation, re-authentication and an options flow for elementary school ids.
- Coordinator polling every 30 minutes, children keyed by student id, entities named after the child.
- Sensors: care today/tomorrow, attendance, next lesson, lunch menu, merit value, current grades,
  active courses, course attendance, upcoming absences, news, unread messages, notifications.
- Binary sensors: gym today/tomorrow, holiday confirmation needed, absent now.
- Diagnostics download without names, ids or credentials.
- Read-only: absences can be read but not reported.
