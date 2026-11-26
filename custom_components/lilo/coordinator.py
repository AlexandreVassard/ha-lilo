"""Coordinator for the Lilo integration."""

from __future__ import annotations

from collections.abc import Callable
from datetime import datetime, time
import logging

from bleak.exc import BleakError

from homeassistant.components import bluetooth
from homeassistant.config_entries import ConfigEntry
from homeassistant.const import CONF_ADDRESS
from homeassistant.core import HomeAssistant, callback
from homeassistant.exceptions import HomeAssistantError
from homeassistant.helpers.event import async_call_later, async_track_time_change
from homeassistant.helpers.update_coordinator import DataUpdateCoordinator, UpdateFailed
from homeassistant.util import dt as dt_util

from .const import (
    CONF_BRIGHTNESS,
    CONF_END,
    CONF_START,
    DEFAULT_BRIGHTNESS,
    DEFAULT_END,
    DEFAULT_START,
    DOMAIN,
    SCHEDULE_RETRIES,
    SCHEDULE_RETRY_DELAY,
)
from .lilo import WINDOW, LiloDevice, LiloState

_LOGGER = logging.getLogger(__name__)

type LiloConfigEntry = ConfigEntry[LiloCoordinator]


def _parse_time(value: str | None) -> time | None:
    return time.fromisoformat(value) if value else None


class LiloCoordinator(DataUpdateCoordinator[LiloState]):
    """Runs the light schedule and talks to the Lilo as rarely as possible.

    The Lilo LEDs blink on every connection, so it is only reached at
    startup, on the scheduled switches, on actions and on manual refreshes.

    The schedule only fires at the start and end times: turning the light
    on or off by hand in between lasts until the next scheduled switch.
    """

    config_entry: LiloConfigEntry

    def __init__(self, hass: HomeAssistant, entry: LiloConfigEntry) -> None:
        super().__init__(
            hass,
            _LOGGER,
            config_entry=entry,
            name=f"{DOMAIN}_{entry.data[CONF_ADDRESS]}",
        )
        self.address: str = entry.data[CONF_ADDRESS]
        self.device = LiloDevice(entry.title)
        self.start = _parse_time(entry.options.get(CONF_START))
        self.end = _parse_time(entry.options.get(CONF_END))
        # Brightness used by the schedule and by a plain "turn on".
        self.on_brightness: int = entry.options.get(CONF_BRIGHTNESS, DEFAULT_BRIGHTNESS)
        self._unsub_schedule: list[Callable[[], None]] = []
        self._unsub_retry: Callable[[], None] | None = None
        entry.async_on_unload(self._cancel_schedule)

    # Schedule

    @callback
    def async_start_schedule(self) -> None:
        """(Re)arm the daily switches."""
        self._cancel_schedule()
        if self.start is None or self.end is None:
            return
        if self.start == self.end:
            _LOGGER.warning(
                "%s: start and end times are equal, the schedule is paused",
                self.config_entry.title,
            )
            return
        for at, on in ((self.start, True), (self.end, False)):
            self._unsub_schedule.append(
                async_track_time_change(
                    self.hass,
                    self._scheduled_callback(on),
                    hour=at.hour,
                    minute=at.minute,
                    second=at.second,
                )
            )

    @callback
    def _cancel_schedule(self) -> None:
        for unsub in self._unsub_schedule:
            unsub()
        self._unsub_schedule.clear()
        self._cancel_retry()

    @callback
    def _cancel_retry(self) -> None:
        if self._unsub_retry:
            self._unsub_retry()
            self._unsub_retry = None

    def _scheduled_callback(
        self, on: bool, attempt: int = 0
    ) -> Callable[[datetime], None]:
        @callback
        def _fire(_now: datetime) -> None:
            self._unsub_retry = None
            self.config_entry.async_create_background_task(
                self.hass,
                self._async_scheduled_switch(on, attempt),
                f"{self.name} scheduled switch",
            )

        return _fire

    async def _async_scheduled_switch(self, on: bool, attempt: int) -> None:
        self._cancel_retry()
        try:
            await self.async_set_brightness(self.on_brightness if on else 0)
        except HomeAssistantError as err:
            if attempt >= SCHEDULE_RETRIES:
                _LOGGER.error(
                    "%s: giving up turning the light %s: %s",
                    self.config_entry.title,
                    "on" if on else "off",
                    err,
                )
                return
            _LOGGER.warning(
                "%s: cannot turn the light %s, retrying: %s",
                self.config_entry.title,
                "on" if on else "off",
                err,
            )
            self._unsub_retry = async_call_later(
                self.hass, SCHEDULE_RETRY_DELAY, self._scheduled_callback(on, attempt + 1)
            )

    @callback
    def async_set_schedule(self, *, start: time | None = None, end: time | None = None) -> None:
        """Change the start or end time; takes effect from the next switch."""
        if start is not None:
            self.start = start
        if end is not None:
            self.end = end
        self._save()
        self.async_start_schedule()
        self.async_update_listeners()

    @callback
    def _save(self) -> None:
        self.hass.config_entries.async_update_entry(
            self.config_entry,
            options={
                CONF_START: self.start.isoformat() if self.start else None,
                CONF_END: self.end.isoformat() if self.end else None,
                CONF_BRIGHTNESS: self.on_brightness,
            },
        )

    @callback
    def _remember(self, found: LiloState, state: LiloState) -> LiloState:
        """Keep the schedule and brightness to restore, saving them if changed."""
        changed = False
        if self.start is None or self.end is None:
            # First run: keep the schedule set on the Lilo, unless it is the
            # whole-day window, which means there is none.
            usable = found.window != WINDOW and found.start != found.end
            self.start = found.start if usable else DEFAULT_START
            self.end = found.end if usable else DEFAULT_END
            changed = True
        if state.brightness and state.brightness != self.on_brightness:
            self.on_brightness = state.brightness
            changed = True
        if changed:
            self._save()
        return state

    # Lilo access

    def _ble_device(self):
        ble_device = bluetooth.async_ble_device_from_address(
            self.hass, self.address, connectable=True
        )
        if ble_device is None:
            raise UpdateFailed(f"Lilo {self.address} is out of Bluetooth range")
        return ble_device

    async def _async_update_data(self) -> LiloState:
        ble_device = self._ble_device()
        try:
            found, state = await self.device.update(ble_device, dt_util.now().time())
        except (BleakError, TimeoutError) as err:
            raise UpdateFailed(f"Cannot read Lilo {self.address}: {err}") from err
        return self._remember(found, state)

    async def async_set_brightness(self, brightness: int) -> None:
        """Set the brightness (0 turns the light off) and publish the new state."""
        try:
            state = await self.device.set_brightness(
                self._ble_device(), dt_util.now().time(), brightness
            )
        except (UpdateFailed, BleakError, TimeoutError) as err:
            raise HomeAssistantError(f"Cannot write to Lilo {self.address}: {err}") from err
        self.async_set_updated_data(self._remember(state, state))

    async def async_turn_on(self, brightness: int | None = None) -> None:
        """Turn the light on by hand, until the next scheduled switch."""
        self._cancel_retry()
        await self.async_set_brightness(brightness or self.on_brightness)

    async def async_turn_off(self) -> None:
        """Turn the light off by hand, until the next scheduled switch."""
        self._cancel_retry()
        await self.async_set_brightness(0)
