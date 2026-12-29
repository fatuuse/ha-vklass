# Vklass för Home Assistant

[English](README.en.md)

<!-- Home Assistant Minimum Version -->
[![Home Assistant](https://img.shields.io/badge/Home%20Assistant-2025.2+-blue?logo=home-assistant)](https://www.home-assistant.io/)
[![Release](https://img.shields.io/github/v/release/fatuuse/ha-vklass_guardian)](https://github.com/fatuuse/ha-vklass_guardian/releases)
[![HACS](https://img.shields.io/badge/HACS-Custom-orange.svg)](https://hacs.xyz)
[![Vklass drift](https://img.shields.io/website?url=https%3A%2F%2Fsupport.vklass.se%2Fdriftinformation%2F&label=Vklass%20drift)](https://support.vklass.se/driftinformation/)
[![Tester och kontroller](https://img.shields.io/github/check-runs/fatuuse/ha-vklass_guardian/main?label=tester)](https://github.com/fatuuse/ha-vklass_guardian/actions)
[![Installationer](https://img.shields.io/badge/dynamic/json?label=installationer&query=%24.vklass_guardian.total&url=https%3A%2F%2Fanalytics.home-assistant.io%2Fcustom_integrations.json)](https://analytics.home-assistant.io/custom_integrations.json)

En inofficiell anpassad integration för [Vklass](https://www.vklass.se), den svenska skolplattformen.
Den läser information från ditt vårdnadshavarkonto och skapar sensorer per barn i Home Assistant.

## Vad den ger

Per barn: omsorgstider och en veckolista för omsorg, närvaro, nästa lektion, lunch, betyg, kursomdömen,
kommande frånvaro, kommande uppgifter (två veckor framåt), idrottsdagar och en kalender (med anmäld frånvaro och ledighetsansökningar). För kontot: nyheter, olästa meddelanden och notiser.
Frånvaro kan anmälas för idag med en knapp, som är inaktiverad som standard.

<img src="Screenshot.png" alt="Ett barns enhet i Home Assistant med Vklass-sensorer" width="300">

## Installation

### HACS (anpassad databas)

[![Lägg till i HACS](https://my.home-assistant.io/badges/hacs_repository.svg)](https://my.home-assistant.io/redirect/hacs_repository/?owner=fatuuse&repository=ha-vklass_guardian&category=integration)

Eller för hand:

1. Öppna menyn i HACS och välj **Anpassade databaser** (Custom repositories).
2. Lägg till databasens URL och välj kategorin **Integration**.
3. Installera **Vklass** och starta om Home Assistant.

### Manuellt

Kopiera `custom_components/vklass_guardian` till mappen `config/custom_components/` i Home Assistant och starta om.

## Inställning

Inställningarna nedan visas vid installationen och kan ändras senare under **Konfigurera**.

### Välj organisation och inloggning

[![Lägg till integrationen](https://my.home-assistant.io/badges/config_flow_start.svg)](https://my.home-assistant.io/redirect/config_flow_start/?domain=vklass_guardian)

1. Gå till **Inställningar → Enheter och tjänster → Lägg till integration** och sök efter **Vklass**.
2. Välj din kommun eller huvudman i listan, samma lista som på Vklass inloggningssida. Därefter visas
   bara de inloggningssätt som den erbjuder. Lämna tomt om den inte finns, så visas alla.
3. Välj inloggningssätt:
   - **Användarnamn och lösenord.** Integrationen loggar in själv och förnyar sessionen utan att du behöver göra något.
     Lösenordet sparas i Home Assistants konfiguration.
   - **BankID.** Ange personnummer, skanna sedan QR-koden i dialogen med BankID-appen.
   - **Freja eID.** Ange personnummer och godkänn i Freja eID-appen.
   - **Sessionscookie.** Fungerar med alla inloggningssätt, även kommunens egen inloggning. Logga in på
     Vklass i webbläsaren, kopiera värdet på cookien `se.vklass.authentication` och klistra in det.

Personnumret skickas bara till Vklass för att starta inloggningen och sparas aldrig. BankID, Freja eID
och cookien ger en session som kan gå ut. Då ber Home Assistant dig att logga in igen på samma sätt.
Lösenord och session sparas som vanlig text i Home Assistants konfigurationslagring.

I samma dialogruta kan du välja vilka kalenderkategorier som visas i kalendern **Schema**. Du kan också dölja heldagshändelser som sträcker sig över flera dagar, till exempel hela terminer eller planeringar.

Där finns också fyra tal: intervall för meddelanden och nyheter (standard 60, 15–240 minuter), dagar med nyheter (standard 7, 1–30), dagar bilagor sparas (standard 30, 1–365) och storlek på bilagecachen (standard 100 MB, 10–2000 MB).

Barnen hittas på Vklass välkomstsida. Ett barn som nämns där men saknar kort får platshållarnamnet
`Student <id>` tills kortet kan läsas.

Organisationerna i rullistan på Vklass inloggningssida finns listade i [ORGANISATIONS.md](ORGANISATIONS.md).

Enheten **Vklass** har en länk till Vklass [driftinformation](https://support.vklass.se/driftinformation/), om störningar och planerat underhåll.

## Uppdateringsschema

- **Full uppdatering:** kl. 07:00 och 17:00, samt när Home Assistant startar. Betyg och kurser hämtas bara på fredagar kl. 07 (och efter en omstart).
- **Närvaro och omsorgstider:** var 15:e minut på vardagar kl. 07:00–08:30 och kl. 15:30–17:00, så att du
  kan se om ett barn har kommit eller blivit hämtat. Hoppas över dagar då inget barn har omsorg.
- **Meddelanden och nyheter:** varje timme på vardagar, även nattetid vid cookie-inloggning (pausar 22–06 vid lösenordsinloggning). En gång per dag på helger, kl. 12. Den fulla uppdateringen hämtar dem också. Håller också sessionen vid liv. Intervallet ställs in under **Konfigurera** (15–240 minuter).
- **Omsorgstid** byter till den nya dagen vid midnatt, från schemat som hämtades dagen innan. Från kl. 07 är det välkomstsidans tid igen.
- **Nästa lektion** räknas om 10 minuter efter att varje lektion har börjat och strax efter att den har slutat.
- **Andra klockberoende värden**, som idag, lunchbytet kl. 15:00 och veckan som visas från lördag, räknas om
  en gång i timmen från sparad data. Vklass anropas inte för detta.
- **Uppdatera entitet:** `homeassistant.update_entity` på en valfri Vklass-entitet startar en full uppdatering direkt.

## Hålla sessionen vid liv

Kontrollen av meddelanden och nyheter varje timme håller också sessionen aktiv, så att en
sessionscookie inte förloras på grund av inaktivitet. En session har hållit i över 8 timmar utan något anrop. Om Vklass byter ut cookien sparas det nya värdet
automatiskt. Om sessionen ändå går ut ber Home Assistant dig att logga in igen.

## Entiteter som är inaktiverade som standard

När en entitet skapas första gången är den inaktiverad om den inte kan ha data för det barnet. Exempel är
närvaro och omsorgstider för ett barn utan omsorg. Aktivera dem i Home Assistant om du behöver dem. Reglerna gäller bara nya
entiteter, så befintliga entiteter behåller sitt tillstånd.

## Närvaro i skolan (device tracker)

Varje barn har en device tracker, **I skolan**, som är **inaktiverad som standard**. Den visar barnet i
skolan när välkomstsidan visar barnet som incheckat i dag, och annars okänt.

Välj skolans zon bredvid barnets skol-id under **Konfigurera**. Trackern placeras då mitt i zonen, så
att zonens namn och kartan visas. Utan zon visar den texten `Skolan`.

Lägg till den bland barnets device trackers i en person (**Inställningar → Personer**). Personen visar
då skolan medan barnet är incheckat. När barnet checkas ut blir trackern okänd, och personen tar
sin plats från de andra trackerna, till exempel barnets telefon.

- Den fungerar bara för barn som checkas in och ut i Vklass, oftast förskola och fritids.
- Närvaron läses var 15:e minut kl. 07:00–08:30 och 15:30–17:00 på vardagar, och vid den fulla
  uppdateringen kl. 07 och 17. Hämtas barnet kl. 13 syns det först kl. 15:30.
- Trackern anger sig som GPS utan koordinater, eftersom en person bara tar en annan plats än
  hemma eller borta från en GPS-tracker.

## Anmäla frånvaro

Varje barn har en knapp, **Anmäl frånvaro Vklass**. När du trycker på den anmäls frånvaro från aktuell
tid till 23:59 samma dag.

- Knappen är **inaktiverad som standard**. Aktivera den i entitetsinställningarna innan du använder den.
- Den gör ingenting om en frånvaro redan täcker aktuell tid.
- Efter anmälan kontrollerar integrationen att Vklass visar den nya frånvaron. Om den inte gör det
  visar Home Assistant ett felmeddelande, så att du kan kontrollera i Vklass själv.
- Kontrollera resultatet i Vklass första gången du använder den. Anmälningar går direkt till skolan.
- En anmälan från en tidpunkt efter skolans sista anmälningstid avvisas av Vklass, och knappen visar ett fel.

## Ändra omsorgstider (åtgärd)

Åtgärden `vklass_guardian.set_care_day` sparar omsorgstiderna för ett barn och en dag, på samma sätt som när du
ändrar omsorgsschemat i Vklass. Bara administratörer kan köra den från gränssnittet. Automationer och skript kan också köra den.

| Fält | Krävs | Beskrivning |
|---|---|---|
| `student_id` | ja | Barnets id i Vklass. Det är siffrorna i slutet av adressen till barnets sida i Vklass. |
| `school_id` | ja | Id för barnets skola eller förskola. |
| `date` | ja | Dagen som ska ändras. |
| `start`, `end` | ja | Omsorgstider, t.ex. `08:00` och `16:00`. |
| `on_leave` | nej | `true` markerar barnet som ledigt den dagen. |
| `message` | nej | Ett meddelande till personalen. Det skickas till skolan. |

```yaml
action: vklass_guardian.set_care_day
data:
  student_id: 111111
  school_id: 9001
  date: "2026-12-14"
  start: "08:00"
  end: "15:30"
```

Ändringen går direkt till skolan. Kontrollera i Vklass första gången du använder den.

## Händelser

Händelse-entiteter utlöses när något ändras mellan två uppdateringar. De jämför data som ändå hämtas, så de kostar inga extra anrop. Första uppdateringen efter start bara registrerar läget, så en omstart utlöser ingenting.

- **Vklass › Händelser** (kontot): `new_article` med `id`, `title`, `publish_date`, `children`, `url` och `attachments` (mediaväljarvärden med `media_content_id`, `media_content_type` och filnamnet i `metadata.title`, färdiga för AI Task).
- **<barn> › Händelser** (en per barn, alla med `child`):
  - `attendance_changed`: `status`, `previous`
  - `checked_in`, `checked_out`: `time`
  - `lesson_cancelled`: `title`, `start`, `end`, `location`, `code`
  - `new_assignment`: `title`, `kind` (Prov, Inlämningsuppgift, Övrigt), `subject`, `start`, `description` (kort), `url`, `assessment`, `attachments`. Bara för uppgifter som inte fanns vid förra uppdateringen, inte för sådana som kommer in i tvåveckorsfönstret när dagarna går.
  - `absence_reported`: `start`, `end`, `type`
  - `leave_status_changed`: `start`, `end`, `status`, `previous`
  - `care_time_changed`: `date`, `start`, `end`, `on_leave`, `closed`, `previous_start`, `previous_end`
  - `new_grade`: `subject`, `grade`, `term`
  - `course_judgement`: `subject`, `judgement`, `date`

```yaml
triggers:
  - trigger: state
    entity_id: event.alex_handelser
    not_from: unavailable
conditions:
  - condition: state
    entity_id: event.alex_handelser
    attribute: event_type
    state: lesson_cancelled
actions:
  - action: notify.notify
    data:
      message: "{{ trigger.to_state.attributes.title }} är inställd"
```

## Bilagor

Bilagor till nyheter och kommande uppgifter finns i mediabläddraren under **Vklass**, en mapp per månad (`2026-12`) med filer namngivna efter dag, och barn när det gäller ett (`18_Alex_Julbrev.pdf`, annars `18_Julbrev.pdf`), och kan ges till AI Task. De hämtas via integrationens Vklass-session första gången de öppnas, sparas i 30 dagar (högst 100 MB, båda går att ändra under **Konfigurera**) i Home Assistants cachemapp och hämtas igen vid behov. De läggs inte i mediamappen. En hämtning som visar sig vara en webbsida (en inloggnings- eller felsida) sparas aldrig.

Nyhetssensorns attribut och händelserna `new_article` och `new_assignment` har varje bilagas `media_content_id`. Nya uppgifters sidor läses för bilagor och bedömningstyp, högst 5 per uppdatering och varje sida en gång.

För en notis ger `vklass_guardian.get_attachment_url` en signerad länk som fungerar utan inloggning, i det antal minuter du väljer (högst en vecka, och tills Home Assistant startas om). Länken skapas när den efterfrågas och sparas aldrig i något tillstånd eller attribut:

```yaml
  - action: vklass_guardian.get_attachment_url
    data:
      media_content_id: "{{ trigger.to_state.attributes.attachments[0].media_content_id }}"
      expires: 120
    response_variable: link
  - action: notify.mobile_app_telefon
    data:
      message: "{{ trigger.to_state.attributes.title }}"
      data:
        url: "{{ link.url }}"
```

```yaml
triggers:
  - trigger: state
    entity_id: event.vklass_handelser
    not_from: unavailable
conditions:
  - condition: template
    value_template: >-
      {{ trigger.to_state.attributes.event_type == 'new_article'
         and trigger.to_state.attributes.attachments | count > 0 }}
actions:
  - action: ai_task.generate_data
    data:
      task_name: Sammanfatta skolbrev
      instructions: Sammanfatta det bifogade brevet i tre korta punkter.
      attachments: "{{ trigger.to_state.attributes.attachments }}"
    response_variable: summary
  - action: notify.notify
    data:
      title: "{{ trigger.to_state.attributes.title }}"
      message: "{{ summary.data }}"
```

## Hela texten i en nyhet eller uppgift (åtgärder)

`vklass_guardian.get_article` ger en nyhetsartikel med hela texten och bilagorna, och `vklass_guardian.get_assignment` en uppgift med hela beskrivningen. Ange id från händelsen `new_article` eller `new_assignment`. Texten returneras bara och sparas aldrig i något tillstånd eller attribut. En artikel äldre än nyhetsdagarna hämtas från Vklass nyhetssida. En uppgift utanför den hämtade kalendern läses från sin egen sida, som saknar titel, datum och beskrivning.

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
      task_name: Sammanfatta skolnyhet
      instructions: "Sammanfatta i tre korta punkter: {{ article.text }}"
      attachments: "{{ article.files }}"
    response_variable: summary
```

## Föreslagna notiser

Tre exempelautomationer finns i `examples/`, färdiga att kopiera in i Home Assistant:

- `notify_unread_messages.yaml`: olästa meddelanden eller notiser, öppnar Vklass när du trycker på notisen.
- `notify_new_news.yaml`: en ny nyhet, öppnar nyheten när du trycker på notisen.
- `notify_idrott_tomorrow.yaml`: kl. 19:00, påminner om vilka barn som har idrott i morgon.

Byt notifieringstjänst i varje fil till din egen. De är exempel och ingen del av integrationen.
Se även `examples/automation_news_to_calendar.yaml` för AI-förslag på kalenderhändelser.

## Ta bort integrationen

1. Gå till **Inställningar → Enheter och tjänster**, öppna **Vklass** och välj **Ta bort** i menyn.
2. Om du installerade med HACS tar du bort den där också. Annars raderar du `custom_components/vklass_guardian`.
3. Starta om Home Assistant.

Den sparade inloggningen tas bort med integrationen. Om du använde en sessionscookie kan du också
logga ut från Vklass i webbläsaren för att avsluta den sessionen.

## Integritet och säkerhet

- Ditt användarnamn och lösenord sparas som vanlig text i Home Assistants konfigurationslagring,
  som andra integrationer som loggar in med lösenord. Använd ett starkt lösenord och håll din
  Home Assistant-installation säker.
- Vissa Vklass-sidor innehåller länkar som ger åtkomst till en kalender utan inloggning. Dela inte
  dessa länkar och klistra inte in dem i ärenden, skärmdumpar eller chattar. Om en länk har delats,
  återkalla den i Vklass.
- Diagnostikfilen döljer inloggningsuppgifter och innehåller inga barnnamn eller id:n. Granska filen
  innan du bifogar den till ett ärende.

## Rapportera problem

Öppna ett ärende (issue) med:

1. Home Assistant-versionen och integrationens version (se manifestet).
2. Vad du förväntade dig och vad som hände.
3. De relevanta loggraderna (sök efter `vklass_guardian`), med namn och id:n borttagna.
4. Diagnostikfilen, nedladdad från integrationens sida.

## Ansvarsfriskrivning

Det här projektet är inte knutet till, godkänt av eller stött av Vklass. Använd det på egen risk.
