"""MQTT bridge: publishes live values of the heat pump, read-only.

Two retained JSON topics:
  <prefix>/state   readings of the last successful poll, "updated" is its time (UTC)
  <prefix>/bridge  {"online", "error"}; the broker sets online to false when the bridge dies

The bridge subscribes to nothing, so nothing in the house can be switched through it.
"""

from __future__ import annotations

import asyncio
import json
import logging

from .db import utcnow
from .settings import Settings
from .sources import vaillant

log = logging.getLogger(__name__)

MAX_PAUSE = 6 * 3600  # seconds between two attempts while the API keeps failing


def to_json(values: dict, **options) -> str:
    return json.dumps(values, ensure_ascii=False, **options)


class Publisher:
    def __init__(self, settings: Settings):
        import paho.mqtt.client as mqtt

        self._prefix = settings.mqtt_prefix
        self._status = {"online": True, "error": None}
        self._client = mqtt.Client(mqtt.CallbackAPIVersion.VERSION2, client_id="energy-dashboard-bridge")
        self._client.enable_logger(log)
        if settings.mqtt_user:
            self._client.username_pw_set(settings.mqtt_user, settings.mqtt_password)
        self._client.will_set(self._topic("bridge"), to_json({**self._status, "online": False}), qos=1, retain=True)
        # The will overwrites the status whenever the connection drops, so it is sent again on every connect
        self._client.on_connect = lambda *_: self.status()
        self._client.connect_async(settings.mqtt_host, settings.mqtt_port)
        self._client.loop_start()  # connects and reconnects in the background

    def state(self, values: dict) -> None:
        self._publish("state", values)
        self.status(error=None)

    def status(self, **changes) -> None:
        self._status.update(changes)
        self._publish("bridge", self._status)

    def _publish(self, name: str, values: dict) -> None:
        self._client.publish(self._topic(name), to_json(values), qos=1, retain=True)

    def _topic(self, name: str) -> str:
        return f"{self._prefix}/{name}"


async def _read(api, homes: list) -> dict:
    async for system in api.get_systems(homes=homes, include_connection_status=True, include_mpc=True):
        return {"updated": utcnow(), **vaillant.live_values(system)}  # a house has one system
    raise RuntimeError("Keine unterstützte Anlage im myVAILLANT-Konto gefunden")


async def _homes(api) -> list:
    return [home async for home in api.get_homes()]


async def _renew(api) -> None:
    try:
        await api.refresh_token()
    except Exception:  # the session itself has expired
        await api.login()


async def _poll(settings: Settings, publisher: Publisher) -> None:
    interval = settings.vaillant_live_minutes * 60
    failures = 0
    while True:
        try:
            async with vaillant.connect(settings) as api:
                homes = await _homes(api)
                while True:
                    values = await _read(api, homes)
                    publisher.state(values)
                    failures = 0
                    log.info("Live-Werte gesendet (%s API-Anfragen seit Anmeldung)", api.aiohttp_session.request_count)
                    await asyncio.sleep(interval)
                    await _renew(api)
        except Exception as exc:  # unofficial API, anything can break
            message = f"{type(exc).__name__}: {exc}"[:300]
            pause = min(interval * 2**failures, MAX_PAUSE)
            failures += 1
            log.warning("Abruf fehlgeschlagen, nächster Versuch in %.0f min: %s", pause / 60, message)
            publisher.status(error=message)
            await asyncio.sleep(pause)


def run(settings: Settings) -> None:
    settings.require_bridge()
    asyncio.run(_poll(settings, Publisher(settings)))


def read_once(settings: Settings) -> dict:
    settings.require_vaillant()

    async def read() -> dict:
        async with vaillant.connect(settings) as api:
            return await _read(api, await _homes(api))

    return asyncio.run(read())
