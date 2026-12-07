"""Dynamic pages over the real authenticated TCP link, with isolated HA fixtures."""
import asyncio
import json
import sys
import types
import unittest
from unittest.mock import patch

from test_link_protocol import LINK, NEEDS_CRYPTOGRAPHY, load_link_module

RUNTIME = load_link_module("link_runtime")
LAYOUT = load_link_module("homeknob_layout")
CC = load_link_module("command_channel")
KEY = bytes(range(32))
IDENTITY = "homeknob_001122334455"
BASE = f"homeknob/{IDENTITY}"

with patch.dict(sys.modules, {
    "homeassistant.core": types.SimpleNamespace(callback=lambda function: function),
    "homeassistant.exceptions": types.SimpleNamespace(HomeAssistantError=RuntimeError),
    "homeassistant.helpers.event": types.SimpleNamespace(
        async_track_state_change_event=lambda hass, ids, cb: lambda: None),
}):
    KNOB = load_link_module("homeknob")


def test_migration_validation_and_limit():
    pages = LAYOUT.load_pages({"homeknob_light": "light.first", "homeknob_scene_away": "scene.away"})
    assert len(pages) == 6 and pages[0]["entities"] == ["light.first"]
    assert pages[5]["actions"] == [{"id": "000000000002", "name": "", "entity": "scene.away"}]
    assert LAYOUT.load_pages({LAYOUT.LAYOUT: []}) == []
    broken = dict(pages[0], entities=["climate.wrong"], name="🌙")
    many = [dict(broken, id=f"{i:012x}") for i in range(20)]
    normalized = LAYOUT.load_pages({LAYOUT.LAYOUT: [None, *many, many[0]]})
    assert len(normalized) == 12 and normalized[0]["name"] == "" and normalized[0]["entities"] == [None]
    assert LAYOUT.valid_name("客廳、書房 2") and not LAYOUT.valid_name("🌙")
    assert not LAYOUT.valid_name("光" * 25)


@NEEDS_CRYPTOGRAPHY
class DynamicLinkTest(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        self.layout = [
            {"id": "000000000101", "kind": 0, "name": "客廳", "entities": ["light.first"], "enabled": True},
            {"id": "000000000102", "kind": 0, "name": "書房", "entities": ["light.second"], "enabled": True},
            {"id": "000000000103", "kind": 3, "name": "", "entities": ["light.first"], "enabled": True},
            {"id": "000000000104", "kind": 5, "name": "", "entities": ["scene.home", None, None], "enabled": True},
        ]
        entry = self.entry = types.SimpleNamespace(
            data=CC.with_pairing_key({"device_id": IDENTITY, "base_topic": BASE}, KEY),
            options={LAYOUT.LAYOUT: self.layout}, entry_id="knob",
        )
        self.calls = []
        color = dict(supported_color_modes=["color_temp"], brightness=100, color_temp_kelvin=3000,
                     min_color_temp_kelvin=2000, max_color_temp_kelvin=6000)
        self.states = {
            "light.first": types.SimpleNamespace(state="on", attributes=color),
            "light.second": types.SimpleNamespace(state="on", attributes=dict(color, brightness=220)),
            "scene.home": types.SimpleNamespace(state="unknown", attributes={}),
        }

        async def call(domain, action, data, blocking):
            self.calls.append((domain, action, data))

        hass = types.SimpleNamespace(states=self.states, services=types.SimpleNamespace(async_call=call),
                                     async_create_task=asyncio.create_task)
        self.runtime = RUNTIME.LinkRuntime(lambda: [entry])
        self.knob = KNOB.HomeKnob(hass, entry, self.runtime.broker)
        self.port = await self.runtime.server.async_start("127.0.0.1", [0])
        self.writer = None

    async def asyncTearDown(self):
        if self.writer:
            self.writer.close()
            await self.writer.wait_closed()
        await self.knob.close()
        await self.runtime.async_stop()

    async def read(self):
        header = await asyncio.wait_for(self.reader.readexactly(4), 2)
        body = await self.reader.readexactly(LINK.parse_frame_length(header))
        return self.opener.open(header, body) if self.opener else LINK.split_body(body)

    async def send(self, kind, payload):
        self.writer.write(self.sealer.frame(kind, payload))
        await self.writer.drain()

    async def connect(self):
        self.reader, self.writer = await asyncio.open_connection("127.0.0.1", self.port)
        nonce = bytes([2] * 16)
        self.opener = None
        hello = LINK.build_hello(IDENTITY, BASE, LINK.MODE_SESSION, CC.key_id_for_key(KEY), nonce)
        self.writer.write(LINK.plain_frame(LINK.TYPE_HELLO, hello))
        await self.writer.drain()
        kind, body = await self.read()
        self.assertEqual(kind, LINK.TYPE_WELCOME)
        panel, bridge = LINK.session_keys(KEY, IDENTITY, BASE, nonce, bytes.fromhex(json.loads(body)["n"]))
        self.sealer, self.opener = LINK.Sealer(panel), LINK.Opener(bridge)
        await self.send(LINK.TYPE_READY, b"")
        self.assertEqual((await self.read())[0], LINK.TYPE_READY)
        await self.send(LINK.TYPE_SUBSCRIBE, f"{BASE}/homeknob/pages".encode())
        await self.send(LINK.TYPE_PUBLISH, LINK.publish_payload(f"{BASE}/stat/connected", b"1", True))
        return await self.snapshot()

    async def snapshot(self):
        kind, payload = await self.read()
        self.assertEqual(kind, LINK.TYPE_PUBLISH)
        topic, body, retained = LINK.parse_publish(payload)
        self.assertEqual(topic, f"{BASE}/homeknob/pages")
        self.assertFalse(retained)
        return json.loads(body)

    async def command(self, rev, identity, action="set", value=54, seq=0, retain=False, action_id="000000000001", enabled=True):
        payload = json.dumps(dict(rev=rev, id=identity, action=action, value=value,
                                  seq=seq, enabled=enabled, action_id=action_id)).encode()
        await self.send(LINK.TYPE_PUBLISH, LINK.publish_payload(f"{BASE}/homeknob/set", payload, retain))

    async def test_volume_direction_mute_and_state_round_trip(self):
        identity = "000000000151"
        self.layout.append({"id": identity, "kind": 4, "name": "", "enabled": True,
                            "entities": ["media_player.receiver"]})
        state = self.states["media_player.receiver"] = types.SimpleNamespace(
            state="playing", attributes={"supported_features": 13, "volume_level": .42,
                                         "is_volume_muted": False})
        await self.knob.update(None, self.entry)
        current = await self.connect()
        self.assertEqual(current["layout"][-1][3], [4, 42, True, 0, 100, 1, "%", 3, 48, 13])
        await self.command(current["rev"], identity, "playback", enabled=False)
        await self.snapshot()
        self.assertEqual(self.calls[-1][:2], ("media_player", "media_pause"))
        state.state = "paused"
        state.attributes["supported_features"] = 16396
        self.knob.publish()
        self.assertEqual((await self.snapshot())["layout"][-1][3][8], 16)
        await self.command(current["rev"], identity, "playback")
        await self.snapshot()
        self.assertEqual(self.calls[-1][:2], ("media_player", "media_play"))
        await self.command(current["rev"], identity, "power", enabled=False)
        await self.snapshot()
        self.assertTrue(self.calls[-1][2]["is_volume_muted"])
        state.attributes["is_volume_muted"] = True
        self.knob.publish()
        self.assertFalse((await self.snapshot())["layout"][-1][3][2])

    async def test_pairing_requires_pending_flow_and_no_authenticated_session(self):
        self.assertIsNone(self.runtime.accept_pairing(IDENTITY, BASE))
        pending = self.runtime.begin_setup(IDENTITY, BASE, "homeknob")
        self.assertEqual(self.runtime.accept_pairing(IDENTITY, BASE), "homeknob")
        self.assertIsNone(self.runtime.accept_pairing(IDENTITY, BASE + "/other"))
        await self.connect()
        self.assertIsNone(self.runtime.accept_pairing(IDENTITY, BASE))
        self.writer.close()
        await self.writer.wait_closed()
        for _ in range(20):
            if not self.runtime.server.connected(IDENTITY):
                break
            await asyncio.sleep(.01)
        self.assertEqual(self.runtime.accept_pairing(IDENTITY, BASE), "homeknob")
        pending.close()

    async def test_scene_slots_publish_independent_names(self):
        scene = self.entry.options[LAYOUT.LAYOUT][3]
        scene["entities"][1] = "script.away"
        scene["scene_names"] = ["返家", "", ""]
        self.states["scene.home"].name = "回家燈光"
        self.states["script.away"] = types.SimpleNamespace(state="off", name="離家關燈")
        await self.knob.update(None, self.entry)
        snapshot = await self.connect()
        row = snapshot["layout"][3]
        self.assertEqual(row[7], [["000000000001", "返家", 4], ["000000000002", "離家關燈", 4]])
        await self.command(snapshot["rev"], row[0], "scene", seq=1, action_id="000000000002")
        self.assertEqual((await self.snapshot())["layout"][3][8], [1, True])
        self.assertEqual(self.calls[-1][:2], ("script", "turn_on"))
        self.states["script.away"].state = "unavailable"
        await self.command(snapshot["rev"], row[0], "scene", seq=2, action_id="000000000002")
        self.assertEqual((await self.snapshot())["layout"][3][8], [2, False])
        self.assertEqual(len(self.calls), 1)
        normalized = LAYOUT.load_pages(self.entry.options)
        normalized[3]["actions"].reverse()
        self.entry.options[LAYOUT.LAYOUT] = normalized
        await self.knob.update(None, self.entry)
        reordered = await self.snapshot()
        await self.command(snapshot["rev"], row[0], "scene", seq=3, action_id="000000000001")
        await self.command(reordered["rev"], row[0], "scene", seq=1, action_id="000000000001")
        self.assertEqual((await self.snapshot())["layout"][3][8], [1, True])
        self.assertEqual(self.calls[1][:2], ("scene", "turn_on"))
        self.assertEqual(len(self.calls), 2)

    async def test_device_settings_travel_on_authenticated_connection(self):
        await self.connect()
        leaf = f"{BASE}/homeknob/device_set"
        await self.send(LINK.TYPE_SUBSCRIBE, leaf.encode())
        report = dict(revision=3, normal=80, standby=10, dim_after=30,
                      off_after=60, remember=True, firmware="0.4.0-dev.1", heap=50000)
        await self.send(LINK.TYPE_PUBLISH, LINK.publish_payload(
            f"{BASE}/homeknob/device", json.dumps(report).encode(), False))
        await self.send(LINK.TYPE_PING, b"")
        self.assertEqual((await self.read())[0], LINK.TYPE_PONG)
        self.assertEqual(self.knob.device, report)
        self.assertFalse(KNOB.valid_device_settings({**report, "dim_after": 90}))
        self.assertTrue(KNOB.valid_device_settings({**report, "dim_after": 0}))
        payload = json.dumps({**report, "normal": 75}).encode()
        self.assertEqual(self.runtime.broker.publish(leaf, payload), 1)
        kind, message = await self.read()
        self.assertEqual(kind, LINK.TYPE_PUBLISH)
        self.assertEqual(LINK.parse_publish(message), (leaf, payload, False))

    async def test_advanced_command_requires_negotiated_schema(self):
        snapshot = await self.connect()
        identity = self.layout[0]["id"]
        payload = dict(id=identity, rev=snapshot["rev"], action="cct", value=4100, enabled=True)
        self.knob._command("", json.dumps({**payload, "control_schema": 1}).encode(), False)
        self.assertFalse(self.knob.pending)

        report = dict(revision=1, normal=80, standby=10, dim_after=30, off_after=60,
                      remember=True, control_schema=1)
        await self.send(LINK.TYPE_PUBLISH, LINK.publish_payload(
            f"{BASE}/homeknob/device", json.dumps(report).encode(), False))
        advanced = await self.snapshot()
        self.assertEqual(advanced["control_schema"], 1)
        self.assertEqual(advanced["layout"][0][6][1], 3000)
        self.assertNotEqual(advanced["rev"], snapshot["rev"])
        payload["rev"] = advanced["rev"]
        self.knob._command("", json.dumps(payload).encode(), False)
        self.assertFalse(self.knob.pending)
        self.knob._command("", json.dumps({**payload, "control_schema": 1}).encode(), False)
        await self.knob.worker
        self.assertEqual(self.calls[-1], ("light", "turn_on", {
            "entity_id": "light.first", "color_temp_kelvin": 4100}))

    async def test_caption_and_authenticated_layout_receipt(self):
        self.states["light.first"].name = "客廳主燈"
        self.entry.options[LAYOUT.LAYOUT][1]["caption"] = "自訂下排"
        await self.knob.update(None, self.entry)

        snapshot = await self.connect()
        self.assertEqual(snapshot["layout"][0][4], "客廳主燈")
        self.assertEqual(snapshot["layout"][1][4], "自訂下排")
        for revision in ("obsolete", snapshot["rev"]):
            await self.send(LINK.TYPE_PUBLISH, LINK.publish_payload(
                f"{BASE}/homeknob/applied", revision.encode(), False))
            await self.send(LINK.TYPE_PING, b"")
            self.assertEqual((await self.read())[0], LINK.TYPE_PONG)
            self.assertEqual(self.knob.applied_revision, revision if revision == snapshot["rev"] else "")

    async def test_reorder_rebind_shared_state_and_reconnect(self):
        snapshot = await self.connect()
        self.assertEqual([row[2] for row in snapshot["layout"][:2]], ["客廳", "書房"])
        first_id, second_id, _, scene_id = [p["id"] for p in self.layout]
        await self.command(snapshot["rev"], second_id)
        await self.snapshot()
        self.assertEqual(self.calls[-1][2]["entity_id"], "light.second")
        self.states["light.first"].state = "off"
        self.knob.publish()
        shared = (await self.snapshot())["layout"]
        self.assertFalse(shared[0][3][2])
        self.assertFalse(shared[2][3][2])

        changed = dict(self.layout[0], entities=["light.second"])
        self.entry.options[LAYOUT.LAYOUT] = [self.layout[1], changed, dict(self.layout[2], enabled=False), self.layout[3]]
        await self.knob.update(None, self.entry)
        revision = await self.snapshot()
        self.assertEqual([row[0] for row in revision["layout"]], [second_id, first_id, scene_id])
        await self.command(snapshot["rev"], first_id)  # Stale even though the ID survives.
        await self.command(revision["rev"], first_id)
        await self.snapshot()
        self.assertEqual(len(self.calls), 2)
        self.assertEqual(self.calls[-1][2]["entity_id"], "light.second")
        await self.command(revision["rev"], scene_id, "scene", 0, 1)
        await self.snapshot()
        await self.command(revision["rev"], scene_id, "scene", 0, 1)
        await self.command(revision["rev"], scene_id, "scene", 0, 2, retain=True)
        await asyncio.sleep(0.05)
        self.assertEqual(len(self.calls), 3)

        self.writer.close()
        await self.writer.wait_closed()
        renewed = await self.connect()
        self.assertNotEqual(renewed["rev"], revision["rev"])
        await self.command(revision["rev"], scene_id, "scene", 0, 3)
        self.entry.options[LAYOUT.LAYOUT] = []
        await self.knob.update(None, self.entry)
        self.assertEqual((await self.snapshot())["layout"], [])
        self.assertEqual(len(self.calls), 3)


def test_volume_uses_play_pause_and_keeps_wire_flags_compatible():
    controls = load_link_module("homeknob_controls")
    state = types.SimpleNamespace(state="playing", attributes={
        "supported_features": 16384 | 1 | 4 | 8, "volume_level": 0.42, "is_volume_muted": True,
    })
    view = controls.page_state(4, "media_player.test", state)
    assert view == [4, 42, False, 0, 100, 1, "%", 3, 48, 16397]
    assert controls.service_for(4, "playback", 42, False, state) == ("media_player", "media_pause", {})
    assert controls.service_for(4, "playback", 42, True, state) is None
    assert controls.service_for(4, "power", 42, True, state) == (
        "media_player", "volume_mute", {"is_volume_muted": False})
    state.attributes["supported_features"] = 8
    state.state = "idle"
    assert controls.page_state(4, "media_player.test", state)[8] == 0
    assert controls.service_for(4, "playback", 42, True, state) is None


def test_volume_support_is_checked_for_the_current_direction():
    controls = load_link_module("homeknob_controls")
    state = types.SimpleNamespace(state="playing", attributes={"supported_features": 1})
    assert controls.page_state(4, "media_player.test", state)[8] == 48
    assert controls.service_for(4, "playback", 0, False, state) == ("media_player", "media_pause", {})
    assert controls.service_for(4, "playback", 0, True, state) is None
    state.state = "paused"
    state.attributes["supported_features"] = 16384
    assert controls.page_state(4, "media_player.test", state)[8] == 16
    assert controls.service_for(4, "playback", 0, True, state) == ("media_player", "media_play", {})


def test_advanced_services_require_actual_capabilities():
    controls = load_link_module("homeknob_controls")
    switch = types.SimpleNamespace(domain="switch", state="off", attributes={})
    assert controls.page_state(0, "switch.test", switch)[7] == controls.POWER
    assert controls.service_for(0, "power", 0, True, switch) == ("switch", "turn_on", {})
    assert controls.service_for(0, "set", 20, True, switch) is None
    cover = types.SimpleNamespace(state="closed", attributes={"supported_features": 1 | 4 | 8})
    assert controls.page_state(2, "cover.test", cover)[1] is None
    assert controls.service_for(2, "set", 10, True, cover) is None
    assert controls.service_for(2, "open", 0, True, cover) == ("cover", "open_cover", {})
    assert controls.service_for(2, "close", 0, True, cover) is None
    media = types.SimpleNamespace(state="playing", attributes={"supported_features": 32})
    assert controls.page_state(4, "media_player.test", media, advanced=True)[1] == controls.NEXT
    assert controls.service_for(4, "previous", 0, True, media) is None
    assert controls.service_for(4, "next", 0, True, media) == ("media_player", "media_next_track", {})


def test_climate_uses_actual_option_tokens_and_does_not_invent_a_setpoint():
    controls = load_link_module("homeknob_controls")
    modes = ["off", "cool", "heat", "dry", "fan_only", "vendor_mode"]
    state = types.SimpleNamespace(state="fan_only", attributes={
        "supported_features": 1 | 8, "min_temp": 16, "max_temp": 30,
        "hvac_modes": modes, "fan_modes": ["auto", "silent", "low", "medium", "high"],
    })
    assert controls.climate_options(state, "mode") == modes[1:]
    assert controls.service_for(1, "set", 240, True, state) is None
    assert controls.service_for(1, "fan", controls.climate_token("silent"), True, state) == (
        "climate", "set_fan_mode", {"fan_mode": "silent"})
    assert controls.service_for(1, "mode", controls.climate_token("off"), True, state) is None
    assert controls.service_for(1, "mode", controls.climate_token("vendor_mode"), True, state) == (
        "climate", "set_hvac_mode", {"hvac_mode": "vendor_mode"})


def test_automatic_name_survives_unavailable_and_renames():
    entity = "light.living_room"
    state = types.SimpleNamespace(state="on", attributes={"friendly_name": "客廳主燈"})
    knob = KNOB.HomeKnob.__new__(KNOB.HomeKnob)
    knob.hass = types.SimpleNamespace(states={entity: state})
    knob.entity_names = {}
    page = {"name": "", "kind": 0, "entities": [entity]}
    assert knob.page_name(page) == "客廳主燈"
    state.state = "unavailable"
    state.attributes = {}
    assert knob.page_name(page) == "客廳主燈"
    state.state = "on"
    state.attributes["friendly_name"] = "客廳壁燈"
    assert knob.page_name(page) == "客廳壁燈"
    assert page["name"] == ""
    assert knob.page_name(dict(page, name="自訂燈光")) == "自訂燈光"
    assert knob.page_name(dict(page, entities=[None])) == "燈光亮度"
    assert knob.page_name({"kind": 5, "name": ""}) == "場景控制"
