"""Automatic hot water: setpoint by expected solar yield, quick heating when the tank gets cold.

Decides on the readings of every poll and only costs API requests when something has to change.
"""

from __future__ import annotations

import json
import math
from datetime import datetime, timedelta
from zoneinfo import ZoneInfo

from . import control

# Expected yield of the day in kWh -> setpoint in °C, linear in between
YIELD = (10, 30)
SETPOINT = (55, 65)
COLD, WARM = 40, 45  # °C, a tank below COLD is heated to WARM right away
FORECAST_MAX_AGE = timedelta(hours=6)
RETRY_PAUSE = timedelta(hours=2)  # after a quick heating that somebody stopped or that had no effect


def setpoint(kwh: float | None) -> int:
    if kwh is None:
        return SETPOINT[0]
    share = (kwh - YIELD[0]) / (YIELD[1] - YIELD[0])
    return round(SETPOINT[0] + min(max(share, 0), 1) * (SETPOINT[1] - SETPOINT[0]))


class Automation:
    def __init__(self, timezone: str):
        self._timezone = ZoneInfo(timezone)
        self._forecast: tuple[float, datetime] | None = None
        self._retry_after: datetime | None = None
        self._quick = False  # own quick heating is running, the setpoint is WARM meanwhile
        self._message = "Automatik ist aus"
        self.enabled = False
        self.actions = {"auto_on": (self._switch_on, {}), "auto_off": (self._switch_off, {})}

    def status(self) -> dict:
        """For user interfaces, and everything restore() needs after a restart."""
        return {
            "enabled": self.enabled,
            "message": self._message,
            "expected_kwh": self._expected(),
            "quick": self._quick,
            "retry_after": self._retry_after and self._retry_after.isoformat(),
        }

    def restore(self, payload: bytes) -> None:
        saved = json.loads(payload)
        self.enabled, self._quick = saved["enabled"] is True, saved["quick"] is True
        self._retry_after = datetime.fromisoformat(saved["retry_after"]) if saved["retry_after"] else None

    def forecast(self, payload: bytes) -> None:
        """Takes {"kwh": expected yield of today, "updated": ISO time}."""
        data = json.loads(payload)
        kwh, updated = float(data["kwh"]), datetime.fromisoformat(data["updated"])
        if not math.isfinite(kwh) or updated.tzinfo is None:
            raise ValueError("Forecast needs a finite number and a time with offset")
        self._forecast = (kwh, updated)

    async def step(self, api, system) -> bool:
        """Compares fresh readings with the rules. True if something was changed."""
        if not self.enabled:
            return False
        tank = control.tank(system)
        if tank.operation_mode_dhw == "OFF" or tank.current_special_function in ("HOLIDAY", "SYSTEM_OFF"):
            self._message = "Pausiert, Warmwasser ist an der Anlage ausgeschaltet"
            return False

        now, temperature, boosting = self._now(), tank.current_dhw_temperature, tank.is_cylinder_boosting
        cold = temperature is not None and temperature < COLD
        charging = self._charging(tank, now)  # the controller heats up to the setpoint anyway
        waiting = self._retry_after is not None and now < self._retry_after
        start = cold and not (self._quick or charging or boosting or waiting)
        running = self._quick and boosting and not charging and (temperature is None or temperature < WARM)

        if self._quick and not running:
            if boosting and not charging:
                await api.cancel_hot_water_boost(tank)
            if cold and not charging:
                self._retry_after = now + RETRY_PAUSE
            self._quick = False
        target = min(setpoint(self._expected()), int(tank.max_setpoint))
        changed = await self._set(api, tank, WARM if start or running else target)
        if start:  # after the setpoint, a boost always heats up to it
            await api.boost_domestic_hot_water(tank)
            self._quick = True
        self._message = self._describe(target)
        if cold and not charging and self._retry_after and now < self._retry_after:
            self._message += f", Schnellheizen wieder ab {self._retry_after.astimezone(self._timezone):%H:%M} Uhr"
        return changed or start

    async def _switch_on(self, api, system) -> str:
        self.enabled = True
        try:
            await self.step(api, system)
        except Exception:
            self.enabled = False
            raise
        return "Automatik eingeschaltet"

    async def _switch_off(self, api, system) -> str:
        tank = control.tank(system)
        if self._quick:  # do not leave the low setpoint behind
            if tank.is_cylinder_boosting:
                await api.cancel_hot_water_boost(tank)
            await self._set(api, tank, SETPOINT[0])
            self._quick = False
        self.enabled, self._message = False, "Automatik ist aus"
        return f"Automatik ausgeschaltet, Soll bleibt bei {tank.tapping_setpoint:g} °C"

    async def _set(self, api, tank, temperature: int) -> bool:
        if tank.tapping_setpoint == temperature:
            return False
        await api.set_domestic_hot_water_temperature(tank, temperature)
        return True

    def _describe(self, target: int) -> str:
        if self._quick:
            return f"Unter {COLD} °C gefallen, heizt schnell auf {WARM} °C"
        kwh = self._expected()
        reason = "keine aktuelle Ertragsprognose" if kwh is None else f"{kwh:.0f} kWh Ertrag erwartet"
        return f"Soll {target} °C, {reason}"

    def _expected(self) -> float | None:
        if self._forecast and self._now() - self._forecast[1] < FORECAST_MAX_AGE:
            return self._forecast[0]
        return None

    def _charging(self, tank, now: datetime) -> bool:
        if tank.operation_mode_dhw not in ("TIME_CONTROLLED", "AUTO"):
            return True  # always on
        program, minute = tank.time_program_dhw, now.hour * 60 + now.minute
        slots = getattr(program, program.weekday_names()[now.weekday()])
        return any(slot.start_time <= minute < slot.end_time for slot in slots)

    def _now(self) -> datetime:
        return datetime.now(self._timezone)
