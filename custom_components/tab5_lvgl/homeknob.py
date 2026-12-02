"""Per-device light binding for HomeKnob on the authenticated direct link."""
import asyncio
import json
import logging
import re
import secrets

from homeassistant.core import callback
from homeassistant.exceptions import HomeAssistantError
from homeassistant.helpers.event import async_track_state_change_event

_LOGGER = logging.getLogger(__name__)

KIND = "homeknob"
LIGHT = "homeknob_light"


def base_for(device_id):
    if isinstance(device_id, str) and re.fullmatch(r"homeknob_[0-9a-f]{12}", device_id):
        return device_id


def dimmable(state):
    modes = state.attributes.get("supported_color_modes") if state else None
    return bool(modes and set(modes) - {"onoff", "unknown"})


def decode_command(payload, revision):
    try:
        data = json.loads(payload)
    except (ValueError, UnicodeError):
        return None
    if not isinstance(data, dict) or data.get("rev") != revision:
        return None
    value, enabled = data.get("value"), data.get("enabled")
    if type(value) is not int or not 0 <= value <= 100 or type(enabled) is not bool:
        return None
    if not enabled or value == 0:
        return "turn_off", {}
    return "turn_on", {"brightness_pct": value}


class HomeKnob:
    def __init__(self, hass, entry, broker):
        self.hass = hass
        self.entry = entry
        self.broker = broker
        self.base = base_for(entry.data.get("device_id"))
        self.entity = None
        self.revision = ""
        self.last_brightness = 75
        self.online = False
        self.lock = asyncio.Lock()
        self.pending = None
        self.worker = None
        self.untrack = lambda: None
        self.subscriptions = [
            broker.subscribe(f"{self.base}/stat/connected", self._connected),
            broker.subscribe(f"{self.base}/homeknob/set", self._command),
        ]
        self._bind()

    def _bind(self):
        self.untrack()
        self.entity = self.entry.options.get(LIGHT)
        self.revision = secrets.token_hex(8)
        self.last_brightness = 75
        if self.entity:
            self.untrack = async_track_state_change_event(
                self.hass, [self.entity], self._state_changed)
        else:
            self.untrack = lambda: None
        self.publish()

    async def update(self, hass, entry):
        async with self.lock:
            self._bind()

    def _connected(self, topic, payload, retained):
        self.online = payload == b"1"
        self.revision = secrets.token_hex(8)
        self.pending = None
        if self.online:
            self.publish()

    @callback
    def _state_changed(self, event):
        self.publish()

    def publish(self):
        state = self.hass.states.get(self.entity) if self.entity else None
        raw = state.attributes.get("brightness") if state else None
        if type(raw) is int and 1 <= raw <= 255:
            self.last_brightness = max(1, round(raw * 100 / 255))
        self.broker.publish(f"{self.base}/homeknob/state", json.dumps({
            "rev": self.revision,
            "available": bool(dimmable(state) and state.state in ("on", "off")),
            "enabled": bool(state and state.state == "on"),
            "value": self.last_brightness,
        }).encode(), retain=False)

    def _command(self, topic, payload, retained):
        if not self.online or retained or len(payload) > 256:
            return
        self.pending = (self.revision, payload)
        if self.worker is None or self.worker.done():
            self.worker = self.hass.async_create_task(self._flush())

    async def _flush(self):
        while self.pending is not None:
            revision, payload = self.pending
            self.pending = None
            async with self.lock:
                if not self.online or revision != self.revision or not self.entity:
                    continue
                command = decode_command(payload, revision)
                state = self.hass.states.get(self.entity)
                if command and dimmable(state) and state.state in ("on", "off"):
                    service, data = command
                    try:
                        await self.hass.services.async_call(
                            "light", service, {"entity_id": self.entity, **data}, blocking=True)
                    except HomeAssistantError as error:
                        _LOGGER.warning("HomeKnob light action failed: %s", error)
                    finally:
                        self.publish()

    async def close(self):
        self.online = False
        self.pending = None
        self.untrack()
        for unsubscribe in self.subscriptions:
            unsubscribe()
        if self.worker is not None:
            self.worker.cancel()
            await asyncio.gather(self.worker, return_exceptions=True)
