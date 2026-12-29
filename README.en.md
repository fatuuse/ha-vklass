# Vklass for Home Assistant

[Svenska](README.md)

<!-- Home Assistant Minimum Version -->
[![Home Assistant](https://img.shields.io/badge/Home%20Assistant-2025.2+-blue?logo=home-assistant)](https://www.home-assistant.io/)
[![Release](https://img.shields.io/github/v/release/fatuuse/ha-vklass_guardian)](https://github.com/fatuuse/ha-vklass_guardian/releases)
[![HACS](https://img.shields.io/badge/HACS-Custom-orange.svg)](https://hacs.xyz)
[![Vklass status](https://img.shields.io/website?url=https%3A%2F%2Fsupport.vklass.se%2Fdriftinformation%2F&label=Vklass%20status)](https://support.vklass.se/driftinformation/)
[![Tests and checks](https://img.shields.io/github/check-runs/fatuuse/ha-vklass_guardian/main?label=tests)](https://github.com/fatuuse/ha-vklass_guardian/actions)
[![Installations](https://img.shields.io/badge/dynamic/json?label=installations&query=%24.vklass_guardian.total&url=https%3A%2F%2Fanalytics.home-assistant.io%2Fcustom_integrations.json)](https://analytics.home-assistant.io/custom_integrations.json)

An unofficial custom integration for [Vklass](https://www.vklass.se), the Swedish school platform.
It reads information from your parent account and creates sensors per child in Home Assistant.

## What it provides

Per child: care times and a weekly care list, attendance, next lesson, lunch, grades, course judgements,
upcoming absences, upcoming assignments (two weeks ahead), idrott days and a calendar (with reported absences and leave applications). For the account: news, unread messages and notifications.
Absences can be reported for today with a button, which is disabled by default.

<img src="Screenshot.png" alt="A child's device in Home Assistant with Vklass sensors" width="300">

## Installation

### HACS (custom repository)

[![Add Repository to HACS](https://my.home-assistant.io/badges/hacs_repository.svg)](https://my.home-assistant.io/redirect/hacs_repository/?owner=fatuuse&repository=ha-vklass_guardian&category=integration)

Or by hand:

1. In HACS, open the menu and choose **Custom repositories**.
2. Add the repository URL and select category **Integration**.
3. Install **Vklass** and restart Home Assistant.

### Manual

Copy `custom_components/vklass_guardian` into your Home Assistant `config/custom_components/` folder and restart.

## Setup

The settings below are shown during setup, and can be changed later under **Configure**.

### Choose organisation and login

[![Add Integration](https://my.home-assistant.io/badges/config_flow_start.svg)](https://my.home-assistant.io/redirect/config_flow_start/?domain=vklass_guardian)

1. Go to **Settings → Devices & services → Add integration** and search for **Vklass**.
2. Choose your municipality or school organiser from the list, the same list as on the Vklass login
   page. Only the login methods it offers are shown next. Leave it empty if it is not listed, and all
   are shown.
3. Choose how to log in:
   - **Username and password.** The integration logs in by itself and renews the session without you.
     The password is stored in Home Assistant's configuration.
   - **BankID.** Enter your personal identity number, then scan the QR code in the dialog with the BankID
     app.
   - **Freja eID.** Enter your personal identity number and confirm in the Freja eID app.
   - **Session cookie.** Works with every login method, also the municipality's own login. Log in to
     Vklass in your browser, copy the value of the cookie named `se.vklass.authentication` and paste it.

The personal identity number is only sent to Vklass to start the login and is never stored. BankID,
Freja eID and the cookie give a session that can expire. Then Home Assistant asks you to log in again
the same way. The password and session are stored in plain text in Home Assistant's configuration
storage.

In the same dialog you can choose which calendar categories appear in the **Schedule** calendar. You can also hide all-day events that span several days, such as whole terms or plans.

Four numbers can be set there too: the messages and news interval (default 60, 15–240 minutes), days of news (default 7, 1–30), days attachments are kept (default 30, 1–365) and the attachment cache size (default 100 MB, 10–2000 MB).

Children are found on the Vklass welcome page. A child that is referenced there but has no card
gets the placeholder name `Student <id>` until its card can be read.

The organisations in the drop-down list on the Vklass login page are listed in [ORGANISATIONS.md](ORGANISATIONS.md).

The **Vklass** device links to Vklass' [status page](https://support.vklass.se/driftinformation/) about outages and planned maintenance.

## Refresh schedule

- **Full refresh:** at 07:00 and 17:00, and when Home Assistant starts. Grades and courses are fetched only on Fridays at 07:00 (and after a restart).
- **Attendance and care times:** every 15 minutes on weekdays from 07:00 to 08:30 and from 15:30 to 17:00, so you
  can see whether a child has arrived or been picked up. Skipped on days when no child has care.
- **Messages and news:** every hour on weekdays, also overnight with a cookie login (paused 22–06 with a password login). Once a day on weekends, at 12:00. The full refreshes also fetch them. It also keeps the session alive. The interval is set under **Configure** (15–240 minutes).
- **Care time** switches to the new day at midnight, from the schedule fetched the day before. From 07:00 it is the welcome page's time again.
- **Next lesson** is recalculated 10 minutes after each lesson starts, and just after it ends.
- **Other clock-dependent values** such as today, the lunch switch at 15:00 and the week shown from Saturday are
  recalculated once an hour from stored data. Vklass is not called for this.
- **Update entity:** `homeassistant.update_entity` on any Vklass entity starts a full refresh now.

## Keeping the session alive

The hourly check of messages and news also keeps the session active, so a session cookie is not
lost from inactivity. A session has been seen to last over 8 hours without any request. If Vklass rotates the cookie, the new value is saved
automatically. If the session expires anyway, Home Assistant asks you to log in again.

## Entities disabled by default

When an entity is first created, it is disabled if it cannot have data for that child. Examples are
attendance and care times for a child without care. Enable them in Home Assistant if you need them. The rules only apply to new
entities, so existing entities keep their state.

## At school (device tracker)

Each child has a device tracker, **At school**, which is **disabled by default**. It shows the child at
school while the welcome page shows the child as checked in today, and unknown otherwise.

Choose the school's zone next to the child's school id under **Configure**. The tracker is then placed
at the zone's centre, so the zone's name and the map show. Without a zone it shows the text `School`.

Add it to the child's device trackers in a person (**Settings → People**). The person then shows
the school while the child is checked in. When the child is checked out the tracker becomes unknown,
and the person takes its location from the other trackers, such as the child's phone.

- It only works for children who are checked in and out in Vklass, usually preschool and
  after-school care.
- Attendance is read every 15 minutes at 07:00–08:30 and 15:30–17:00 on weekdays, and at the full
  refresh at 07 and 17. A child picked up at 13:00 shows from 15:30.
- The tracker reports itself as GPS without coordinates, because a person only takes a location
  other than home or away from a GPS tracker.

## Reporting an absence

Each child has a button, **Report absence today**. Pressing it reports an absence from the current
time until 23:59 the same day.

- The button is **disabled by default**. Enable it in the entity settings before you use it.
- It does nothing if an absence already covers the current time.
- After reporting, the integration checks that Vklass shows the new absence. If it does not,
  Home Assistant shows an error, so you can check Vklass yourself.
- Check the result in Vklass the first time you use it. Reports go straight to the school.
- A report made from a time after the school's cut-off is rejected by Vklass, and the button shows an error.

## Changing care times (action)

The action `vklass_guardian.set_care_day` saves the care times for one child and one day, the same as editing
the care schedule in Vklass. Only administrators can run it from the UI. Automations and scripts can run it too.

| Field | Required | Description |
|---|---|---|
| `student_id` | yes | The child's Vklass id. It is the number at the end of the address of the child's page in Vklass. |
| `school_id` | yes | The id of the child's school or preschool. |
| `date` | yes | The day to change. |
| `start`, `end` | yes | Care times, e.g. `08:00` and `16:00`. |
| `on_leave` | no | `true` marks the child as on leave that day. |
| `message` | no | A message to the staff. It is sent to the school. |

```yaml
action: vklass_guardian.set_care_day
data:
  student_id: 111111
  school_id: 9001
  date: "2026-12-14"
  start: "08:00"
  end: "15:30"
```

The change goes straight to the school. Check it in Vklass the first time you use it.

## Events

Event entities fire when something changes between two updates. They compare data that is fetched anyway, so they cost no extra requests. The first update after start-up only records the current state, so a restart fires nothing.

- **Vklass › Events** (account): `new_article` with `id`, `title`, `publish_date`, `children`, `url` and `attachments` (media selector values with `media_content_id`, `media_content_type` and the file name in `metadata.title`, ready for AI Task).
- **<child> › Events** (one per child, all with `child`):
  - `attendance_changed`: `status`, `previous`
  - `checked_in`, `checked_out`: `time`
  - `lesson_cancelled`: `title`, `start`, `end`, `location`, `code`
  - `new_assignment`: `title`, `kind` (Prov, Inlämningsuppgift, Övrigt), `subject`, `start`, `description` (short), `url`, `assessment`, `attachments`. Only for assignments that were not there at the last update, not for those that come into the two-week window as days pass.
  - `absence_reported`: `start`, `end`, `type`
  - `leave_status_changed`: `start`, `end`, `status`, `previous`
  - `care_time_changed`: `date`, `start`, `end`, `on_leave`, `closed`, `previous_start`, `previous_end`
  - `new_grade`: `subject`, `grade`, `term`
  - `course_judgement`: `subject`, `judgement`, `date`

```yaml
triggers:
  - trigger: state
    entity_id: event.alex_events
    not_from: unavailable
conditions:
  - condition: state
    entity_id: event.alex_events
    attribute: event_type
    state: lesson_cancelled
actions:
  - action: notify.notify
    data:
      message: "{{ trigger.to_state.attributes.title }} is cancelled"
```

## Attachments

Attachments of the news and of upcoming assignments are in the media browser under **Vklass**, one folder per month (`2026-12`) with files named by day, and child when it concerns one (`18_Alex_Julbrev.pdf`, otherwise `18_Julbrev.pdf`), and can be given to AI Task. They are downloaded through the integration's Vklass session the first time they are opened, kept for 30 days (at most 100 MB, both settable under **Configure**) in Home Assistant's cache folder, and downloaded again when needed. They are not put in the media folder. A download that turns out to be a web page (a sign-in or error page) is never saved.

The news sensor's attributes and the `new_article` and `new_assignment` events carry each attachment's `media_content_id`. The pages of new assignments are read for their attachments and assessment type, at most 5 per refresh and each one once.

For a notification, `vklass_guardian.get_attachment_url` returns a signed link that works without signing in, for the minutes you choose (at most a week, and until Home Assistant restarts). The link is made when asked for and never stored in a state or attribute:

```yaml
  - action: vklass_guardian.get_attachment_url
    data:
      media_content_id: "{{ trigger.to_state.attributes.attachments[0].media_content_id }}"
      expires: 120
    response_variable: link
  - action: notify.mobile_app_phone
    data:
      message: "{{ trigger.to_state.attributes.title }}"
      data:
        url: "{{ link.url }}"
```

```yaml
triggers:
  - trigger: state
    entity_id: event.vklass_events
    not_from: unavailable
conditions:
  - condition: template
    value_template: >-
      {{ trigger.to_state.attributes.event_type == 'new_article'
         and trigger.to_state.attributes.attachments | count > 0 }}
actions:
  - action: ai_task.generate_data
    data:
      task_name: Summarize school letter
      instructions: Summarize the attached letter in three short points.
      attachments: "{{ trigger.to_state.attributes.attachments }}"
    response_variable: summary
  - action: notify.notify
    data:
      title: "{{ trigger.to_state.attributes.title }}"
      message: "{{ summary.data }}"
```

## Full text of an article or assignment (actions)

`vklass_guardian.get_article` returns a news article with its full text and attachments, and `vklass_guardian.get_assignment` an assignment with its full description. Give the id from the `new_article` or `new_assignment` event. The text is only returned, never stored in a state or attribute. An article older than the news days is fetched from the Vklass news page. An assignment outside the fetched calendar is read from its own page, which has no title, date or description.

```yaml
triggers:
  - trigger: state
    entity_id: event.vklass_events
    not_from: unavailable
conditions:
  - "{{ trigger.to_state.attributes.event_type == 'new_article' }}"
actions:
  - action: vklass_guardian.get_article
    data:
      id: "{{ trigger.to_state.attributes.id }}"
    response_variable: article
  - action: ai_task.generate_data
    data:
      task_name: Summarize school news
      instructions: "Summarize in three short points: {{ article.text }}"
      attachments: "{{ article.files }}"
    response_variable: summary
```

## Suggested notifications

Three example automations are in `examples/`, ready to copy into Home Assistant:

- `notify_unread_messages.yaml`: unread messages or notifications, opens Vklass when tapped.
- `notify_new_news.yaml`: a new news article, opens the article when tapped.
- `notify_idrott_tomorrow.yaml`: at 19:00, reminds you which children have idrott tomorrow.

Change the notify service in each file to your own. They are examples, not part of the integration.
See also `examples/automation_news_to_calendar.yaml` for AI proposals of calendar events.

## Removing the integration

1. Go to **Settings → Devices & services**, open **Vklass** and choose **Delete** in the menu.
2. If you installed it with HACS, remove it in HACS too. Otherwise delete `custom_components/vklass_guardian`.
3. Restart Home Assistant.

The stored login is deleted with the integration. If you used a session cookie, you can also log out
of Vklass in the browser to end that session.

## Privacy and security

- Your username and password are stored in Home Assistant's configuration storage in plain text,
  like other integrations that log in with a password. Use a strong password and keep your
  Home Assistant instance secure.
- Some Vklass pages contain links that give access to a calendar without logging in. Do not share
  these links, and do not paste them into issues, screenshots or chats. If one was shared, revoke
  it in Vklass.
- The diagnostics download redacts credentials and contains no child names or ids. Check the file
  before you attach it to an issue.

## Reporting problems

Open an issue with:

1. The Home Assistant version and the integration version (see the manifest).
2. What you expected and what happened.
3. The relevant log lines (search for `vklass_guardian`), with names and ids removed.
4. The diagnostics file, downloaded from the integration's page.

## Disclaimer

This project is not affiliated with, endorsed by or supported by Vklass. Use it at your own risk.
