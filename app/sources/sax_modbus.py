"""SAX Power battery over Modbus TCP in the home network, read-only (function 03).

Two register sets exist:
  unit 64   basic mode of every firmware: status, SOC, battery and grid power
  unit 100  SunSpec, from firmware Master V61 / Gateway V54: PV, temperature, phases and more
            (PV and grid phases need the ADW200 meter)

An unknown unit is not refused by the battery, it just never answers. That is why unit 100 is only read on request
(extended) and, if it stays silent, tried again only once an hour.
"""

from __future__ import annotations

import logging
import socket
import struct
import time

from .sax import status_text

log = logging.getLogger(__name__)

TIMEOUT = 4  # seconds, the display refresh blocks the interface for up to 3 seconds
REQUEST_PAUSE = 0.5  # seconds, recommended by SAX
RETRY_PAUSE = 3600

# Battery and grid power: positive = into the house
BASIC_UNIT, BASIC_BLOCK, BASIC_OFFSET = 64, (45, 4), 16384

SUNSPEC_UNIT, SUNSPEC_ID = 100, [21365, 28243]  # "SunS"
SUNSPEC_BLOCKS = ((0, 47), (54, 38), (95, 20))  # (address, count), one per model
# name: (address, address of the scale factor). What the basic mode has as well is left out on purpose.
SUNSPEC = {
    "temperature": (41, 42),  # °C, warmest cell
    "pv_power": (45, 46),
    "grid_frequency": (70, 71),
    "grid_power_l1": (73, 76),
    "grid_power_l2": (74, 76),
    "grid_power_l3": (75, 76),
    "capacity_wh": (97, 110),
    "charge_available": (98, 111),  # W
    "discharge_available": (99, 111),  # W
    "soc_max": (100, 112),
    "soc_min": (101, 112),
    "cell_voltage_mv": (109, 114),
}
SUNSPEC_EVENTS = {
    44: {4: "Insel-Fehler", 8: "Netzfrequenz zu hoch", 9: "Netzfrequenz zu niedrig", 10: "Netzspannung zu hoch", 11: "Netzspannung zu niedrig", 15: "Hardwarefehler"},
    108: {3: "Übertemperatur", 4: "Untertemperatur"},
}
NOT_IMPLEMENTED = (-32768, 65535)  # SunSpec markers for a missing reading, signed and unsigned
SIGNED = {"temperature", "grid_power_l1", "grid_power_l2", "grid_power_l3"}


class ModbusError(RuntimeError):
    pass


class Battery:
    """Keeps one connection open. The battery never closes its side, a new one per reading would pile up there."""

    def __init__(self, host: str, port: int = 502, extended: bool = False):
        self._address = (host, port)
        self._sock: socket.socket | None = None
        self._extended = extended
        self._has_answered = False  # unit 100, a single missed answer is no reason to pause then
        self._retry_at = 0.0

    def read(self) -> dict:
        """All values the battery offers. Raises OSError or ModbusError if it does not answer."""
        try:
            self._connect()
            values = _basic(self._sock)
        except (OSError, ModbusError):
            self._disconnect()
            raise
        if self._extended and time.monotonic() >= self._retry_at:
            try:
                values |= _sunspec(self._sock)
                self._has_answered = True
            except (OSError, ModbusError) as exc:
                self._disconnect()  # a late answer would be taken for the next one
                if not self._has_answered:
                    self._retry_at = time.monotonic() + RETRY_PAUSE
                log.info("Erweiterte Modbus-Werte (Einheit %s) nicht verfügbar: %s", SUNSPEC_UNIT, exc)
        return values

    def _connect(self) -> None:
        if not self._sock:
            self._sock = socket.create_connection(self._address, timeout=TIMEOUT)
            # Close with a reset, also when the process ends: it frees the connection on the other side as well
            self._sock.setsockopt(socket.SOL_SOCKET, socket.SO_LINGER, struct.pack("ii", 1, 0))

    def _disconnect(self) -> None:
        if self._sock:
            self._sock.close()
            self._sock = None


def _basic(sock: socket.socket) -> dict:
    status, soc, battery, grid = _read(sock, BASIC_UNIT, *BASIC_BLOCK)
    return {
        "status": status_text(status),
        "soc": soc,
        "battery_power": battery - BASIC_OFFSET,
        "grid_power": grid - BASIC_OFFSET,
    }


def _sunspec(sock: socket.socket) -> dict:
    registers: dict[int, int] = {}
    for address, count in SUNSPEC_BLOCKS:
        time.sleep(REQUEST_PAUSE)
        registers.update(enumerate(_read(sock, SUNSPEC_UNIT, address, count), address))
    if [registers[0], registers[1]] != SUNSPEC_ID:
        raise ModbusError("keine SunSpec-Kennung")
    values = {name: _scaled(registers, name, *addresses) for name, addresses in SUNSPEC.items()}
    return {
        **{name: value for name, value in values.items() if value is not None},
        "errors": [names.get(registers[address], f"Fehler {registers[address]}") for address, names in SUNSPEC_EVENTS.items() if registers[address]],
        "firmware": f"Master {registers[11]}, Gateway {registers[12]}",
    }


def _signed(value: int) -> int:
    return value - 65536 if value > 32767 else value


def _scaled(registers: dict[int, int], name: str, address: int, scale: int) -> float | None:
    value = _signed(registers[address]) if name in SIGNED else registers[address]
    if value in NOT_IMPLEMENTED:
        return None
    number = round(value * 10.0 ** _signed(registers[scale]), 2)
    return int(number) if number == int(number) else number


def _read(sock: socket.socket, unit: int, address: int, count: int) -> list[int]:
    sock.sendall(struct.pack(">HHHBBHH", 1, 0, 6, unit, 3, address, count))
    _, _, length, _ = struct.unpack(">HHHB", _receive(sock, 7))
    body = _receive(sock, length - 1)
    if body[0] != 3 or body[1] != 2 * count:
        raise ModbusError(f"Speicher lehnt Register {address} von Einheit {unit} ab")
    return list(struct.unpack(f">{count}H", body[2:]))


def _receive(sock: socket.socket, size: int) -> bytes:
    data = b""
    while len(data) < size:
        part = sock.recv(size - len(data))
        if not part:
            raise ModbusError("Speicher hat die Verbindung beendet")
        data += part
    return data
