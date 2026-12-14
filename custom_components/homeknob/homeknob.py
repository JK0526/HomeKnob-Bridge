"""Per-device bindings on the authenticated HomeTiles direct link."""
import asyncio
import json
import logging
import re
import secrets
from types import SimpleNamespace

from homeassistant.core import callback
from homeassistant.exceptions import HomeAssistantError
from homeassistant.helpers.event import async_track_state_change_event

from .homeknob_controls import (
    READY, UNBOUND, UNAVAILABLE, PREVIOUS, NEXT, PLAYBACK, available, page_state, service_for,
    CLIMATE_LABELS, climate_options, climate_token,
)

from .homeknob_layout import LAYOUT, NAME_GLYPHS, TEMPLATES, load_pages
from .link_protocol import publish_data_limit

_LOGGER = logging.getLogger(__name__)
KIND = "homeknob"
DEVICE_FIELDS = ("normal", "standby", "dim_after", "off_after", "remember")
# Capacity of one climate option list in the firmware (HK_MAX_CLIMATE_OPTIONS).
MAX_CLIMATE_OPTIONS = 24
CLIMATE_KIND = {"mode": "模式", "fan": "風量"}


def valid_device_settings(data):
    normal, standby, dim, off, remember = (data.get(key) for key in DEVICE_FIELDS)
    return (all(type(value) is int for value in (normal, standby, dim, off))
            and 1 <= normal <= 100 and 0 <= standby <= normal
            and 0 <= dim <= 3600 and 0 <= off <= 3600 and (not dim or not off or dim < off)
            and type(remember) is bool)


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
        self.entity_names = {}
        self.published_names = {}
        self.revision = ""
        self.applied_revision = ""
        self.online = False
        self.device = None
        self.control_schema = 0
        self.lock = asyncio.Lock()
        self.pending = {}
        self.last_scene = {}
        self.results = {}
        self.worker = None
        # The last pages message the panel took, why the next one was held back,
        # and the largest message the panel was last known to take.
        self._published = None
        self.publish_error = self._logged_error = self.known_limit = None
        # Climate option lists that were hidden for exceeding the panel's capacity.
        self.warnings, self._logged_warnings = {}, set()
        self.stats = {"sent": 0, "deduped": 0, "rejected": 0}
        self.untrack = lambda: None
        self.subscriptions = [
            broker.subscribe(f"{self.base}/stat/connected", self._connected),
            broker.subscribe(f"{self.base}/homeknob/set", self._command),
            broker.subscribe(f"{self.base}/homeknob/applied", self._applied),
            broker.subscribe(f"{self.base}/homeknob/device", self._device_report),
        ]
        self._bind()

    def _reset(self, revision=None):
        self.revision = revision or secrets.token_hex(8)
        self._published = None
        self.pending.clear()
        self.last_scene = {}
        self.results = {}

    @staticmethod
    def targets(page):
        return [item["entity"] for item in page["actions"]] if page["kind"] == 5 else page["entities"]

    def _bind(self):
        self.untrack()
        self.layout = load_pages(self.entry.options)
        self.pages = {page["id"]: page for page in self.layout if page["enabled"]}
        self._reset()
        tracked = sorted({entity for page in self.layout
                          for entity in self.targets(page) if entity})
        self.untrack = (async_track_state_change_event(self.hass, tracked, self._state_changed)
                        if tracked else lambda: None)
        self.publish()

    async def update(self, hass, entry):
        async with self.lock:
            self._bind()

    def _applied(self, topic, payload, retained):
        if self.online and not retained and payload == self.revision.encode():
            self.applied_revision = self.revision

    def _device_report(self, topic, payload, retained):
        if not self.online or retained or len(payload) > 512:
            return
        try:
            data = json.loads(payload)
        except (UnicodeError, ValueError):
            return
        if not isinstance(data, dict) or not valid_device_settings(data):
            return
        revision = data.get("revision")
        if type(revision) is not int or not 1 <= revision <= 0xFFFFFFFF:
            return
        schema = 1 if type(data.get("control_schema")) is int and data["control_schema"] == 1 else 0
        schema_changed = self.control_schema != schema
        self.control_schema = schema
        self.device = {key: data[key] for key in (*DEVICE_FIELDS, "revision")}
        for key in ("firmware", "ip", "rssi", "uptime", "heap", "min_heap", "psram", "flash", "app"):
            value = data.get(key)
            if type(value) is int or isinstance(value, str) and len(value) <= 40:
                self.device[key] = value

        if schema_changed:
            self._reset()
            self.publish()

    def _connected(self, topic, payload, retained):
        self.online = payload == b"1"
        _LOGGER.debug("HomeKnob %s link %s; snapshots %s", self.base, "up" if self.online else "down", self.stats)
        self.control_schema = 0
        self.device = None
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

    @staticmethod
    def display_name(label):
        return "".join(ch if ch in NAME_GLYPHS else "?" for ch in label[:24])

    def entity_name(self, entity):
        state = self.hass.states.get(entity)
        if available(state):
            self.entity_names[entity] = state.attributes.get("friendly_name") or entity
        return self.display_name(self.entity_names.get(entity, entity))

    def page_name(self, page):
        kind = page["kind"]
        entity = page["entities"][0] if kind != 5 else None
        return page["name"] or (self.entity_name(entity) if entity else TEMPLATES[kind])

    def _payload(self, pages, names, revision, results):
        """The final pages message and the warnings found while building it.

        A climate option list above the panel's capacity is not cut: that one
        list is sent empty (the control is hidden, as when it has fewer than two
        options) and a warning names it. Everything else is unaffected."""
        layout = []
        warnings = {}
        for identity, page in pages.items():
            kind = page["kind"]
            if kind == 5:
                actions = []
                for action in page["actions"]:
                    entity = action["entity"]
                    state = self.snapshot(kind, entity)
                    label = action["name"] or getattr(state, "name", "") or entity or "未綁定"
                    status = UNBOUND if not entity else READY if available(state, scene=entity.startswith("scene.")) else UNAVAILABLE
                    actions.append([action["id"], self.display_name(label), status])
                layout.append([identity, kind, names[identity], [1, 1, 1, -1], "",
                               None, None, actions, results.get(identity)])
                continue
            entity = page["entities"][0]
            state = self.snapshot(kind, entity)
            caption = page["caption"]
            if not caption and self.control_schema == 0:
                caption = self.display_name(getattr(state, "name", ""))
            raw = page_state(kind, entity, state, advanced=self.control_schema == 1)
            value, advanced = raw if isinstance(raw, tuple) else (raw, 0)
            hidden = page.get("hidden", ())
            if "previous" in hidden:
                advanced &= ~PREVIOUS
            if "next" in hidden:
                advanced &= ~NEXT
            if self.control_schema == 1 and kind == 4 and "playback" in hidden and len(value) > 8:
                value[8] &= ~PLAYBACK
            cct = page_state(3, entity, state) if self.control_schema == 1 and kind == 0 and "cct" not in hidden else None
            climate = None
            if self.control_schema == 1 and kind == 1 and available(state):
                climate = []
                for action, current in (("mode", state.state), ("fan", state.attributes.get("fan_mode"))):
                    options = climate_options(state, action)
                    title = self.display_name(CLIMATE_LABELS.get(current, current or "--"))
                    overflow = action not in hidden and len(options) > MAX_CLIMATE_OPTIONS
                    if overflow:
                        warnings[(identity, action)] = (
                            f"設備「{getattr(self.entry, 'title', self.base)}」頁面「{names[identity]}」"
                            f"（{entity}）的冷氣{CLIMATE_KIND[action]}選項共 {len(options)} 個，"
                            f"超過旋鈕上限 {MAX_CLIMATE_OPTIONS} 個，已隱藏該組選項；其他控制不受影響。"
                            "請減少該實體的選項，或在頁面設定隱藏此選項。")
                    choices = [[climate_token(option), self.display_name(CLIMATE_LABELS.get(option, option))[:16]]
                               for option in options] if action not in hidden and len(options) > 1 and not overflow else []
                    climate.append([title, climate_token(current) if current else -1, choices])
            layout.append([identity, kind, names[identity], value, caption, advanced, cct, climate])

        metadata = getattr(self.hass, "data", {}).get("homeknob", {}).get("panel", {})
        payload = json.dumps(
            {"rev": revision, "layout": layout, "control_schema": self.control_schema, "bridge": metadata.get("bridge_version")},
            ensure_ascii=False, separators=(",", ":")
        ).encode()
        return payload, warnings

    @property
    def publish_warnings(self):
        return list(self.warnings.values())

    def _set_warnings(self, warnings):
        """Keep the current warnings; log each one once until it is gone."""
        self.warnings = warnings
        for key in [key for key in self._logged_warnings if key not in warnings]:
            self._logged_warnings.discard(key)
        for key, text in warnings.items():
            if key not in self._logged_warnings:
                self._logged_warnings.add(key)
                _LOGGER.warning("HomeKnob climate options hidden: %s", text)

    def diagnostic_summary(self):
        return {**self.stats, "warnings": len(self.warnings), "error": bool(self.publish_error)}

    @property
    def pages_topic(self):
        return f"{self.base}/homeknob/pages"

    def publish_limit(self):
        """Data bytes the panel takes in one pages message.

        The connected panel's announced limit; the last one seen while it is
        away; the v1.2.0 limit when nothing is known."""
        session = self.broker.session(self.entry.data.get("device_id"))
        limit = getattr(session, "publish_limit", lambda topic: None)(self.pages_topic)
        if limit is not None:
            self.known_limit = limit
        return self.known_limit if self.known_limit is not None else publish_data_limit(self.pages_topic)

    def capacity_error(self, raw_pages):
        """Why a candidate layout (the validated option list) cannot be shown, or None."""
        pages = {page["id"]: page for page in load_pages({LAYOUT: raw_pages}) if page["enabled"]}
        names = {identity: self.page_name(page) for identity, page in pages.items()}
        size = len(self._payload(pages, names, self.revision or "0" * 16, {})[0])
        limit = self.publish_limit()
        if size > limit:
            return (f"頁面配置約 {size} bytes，超過旋鈕可接收的 {limit} bytes。"
                    "請減少頁面、冷氣選項或縮短名稱。")
        return None

    def _reject(self, reason):
        self.publish_error = reason
        if reason != self._logged_error:
            self._logged_error = reason
            _LOGGER.warning("HomeKnob page configuration not sent: %s", reason)

    def publish(self, force=False):
        """Send the pages message. Identical content is not sent again, except
        `force`: the answer to a command is the feedback the panel waits for."""
        if not self.online:
            return  # Nothing is delivered; the panel gets a full snapshot when it connects.
        names = {identity: self.page_name(page) for identity, page in self.pages.items()}
        reset = names != self.published_names
        # A new revision only takes effect once the snapshot that carries it is accepted.
        revision = secrets.token_hex(8) if reset else self.revision
        payload, warnings = self._payload(self.pages, names, revision, {} if reset else self.results)
        self._set_warnings(warnings)
        limit = self.publish_limit()
        if len(payload) > limit:
            self.stats["rejected"] += 1
            self._reject(f"頁面配置 {len(payload)} bytes，超過旋鈕可接收的 {limit} bytes。"
                         "未送出，旋鈕保留上一次有效的配置。")
            return
        if reset:
            self._reset(revision)
            self.published_names = names
        elif payload == self._published and not force:
            self.publish_error = self._logged_error = None  # valid again, and the panel already has it
            self.stats["deduped"] += 1
            return
        if self.broker.publish(self.pages_topic, payload, retain=False):
            self.stats["sent"] += 1
            self._published = payload
            self.publish_error = self._logged_error = None
        else:
            self._published = None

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
                or action not in ("set", "power", "stop", "scene", "playback", "open", "close", "previous", "next", "cct", "mode", "fan")):
            return
        if action in ("open", "close", "previous", "next", "cct", "mode", "fan") and (
                self.control_schema != 1 or type(data.get("control_schema")) is not int
                or data["control_schema"] != self.control_schema):
            return
        target = None
        sequence = 0
        if action == "scene":
            sequence = data.get("seq")
            if (kind != 5 or type(sequence) is not int or sequence <= self.last_scene.get(identity, 0)):
                return
            target = next((item for item in self.pages[identity]["actions"]
                           if item["id"] == data.get("action_id")), None)
            if target is None:
                return
            self.last_scene[identity] = sequence
        elif kind == 5 or (action == "stop" and kind != 2) or (action == "playback" and kind != 4):
            return
        separate = action in ("playback", "previous", "next", "mode", "fan") or (action == "power" and kind in (1, 4))
        key = (identity, action if separate else "value")
        self.pending[key] = (self.revision, action, value, enabled, target, sequence)
        if self.worker is None or self.worker.done():
            self.worker = self.hass.async_create_task(self._flush())

    async def _flush(self):
        while self.pending:
            key = next(iter(self.pending))
            identity = key[0]
            revision, action, value, enabled, target, sequence = self.pending.pop(key)
            async with self.lock:
                if not self.online or revision != self.revision or load_pages(self.entry.options) != self.layout:
                    continue
                page = self.pages.get(identity)
                if not page:
                    continue
                kind = page["kind"]
                entity = target["entity"] if target else page["entities"][0]
                state = self.snapshot(kind, entity)
                if not available(state, scene=bool(entity and entity.startswith("scene."))):
                    if target:
                        self.results[identity] = [sequence, False]
                        self.publish()
                    continue
                if action in page.get("hidden", ()) or (action == "cct" and kind != 0) or (action in ("mode", "fan") and kind != 1):
                    continue
                command = ((entity.split(".", 1)[0], "turn_on", {}) if target
                           else service_for(3, "set", value, enabled, state) if action == "cct"
                           else service_for(kind, action, value, enabled, state))
                if not command:
                    continue
                domain, service, data = command
                accepted = False
                try:
                    await self.hass.services.async_call(
                        domain, service, {"entity_id": entity, **data}, blocking=True)
                    accepted = True
                except HomeAssistantError as error:
                    _LOGGER.warning("HomeKnob action failed: %s", error)
                except Exception as error:  # One bad service call must not stop the queue.
                    _LOGGER.warning("HomeKnob action failed unexpectedly (%s): %s", type(error).__name__, error)
                finally:
                    if target and revision == self.revision:
                        self.results[identity] = [sequence, accepted]
                    self.publish(force=True)

    async def close(self):
        self.online = False
        self.pending.clear()
        self.untrack()
        for unsubscribe in self.subscriptions:
            unsubscribe()
        if self.worker is not None:
            self.worker.cancel()
            await asyncio.gather(self.worker, return_exceptions=True)
