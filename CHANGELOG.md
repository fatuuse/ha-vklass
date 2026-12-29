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
