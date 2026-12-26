"""MQTT bridge: publishes live values of the heat pump and the battery and, if enabled, accepts a few commands.

Topics, all JSON:
  <prefix>/state   retained, readings of the last successful poll, "updated" is its time (UTC)
  <prefix>/bridge  retained, {"online", "error", "control"}; the broker sets online to false when the bridge dies,
                   "control" holds the limits for commands or null when they are switched off
  <prefix>/set     commands, see control.py; only subscribed with VAILLANT_CONTROL=true
  <prefix>/result  {"id", "ok", "message"} for each command
  <prefix>/auto    retained, status of the automatic rules, see automation.py; also its memory across restarts
  <prefix>/forecast  expected solar yield of today for the automation, {"kwh", "updated"}, may be retained
  <prefix>/surplus   power fed into the grid for the automation, {"w", "updated"}, negative while drawing, may be retained
  sax/state        retained, readings of the battery every minute, see battery.py; only with SAX_MODBUS_HOST

With INGEST_URL, INGEST_TOKEN and PLANT_METERS it also listens to the metering plugs of further solar plants and
reports their meter readings to the web app every hour, see plants.py.
"""

from __future__ import annotations

import asyncio
import json
import logging
from collections import deque
from contextlib import suppress
from datetime import datetime, timedelta
from functools import partial
from typing import Any, Callable
from urllib.parse import urlsplit
from zoneinfo import ZoneInfo

import requests

from . import control, plants
from .automation import Automation
from .battery import BatteryFeed
from .db import utcnow
from .settings import MIN_LIVE_MINUTES, Settings
from .sources import vaillant

log = logging.getLogger(__name__)

MAX_PAUSE = 6 * 3600  # seconds between two attempts while the API keeps failing
SETTLE_SECONDS = 10  # the cloud returns old values right after a change
RESTORE_SECONDS = 5  # the stored status of the automation arrives right after connecting, if there is one
MAX_COMMANDS_PER_HOUR = 12  # each one costs about 8 API requests
BATTERY_TOPIC = "sax/state"
BATTERY_SECONDS = 60
REPORT_SECONDS = 3600
REPORT_RETRY_SECONDS = 600
REPORT_START_SECONDS = 120  # time for every plug to send a reading after the start
LOCAL_HOSTS = {"localhost", "127.0.0.1", "::1"}


def to_json(values: dict, **options) -> str:
    return json.dumps(values, ensure_ascii=False, **options)


def _describe(exc: Exception) -> str:
    return f"{type(exc).__name__}: {exc}"[:300]


class Publisher:
    def __init__(self, settings: Settings, handlers: dict[str, Callable[[bytes, bool], None]], on_connect: Callable[[], None]):
        """handlers: full topic -> function(payload, retained). All callbacks run in the MQTT thread."""
        import paho.mqtt.client as mqtt

        self._prefix = settings.mqtt_prefix
        self._status = {"online": True, "error": None, "control": control.LIMITS if settings.vaillant_control else None}
        self._handlers = handlers
        self._on_connect = on_connect
        self._client = mqtt.Client(mqtt.CallbackAPIVersion.VERSION2, client_id="energy-dashboard-bridge")
        self._client.enable_logger(log)
        if settings.mqtt_user:
            self._client.username_pw_set(settings.mqtt_user, settings.mqtt_password)
        self._client.will_set(self._topic("bridge"), to_json({**self._status, "online": False}), qos=1, retain=True)
        self._client.on_connect = self._connected
        self._client.on_message = self._received
        self._client.connect_async(settings.mqtt_host, settings.mqtt_port)
        self._client.loop_start()  # connects and reconnects in the background

    def state(self, values: dict) -> None:
        self._publish("state", values)
        self.status(error=None)

    def status(self, **changes) -> None:
        self._status.update(changes)
        self._publish("bridge", self._status)

    def result(self, command_id: Any, ok: bool, message: str) -> None:
        log.info("Befehl %s: %s", "ausgeführt" if ok else "abgelehnt", message)
        self._publish("result", {"id": command_id, "ok": ok, "message": message}, retain=False)

    def automation(self, status: dict) -> None:
        self._publish("auto", status)

    def battery(self, values: dict) -> None:
        self._client.publish(BATTERY_TOPIC, to_json(values), qos=1, retain=True)

    def _connected(self, client, *_) -> None:
        self.status()  # the will overwrites the status whenever the connection drops
        for topic in self._handlers:
            client.subscribe(topic, qos=1)
        self._on_connect()

    def _received(self, _client, _userdata, message) -> None:
        handler = self._handlers.get(message.topic)
        if handler:  # an exception here would end the MQTT thread
            handler(message.payload, message.retain)

    def _publish(self, name: str, values: dict, retain: bool = True) -> None:
        self._client.publish(self._topic(name), to_json(values), qos=1, retain=retain)

    def _topic(self, name: str) -> str:
        return f"{self._prefix}/{name}"


class ReportError(Exception):
    """The web app did not take a report; the message says what to check."""


class MeterReport:
    """Keeps the last meter reading of each solar plant and sends them to the web app."""

    def __init__(self, settings: Settings):
        url = urlsplit(settings.ingest_url)
        if url.scheme != "https" and url.hostname not in LOCAL_HOSTS:
            raise RuntimeError("INGEST_URL muss mit https:// beginnen, sonst ist das Token mitlesbar.")
        self._url, self._token = settings.ingest_url, settings.ingest_token
        self.topics = settings.plant_meters
        self._readings: dict[str, float] = {}

    def take(self, topic: str, payload: bytes, _stored: bool) -> None:
        try:
            self._readings[self.topics[topic]] = float(json.loads(payload)["energy"])
        except (ValueError, KeyError, TypeError):
            pass  # plugs also send messages without a reading

    def send(self) -> dict | None:
        """Blocking. None while no plug has sent a reading yet."""
        if not self._readings:
            return None
        try:
            # a web app without /ingest redirects to its login page, following that would hide the reason
            response = requests.post(
                self._url, json={"meters": self._readings}, headers={plants.TOKEN_HEADER: self._token}, timeout=30, allow_redirects=False
            )
        except requests.RequestException as exc:
            raise ReportError(f"Web-App nicht erreichbar ({type(exc).__name__})") from exc
        if response.is_redirect:
            raise ReportError("Die Adresse leitet um. INGEST_URL prüfen, oder die Web-App ist zu alt und kennt /ingest noch nicht")
        if response.status_code == 404:
            raise ReportError("Abgelehnt (404). INGEST_TOKEN muss in der Web-App gesetzt und hier gleich sein, sonst INGEST_URL prüfen")
        if not response.ok:
            raise ReportError(f"Die Web-App antwortet mit Fehler {response.status_code}")
        try:
            return response.json()
        except ValueError as exc:
            raise ReportError("Unerwartete Antwort, INGEST_URL zeigt vermutlich nicht auf /ingest der Web-App") from exc


class Bridge:
    def __init__(self, settings: Settings):
        self._settings = settings
        self._interval = settings.vaillant_live_minutes * 60
        self._commands: asyncio.Queue[control.Command] = asyncio.Queue()
        self._accepted: deque[float] = deque(maxlen=MAX_COMMANDS_PER_HOUR)
        self._unavailable: str | None = "Die Brücke startet gerade."  # reason why commands are refused
        self._automation = Automation(partial(datetime.now, ZoneInfo(settings.timezone)))
        self._restored = asyncio.Event()  # until then the automation neither acts nor overwrites its stored status
        self._failures = 0

    async def run(self) -> None:
        self._loop = asyncio.get_running_loop()
        settings, handlers = self._settings, {}
        if settings.vaillant_control:
            control_handlers = {"set": self._accept, "auto": self._restore, **{name: partial(self._read, name) for name in self._automation.readings}}
            handlers = {f"{settings.mqtt_prefix}/{name}": handler for name, handler in control_handlers.items()}
        report = MeterReport(settings) if settings.ingest_url and settings.ingest_token and settings.plant_meters else None
        if report:
            handlers |= {topic: partial(report.take, topic) for topic in report.topics}
        self._publisher = Publisher(
            settings,
            {topic: partial(self._loop.call_soon_threadsafe, handler) for topic, handler in handlers.items()},
            on_connect=partial(self._loop.call_soon_threadsafe, self._loop.call_later, RESTORE_SECONDS, self._restored.set),
        )
        if self._settings.sax_modbus_host:
            self._battery = asyncio.create_task(self._watch_battery())  # keeps running while Vaillant is unavailable
        if report:
            self._report = asyncio.create_task(self._report_meters(report))
        if settings.vaillant_control:
            with suppress(asyncio.TimeoutError):
                await asyncio.wait_for(self._restored.wait(), 2 * RESTORE_SECONDS)
        while True:
            try:
                await self._session()
            except Exception as exc:  # unofficial API, anything can break
                await self._pause(_describe(exc))

    async def _watch_battery(self) -> None:
        feed, failed = BatteryFeed(self._settings), False
        while True:
            try:
                self._publisher.battery(await asyncio.to_thread(feed.read))
                failed = False
            except Exception as exc:  # consumers notice it by the age of "updated"
                if not failed:
                    log.warning("Akku nicht lesbar: %s", _describe(exc))
                failed = True
            await asyncio.sleep(BATTERY_SECONDS)

    async def _report_meters(self, report: MeterReport) -> None:
        await asyncio.sleep(REPORT_START_SECONDS)
        quiet = False  # a problem is logged once, not every time
        while True:
            try:
                result = await asyncio.to_thread(report.send)
                problem = None if result else "noch kein Zählerstand empfangen"
            except ReportError as exc:  # the next report carries the same meter readings, nothing is lost
                problem = str(exc)
            except Exception as exc:
                problem = _describe(exc)
            if not problem:
                log.info("Zählerstände gemeldet: %s", result)
            elif not quiet:
                log.warning("Zählerstände nicht gemeldet: %s. Neuer Versuch alle %d Minuten.", problem, REPORT_RETRY_SECONDS // 60)
            quiet = bool(problem)
            await asyncio.sleep(REPORT_RETRY_SECONDS if problem else REPORT_SECONDS)

    async def _session(self) -> None:
        """Polls and runs commands with one login, until the first error of the API."""
        async with vaillant.connect(self._settings) as api:
            homes = await _homes(api)
            settled = True  # False right after a change, the readings can still be old
            while True:
                system = await _system(api, homes, live=True)
                self._publisher.state(_state(system))
                self._failures, self._unavailable = 0, None
                log.info("Live-Werte gesendet (%s API-Anfragen seit Anmeldung)", api.aiohttp_session.request_count)
                if settled and await self._automate(api, system):
                    settled = False
                    await asyncio.sleep(SETTLE_SECONDS)
                    continue
                settled = True
                try:
                    command = await asyncio.wait_for(self._commands.get(), self._wait())
                except asyncio.TimeoutError:
                    await _renew(api)
                else:
                    await self._execute(api, homes, command)
                    settled = False
                    await asyncio.sleep(SETTLE_SECONDS)

    def _wait(self) -> float:
        """Seconds until the next poll."""
        return min(self._interval, MIN_LIVE_MINUTES * 60) if self._automation.hot_water.hurry else self._interval

    async def _pause(self, message: str) -> None:
        pause = min(self._interval * 2**self._failures, MAX_PAUSE)
        self._failures += 1
        until = datetime.now(ZoneInfo(self._settings.timezone)) + timedelta(seconds=pause)
        self._unavailable = f"Vaillant ist nicht erreichbar, nächster Versuch um {until:%H:%M} Uhr."
        log.warning("Abruf fehlgeschlagen, nächster Versuch um %s Uhr: %s", f"{until:%H:%M}", message)
        self._publisher.status(error=message)
        while not self._commands.empty():
            self._publisher.result(self._commands.get_nowait().id, False, self._unavailable)
        await asyncio.sleep(pause)

    async def _automate(self, api, system) -> bool:
        """True if the automation changed something."""
        if not self._settings.vaillant_control or not self._restored.is_set():
            return False
        changed = await self._automation.step(api, system)
        self._publish_automation()
        return changed

    def _publish_automation(self) -> None:
        self._publisher.automation(self._automation.status())

    def _restore(self, payload: bytes, stored: bool) -> None:
        if not stored or self._restored.is_set():  # own messages come back, too
            return
        try:
            self._automation.restore(payload)
        except (ValueError, KeyError, TypeError):
            log.warning("Gespeicherter Stand der Automatik ist unlesbar")
        self._restored.set()

    def _read(self, name: str, payload: bytes, _stored: bool) -> None:
        try:
            self._automation.readings[name].take(payload)
        except (ValueError, KeyError, TypeError):
            log.warning("Nachricht auf %s ist unlesbar", name)

    def _accept(self, payload: bytes, stored: bool) -> None:
        """Queues a command or refuses it, without any API request."""
        if stored:  # would run again on every restart
            log.warning("Gespeicherten Befehl ignoriert")
            return
        command = None
        try:
            command = control.parse(payload, {**control.ACTIONS, **self._automation.actions})
            if command.action == "hot_water_setpoint" and self._automation.hot_water.enabled:
                raise control.CommandError("Die Automatik bestimmt das Soll, bitte zuerst ausschalten.")
            if self._unavailable:
                raise control.CommandError(self._unavailable)
            now = self._loop.time()
            if len(self._accepted) == MAX_COMMANDS_PER_HOUR and now - self._accepted[0] < 3600:
                raise control.CommandError("Zu viele Befehle in einer Stunde, bitte später noch einmal.")
        except control.CommandError as exc:
            self._publisher.result(command and command.id, False, str(exc))
        else:
            self._accepted.append(now)
            self._commands.put_nowait(command)

    async def _execute(self, api, homes: list, command: control.Command) -> None:
        """A failed command does not end the session: if the API is down, the next poll notices it."""
        try:
            await _renew(api)
            # The library picks the request by the current state, the last poll can be half an hour old
            message = await command.run(api, await _system(api, homes), **command.values)
        except control.CommandError as exc:
            self._publisher.result(command.id, False, str(exc))
        except Exception as exc:
            log.warning("Befehl fehlgeschlagen: %s", _describe(exc))
            self._publisher.result(command.id, False, "Vaillant hat den Befehl nicht angenommen.")
        else:
            self._automation.room.taken_over(command.action)
            self._publisher.result(command.id, True, message)
        self._publish_automation()


async def _homes(api) -> list:
    return [home async for home in api.get_homes()]


async def _system(api, homes: list, live: bool = False):
    """The system of the house, with live=True including connection status and current power."""
    async for system in api.get_systems(homes=homes, include_connection_status=live, include_mpc=live):
        return system  # a house has one
    raise RuntimeError("Keine unterstützte Anlage im myVAILLANT-Konto gefunden")


def _state(system) -> dict:
    return {"updated": utcnow(), **vaillant.live_values(system)}


async def _renew(api) -> None:
    try:
        await api.refresh_token()
    except Exception:  # the session itself has expired
        await api.login()


def run(settings: Settings) -> None:
    settings.require_bridge()
    asyncio.run(Bridge(settings).run())


def read_once(settings: Settings) -> dict:
    settings.require_vaillant()

    async def read() -> dict:
        async with vaillant.connect(settings) as api:
            return _state(await _system(api, await _homes(api), live=True))

    return asyncio.run(read())
