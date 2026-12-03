"""Per-device bindings on the authenticated HomeTiles direct link."""
import asyncio
import json
import logging
import re
import secrets
from datetime import datetime, timezone
from types import SimpleNamespace

from homeassistant.core import callback
from homeassistant.exceptions import HomeAssistantError
from homeassistant.helpers.event import async_track_state_change_event

from .homeknob_controls import (
    READY, available, page_state, service_for, slot_state,
)

from .homeknob_layout import NAME_GLYPHS, load_pages

_LOGGER = logging.getLogger(__name__)
KIND = "homeknob"


def base_for(device_id):
    if isinstance(device_id, str) and re.fullmatch(r"homeknob_[0-9a-f]{12}", device_id):
        return f"homeknob/{device_id}"


class HomeKnob:
    def __init__(self, hass, entry, broker):
        self.hass = hass
        self.entry = entry
        self.broker = broker
        self.base = base_for(entry.data.get("device_id"))
        self.pages = {}
        self.revision = ""
        self.applied_revision = ""
        self.online = False
        self.lock = asyncio.Lock()
        self.pending = {}
        self.last_scene = {}
        self.worker = None
        self.untrack = lambda: None
        self.subscriptions = [
            broker.subscribe(f"{self.base}/stat/connected", self._connected),
            broker.subscribe(f"{self.base}/homeknob/set", self._command),
            broker.subscribe(f"{self.base}/homeknob/applied", self._applied),
        ]
        self._bind()

    def _reset(self):
        self.revision = secrets.token_hex(8)
        self.pending.clear()
        self.last_scene = {}

    def _bind(self):
        self.untrack()
        self.layout = load_pages(self.entry.options)
        self.pages = {page["id"]: page for page in self.layout if page["enabled"]}
        self._reset()
        tracked = sorted({entity for page in self.pages.values()
                          for entity in page["entities"] if entity})
        self.untrack = (async_track_state_change_event(self.hass, tracked, self._state_changed)
                        if tracked else lambda: None)
        self.publish()

    async def update(self, hass, entry):
        async with self.lock:
            self._bind()

    def _applied(self, topic, payload, retained):
        if self.online and not retained and payload == self.revision.encode():
            self.applied_revision = self.revision

    def _connected(self, topic, payload, retained):
        self.online = payload == b"1"
        self._reset()
        if self.online:
            self.publish()

    @callback
    def _state_changed(self, event):
        self.publish()

    def snapshot(self, page, entity):
        state = self.hass.states.get(entity) if entity else None
        if state is not None and page == 1:
            # Climate service temperatures use HA's configured unit.
            unit = getattr(getattr(self.hass, "config", None), "units", None)
            if unit is not None:
                state = SimpleNamespace(state=state.state, attributes={
                    **state.attributes, "temperature_unit": str(unit.temperature_unit),
                })
        return state

    def scene_snapshot(self, entities):
        scene_states = [self.snapshot(5, entity) for entity in entities]
        scenes = [slot_state(entity, state) for entity, state in zip(entities, scene_states)]
        latest = None
        selected = -1
        for slot, state in enumerate(scene_states):
            if scenes[slot] != READY:
                continue
            try:
                activated = datetime.fromisoformat(state.state)
            except ValueError:
                continue
            if activated.tzinfo is None:
                activated = activated.replace(tzinfo=timezone.utc)
            if latest is None or activated > latest:
                latest, selected = activated, slot
        return scenes, selected

    def publish(self):
        layout = []
        for identity, page in self.pages.items():
            kind, entities = page["kind"], page["entities"]
            if kind == 5:
                scenes, selected = self.scene_snapshot(entities)
                data = [*scenes, selected]
            else:
                entity = entities[0]
                data = page_state(kind, entity, self.snapshot(kind, entity))
            state = next((s for entity in entities if entity and (s := self.hass.states.get(entity))), None)
            caption = page.get("caption") or (getattr(state, "name", "") if state else "")
            caption = "".join(ch if ch in NAME_GLYPHS else "?" for ch in caption[:24])
            row = [identity, kind, page["name"], data, caption]
            if kind == 5:
                aliases = page.get("scene_names", ["", "", ""])
                names = [getattr(self.hass.states.get(entity), "name", "") if entity else ""
                         for entity in entities]
                clean = lambda name: "".join(ch if ch in NAME_GLYPHS else "?" for ch in name[:24])
                row.extend([[clean(alias or name) for alias, name in zip(aliases, names)],
                            [clean(name) for name in names]])
            layout.append(row)

        self.broker.publish(f"{self.base}/homeknob/pages", json.dumps(
            {"rev": self.revision, "layout": layout}, ensure_ascii=False, separators=(",", ":")
        ).encode(), retain=False)
    def _command(self, topic, payload, retained):
        if not self.online or retained or len(payload) > 256:
            return
        try:
            data = json.loads(payload)
        except (ValueError, UnicodeError):
            return
        if not isinstance(data, dict) or data.get("rev") != self.revision:
            return
        identity = data.get("id")
        if not isinstance(identity, str) or identity not in self.pages:
            return
        kind = self.pages[identity]["kind"]
        action = data.get("action", "set")
        value, enabled = data.get("value"), data.get("enabled")
        if (type(value) is not int or type(enabled) is not bool
                or action not in ("set", "power", "stop", "scene")):
            return
        if action == "scene":
            sequence = data.get("seq")
            if (kind != 5 or not 0 <= value < 3 or type(sequence) is not int
                    or sequence <= self.last_scene.get(identity, 0)):
                return
            self.last_scene[identity] = sequence
        elif kind == 5 or (action == "stop" and kind != 2):
            return
        key = (identity, "power" if action == "power" and kind in (1, 4) else "value")
        self.pending[key] = (self.revision, action, value, enabled)
        if self.worker is None or self.worker.done():
            self.worker = self.hass.async_create_task(self._flush())

    async def _flush(self):
        while self.pending:
            key = next(iter(self.pending))
            identity = key[0]
            revision, action, value, enabled = self.pending.pop(key)
            async with self.lock:
                if not self.online or revision != self.revision or load_pages(self.entry.options) != self.layout:
                    continue
                page = self.pages.get(identity)
                if not page:
                    continue
                kind = page["kind"]
                entity = page["entities"][value if kind == 5 else 0]
                state = self.snapshot(kind, entity)
                if not available(state, scene=kind == 5):
                    continue
                command = ("scene", "turn_on", {}) if kind == 5 else service_for(kind, action, value, enabled, state)
                if not command:
                    continue
                domain, service, data = command
                try:
                    await self.hass.services.async_call(
                        domain, service, {"entity_id": entity, **data}, blocking=True)
                except HomeAssistantError as error:
                    _LOGGER.warning("HomeKnob action failed: %s", error)
                finally:
                    self.publish()

    async def close(self):
        self.online = False
        self.pending.clear()
        self.untrack()
        for unsubscribe in self.subscriptions:
            unsubscribe()
        if self.worker is not None:
            self.worker.cancel()
            await asyncio.gather(self.worker, return_exceptions=True)
