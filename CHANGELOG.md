# Changelog

## 1.1.0

- **Organisation list in the setup:** choose your municipality or school organiser, as on the Vklass login page. Only the login methods it offers are shown next (an organisation with only its own login gets the session cookie). If the list cannot be read, all methods are shown.
- **Log in with BankID or Freja eID**, besides username and password and the session cookie. Freja eID sends a notice to the app. BankID shows the QR code in the dialog, a new frame each second. The personal identity number is only sent to Vklass and never stored. The login ends with the same session cookie as a pasted one; when it expires, Home Assistant asks you to log in again with the same e-ID.
- The e-ID login works as the Vklass login page: the first status call after 4 s, up to 10 retries, every cookie kept and sent back unquoted.
- The README is in Swedish by default (`README.md`), English in `README.en.md`.

## 1.0.0

- A child without grades or courses no longer stops the integration with a cookie login. The grades page answers HTTP 403 for such a child, also with a valid cookie, and that was taken for an expired session, so a new cookie was asked for again and again. The same goes for the calendar (per child), school id discovery, reporting an absence and changing care time: HTTP 403 there means "not available", like on the care schedule (#19). If one child's calendar fails in another way, the refresh goes on and that child keeps its last calendar. Only the pages every account has (welcome page, account settings, news, unread counters) still take HTTP 403 as an expired session.

## 0.5.3

- Times follow Home Assistant's time zone, not the operating system's. Vklass gives wall-clock times without a zone; they were read in the system's zone, which in a container is often UTC, so calendar times could be off by one or two hours. Timers over a daylight saving change count real time. Tests cover Home Assistant in Europe/Stockholm on a UTC system, winter and summer time, and events that pass midnight.
- Requires Home Assistant 2025.2 or later, the first version on Python 3.13, which the integration is built and tested for.
- The upgrade to 0.5.2 could fail with "Error migrating entry" (the old interval was read from an internal of Home Assistant's restore cache). It now uses the public method, and a missing value only means the default interval.

## 0.5.2

- The media browser names each file by the day of its article or assignment, and the child's first name when it concerns one child only: `18_Alex_Julbrev.pdf`, otherwise `18_Julbrev.pdf`. Newest day first.
- Upcoming assignments, current grades, active courses and merit value have `state_class: measurement`, like messages, notifications, news and upcoming absences already had: graphs, long-term statistics and Trend cards.
- The messages and news interval is a setting under Configure (15–240 minutes) instead of the disabled number entity. A value set in the entity moves to the setting, and the entity is removed.
- Supply chain: OpenSSF Scorecard checks the repository and its workflows (results under Security > Code scanning, badge in README). All workflows give the token only the permissions each job needs, keep no credentials in the checkout, and pin `actions/checkout` to a commit. Dependabot keeps the actions up to date.
- The release notes on GitHub are the version's section of this changelog.
- The release zip also carries `hacs.json` at its top level, which Home Assistant's Marketplace reads from the release asset.

## 0.5.1

**Attachments**
- Downloads work: files.vklass.se answers HTTP 403 when the other Vklass cookies come along, so files are fetched with a Referer from Vklass and only the session cookie, through a session without its own cookie jar. `scripts/file_check.py` tests a download step by step without Home Assistant.
- Downloads that are cut off (fewer bytes than announced, a PDF without its end marker) are never saved. A refused file never asks for re-authentication.
- The media browser has one folder per month (`2026-12`), newest first.
- A download in progress is no longer removed by the clean-up after a refresh.

**Actions**
- New actions `vklass.get_article` and `vklass.get_assignment`: the full text, description and attachments (ready for AI Task) by id, only returned, never stored. An older article is fetched from the news page, an assignment outside the calendar from its own page, each at most once per 10 minutes.
- `new_assignment` carries the assignment's `id`.

**Settings** (under Configure)
- Days of news (7, 1–30), days attachments are kept (30, 1–365) and the attachment cache size (100 MB, 10–2000 MB). The news sensor is now named **News**.

**Other**
- The **Update** button is under Controls instead of Configuration.
- **Care time** switches to the new day at midnight, from the schedule already fetched, instead of showing yesterday's time until 07:00. Care tomorrow and the week also move at midnight.
- **Next lesson** has the lesson's `code` (room or course code) as an attribute.
- Debug lines that repeated on every refresh (care schedule keys, welcome cards matched by name) are written once, and again only if they change.

## 0.5.0

**Events**
- Event entities: one for the account (`new_article`) and one per child (`attendance_changed`, `checked_in`, `checked_out`, `lesson_cancelled`, `new_assignment`, `absence_reported`, `leave_status_changed`, `care_time_changed`, `new_grade`, `course_judgement`).
- They compare each update with the one before: no extra requests, and nothing fires after a restart.
- The event data is kept short: no student ids, no long texts and no names of who reported or decided.

**Assignments**
- New sensor per child, **Upcoming assignments**, two weeks ahead, with kind (Prov, Inlämningsuppgift, Övrigt), subject, assessment type, description, link and attachments.
- Each assignment's own page is read once, at most 5 new pages per full refresh.

**Calendar**
- The calendar is fetched from Monday this week to two weeks ahead, in the same request as before.
- Events and assignments have their text as description.
- Reported absences and leave applications show as their own categories. Saved category choices get them on update (config entry 1.3).
- The calendar view is answered from the fetched data, or from a 10-minute cache, instead of asking Vklass each time.

**Attachments**
- Attachments of news and assignments, and the pictures of news articles, are in the media browser and can be given to AI Task.
- They are downloaded through the integration's session when opened and kept in `<config>/.cache/vklass/` for 30 days or up to 100 MB. A removed file is downloaded again when needed.
- Downloads that are web pages instead of files are never saved.
- New action `vklass.get_attachment_url`: a signed, time-limited link for notifications, never stored in a state or attribute.

**News and attendance**
- The news sensor shows the last 7 days.
- Intros and texts keep their line breaks. `latest_text` uses the intro when an article has no body.
- The attendance sensor gets `state` and `time` from texts such as "Incheckad (08:37)".

**Fixes**
- An optional page kept being optional after a new sign-in.
- Right after the host started, a client that had not signed in yet no longer counts as just signed in.
- No `Config.cache_path`, which older Home Assistant versions lack. HTTP is an after-dependency.
- The assignment page's binding pattern runs in linear time (CodeQL).
- Swedish: "Autentiseringsmetod".

## 0.4.x

- **Requests:**
  - Full refresh at 07:00 and 17:00.
  - Attendance every 15 minutes on weekdays 07:00–08:30 and 15:30–17:00.
  - An hourly light check of messages, notifications and news instead of a 10-minute keepalive; once a day on weekends.
  - Grades and courses on Fridays, and school ids kept.
- **Robustness:**
  - HTML is parsed with BeautifulSoup by class names, in the executor.
  - JSON inside JavaScript strings is decoded properly (news, care, grades, courses).
  - Children are found by name on holidays and from the account settings page.
  - Accounts without care work: HTTP 403 means "no care", not an expired session.
- **Sign-in:**
  - Paced, with backoff after a refusal.
  - A refusal right after a good sign-in counts as a temporary block, not a wrong password.
  - The sign-in redirect is followed only when needed.
- **Offline:** without network the last data is kept, a full refresh is retried every hour, and the notifications sensor shows whether the data is current.
- **Devices:** a new child gets entities without reload, and a child that is gone is removed after two full refreshes.
- **Repairs:** issues for an expired login and for a care schedule unreadable for 2 days.
- **Quality:**
  - Typed data (`TypedDict`, dataclasses).
  - `mypy --strict`.
  - Translated errors and action texts.
  - `icons.json` and `PARALLEL_UPDATES`.
  - `set_care_day` limited to administrators (CWE-862).
  - No ids or page contents in logs (CWE-532).
- **CI:**
  - Tests in a real Home Assistant.
  - HACS and Hassfest validation.
  - Tag and release workflows, and a cleanup workflow.
  - A monthly live check of vklass.se, and monthly test and Hassfest runs.
- **Docs:** Swedish README and a list of organisations.
