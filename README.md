# Wolf CHA Insights

Home-Assistant-Add-on für die Luft/Wasser-Wärmepumpe **Wolf CHA**. Es liest die Werte der
Anlage aus VictoriaMetrics und legt fünf Dashboard-Seiten an:

| Seite | Inhalt | Aktualisierung |
|---|---|---|
| **Anlagenschema** | Hydraulikschema mit Live-Werten, Fließbewegung je Kreis, Skala für die Sammlertemperatur zwischen Ein- und Ausschaltpunkt (Zeiger rot = Verdichter läuft, blau = aus) | jede Minute |
| **Werte** | alle Mess- und Statuswerte als Tabelle, nach Anlage, Verdichter, Verbrauch und Temperaturen geordnet | jede Minute |
| **Einstellungen** | alle Regler-Einstellungen nach Wirkungsbereich, mit „seit" = letzte Änderung | jede Minute |
| **Wirkung je Tag** | Tagesarbeitszahl über Außentemperatur, je Einstellungsphase eingefärbt, dazu Starts je Tag und Tagestabelle (Woche/Monat/Jahr) | stündlich |
| **Taktung** | Schalthysterese Warmwasser und Heizbetrieb: Temperaturverlauf, Verdichterläufe, Ein-/Ausschaltlinien aus den Regler-Einstellungen, Abtauungen (Tag/Woche) | stündlich |

Die Seiten sind statische HTML-Dateien unter `/local/wolf/`, eingebunden als iframe.

> Dieses Projekt hat nichts mit der Wolf GmbH zu tun. Entstanden ist es an einer
> CHA-07 mit HCM-4, BM-2 und Mischermodul MM-2 in den Anlagenkonfigurationen 11 und 12.
> An anderen Anlagen ist es ungetestet.

## Voraussetzungen

### Datenweg

```
Wolf CHA ──eBus── ISM7 (LAN-Schnittstelle) ── ism7mqtt ── MQTT ── Home Assistant
                                                                    │ Integration InfluxDB
                                                                    ▼
                                                            VictoriaMetrics
                                                                    │ MetricsQL (lesend)
                                                                    ▼
                                                         dieses Add-on ── /local/wolf/*.html
```

1. **Wolf CHA mit ISM7-Schnittstelle** und **[ism7mqtt](https://github.com/zivillian/ism7mqtt)**:
   die Wolf-Parameter erscheinen als Entitäten im Home Assistant.
2. **Home Assistant OS oder Supervised**, da Add-ons den Supervisor brauchen.
   Architektur amd64 oder aarch64.
3. **VictoriaMetrics**, befüllt von der HA-Integration **InfluxDB**. Das Add-on erwartet je
   Entität eine Reihe mit dem Namen `<entity_id>_value`, z. B.
   `sensor.wolfcha07_cha_0x3_270006_kesseltemperatur_value`. Diesen Namen bildet
   VictoriaMetrics aus Measurement = Entitäts-ID und Feld `value`. In der Installation, an
   der das Add-on entstand, trägt eine solche Reihe die Labels `db="home_assistant"`,
   `domain`, `entity_id` (ohne Domain), `friendly_name`, `unit_of_measurement` und `source="HA"`.
4. **Exportierte Domains**: `sensor`, `number`, `binary_sensor`, `switch`. VictoriaMetrics
   speichert nur Zahlen, Text-Zustände (`select`, Text-Sensoren) kommen dort nicht an. Die
   Textwerte (Anlagenkonfiguration, Programmwahl, Betriebsart, Status) holt das Add-on
   deshalb direkt über die HA-API. Das klappt nur, wenn das Add-on **auf demselben Home
   Assistant läuft wie ism7mqtt**, sonst zeigen diese Felder „–".

   Die InfluxDB-Integration in der Installation, an der das Add-on entstand (Auszug aus der
   `configuration.yaml`; die Verbindungsangaben `host`/`port`/`database` sind Beispiele und
   an die eigene VictoriaMetrics anzupassen):

   ```yaml
   influxdb:
     api_version: 1
     host: victoriametrics.local   # anpassen
     port: 8428                    # anpassen
     database: home_assistant      # wird in VictoriaMetrics zum Label db
     tags:
       source: HA
     measurement_attr: entity_id   # Measurement = Entitäts-ID → Reihe <entity_id>_value
     default_measurement: state
     tags_attributes:
       - friendly_name
       - unit_of_measurement
     include:
       domains:
         - sensor
         - binary_sensor
         - number
         - switch
   ```

   Entscheidend sind `measurement_attr: entity_id` und die vier Domains; weitere Domains,
   `exclude`-Regeln und `ignore_attributes` stören das Add-on nicht.
5. **Historie**: Die Einstellungs-Werte (`number.*`) melden sich selten. Für „seit"
   schaut das Add-on bis zu 365 Tage zurück; liegt die letzte Änderung weiter zurück oder
   vor Beginn der Daten, steht „seit" für den ältesten gefundenen Wert.

### Benötigte Wolf-Parameter

Das Add-on fragt diese ism7-Parameter ab, Nummer wie in ism7 bzw. am Wolf-Display:

```
40002 40004 40005 40006 40007 40027 40070
220022 220028 220103 220134
270004 270006 270007 270009 270010 270012 270013 270016 270017 270022 270023 270025
270027 270028 270029 270030 270035 270038 270040 270043 270046 270047 270048 270049
270050 270051 270059 270060 270067 270074 270075 270076 270077 270082 270083 270107
270108 270109 270116 270143 270146 270160 270161 270162 270163 270164 270165 270166
270167 270173 270175 270176
340012 340013 340014 340015   (direkter Heizkreis, nur bei Anlagenkonfiguration 11)
350009 350012
360001 360004 360005 360006 360011 360012 360013 360014 360015 360029 360051
```

Fehlt ein Parameter, bleibt das Feld leer („–"), die übrigen Seiten laufen weiter. Die vollen
Entitäts-IDs stehen in `wolf_cha_insights/app/config.py` und `schema_live.py`. Sie müssen
bis auf das Präfix genau so heißen, wie ism7mqtt sie bei der Entstehung angelegt hat (z. B.
`sensor.<präfix>_cha_0x3_270029_sammlertemperatur`). Weichen die Namen ab, etwa durch
eine andere Sprache in ism7mqtt, müssen sie dort angepasst werden.

## Installation

1. **Add-on-Repository hinzufügen**: Einstellungen → Add-ons → Add-on-Store → ⋮ →
   Repositories → URL dieses Repositorys eintragen.
2. **„Wolf CHA Insights" installieren**, Optionen setzen (siehe unten), starten. Im Protokoll
   steht nach dem Start eine Zeile `Lauf fertig: … Fenster`.
3. **Dashboard anlegen**: `dashboard/wolf_cha_dashboard.yaml` nach `/homeassistant/`
   kopieren, darin `ADDON_SLUG` (2×) durch den Slug des installierten Add-ons ersetzen und
   in der `configuration.yaml` registrieren.

   **Slug finden**: Einstellungen → Add-ons → „Wolf CHA Insights" anklicken. Auf der
   Info-Seite steht der *Hostname*, z. B. `905bee73-wolf-cha-insights`. Der Slug ist
   derselbe Name mit Unterstrichen statt Bindestrichen: `905bee73_wolf_cha_insights`. Der
   vordere Teil ist eine Kennung des Repositorys, die Home Assistant bei der Installation
   vergibt, er ist also bei jeder Installation anders. Der Slug wird nur für den Knopf
   „Daten aktualisieren" gebraucht (Add-on-Neustart); die Seiten laufen auch ohne ihn.

   Registrierung in der `configuration.yaml`:

   ```yaml
   lovelace:
     dashboards:
       wolf-cha:
         mode: yaml
         title: Wolf CHA Insights
         icon: mdi:heat-pump
         show_in_sidebar: true
         filename: wolf_cha_dashboard.yaml
   ```

   Danach Home Assistant neu starten.
4. **Optional**: `extras/betriebsart_nr.yaml` als Package einbinden. Der Template-Sensor
   macht die Betriebsart (270050) zur Zahl, damit sie in VictoriaMetrics landet; »Taktung«
   erkennt Abtauungen dann direkt statt über die Ersatzregel „Heizleistung < 0".

**Browser-Cache**: Home Assistant liefert `/local/` mit langem Cache aus. Nach einem
Add-on-Update in der Dashboard-YAML die Zahl hinter `?v=` hochsetzen.

## Optionen

| Option | Bedeutung | Standard |
|---|---|---|
| `vm_url` | Adresse von VictoriaMetrics (lesend), z. B. `http://192.0.2.10:8428` | – |
| `entity_prefix` | gemeinsamer Anfang der Wolf-Entitäten: `sensor.<präfix>_cha_0x3_…` | `wolfcha07` |
| `interval_minutes` | Abstand der Report-Läufe (Wirkung, Taktung) | `60` |
| `anlagenkonfiguration` | Wolf-Anlagenkonfiguration (WP001 / 270067): `11` = direkter Heizkreis, `12` = Mischerkreis. Bestimmt, welche Heizkurve in »Taktung« die Schaltlinien liefert | `12` |
| `konfig12_ab` | bei einem Wechsel von 11 auf 12: Zeitpunkt (ISO, z. B. `2026-11-07T11:48:00+01:00`); davor rechnet »Taktung« mit Konfig 11 | leer = immer 12 |
| `native_zaehler_ab` | erst ab hier liegen Verdichterstarts/-stunden (270025/270027) in VictoriaMetrics; davor rekonstruiert das Add-on die Takte aus der Verdichterfrequenz | leer = immer vorhanden |
| `betriebsart_entity` | Template-Sensor aus `extras/betriebsart_nr.yaml` (ohne `_value`) | `sensor.wolf_cha_betriebsart_nr` |
| `raeume` | Referenzräume für »Wirkung je Tag«, je Raum `name`, `ist`, `soll` (Entitäts-IDs, die in VictoriaMetrics liegen) | keine |
| `umstellungen` | eigene Regler-Umstellungen, je Eintrag `zeit` (ISO mit Zeitzone) und `text`; »Wirkung je Tag« färbt die Tage danach je Phase ein | keine |

Beispiel:

```yaml
vm_url: http://192.0.2.10:8428
entity_prefix: wolfcha07
interval_minutes: 60
anlagenkonfiguration: "12"
raeume:
  - name: Wohnzimmer
    ist: sensor.temperatur_wohnzimmer
    soll: sensor.soll_temperatur_wohnzimmer
umstellungen:
  - zeit: "2026-11-03T13:46:37+01:00"
    text: "WP011 Hysterese 5->8 K"
```

## Anlagenschema

Das Schema (`wolf_cha_insights/app/anlagenschema.svg`) ist für eine bestimmte Hydraulik
gezeichnet: Wärmepumpencenter CHC-Monoblock 07/300-50S (Wolf-Schema 14.3, Trennspeicher
PU-50), dazu ein gemischter Fußbodenheizkreis nach Anlagenkonfiguration 12. Live-Werte
hängen an Elementen mit `data-key`. Für eine andere Hydraulik lässt sich die SVG umzeichnen,
solange die `data-key`-Attribute bleiben.

Die Produktfotos im Schema stammen von Wolf und fallen nicht unter die MIT-Lizenz dieses
Repositorys.

## Aufbau

```
repository.yaml              Add-on-Repository für den Supervisor
wolf_cha_insights/           das Add-on
  config.yaml                Name, Version, Optionen
  Dockerfile, requirements.txt
  app/
    run.py                   Einstieg: Seiten schreiben, Live-Thread, Report-Schleife
    config.py                Metriknamen, Schwellen, Optionen
    vm_client.py             MetricsQL-Abfragen (nur lesend)
    schema_live.py           Live-Werte → anlagenschema_data.json (jede Minute)
    anlagenschema_html.py    erzeugt anlagenschema.html aus anlagenschema.svg
    werte_html.py            erzeugt werte.html und einstellungen.html
    wirkung_tag.py           Report »Wirkung je Tag«
    hysterese.py             Report »Taktung«
    neue_auswertung.py, takt_rekonstruktion.py, bundle.py   gemeinsame Bausteine
dashboard/wolf_cha_dashboard.yaml   Dashboard-Vorlage
extras/betriebsart_nr.yaml          optionaler Template-Sensor
tests/                              pytest, ohne Netz
```

## Entwickeln

```bash
python3 -m venv .venv
.venv/bin/pip install -r wolf_cha_insights/requirements.txt pytest
.venv/bin/python -m pytest -q tests
```

Ein Lauf außerhalb von Home Assistant: Optionen als JSON-Datei anlegen und über
`WOLF_OPTIONS` übergeben, dann z. B.
`python wolf_cha_insights/app/wirkung_tag.py --period woche --out ausgabe/`.

## Lizenz

MIT, siehe [LICENSE](LICENSE).
