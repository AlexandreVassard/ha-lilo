"""BLE client for the Prêt à Pousser Lilo (firmware exposing service c9d9bfe1).

Protocol, reverse-engineered from the official app:

    e2      clock, seconds since local midnight (uint32 LE, read/write/notify)
    e4      mode (uint8): 0xc3 manual, 0xb2 automatic
    e5, e6  light brightness, 0-100 (uint8); 0 means "off"
    e7, e8  daily light start, seconds since midnight (uint32 LE)
    e9, ea  daily light end, seconds since midnight (uint32 LE)

Each setting is stored twice (e5/e6, e7/e8, e9/ea); the app always writes
both, so this client does the same.

The Lilo has no plain on/off command: it lights up at the stored brightness,
but only between the start and end times. Home Assistant runs the schedule
itself, so this client keeps the Lilo in manual mode with a window covering
the whole day (what the app writes for its own "turn off" / "turn back on"
buttons), and only ever changes the brightness.
"""

from __future__ import annotations

import asyncio
from dataclasses import dataclass
from datetime import time
import logging

from bleak.backends.device import BLEDevice
from bleak_retry_connector import BleakClientWithServiceCache, establish_connection

_LOGGER = logging.getLogger(__name__)


def _uuid(short: str) -> str:
    return f"c9d9bf{short}-324c-4b79-bbaf-8a473e6540ec"


SERVICE_UUID = _uuid("e1")
CHAR_CLOCK = _uuid("e2")
CHAR_MODE = _uuid("e4")
CHARS_BRIGHTNESS = (_uuid("e5"), _uuid("e6"))
CHARS_START = (_uuid("e7"), _uuid("e8"))
CHARS_END = (_uuid("e9"), _uuid("ea"))

MODE_MANUAL = 0xC3
MODE_AUTO = 0xB2

# Window written to the Lilo (seconds since midnight) so that only the
# brightness decides whether it is lit: the whole day, end included. The
# firmware rounds times to the minute and keeps 86400 as is.
WINDOW = (0, 86400)

# Tolerated drift between the Lilo clock and Home Assistant before resyncing.
CLOCK_TOLERANCE = 60


def _seconds_to_time(value: int) -> time:
    value %= 86400
    return time(value // 3600, value % 3600 // 60, value % 60)


def _time_to_seconds(value: time) -> int:
    return value.hour * 3600 + value.minute * 60 + value.second


@dataclass(frozen=True)
class LiloState:
    """Snapshot of the Lilo settings."""

    mode: int
    brightness: int
    window: tuple[int, int]  # start and end, in seconds since midnight
    clock: time

    @property
    def start(self) -> time:
        return _seconds_to_time(self.window[0])

    @property
    def end(self) -> time:
        return _seconds_to_time(self.window[1])


class LiloDevice:
    """Short-lived connections to a Lilo, so the official app keeps working.

    Every connection resyncs the clock and puts the Lilo back in manual mode
    with the whole-day window if something (e.g. the official app) changed it.
    """

    def __init__(self, name: str) -> None:
        self._name = name
        self._lock = asyncio.Lock()

    async def update(
        self, ble_device: BLEDevice, now: time
    ) -> tuple[LiloState, LiloState]:
        """Read the Lilo and take control of it.

        Returns the state found on connection, then the state after taking
        control (the same object when there was nothing to change).
        """
        return await self._session(ble_device, now, None)

    async def set_brightness(
        self, ble_device: BLEDevice, now: time, brightness: int
    ) -> LiloState:
        """Write the brightness (0 turns the light off) and return the new state."""
        _, state = await self._session(ble_device, now, max(0, min(100, brightness)))
        return state

    async def _session(
        self, ble_device: BLEDevice, now: time, brightness: int | None
    ) -> tuple[LiloState, LiloState]:
        async with self._lock:
            client = await establish_connection(
                BleakClientWithServiceCache, ble_device, self._name, max_attempts=3
            )
            try:
                await self._sync_clock(client, now)
                found = await self._read(client)
                writes: list[tuple[tuple[str, ...], bytes]] = []
                if found.mode != MODE_MANUAL:
                    writes.append(((CHAR_MODE,), bytes([MODE_MANUAL])))
                for chars, current, wanted in zip(
                    (CHARS_START, CHARS_END), found.window, WINDOW, strict=True
                ):
                    if current != wanted:
                        writes.append((chars, wanted.to_bytes(4, "little")))
                if brightness is not None and brightness != found.brightness:
                    writes.append((CHARS_BRIGHTNESS, bytes([brightness])))
                if not writes:
                    return found, found
                for chars, data in writes:
                    for char in chars:
                        await client.write_gatt_char(char, data, response=True)
                return found, await self._read(client)
            finally:
                await client.disconnect()

    async def _sync_clock(self, client: BleakClientWithServiceCache, now: time) -> None:
        clock = int.from_bytes(await client.read_gatt_char(CHAR_CLOCK), "little")
        drift = abs(clock - _time_to_seconds(now))
        if min(drift, 86400 - drift) > CLOCK_TOLERANCE:
            _LOGGER.debug("Resyncing %s clock (drift %ss)", self._name, drift)
            await client.write_gatt_char(
                CHAR_CLOCK, _time_to_seconds(now).to_bytes(4, "little"), response=True
            )

    async def _read(self, client: BleakClientWithServiceCache) -> LiloState:
        async def read_int(char: str) -> int:
            return int.from_bytes(await client.read_gatt_char(char), "little")

        return LiloState(
            mode=await read_int(CHAR_MODE),
            brightness=await read_int(CHARS_BRIGHTNESS[0]),
            window=(await read_int(CHARS_START[0]), await read_int(CHARS_END[0])),
            clock=_seconds_to_time(await read_int(CHAR_CLOCK)),
        )
