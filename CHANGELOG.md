# Changelog

## 1.2.1

No action needed when upgrading from 1.2.0.

- Password sign-ins keep the session, so a restart no longer signs in again. A session Vklass refuses is renewed with the password as before.
- Setup and re-authentication no longer hold back the background sign-ins of the entry. Blocked sign-ins are logged with a short account tag, not the account name.
- BankID: the login page shows a link that opens the BankID app on the same device (`https://app.bankid.com`). The QR code is still there.
- A missing session cookie asks for re-authentication instead of failing with an error.
- Attachments: server errors (HTTP 5xx and 429) are retried later instead of being reported as removed files.
- Scoreboard counters are accepted as whole numbers in text form too.
- The school tracker uses the `TrackerEntity` import recommended by Home Assistant.
- The English names of the physical education sensors are translated.
- The GitHub Actions in the workflows are updated.

## 1.2.0

> **Breaking change.** The integration has a new domain, `vklass_guardian`. Vklass and the other `vklass` integration use the same domain, so the two overwrote each other's files. Existing entries are not moved to the new domain. Before upgrading, remove the old Vklass entry in Settings, then add the integration again and sign in. Update every automation, script and dashboard that uses the old names listed below.

### What changed

- The folder is `custom_components/vklass_guardian`, and `hacs.json` and the release zip are named `vklass_guardian.zip`.
- Actions are renamed: `vklass.get_article`, `vklass.get_assignment`, `vklass.get_attachment_url` and `vklass.set_care_day` are now `vklass_guardian.get_article`, `vklass_guardian.get_assignment`, `vklass_guardian.get_attachment_url` and `vklass_guardian.set_care_day`.
- Attachment ids are `media-source://vklass_guardian/...`. Links to the old `media-source://vklass/...` ids stop working.
- The attachment cache is in `<config>/.cache/vklass_guardian/`. The old `.cache/vklass/` folder is not used any more and can be deleted.
- Entity ids such as `sensor.vklass_notifications` and `event.vklass_events` are unchanged.
- The GitHub repository is `fatuuse/ha-vklass_guardian`. Vklass' own addresses and the cookie name `se.vklass.authentication` are unchanged.

### Upgrade steps

1. Remove the old Vklass integration in HACS, or delete `custom_components/vklass` if you copied it by hand.
2. Restart Home Assistant.
3. Add Vklass again under Settings > Devices and services and sign in.
4. Replace the old action and media names in your automations, scripts and dashboards.

### Changes

- The new domain makes the integration installable next to the other Vklass integration.

## 1.1.3

- **Password sign-in refused overnight.** Every session to Vklass now sends cookie values exactly as received (aiohttp quotes values with characters like "/" or ":") and sends back every cookie Vklass sets, also those aiohttp's parser drops. The same two things made the e-ID calls answer HTTP 403. Which value a cookie gets varies, so the refusals came and went.
- After refused sign-ins the wait between attempts grows to at most 3 hours (was 2). Vklass being down can look like a refused password, so the integration keeps trying and comes back by itself.
- After setup or re-authentication the entry signs in right away. The password check counted as the last sign-in, so the entry waited two minutes and Home Assistant showed it as not ready.
- When Vklass sends every page to the account settings to confirm the contact details (about every three months), a Repairs issue says so and links there. The last data is kept and no new sign-in is tried: that is not an expired session. The integration never confirms the details itself.
- The warnings for an expired session and for Vklass not answering link to Vklass' operating status page, support.vklass.se/driftinformation.

## 1.1.2

- CI: a new workflow, Home Assistant beta, runs the Home Assistant tests and strict typing against the coming release every Thursday, so changes in Home Assistant's internal APIs show up early. It is separate from Tests, so a beta never turns Tests red.
- **At school device tracker** per child, disabled by default, to add to a person's device trackers. While the welcome page shows the child as checked in today it is in the school zone chosen under Configure (next to the child's school id), or shows School without one; otherwise unknown, so the person's other trackers decide. Only a check-in read today counts.
- Renewing the login of a cookie, BankID or Freja eID entry with another Vklass account is refused ("another account"), so another guardian's session cannot replace this entry's. One child in common is enough.
- An e-ID status call that times out is retried like other errors, instead of ending the login as too late.
- Closing the BankID dialog no longer logs an error from the QR image stream.
- When Vklass ends an e-ID login (cancelled, refused, the app not started in time), its own message is shown in the setup instead of a general error.
- An e-ID status answer that is not JSON is retried like an HTTP error, and a QR code that cannot be decoded is an e-ID error. Both ended the setup with "unknown error".
- A cookie Vklass replaces during an e-ID login is updated even when aiohttp drops the new value, instead of the old one being sent on.
- A personal identity number for someone over 130 or born in the future is refused before anything is sent.
- The school device tracker takes the zone's name even for a passive zone or one with a smaller zone at its centre, shows home for the home zone, and is unknown while Vklass cannot be reached.
- The calendar view shows a message when Vklass cannot be reached for a range outside the last refresh, instead of failing with an error in the log.
- The attachment index is written by one thread at a time. A refresh, a download and the clean-up at the same moment could lose links, or make a finished download fail.
- The cache size limit no longer removes or counts a download in progress, and a damaged index entry is dropped instead of stopping the refresh.
- Attachment links are not served while the integration is unloaded, and removing a device while it is unloaded no longer fails.
- A Vklass page that does not answer within the time limit is now a connection error, like no network. Before, the refresh failed outright and every entity became unavailable instead of keeping its last data; the setup said "unknown error"; an attachment gave an error page.
- An all-day calendar event (a study day, a break) is no longer the next lesson. It stood first at 00:00 and made every lesson that day a "conflict".
- Odd answers from Vklass (a calendar that is not a list, news files or children that are not objects, a care schedule in another format) give a connection error or are skipped, instead of stopping the refresh.
- The absence report's confirmation page is parsed outside the event loop.
- A weekend light refresh that fails no longer counts as the day's refresh: it is tried again at the next interval, instead of leaving news and messages until the next day.
- vklass.get_article and vklass.get_assignment look in the other accounts when one fails (an expired session), instead of stopping at the first.
- The calendar view logs when a child has no calendar (HTTP 403), so it can be told from an empty week.
- Attachments ending in .csv and .json get their own types; .html, .htm and .xml are shown as plain text, so they never run as pages on Home Assistant's address.
- Event entities write one state per event. Several events from the same refresh (checked in gives attendance_changed and checked_in; two new assignments; two news articles) were all fired, but only the last reached automations.
- Grades, course judgements and absences that could not be read are no longer compared. When they could be read again, every grade, judgement and absence was announced as new.
- A failed grades or courses fetch is no longer kept for the whole week: the next refresh tries again, and the last grades that could be read stay until then.
- A failed news or unread-counter fetch at the end of a full refresh keeps the values from before, instead of discarding the whole refresh or showing the counters as unknown.
- The presence refresh keeps the attendance from the welcome page when the care schedule fails.
- "Absent now" no longer uses the presence device class, where on reads Home: an absent child showed as Home and a child at school as Away. The states are now Yes and No.
- The news sensor's article list and latest text are kept out of the recorder, which limits attributes to 16 KB.

## 1.1.1

- The Vklass device links to Vklass' page about outages and planned maintenance (support.vklass.se/driftinformation), and so does the Repairs issue about an unreadable care schedule.
- CI: the duplicate Validate workflow is removed (Ruff and the tests already ran elsewhere); coverage moved to the Tests workflow. Type checking runs once, strict against the real Home Assistant, and now blocks a merge on errors.
- README badges: Home Assistant version, release, HACS, Vklass status, tests and installations, and buttons to add the repository to HACS and start the setup.

## 1.1.0

- **Organisation list in the setup:** choose your municipality or school organiser, as on the Vklass login page. Only the login methods it offers are shown next (an organisation with only its own login gets the session cookie). If the list cannot be read, all methods are shown.
- **Log in with BankID or Freja eID**, besides username and password and the session cookie. Freja eID sends a notice to the app. BankID shows the QR code in the dialog, a new frame each second. The personal identity number is only sent to Vklass and never stored. The login ends with the same session cookie as a pasted one; when it expires, Home Assistant asks you to log in again with the same e-ID.
- The e-ID login works as the Vklass login page: the first status call after 4 s, up to 10 retries, every cookie kept and sent back unquoted.
- OpenSSF Scorecard is removed (workflow and README badge).
- The README is in Swedish by default (`README.md`), English in `README.en.md`.

## 1.0.0 and earlier

- **1.0.0:** Optional pages (grades, courses, calendar per child, absences, care time) answer HTTP 403 for accounts without that feature. That means "not available", not an expired session.
- **0.5.x:** Times follow Home Assistant's time zone. Event entities for the account and each child, upcoming assignments, attachments in the media browser and for AI Task, and settings for news days, attachment days and cache size. Requires Home Assistant 2025.2 or later.
- **0.4.x:** First full version: scheduled refreshes, paced sign-in with backoff, offline data kept, devices and Repairs, typed code, and CI with tests in a real Home Assistant, HACS and Hassfest checks.
