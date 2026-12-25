"""Commands for the heat pump with fixed limits, used by the MQTT bridge.

Only what ends by itself or stays harmless: heating curve, operating modes and time programs are left out on purpose,
a wrong value there would last unnoticed.
"""

from __future__ import annotations

import json
from dataclasses import dataclass
from typing import Any, Awaitable, Callable

# Sent along with the bridge status, so user interfaces need no limits of their own
LIMITS = {
    "room": {"min": 16, "max": 25, "step": 0.5},  # °C
    "hours": {"min": 1, "max": 24, "step": 1},
    "hot_water": {"min": 45, "max": 65, "step": 1},  # °C, lower values favour legionella, higher ones scald
}


class CommandError(ValueError):
    """The command is refused, the message is meant for the user."""


@dataclass(frozen=True)
class Command:
    action: str
    id: Any  # chosen by the sender, comes back with the result
    values: dict[str, float]
    run: Callable[..., Awaitable[str]]


async def _room_override(api, system, temperature: float, hours: float) -> str:
    zone = _first(system.zones, "Die Anlage meldet keinen Raum.")
    await api.quick_veto_zone_temperature(zone, temperature, hours)
    return f"{zone.name}: {_number(temperature)} °C für {_number(hours)} Std. eingestellt"


async def _room_program(api, system) -> str:
    zone = _first(system.zones, "Die Anlage meldet keinen Raum.")
    await api.cancel_quick_veto_zone_temperature(zone)
    return f"{zone.name}: wieder nach Programm"


async def _hot_water_boost(api, system) -> str:
    await api.boost_domestic_hot_water(tank(system))
    return "Warmwasser wird einmal aufgeheizt"


async def _hot_water_stop(api, system) -> str:
    await api.cancel_hot_water_boost(tank(system))
    return "Aufheizen beendet"


async def _hot_water_setpoint(api, system, temperature: float) -> str:
    await api.set_domestic_hot_water_temperature(tank(system), int(temperature))
    return f"Warmwasser: Soll auf {_number(temperature)} °C gestellt"


# action: (function, {parameter: key in LIMITS})
ACTIONS = {
    "room_override": (_room_override, {"temperature": "room", "hours": "hours"}),
    "room_program": (_room_program, {}),
    "hot_water_boost": (_hot_water_boost, {}),
    "hot_water_stop": (_hot_water_stop, {}),
    "hot_water_setpoint": (_hot_water_setpoint, {"temperature": "hot_water"}),
}


def parse(payload: bytes, actions: dict = ACTIONS) -> Command:
    """Checks a JSON command such as {"action": "room_override", "temperature": 21.5, "hours": 3} without any API call."""
    try:
        data = json.loads(payload)
        action = data["action"]
        run, parameters = actions[action]
    except (ValueError, KeyError, TypeError):
        raise CommandError("Unbekannter Befehl.") from None
    values = {name: _checked(data.get(name), LIMITS[key]) for name, key in parameters.items()}
    return Command(action, data.get("id"), values, run)


def _checked(value: Any, limit: dict[str, float]) -> float:
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        raise CommandError("Im Befehl fehlt eine Zahl.")
    if not limit["min"] <= value <= limit["max"] or value % limit["step"]:
        raise CommandError(f"{_number(value)} ist nicht erlaubt, möglich sind {limit['min']} bis {limit['max']}.")
    return value


def tank(system):
    return _first(system.domestic_hot_water, "Die Anlage meldet keinen Warmwasserspeicher.")


def _first(items: list, message: str):
    if not items:
        raise CommandError(message)
    return items[0]


def _number(value: float) -> str:
    return f"{value:g}".replace(".", ",")
