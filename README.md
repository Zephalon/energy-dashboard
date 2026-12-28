# Energy Dashboard: Solar (SAX Power) + Wärmepumpe (Vaillant)

Kleine, passwortgeschützte Flask-App für das eigene Zuhause. Sie holt Tageswerte einer SAX-Power-Speicheranlage und einer Vaillant-Wärmepumpe (myVAILLANT), speichert sie in SQLite und zeigt sie nach Monaten gruppiert mit Kennzahlen und Diagrammen an.

> **Hinweis:** Beide Schnittstellen sind inoffiziell und nicht von SAX Power oder Vaillant unterstützt. Sie können sich jederzeit ändern. Das Projekt steht in keiner Verbindung zu den Herstellern.

![Übersicht mit Kennzahlen und Monatstabelle](docs/screenshots/uebersicht.png)

<p>
  <img src="docs/screenshots/verlauf.png" width="32%" alt="Verlauf in der Tagesansicht">
  <img src="docs/screenshots/prognosen.png" width="32%" alt="Prognosen: Heizbedarf nach Außentemperatur">
  <img src="docs/screenshots/energieausweis.png" width="32%" alt="Fiktiver Energieausweis">
</p>

*Screenshots mit erfundenen Demo-Daten (siehe [Demo-Daten und Screenshots](#demo-daten-und-screenshots)).*

## Features

- Übersicht nach Monaten oder Tagen für die letzten 12 Monate, die letzten 30 Tage oder einen taggenau wählbaren Zeitraum mit Kennzahlen (Hausverbrauch, Arbeitszahl, Autarkie, Eigenverbrauch …)
- Diagramme (Chart.js) für den gewählten Zeitraum
- Wettervergleich: Außentemperatur, Heizgradtage und Globalstrahlung des Zeitraums gegen dieselben Kalendertage der letzten fünf vollständigen DWD-Jahre, als Skala in der Übersicht und als gestrichelte Linie im Verlauf
- Prognosen: täglicher Heizbedarf (Wärme und WP-Strom) für +20 … −15 °C Außentemperatur, abgeleitet aus Tagesdaten und DWD-Temperaturen, dazu ein typisches Jahr mit WP-Strom, Wärme und PV-Erzeugung je Monat
- Energieausweis: fiktiver Verbrauchsausweis mit Effizienzklasse, modelliert für ein typisches Wetterjahr
- Synchronisation per HTTP-Endpoint oder CLI, mit Max-Alter pro Quelle und Datei-Lock
- Ein Benutzer, PBKDF2-Passwort-Hash, CSRF-Schutz, Login-Sperre, strikte Security-Header
- Kurzreport per Link teilen: Basis-Werte der letzten 12 Monate und Effizienzklasse, ohne Login einsehbar, 30 Tage gültig, jederzeit widerrufbar
- Läuft ohne venv auf Shared Hosting mit Phusion Passenger (z. B. Plesk)

## Projektstruktur

```
passenger_wsgi.py      Einstieg für Phusion Passenger (bindet optional packages/ ein)
manage.py              CLI: sync, backfill, bridge, battery, hash-password
build.sh               Baut ein Upload-Bundle mit Linux-Wheels nach build/
requirements.txt
requirements-bridge.txt  Zusätzlich für die MQTT-Brücke
Dockerfile, compose.yaml Container der MQTT-Brücke
.env.example           Vorlage für die Konfiguration
app/
  __init__.py          App-Factory, Security-Header
  settings.py          Konfiguration aus .env
  auth.py              Login, Logout, CSRF, Login-Sperre, Freigabe-Links
  errors.py            Lesbare Fehlertexte der Quellen
  db.py                SQLite: daily(day, source, metric, kwh), meters, sync_state, login_failures
  plants.py            Weitere Solaranlagen: Zählerstände der Brücke annehmen
  sync.py              Sync mit Max-Alter pro Quelle + Datei-Lock
  bridge.py            MQTT-Brücke: Live-Werte von Wärmepumpe und Akku, nimmt auf Wunsch Befehle an
  control.py           Befehle der Brücke mit festen Grenzen
  battery.py           Akkuwerte der Brücke: Modbus zuerst, SAX-Cloud füllt Lücken, Leistungen nie gemischt
  automation.py        Automatiken der Brücke: Warmwasser nach Solarertrag, Räume wärmer bei Solarüberschuss
  metrics.py           Monatsaggregation, abgeleitete Kennzahlen, Spalten- und Chartdefinition
  views.py             Übersicht (/), Prognosen (/prognosen), Energieausweis (/energieausweis) und Sync-Endpoint (/sync)
  forecast.py          Heizkennlinie: Heizwärme und WP-Strom über der Außentemperatur
  climate.py           Wettervergleich: Mittel der DWD-Vergleichsjahre, Abweichung des Zeitraums
  certificate.py       Energieausweis: typisches Jahr, Kennwerte je m², Effizienzklasse
  sources/sax.py       SAX-Power-API
  sources/sax_modbus.py  SAX-Speicher per Modbus TCP im Heimnetz, nur lesend
  sources/vaillant.py  myVAILLANT über myPyllant
  sources/dwd.py       Tagesmitteltemperatur und Globalstrahlung (DWD) über Bright Sky
  templates/           Jinja + Tailwind (CDN)
  static/theme.css     Design-Tokens und Look (überschreibt die Tailwind-Palette)
  static/fonts/        Rajdhani (SIL OFL 1.1), lokal eingebunden
  static/chart-theme.js  Gemeinsames Chart-Styling aus den CSS-Tokens
  static/charts.js     Diagramme (Chart.js, CDN)
  static/forecast.js   Diagramme der Prognosen-Seite
  static/range.js      Von/Bis-Auswahl (hält Von ≤ Bis)
  static/live.js       Umschalter ohne Neuladen (Energieausweis): tauscht die Werte per fetch, Zahlen zählen hoch/runter
tools/                 Nur lokal, nicht im Bundle
  house_svg.py         Erzeugt die Hauszeichnung im Energieausweis aus einem 3D-Modell
  demo_data.py         Demo-Datenbank mit erfundenen Werten plus passende .env
  screenshots.py       Rendert die README-Screenshots aus Demo-Daten nach docs/screenshots/
docs/screenshots/      Screenshots für die README
```

Laufzeitdaten (`data/`, `.env`) und Build-Artefakte (`build/`) sind nicht im Repository.

## Voraussetzungen

- Python >= 3.10 (wegen [myPyllant](https://github.com/signalkraft/myPyllant))
- Zugangsdaten für SAX Power (inkl. Seriennummer) und/oder myVAILLANT. Eine Quelle ist nur aktiv, wenn ihre Zugangsdaten gesetzt sind.

## Lokal starten

```bash
python3 -m venv .venv
.venv/bin/pip install -r requirements.txt
cp .env.example .env             # ausfüllen
.venv/bin/python manage.py hash-password
.venv/bin/python manage.py backfill --from 2026-01
COOKIE_SECURE=false .venv/bin/flask --app passenger_wsgi:application run
```

### Lokal testen mit echten Daten

Schneller als ein Backfill: `data/energy.sqlite` vom Server nach `data/` kopieren. Für den Login reicht ein temporärer Hash als Umgebungsvariable. Er hat Vorrang vor der `.env`, die bleibt unverändert:

```bash
APP_PASSWORD_HASH="$(.venv/bin/python -c 'from werkzeug.security import generate_password_hash as g; print(g("local-test"))')" \
COOKIE_SECURE=false .venv/bin/flask --app passenger_wsgi:application run --port 5055
# Login unter http://127.0.0.1:5055 mit Passwort local-test
```

Browser-Checks (Diagramme, JS-Fehler, Screenshots) laufen mit Playwright, installiert nur in der `.venv`, nicht in `requirements.txt`:

```bash
.venv/bin/pip install playwright && .venv/bin/python -m playwright install chromium
```

### Demo-Daten und Screenshots

Ohne Zugang zu echten Daten lässt sich die App mit erfundenen Werten starten. `tools/demo_data.py` legt eine SQLite-Datenbank (Wetter ab 2021, Haus- und WP-Daten ab 11.2025, jeweils bis gestern) und eine passende `.env` in einem beliebigen Ordner an. Die Zugangsdaten darin sind Platzhalter, Seitenaufrufe synchronisieren ohnehin nie.

```bash
.venv/bin/python tools/demo_data.py /tmp/energy-demo
ENV_FILE=/tmp/energy-demo/.env FLASK_SKIP_DOTENV=1 .venv/bin/flask --app passenger_wsgi:application run --port 5055
# Login unter http://127.0.0.1:5055 mit Passwort demo
```

`FLASK_SKIP_DOTENV=1` ist nötig, weil `flask run` sonst zuerst die echte `.env` aus dem Projektordner lädt und deren Werte Vorrang haben.

Die Screenshots oben erzeugt `tools/screenshots.py` (braucht Playwright, siehe oben). Das Skript baut die Demo-Daten in einem temporären Ordner, startet die App auf einem freien Port, meldet sich an und speichert je Seite den ersten Bildschirm (1280 × 900, doppelte Auflösung) nach `docs/screenshots/`. Fehler oder Warnungen in der Browser-Konsole lassen es mit Exit-Code 1 abbrechen.

```bash
.venv/bin/python tools/screenshots.py
```

## Konfiguration

Alle Einstellungen kommen aus `.env` (siehe [`.env.example`](.env.example)). Pflicht für die Web-App sind `SECRET_KEY` und `APP_PASSWORD_HASH`, für `/sync` zusätzlich `SYNC_TOKEN`.

```bash
python3 -c "import secrets; print(secrets.token_urlsafe(32))"   # SECRET_KEY / SYNC_TOKEN
python manage.py hash-password                                  # APP_PASSWORD_HASH
```

## CLI

```bash
python manage.py sync [--source sax|vaillant|dwd] [--force]
python manage.py backfill --from YYYY-MM [--to YYYY-MM] [--source sax|vaillant|dwd]
python manage.py bridge [--once]
python manage.py battery
python manage.py hash-password
```

## Aktualisierung ohne Cron

- Seitenaufrufe synchronisieren nie, aktualisiert wird nur über `/sync`, `manage.py sync` oder „Jetzt synchronisieren“ im Profilmenü.
- Der Menüpunkt fragt auch Quellen ab, deren Max-Alter noch nicht erreicht ist, aber jede höchstens einmal pro Stunde (`MANUAL_MAX_AGE` in `sync.py`). Das schützt vor den Abruflimits der Anbieter.
- Ein externer Scheduler (z. B. [cron-job.org](https://cron-job.org)) ruft regelmäßig `GET /sync?token=<SYNC_TOKEN>` auf, alternativ mit Header `X-Sync-Token`.
- Jede Quelle wird höchstens einmal pro Stunde abgefragt (`SAX_MAX_AGE_HOURS`, `VAILLANT_MAX_AGE_HOURS`). Das Max-Alter zählt ab dem letzten Versuch, auch Fehlschläge hämmern also nicht.
- Backfill per HTTP: `/sync?token=…&from=2025-01&source=sax`. Für Vaillant lieber per CLI, da es wegen der Pausen zwischen den Blöcken lange dauert.

## Deployment (Passenger, z. B. Plesk)

Auf vielen Shared-Hostern gibt es kein venv. `passenger_wsgi.py` hängt stattdessen einen hochgeladenen `packages/`-Ordner in den Modul-Suchpfad.

1. **Python-Version prüfen.** Per SSH `python3 --version`. Der Build zielt standardmäßig auf 3.11, für eine andere Version `TARGET_PYTHON=3.12 ./build.sh`.
2. **Bauen.** Lokal `./build.sh` ausführen. Beim ersten Lauf legt das Skript unter `.cache/build-venv/` eine eigene Umgebung mit aktuellem pip an. Ergebnis ist `build/` mit `app/`, `packages/` (Linux-x86_64-Wheels), leerem `public/` und `tmp/restart.txt`. `.env` und `data/` sind bewusst nicht enthalten.
3. **Hochladen.** Den Inhalt von `build/` in einen Ordner außerhalb des Webroots legen, z. B. `~/energie/`. Beim ersten Mal `.env` (aus `.env.example`) dort anlegen und `chmod 600 .env` setzen. `data/` entsteht von selbst.
4. **Passenger-App** anlegen: Anwendungsstamm `~/energie`, Startdatei `passenger_wsgi.py`, Dokumentenstamm `~/energie/public`.
5. **HTTPS** aktivieren und auf HTTPS umleiten. Das Session-Cookie ist `Secure`, ohne HTTPS klappt der Login nicht.
6. **Historie laden:** `python3 manage.py backfill --from 2026-01`.
7. **Scheduler** einrichten (Cron, falls verfügbar, sonst cron-job.org, siehe oben).

Nach Code-Änderungen startet Passenger die App neu, wenn `tmp/restart.txt` im App-Root angefasst wird (`mkdir -p tmp && touch tmp/restart.txt`).

## MQTT-Brücke (Live-Werte, z. B. für Node-RED)

`manage.py bridge` fragt die Wärmepumpe alle 30 Minuten ab und sendet die Live-Werte an einen MQTT-Broker. Sie läuft getrennt von der Web-App, braucht weder deren Datenbank noch Login und liest standardmäßig nur. Befehle nimmt sie erst mit `VAILLANT_CONTROL=true` an, siehe [Steuern](#steuern).

| Topic | Inhalt |
| --- | --- |
| `vaillant/state` | Werte der letzten erfolgreichen Abfrage: `updated` (UTC), `connected`, `mode` (`STANDBY`, `HEATING`, `DHW`, `COOLING`), `power` in W (alle Wärmeerzeuger), `heater_power` in W (Anteil des Heizstabs), `outdoor_temperature`, `water_pressure`, dazu je Eintrag `circuits` (Vorlauf), `hot_water` und `zones` (Räume, mit `override_until`, solange eine Temperatur auf Zeit gilt). `null` = liefert der Regler nicht. Retained |
| `vaillant/bridge` | `online` (setzt der Broker auf `false`, wenn die Brücke ausfällt) und `error` der letzten Abfrage, `control` mit den Grenzen für Befehle oder `null`, wenn die Steuerung aus ist. Retained |

Mit Docker, neben einem vorhandenen Broker-Container. In der `.env` genügen `VAILLANT_USER`, `VAILLANT_PASSWORD` und `MQTT_HOST` (Name des Broker-Containers):

```bash
docker compose build
docker compose run --rm vaillant-bridge python manage.py bridge --once   # Test: zeigt die Werte, sendet nichts
docker compose up -d
```

Das Docker-Netz des Brokers heißt in `compose.yaml` standardmäßig `iotstack_default`, ein anderes setzt `MQTT_NETWORK` in der `.env`. Die `.env` muss dem Benutzer mit der ID 1000 gehören. Ohne Docker: `pip install -r requirements-bridge.txt`, dann `python manage.py bridge`.

**Abruflimit:** Vaillant sperrt Konten bei zu vielen Abfragen vorübergehend, Grenzen sind nicht dokumentiert. Eine Abfrage kostet 5 API-Anfragen, die Anmeldung einmalig weitere. Der Abstand (`VAILLANT_LIVE_MINUTES`) beträgt mindestens 10 Minuten, nach Fehlern verdoppelt er sich bis auf 6 Stunden. Läuft die Web-App mit demselben Konto, dort `VAILLANT_MAX_AGE_HOURS=20` setzen, damit sie nur noch einmal täglich abfragt.

### Akkuwerte (SAX)

Mit `SAX_MODBUS_HOST` (IP-Adresse des Speichers im Heimnetz) liest die Brücke zusätzlich jede Minute den Akku und sendet die Werte retained an `sax/state`. Sie liest nur und schreibt nie in den Speicher.

**Modbus geht immer vor.** Was der Speicher dort nicht liefert, ergänzt die SAX-Cloud, sofern `SAX_EMAIL`, `SAX_PASSWORD` und `SAX_SERIAL` gesetzt sind. `sources` nennt zu jedem Wert die Herkunft.

**Ausnahme: PV, Netz und Akku kommen immer aus derselben Quelle.** Liefert Modbus kein `pv_power`, stammen alle drei Leistungen aus der letzten Cloud-Meldung. Gemischt lägen die Messwerte bis zu einer halben Minute auseinander, und der Hausverbrauch wäre bei wechselnder Sonne um Tausende Watt falsch. Dafür sind die Leistungen bis zu anderthalb Minuten alt (`cloud_updated`). Fehlt die Cloud, bleiben Netz und Akku per Modbus, `pv_power` und `house_power` entfallen.

| Werte | Modbus | Cloud |
| --- | --- | --- |
| `soc`, `status` | jede Firmware | Ersatz, wenn der Speicher nicht antwortet |
| `battery_power`, `grid_power` | jede Firmware | Vorrang, solange auch `pv_power` von hier kommt |
| `pv_power` | erweitert, mit Smartmeter ADW200 | jede Minute (`SAX_LIVE_MINUTES`) |
| `errors` (Liste, leer = alles in Ordnung) | erweitert | ja |
| `temperature`, `cell_voltage_mv`, `capacity_wh`, `charge_available`, `discharge_available`, `soc_min`, `soc_max`, `grid_frequency`, `grid_power_l1` bis `l3`, `firmware` | erweitert | nein |
| `cycles` | nein | ja, mit PV per Modbus nur noch stündlich |

- Leistungen in W, positiv = Fluss ins Haus (Netzbezug, Akku entladen). `pv_power` ist der Messwert des Speichers.
- `house_power` ist der Hausverbrauch: PV + Netz + Akku. Ein größeres `SAX_LIVE_MINUTES` macht ihn nur älter, nicht ungenauer. Anlagen, die der Speicher nicht misst (etwa Balkonkraftwerke), fehlen in `pv_power` und lassen den Hausverbrauch zu klein erscheinen. Dann ihre Leistung zu `pv_power` addieren und den Hausverbrauch neu berechnen, weil `house_power` nie unter 0 fällt.
- `updated` ist die Zeit der Modbus-Abfrage, `cloud_updated` die letzte Meldung des Speichers an die Cloud (beide UTC). Cloud-Werte verfallen fünf Abfrageabstände nach dieser Meldung. Fehlt `updated`, antwortet der Speicher nicht per Modbus.
- Die Brücke hält eine einzige Modbus-Verbindung offen, weil der Speicher beendete Verbindungen auf seiner Seite nicht schließt. Aus demselben Grund `manage.py battery` nicht in einer Schleife aufrufen.
- „Erweitert“ heißt: Firmware ab Master V61 / Gateway V54 und `SAX_MODBUS_EXTENDED=true`. Updates gibt es beim SAX-Kundendienst. Vorher ausgeschaltet lassen, weil ältere Speicher auf diese Abfrage nicht antworten.

Test ohne MQTT und ohne Vaillant-Abfrage: `python manage.py battery`

### Weitere Solaranlagen

Der Speicher misst nur die Anlage, die an ihm hängt. Balkonkraftwerke und andere Anlagen fehlen dann in der PV-Erzeugung, und der Hausverbrauch fällt zu niedrig aus. Hängen sie an Messsteckdosen, die per MQTT einen Zählerstand senden (Feld `energy` in kWh, etwa über Zigbee2MQTT), meldet die Brücke diese Zählerstände stündlich an die Web-App:

| Wo | Einstellung | Bedeutung |
| --- | --- | --- |
| Web-App | `INGEST_TOKEN` | Geheimnis für die Meldungen, ohne ist die Adresse `/ingest` geschlossen |
| Brücke | `INGEST_URL` | Adresse der Web-App, z. B. `https://example.org/ingest`, nur mit `https://` |
| Brücke | `INGEST_TOKEN` | dasselbe Geheimnis |
| Brücke | `PLANT_METERS` | `name=topic`, mehrere mit Komma: `balkon=zigbee2mqtt/steckdose_1,garage=zigbee2mqtt/steckdose_2` |

- Die Web-App rechnet aus den Zählerständen den Ertrag je Tag und Anlage (`plant_<name>` der Quelle `plants`). Der Tag ist der, an dem die Meldung ankommt.
- Die erste Meldung setzt nur den Startwert. Fällt die Brücke aus, landet der Ertrag der Zwischenzeit am Tag der nächsten Meldung, verloren geht nichts.
- Ein Zählerstand unter dem letzten gilt als Neustart des Zählers bei 0.
- Namen: Kleinbuchstaben, Ziffern und `_`, höchstens 8 Anlagen.
- PV-Erzeugung, Hausverbrauch, Autarkie und Eigenverbrauch rechnen ab dem ersten gemeldeten Tag mit der Summe aller Anlagen. Die Übersicht zeigt dann zusätzlich die Erzeugung nach Anlage.

### Steuern

Mit `VAILLANT_CONTROL=true` nimmt die Brücke JSON-Befehle auf `vaillant/set` an und antwortet auf `vaillant/result` mit `{"id", "ok", "message"}`. Die `id` ist frei wählbar und kommt mit der Antwort zurück.

| `action` | Weitere Felder | Wirkung |
| --- | --- | --- |
| `room_override` | `temperature` 16–25 °C in 0,5er-Schritten, `hours` 1–24 | Raumtemperatur auf Zeit, danach gilt wieder das Programm |
| `room_program` | | Sofort zurück zum Programm |
| `hot_water_boost` | | Warmwasser schnell aufheizen, bis zum Soll |
| `hot_water_stop` | | Aufheizen beenden |
| `hot_water_setpoint` | `temperature` 45–65 °C | Solltemperatur dauerhaft ändern, nur bei ausgeschalteter Automatik |
| `auto_on`, `auto_off` | | [Warmwasser-Automatik](#warmwasser-automatik) schalten, anfangs aus |
| `auto_minimum` | `temperature` 35–47 °C | Minimale Temperatur der Warmwasser-Automatik, anfangs 40 °C |
| `room_auto_on`, `room_auto_off` | | [Raum-Automatik](#raum-automatik) schalten, anfangs aus |

```bash
mosquitto_pub -t vaillant/set -m '{"id": 1, "action": "room_override", "temperature": 21.5, "hours": 3}'
```

- Die Grenzen stehen in `app/control.py` und gelten für jeden Absender. Heizkurve, Betriebsarten und Zeitprogramme fehlen absichtlich, weil dort ein falscher Wert unbemerkt bestehen bliebe.
- Befehle nie mit `retain` senden, die Brücke ignoriert solche. Höchstens 12 Befehle pro Stunde, jeder kostet etwa 8 API-Anfragen.
- Wer auf den Broker zugreifen kann, kann schalten. Der Broker gehört deshalb nicht ins Internet und bekommt am besten eine Anmeldung.
- Die Brücke bedient den ersten Raum und den ersten Speicher der Anlage.
- Über 60 °C besteht an der Zapfstelle Verbrühungsgefahr, wenn kein Thermostatmischer eingebaut ist.

### Warmwasser-Automatik

Nach jeder Abfrage prüft die Brücke zwei Regeln. Alle Werte beider Automatiken stehen als Konstanten oben in `app/automation.py`.

- **Soll nach Solarertrag:** 55 °C bis 10 kWh erwartetem Tagesertrag, 65 °C ab 30 kWh, dazwischen linear. Höchstens das, was die Anlage erlaubt. Ohne aktuelle Prognose (älter als 6 Stunden) gelten 55 °C.
- **Schnell aufheizen:** Unter der minimalen Temperatur (anfangs 40 °C, Befehl `auto_minimum`) wird sofort auf 5 °C darüber geheizt, auch außerhalb der Warmwasser-Zeiten. Innerhalb der Warmwasser-Zeiten heizt der Regler ohnehin. Bricht jemand das Aufheizen ab, pausiert es 2 Stunden.
- **Ende des Aufheizens:** Das Soll bleibt unverändert, die Anlage würde also bis 55 °C heizen. Die Automatik bricht vorher ab und fragt dafür so lange alle 10 Minuten ab (höchstens 2 Stunden). Der Speicher kann deshalb etwas wärmer werden als 5 °C über dem Minimum. Ein niedrigeres Soll wäre keine Lösung: Die Anlage heizt erst, wenn der Speicher um die Schalthysterese des Reglers (z. B. 7 K) unter dem Soll liegt. Ist der Speicher nach 45 Minuten nicht wärmer, steht das in `message`.
- Geprüft wird sonst bei jeder Abfrage, also alle `VAILLANT_LIVE_MINUTES`. Bis zum Aufheizen kann der Speicher deshalb etwas unter die minimale Temperatur fallen.

Die Prognose liefert ein anderes Programm, z. B. Node-RED, mindestens alle 6 Stunden auf `vaillant/forecast`:

```json
{"kwh": 14.2, "updated": "2026-06-01T08:00:00Z"}
```

Den Stand zeigt `vaillant/auto` (retained): `enabled`, `message`, `minimum`, `quick`, `quick_since`, `quick_from` und `retry_after`, unter `room` den der Raum-Automatik. Damit überlebt die Automatik auch einen Neustart, der Broker muss gespeicherte Nachrichten also behalten. Ist die Warmwasserbereitung an der Anlage ausgeschaltet oder im Urlaubsmodus, greift die Automatik nicht ein. Änderungen am Soll in der myVAILLANT-App überschreibt sie bei der nächsten Abfrage.

### Raum-Automatik

Speist die PV-Anlage ein, hebt die Brücke die Raumtemperatur stufenweise an und speichert so Überschuss als Wärme im Haus. Weil der Akku vorher lädt, zählt nur, was wirklich ins Netz geht.

| Einspeisung | Anhebung | Bleibt bestehen bis |
| --- | --- | --- |
| ab 1000 W | +1 °C | unter 200 W |
| ab 2000 W | +2 °C | unter 1200 W |
| ab 3000 W | +3 °C | unter 2200 W |

- Der Abstand zwischen Ein- und Ausschaltwert ist nötig, weil die Wärmepumpe einen Teil des Überschusses selbst verbraucht. Mehr als 25 °C stellt die Brücke nie ein.
- **Nur im Heizbetrieb:** In den letzten 12 Stunden muss ohne Anhebung geheizt worden sein. Bei Kühlung, Urlaub oder ausgeschalteter Heizung passiert nichts.
- **Das Zeitprogramm bleibt unverändert.** Die Anhebung ist eine Temperatur auf Zeit (3 Stunden, wird bei Bedarf verlängert). Fällt die Brücke aus, kehrt der Regler von selbst zum Programm zurück.
- **Von Hand geht vor:** Eine selbst eingestellte Temperatur bleibt unangetastet. Wer die Anhebung beendet, hat bis Mitternacht Ruhe.

Den Überschuss liefert ein anderes Programm auf `vaillant/surplus`, am besten als Mittel über 15 Minuten. Negativ bedeutet Netzbezug, nach 30 Minuten ohne neuen Wert endet die Anhebung:

```json
{"w": 1850, "updated": "2026-10-01T11:00:00Z"}
```

Unter `room` in `vaillant/auto` stehen `raised` (Anhebung in °C), `base` (Soll laut Programm), `temperature` (eingestellt) und `until`.

## Kennzahlen

| Kennzahl | Formel |
| --- | --- |
| Hausverbrauch | PV + Netzbezug − Einspeisung + Akku entladen − Akku laden |
| WP-Strom | Heizen + Warmwasser + Kühlung |
| ohne WP | Hausverbrauch − WP-Strom |
| Wärme erzeugt | Heizen + Warmwasser, ohne Kühlung (Fallback: Strom + Umweltenergie derselben Modi) |
| Arbeitszahl | Wärme erzeugt / WP-Strom für Heizen + Warmwasser |
| WP-Strom nach Nutzung | Strom je Modus im Zeitraum und Anteil am WP-Strom |
| WP-Anteil | WP-Strom / Hausverbrauch |
| Autarkie | 1 − Netzbezug / Hausverbrauch |
| Eigenverbrauch | (PV − Einspeisung) / PV, ohne PV-Erzeugung 100 % |
| Ø pro Tag | Summe im Zeitraum / Tage mit Daten (SAX, für WP-Strom Vaillant) |
| Ø Stromkosten pro Monat | Ø pro Tag × 365,25 / 12 × `ELECTRICITY_PRICE` (ohne Grundgebühr) |
| Heizenergie pro m² | WP-Strom bzw. erzeugte Wärme für Heizen + Warmwasser im Zeitraum / `HOUSE_AREA_M2` |

Die Statistik bezieht sich auf den gewählten Zeitraum. Ohne `ELECTRICITY_PRICE` bzw. `HOUSE_AREA_M2` entfällt die jeweilige Karte.

PV ist der SAX-Wert plus die [weiteren Solaranlagen](#weitere-solaranlagen), sofern welche gemeldet werden. Angezeigt werden Monate ab `DISPLAY_FROM` in `app/metrics.py`, den Zeitraum wählt man taggenau über Von/Bis (`/?from=2026-09-15&to=2026-11-30`, ganze Monate auch als `/?from=2026-05&to=2026-11`), höchstens bis gestern, weil der laufende Tag unvollständig ist. Daneben gibt es zwei Schnellauswahlen: die letzten 12 kompletten Monate mit Daten (Standard, `DEFAULT_MONTHS`) und die letzten 30 Tage bis einschließlich gestern (`/?days=30`, `RECENT_DAYS`).

Bis `TABLE_MAX_DAYS` (60) Tage listet die Tabelle einzelne Tage, darüber Monate. Ein Klick auf einen Monat öffnet dessen Tage. Angeschnittene Monate enthalten nur die Tage im Zeitraum und sind entsprechend beschriftet (z. B. `15.–30.09.2026`).

Die Diagramme lassen sich zwischen Monats- und Tageswerten umschalten. Bei Zeiträumen bis `DAILY_MAX_MONTHS` (3) Monaten sind die Tage vorausgewählt. Die Tagesansicht lässt den laufenden, unvollständigen Tag weg.

## Prognosen

`/prognosen` setzt die tägliche Heizenergie (nur Modus Heizen, ohne Warmwasser und Kühlung) ins Verhältnis zur Tagesmitteltemperatur. Die Temperaturen kommen aus DWD-Daten über [Bright Sky](https://brightsky.dev) für `LATITUDE`/`LONGITUDE` und werden wie die anderen Quellen per Sync in SQLite gespeichert (Metriken `temp_mean` in °C und `irradiation` in kWh/m² pro Tag, Quelle `dwd`). Historie nachladen: `python manage.py backfill --from 2026-01 --source dwd`.

Darunter zeigt „Typisches Jahr nach Monaten“ WP-Strom und Wärme (Heizung + Warmwasser, Datenbasis wie der Energieausweis) sowie die PV-Erzeugung je Monat. PV kommt aus `app/solar.py`: Ertragsfaktor (kWh PV je kWh/m² Globalstrahlung) je Messmonat mit mindestens 14 Tagen, nach Sonnenstand interpoliert und außerhalb der gemessenen Monate konstant, angewendet auf die Einstrahlung der Wetterjahre. Für die Einstrahlung einmalig die DWD-Historie neu laden, lokal und auf dem Server: `python manage.py backfill --from 2021-01 --source dwd`.

Als vollständig gelten nur Tage vor dem letzten erfolgreichen Sync jeder Quelle (`sync.complete_before`). Ein Tag, der nur bis zur Sync-Uhrzeit Daten hat, verfälscht sonst Kennlinie und PV-Faktor.

| Größe | Modell |
| --- | --- |
| Wärme pro Tag | Steigung × max(0, Heizgrenze − Tagesmittel). Heizgrenze per Suche zwischen 8 und 22 °C, Steigung per kleinster Quadrate über alle Tage im Zeitraum |
| Arbeitszahl | Kehrwert (Strom je kWh Wärme) als lineare Regression über die Außentemperatur, Heiztage ab 2 kWh, gewichtet nach Wärme, begrenzt auf 1 … max. gemessener Wert |
| Strom pro Tag | Wärme / Arbeitszahl |

Werte außerhalb der gemessenen Temperaturen sind extrapoliert (im Diagramm gestrichelt). Für eine Prognose braucht es mindestens 10 Heiztage. Standard sind wie in der Übersicht die letzten 12 kompletten Monate (sofern vorhanden), über Von/Bis lassen sich auch ältere Tage und der laufende Monat bis gestern wählen. Das Diagramm zeigt +20 bis −15 °C, die Tabelle +15 bis −15 °C in 3-K-Schritten.

## Energieausweis

`/energieausweis` zeigt einen fiktiven Ausweis im Aufbau eines Verbrauchsausweises (kein amtliches Dokument nach GEG). Bewertet werden Heizung und Warmwasser für ein typisches Jahr, Kühlung wird nur ausgewiesen.

| Größe | Modell |
| --- | --- |
| Heizung | Heizkennlinie der Prognosen über alle Messtage, angewendet auf die DWD-Tagesmittel der letzten 5 vollständigen Kalenderjahre (`WEATHER_YEARS`), Mittelwert der Jahre |
| Warmwasser | Tagesmittel der Messtage × 365 |
| Endenergie | WP-Strom für Heizung + Warmwasser / `HOUSE_AREA_M2`, bestimmt die Klasse (A+ bis H nach GEG Anlage 10) |
| Primärenergie | Endenergie × 1,8 (Netzstrom nach GEG, ohne Abzug für eigenen PV-Strom) |
| CO₂ | Endenergie × 0,56 kg/kWh |

Die Seite braucht `HOUSE_AREA_M2`, mindestens 10 Heiztage und Temperaturen für mindestens ein vollständiges Kalenderjahr. Einmalig nachladen, lokal und auf dem Server: `python manage.py backfill --from 2021-01 --to 2025-12 --source dwd` (Zeitraum an das aktuelle Jahr anpassen). Die Spanne zwischen den Wetterjahren und der Anteil extrapolierter Heizwärme (Tage kälter als der kälteste Messtag) stehen unter „Erläuterungen zum Verfahren".

Mit PV-Daten (SAX) lässt sich der eigene PV-Strom abziehen, Standard ist „Ohne PV". Der PV-Ertrag kommt aus dem PV-Modell der Prognosen. Endenergie, Primärenergie, CO₂ und Stromkosten rechnen dann mit dem verbleibenden Strom.

| Umschalter | Verfahren |
| --- | --- |
| PV (nach § 23), `?pv=geg` | Monatsbilanz in Anlehnung an GEG § 23: je Kalendermonat und Wetterjahr höchstens der WP-Strom für Heizung und Warmwasser, Überschüsse verfallen. Haushaltsstrom und Akku bleiben außen vor |
| PV (praxisnah), `?pv=real` | Tagesbilanz: je Tag höchstens der gesamte Hausverbrauch (WP-Strom + Ø übriger Verbrauch der Messtage) × gemessener Nutzungsgrad (selbst gedeckter Verbrauch / min(PV, Verbrauch), deckt Akkugrenzen und Verluste ab). Die Wärmepumpe erhält den PV-Strom anteilig nach ihrem Anteil am Tagesverbrauch |

Das GEG rechnet nur auf die Primärenergie des Bedarfsausweises an; der Abzug von der Endenergie (und damit die Klasse) ist eine Vereinfachung.

Stammdaten (Gebäudetyp, Adresse, Baujahre, Wohnungen) kommen nur aus der `.env`: `BUILDING_TYPE`, `BUILDING_ADDRESS`, `BUILDING_YEAR`, `BUILDING_UNITS`, `HEATING_YEAR`. Leere Werte erscheinen als „–".

Die Hauszeichnung (Makro `house` in `app/templates/_macros.html`) ist generiert. Maße, Blickwinkel, PV-Felder oder der Standort der Wärmepumpe stehen als 3D-Modell in `tools/house_svg.py`; nach einer Änderung `.venv/bin/python tools/house_svg.py` ausführen, das Skript schreibt das Makro neu.

## SAX-Felder

Werte kommen in Wh/Tag. Positiv bedeutet Fluss ins Haus, negativ aus dem Haus.

| Key | Bedeutung |
| --- | --- |
| `m2` | Netzbezug |
| `m2N` | Netzeinspeisung |
| `m4` | PV-Erzeugung |
| `m5` | Akku entladen |
| `m5N` | Akku laden |

`m5`/`m5N` wurden per Plausibilität zugeordnet (andersherum wäre über Monate mehr entladen als geladen worden).

## Sicherheit

- Ein Benutzer, das Passwort steht als PBKDF2-Hash in `.env`. Session-Cookie mit `HttpOnly`, `Secure` und `SameSite=Lax`, Gültigkeit 30 Tage.
- CSRF-Token auf allen Formularen, Sperre nach 5 Fehlversuchen in 15 Minuten pro IP.
- CSP, `X-Frame-Options: DENY`, `noindex`, `Cache-Control: no-store`.
- `/sync` ohne gültiges Token liefert 404.
- „Kurzreport teilen“ im Profilmenü erzeugt einen Link `/teilen/<Token>`, gültig `SHARE_DAYS` (30) Tage (`app/auth.py`). Wer ihn hat, sieht ohne Login nur `share.html`: Solarstrom, Verbrauch, Autarkie und Arbeitszahl der letzten 12 kompletten Monate mit Daten (wie die Übersicht im Standard), den Solarstrom pro Monat und die Effizienzklasse. Kosten, Wohnfläche, Adresse und Tageswerte (der Verbrauch verrät Abwesenheiten) fehlen bewusst. In der Datenbank steht nur der SHA-256-Hash des Tokens, der Link wird daher nur einmal angezeigt. „Freigaben beenden“ macht alle Links sofort ungültig.
