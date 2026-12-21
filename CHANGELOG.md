# Changelog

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
- Attachments of news and assignments, and the pictures of news articles, are in the media browser (one folder per article or assignment) and can be given to AI Task.
- They are downloaded through the integration's session when opened and kept in `<config>/.cache/vklass/` for 30 days or up to 100 MB. A removed file is downloaded again when needed.
- Downloads that are web pages instead of files, or cut off (fewer bytes than announced, a PDF without its end marker), are never saved. A refused file never asks for re-authentication.
- Files are fetched like the browser does: with a Referer from Vklass and the site's session cookies, and once more if the file server sets its client cookie on a refusal. With a password, the sign-in redirect is followed before the first download, sent like a browser navigation: it sets `vhvklass.ASPXAUTH`, which files.vklass.se requires (valid about two hours, then a new sign-in, never within the sign-in pacing).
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
