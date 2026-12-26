"""Automatic rules of the bridge: hot water by expected solar yield, warmer rooms with solar surplus.

They decide on the readings of every poll and only cost API requests when something has to change.
"""

from __future__ import annotations

import json
import logging
import math
from datetime import datetime, timedelta
from typing import Callable

from . import control

log = logging.getLogger(__name__)

# Hot water: expected yield of the day in kWh -> setpoint in °C, linear in between
YIELD = (10, 30)
SETPOINT = (55, 65)
MINIMUM = 40  # °C, a tank below is heated by at least REHEAT °C right away; the user can change it
REHEAT = 5
HYSTERESIS = 7  # K the tank has to be below its setpoint before the plant heats, if the controller does not tell
PROOF = timedelta(minutes=45)  # by then a quick heating has to show in the temperature
RETRY_PAUSE = timedelta(hours=2)  # after a quick heating that somebody stopped or that had no effect

# Room: 1 °C more per STEP W fed into the grid. The battery charges first, only the rest is fed in.
# A step stays until the surplus is HOLD W below its start, because the heat pump itself uses up a part of it.
STEP, HOLD = 1000, 800
MAX_RAISE = 3  # °C
HEATING_MEMORY = timedelta(hours=12)  # the house counts as heated for so long, hot water interrupts the heating
OVERRIDE_HOURS = 3  # the controller returns to its program by itself, even if the bridge dies
RENEW_BEFORE = timedelta(minutes=45)


def setpoint(kwh: float | None) -> int:
    if kwh is None:
        return SETPOINT[0]
    share = (kwh - YIELD[0]) / (YIELD[1] - YIELD[0])
    return round(SETPOINT[0] + min(max(share, 0), 1) * (SETPOINT[1] - SETPOINT[0]))


def room_raise(surplus: float | None, current: int) -> int:
    """°C to add for a surplus in W while current °C are already added."""
    if surplus is None:
        return 0
    steps = range(1, MAX_RAISE + 1)
    return max((step for step in steps if surplus >= step * STEP - (HOLD if step <= current else 0)), default=0)


class Reading:
    """Value that another program sends as {key: number, "updated": ISO time}, only valid for a while."""

    def __init__(self, key: str, max_age: timedelta):
        self._key, self._max_age = key, max_age
        self._value: tuple[float, datetime] | None = None

    def take(self, payload: bytes) -> None:
        data = json.loads(payload)
        value, updated = float(data[self._key]), datetime.fromisoformat(data["updated"])
        if not math.isfinite(value) or updated.tzinfo is None:
            raise ValueError("Needs a finite number and a time with offset")
        self._value = (value, updated)

    def at(self, now: datetime) -> float | None:
        return self._value[0] if self._value and now - self._value[1] < self._max_age else None


class Rule:
    """An automatic control that can be switched on and off."""

    NAME: str
    STORED: dict[str, Callable] = {}  # attribute -> function that reads it back, None stays None

    def __init__(self, now: Callable[[], datetime], reading: Reading):
        self._now, self._reading = now, reading
        self.enabled = False
        self.message = "Aus"

    def status(self) -> dict:
        """For user interfaces, and everything restore() needs after a restart."""
        stored = {name: getattr(self, name) for name in self.STORED}
        return {
            "enabled": self.enabled,
            "message": self.message,
            **{name: value.isoformat() if isinstance(value, datetime) else value for name, value in stored.items()},
        }

    def restore(self, saved: dict) -> None:
        # A status of an older version lacks some values, they keep their defaults
        values = {name: read(saved[name]) if saved[name] is not None else None for name, read in self.STORED.items() if name in saved}
        self.enabled = saved["enabled"] is True
        for name, value in values.items():
            setattr(self, name, value)

    async def step(self, api, system) -> bool:
        """Compares fresh readings with the rule. True if something was changed."""
        raise NotImplementedError

    async def undo(self, api, system) -> str:
        """Ends what the rule is doing right now, returns what applies from now on."""
        raise NotImplementedError

    async def switch_on(self, api, system) -> str:
        self.enabled = True
        try:
            await self.step(api, system)
        except Exception:
            self.enabled = False
            raise
        return f"{self.NAME} eingeschaltet"

    async def switch_off(self, api, system) -> str:
        result = await self.undo(api, system)
        self.enabled, self.message = False, "Aus"
        return f"{self.NAME} ausgeschaltet, {result}"


class HotWater(Rule):
    NAME = "Warmwasser-Automatik"
    STORED = {
        "minimum": int,
        "quick": bool,
        "quick_since": datetime.fromisoformat,
        "quick_from": float,
        "retry_after": datetime.fromisoformat,
    }

    def __init__(self, *args):
        super().__init__(*args)
        self.minimum = MINIMUM
        self.quick = False  # own quick heating is running, with a setpoint of its own
        self.quick_since: datetime | None = None
        self.quick_from: float | None = None  # °C at its start
        self.retry_after: datetime | None = None

    async def step(self, api, system) -> bool:
        if not self.enabled:
            return False
        tank = control.tank(system)
        if tank.operation_mode_dhw == "OFF" or tank.current_special_function in ("HOLIDAY", "SYSTEM_OFF"):
            self.message = "Pausiert, Warmwasser ist an der Anlage ausgeschaltet"
            return False

        now, temperature, boosting = self._now(), tank.current_dhw_temperature, tank.is_cylinder_boosting
        cold, warm = temperature is not None and temperature < self.minimum, self.minimum + REHEAT
        # In its charging time the controller heats up to the setpoint anyway
        charging = tank.operation_mode_dhw not in ("TIME_CONTROLLED", "AUTO") or _slot(tank.time_program_dhw, now) is not None
        waiting = self.retry_after is not None and now < self.retry_after
        start = cold and not (self.quick or charging or boosting or waiting)
        running = self.quick and boosting and not charging and (temperature is None or temperature < warm)

        if self.quick and not running:
            if boosting and not charging:
                await api.cancel_hot_water_boost(tank)
            if cold and not charging:
                self.retry_after, waiting = now + RETRY_PAUSE, True
            self.quick = False
        kwh = self._reading.at(now)
        target = min(setpoint(kwh), int(tank.max_setpoint))
        proven = temperature is None or self.quick_since is None or temperature > self.quick_from
        stuck = running and not proven and now - self.quick_since >= PROOF
        changed = False
        if start:
            changed = await self._set(api, tank, min(max(warm, _effective(temperature, system)), target))
            await api.boost_domestic_hot_water(tank)  # after the setpoint, a boost always heats up to it
            self.quick, self.quick_since, self.quick_from = True, now, temperature
        elif stuck or not running:
            changed = await self._set(api, tank, target)

        if stuck:
            self.message = f"Schnellheizen seit {self.quick_since.astimezone(now.tzinfo):%H:%M} Uhr angefordert, die Anlage heizt aber noch nicht"
        elif self.quick:
            self.message = f"Unter {self.minimum} °C gefallen, heizt schnell auf mindestens {warm} °C"
        else:
            reason = "keine aktuelle Ertragsprognose" if kwh is None else f"{kwh:.0f} kWh Ertrag erwartet"
            self.message = f"Soll {target} °C, {reason}"
            if cold and waiting and not charging:
                self.message += f", Schnellheizen wieder ab {self.retry_after.astimezone(now.tzinfo):%H:%M} Uhr"
        return changed or start

    async def undo(self, api, system) -> str:
        tank = control.tank(system)
        if self.quick:  # do not leave the low setpoint behind
            if tank.is_cylinder_boosting:
                await api.cancel_hot_water_boost(tank)
            await self._set(api, tank, SETPOINT[0])
            self.quick = False
        return f"Soll bleibt bei {control.number(tank.tapping_setpoint)} °C"

    async def set_minimum(self, api, system, temperature: float) -> str:
        before = self.minimum, self.retry_after
        self.minimum, self.retry_after = int(temperature), None
        try:
            await self.step(api, system)
        except Exception:
            self.minimum, self.retry_after = before
            raise
        return f"Minimale Temperatur: {self.minimum} °C"

    async def _set(self, api, tank, temperature: int) -> bool:
        if tank.tapping_setpoint == temperature:
            return False
        await api.set_domestic_hot_water_temperature(tank, temperature)
        return True


class Room(Rule):
    """Raises the setpoint with a temporary override, so the program of the controller stays as it is."""

    NAME = "Raum-Automatik"
    STORED = {
        "raised": int,
        "base": float,
        "temperature": float,
        "until": datetime.fromisoformat,
        "heated": datetime.fromisoformat,
        "paused_until": datetime.fromisoformat,
    }

    def __init__(self, *args):
        super().__init__(*args)
        self.heated: datetime | None = None  # last time the house was heated without a raise
        self.paused_until: datetime | None = None
        self._forget()

    def _forget(self) -> None:
        self.raised = 0  # °C added at the moment
        self.base: float | None = None  # setpoint of the program without the raise
        self.temperature: float | None = None  # tells the own override from one set by hand
        self.until: datetime | None = None

    async def step(self, api, system) -> bool:
        zone, now = control.zone(system), self._now()
        states = [circuit.circuit_state for circuit in system.circuits]
        if not self.raised and "HEATING" in states:
            self.heated = now
        if not self.enabled:
            return False

        own = self.raised and zone.quick_veto_ongoing and zone.desired_room_temperature_setpoint == self.temperature
        if self.raised and not own:
            if not zone.quick_veto_ongoing and now < self.until - timedelta(minutes=5):
                self._pause(now)
            self._forget()

        surplus, base = self._reading.at(now), self._program(zone, now)
        blocked = self._blocked(zone, states, base, now, bool(own))
        wanted = 0 if blocked else max(0, min(room_raise(surplus, self.raised), int(control.LIMITS["room"]["max"] - base)))
        changed = False
        if wanted:
            if not own or base + wanted != self.temperature or zone.quick_veto_end_date_time - now < RENEW_BEFORE:
                await api.quick_veto_zone_temperature(zone, base + wanted, OVERRIDE_HOURS)
                self.until, changed = now + timedelta(hours=OVERRIDE_HOURS), True
            self.raised, self.base, self.temperature = wanted, base, base + wanted
        elif own:
            await api.cancel_quick_veto_zone_temperature(zone)
            self._forget()
            changed = True

        if self.raised:
            self.message = f"{control.number(round(surplus / 1000, 1))} kW Überschuss"
        else:
            self.message = blocked or ("Überschuss unbekannt" if surplus is None else "Wartet auf Überschuss")
        return changed

    async def undo(self, api, system) -> str:
        zone = control.zone(system)
        if self.raised and zone.quick_veto_ongoing:
            await api.cancel_quick_veto_zone_temperature(zone)
        self._forget()
        return "es gilt das Programm"

    def taken_over(self, action: str) -> None:
        """Somebody changed the room temperature by hand."""
        if action == "room_program" and self.raised:
            self._pause(self._now())
        if action in ("room_program", "room_override"):
            self._forget()

    def _pause(self, now: datetime) -> None:
        self.paused_until = (now + timedelta(days=1)).replace(hour=0, minute=0, second=0, microsecond=0)

    def _blocked(self, zone, states: list, base: float | None, now: datetime, own: bool) -> str | None:
        """Reason why the temperature must not be raised."""
        if zone.quick_veto_ongoing and not own:
            return "Pausiert, Temperatur ist von Hand eingestellt"
        if self.paused_until and now < self.paused_until:
            return "Heute pausiert, von Hand beendet"
        if base is None or zone.heating.operation_mode_heating == "OFF" or zone.current_special_function not in ("NONE", "QUICK_VETO"):
            return "Pausiert, die Heizung ist aus"
        if "COOLING" in states or not self.heated or now - self.heated > HEATING_MEMORY:
            return "Pausiert, es wird nicht geheizt"
        return None

    @staticmethod
    def _program(zone, now: datetime) -> float | None:
        heating = zone.heating
        if heating.operation_mode_heating != "TIME_CONTROLLED":
            return heating.manual_mode_setpoint_heating
        slot = _slot(heating.time_program_heating, now)
        return slot.setpoint if slot else heating.set_back_temperature


class Automation:
    def __init__(self, now: Callable[[], datetime]):
        self.readings = {"forecast": Reading("kwh", timedelta(hours=6)), "surplus": Reading("w", timedelta(minutes=30))}
        self.hot_water = HotWater(now, self.readings["forecast"])
        self.room = Room(now, self.readings["surplus"])
        self.actions = {
            "auto_on": (self.hot_water.switch_on, {}),
            "auto_off": (self.hot_water.switch_off, {}),
            "auto_minimum": (self.hot_water.set_minimum, {"temperature": "minimum"}),
            "room_auto_on": (self.room.switch_on, {}),
            "room_auto_off": (self.room.switch_off, {}),
        }

    def status(self) -> dict:
        return {**self.hot_water.status(), "room": self.room.status()}

    def restore(self, payload: bytes) -> None:
        saved = json.loads(payload)
        self.hot_water.restore(saved)
        if "room" in saved:
            self.room.restore(saved["room"])

    async def step(self, api, system) -> bool:
        """Runs all rules, a failure of one does not stop the others. It is tried again after the next poll."""
        changed = False
        for rule in (self.hot_water, self.room):
            try:
                if await rule.step(api, system):
                    changed = True
                    log.info("%s: %s", rule.NAME, rule.message)
            except Exception as exc:
                log.warning("%s fehlgeschlagen: %s: %s", rule.NAME, type(exc).__name__, str(exc)[:300])
        return changed


def _effective(temperature: float, system) -> int:
    """Lowest setpoint that makes the plant heat a tank of this temperature, even a boost respects the hysteresis."""
    configuration = (getattr(system, "configuration", None) or {}).get("system") or {}
    return math.floor(temperature + (configuration.get("dhw_hysteresis") or HYSTERESIS)) + 1


def _slot(program, now: datetime):
    """The time slot of a weekly program that applies now."""
    minute = now.hour * 60 + now.minute
    slots = getattr(program, program.weekday_names()[now.weekday()])
    return next((slot for slot in slots if slot.start_time <= minute < slot.end_time), None)
