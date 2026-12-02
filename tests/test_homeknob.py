"""Exercise HomeKnob against the actual encrypted broker and a fake HA light."""
import asyncio
import json
import sys
import types
import unittest
from unittest.mock import patch

from test_link_server import CC, KEY, LINK, NEEDS_CRYPTOGRAPHY, PanelClient, RUNTIME, entry, settle
from test_link_protocol import load_link_module

with patch.dict(sys.modules, {
    "homeassistant.core": types.SimpleNamespace(callback=lambda function: function),
    "homeassistant.exceptions": types.SimpleNamespace(HomeAssistantError=RuntimeError),
    "homeassistant.helpers.event": types.SimpleNamespace(
        async_track_state_change_event=lambda hass, ids, cb: hass.track(ids[0], cb)),
}):
    KNOB = load_link_module("homeknob")

ID = "homeknob_001122334455"


@NEEDS_CRYPTOGRAPHY
class HomeKnobTest(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        self.entry = entry(device_id=ID, base=ID)
        self.entry.options[KNOB.LIGHT] = "light.first"
        self.other = entry()
        self.runtime = RUNTIME.LinkRuntime(lambda: [self.entry, self.other])
        self.port = await self.runtime.server.async_start("127.0.0.1", [0])
        self.states = {}
        self.events = {}
        self.calls = []
        self.set_state("light.first", "on", 128)
        self.set_state("light.second", "off", 200)
        hass = types.SimpleNamespace(
            states=self.states, services=types.SimpleNamespace(async_call=self.call),
            async_create_task=asyncio.create_task, track=self.track)
        self.knob = KNOB.HomeKnob(hass, self.entry, self.runtime.broker)
        self.clients = []

    async def asyncTearDown(self):
        await self.knob.close()
        for client in self.clients:
            client.close()
        await self.runtime.async_stop()

    def track(self, entity, callback):
        self.events[entity] = callback
        return lambda: self.events.pop(entity)

    def set_state(self, entity, state, brightness):
        self.states[entity] = types.SimpleNamespace(
            state=state, attributes={"supported_color_modes": ["brightness"], "brightness": brightness})
        if entity in self.events:
            self.events[entity](None)

    async def call(self, domain, service, data, blocking):
        self.calls.append((domain, service, data))
        entity = data["entity_id"]
        if service == "turn_off":
            self.set_state(entity, "off", self.states[entity].attributes["brightness"])
        else:
            self.set_state(entity, "on", round(data["brightness_pct"] * 255 / 100))

    async def connect(self, config):
        client = PanelClient(self.port)
        self.clients.append(client)
        frame, _ = await client.hello(
            LINK.MODE_SESSION, config.data["device_id"], config.data["base_topic"],
            KEY, CC.key_id_for_key(KEY))
        self.assertEqual(frame, LINK.TYPE_WELCOME)
        return client

    async def state(self, client):
        topic, value, retain = await client.receive_publish()
        self.assertEqual(topic, f"{ID}/homeknob/state")
        self.assertFalse(retain)
        return json.loads(value)

    async def test_light_rebind_and_reconnect(self):
        client = await self.connect(self.entry)
        await client.subscribe(f"{ID}/homeknob/state")
        await client.publish(f"{ID}/stat/connected", b"1", True)
        first = await self.state(client)
        self.assertEqual((first["value"], first["enabled"]), (50, True))
        first_command = json.dumps(dict(rev=first["rev"], value=60, enabled=True)).encode()
        other = await self.connect(self.other)
        await other.publish(f"{ID}/homeknob/set", first_command)
        await client.publish(f"{ID}/homeknob/set", first_command, True)
        await settle()
        self.assertEqual(self.calls, [])
        await client.publish(f"{ID}/homeknob/set", first_command)
        self.assertEqual((await self.state(client))["value"], 60)
        self.assertEqual((await self.state(client))["value"], 60)
        self.assertEqual(self.calls[-1][2], {"entity_id": "light.first", "brightness_pct": 60})

        self.entry.options[KNOB.LIGHT] = "light.second"
        await self.knob.update(None, self.entry)
        second = await self.state(client)
        self.assertNotEqual(first["rev"], second["rev"])
        await client.publish(f"{ID}/homeknob/set", first_command)
        await settle()
        self.assertEqual(len(self.calls), 1)
        self.set_state("light.second", "on", 192)
        self.assertEqual((await self.state(client))["value"], 75)
        await client.publish(f"{ID}/homeknob/set",
                             json.dumps(dict(rev=second["rev"], value=75, enabled=False)).encode())
        self.assertFalse((await self.state(client))["enabled"])
        self.assertEqual(self.calls[-1], ("light", "turn_off", {"entity_id": "light.second"}))

        client.close()
        await settle()
        self.set_state("light.second", "on", 102)
        resumed = await self.connect(self.entry)
        await resumed.subscribe(f"{ID}/homeknob/state")
        await resumed.publish(f"{ID}/stat/connected", b"1", True)
        snapshot = await self.state(resumed)
        self.assertEqual((snapshot["value"], snapshot["enabled"]), (40, True))
        self.assertNotEqual(snapshot["rev"], second["rev"])
        self.assertEqual(len(self.calls), 2)

    async def test_coalesces_while_light_service_is_busy(self):
        client = await self.connect(self.entry)
        await client.subscribe(f"{ID}/homeknob/state")
        await client.publish(f"{ID}/stat/connected", b"1", True)
        state = await self.state(client)
        started = asyncio.Event()
        resume = asyncio.Event()

        async def service(domain, action, data, blocking):
            started.set()
            await resume.wait()
            await self.call(domain, action, data, blocking)

        self.knob.hass.services.async_call = service

        async def brightness(value):
            await client.publish(f"{ID}/homeknob/set",
                                 json.dumps(dict(rev=state["rev"], value=value, enabled=True)).encode())

        await brightness(60)
        await asyncio.wait_for(started.wait(), 2)
        for value in range(61, 71):
            await brightness(value)
        await settle()
        resume.set()
        for _ in range(4):
            await self.state(client)
        self.assertEqual([call[2]["brightness_pct"] for call in self.calls], [60, 70])

    async def test_six_pages_shared_light_and_scene_at_most_once(self):
        keys = KNOB.PAGE_KEYS
        self.entry.options.update(dict(zip(keys, (
            "light.first", "climate.ac", "cover.curtain", "light.first",
            "media_player.speaker", "scene.home", None, "scene.night",
        ))))
        def fixture(entity, state, **attributes):
            self.states[entity] = types.SimpleNamespace(state=state, attributes=attributes)
        fixture("light.first", "on", supported_color_modes=["color_temp"], brightness=128,
                color_temp_kelvin=3000, min_color_temp_kelvin=2200, max_color_temp_kelvin=4500)
        fixture("climate.ac", "cool", supported_features=1, temperature=23.5,
                min_temp=16, max_temp=30, target_temp_step=0.5, hvac_modes=["off", "cool"])
        fixture("cover.curtain", "opening", supported_features=12, current_position=42)
        fixture("media_player.speaker", "playing", supported_features=12, volume_level=0.42,
                is_volume_muted=False)
        fixture("scene.home", "unknown")
        fixture("scene.night", "unavailable")

        def track(entities, callback):
            self.events.update({entity: callback for entity in entities})
            return lambda: [self.events.pop(entity, None) for entity in entities]

        from unittest.mock import AsyncMock, patch
        self.knob.hass.services.async_call = AsyncMock()
        with patch.object(KNOB, "async_track_state_change_event",
                          side_effect=lambda hass, entities, callback: track(entities, callback)):
            await self.knob.update(None, self.entry)

        client = await self.connect(self.entry)
        await client.subscribe(f"{ID}/homeknob/state")
        await client.publish(f"{ID}/stat/connected", b"1", True)
        first = await self.state(client)
        self.assertEqual(first["pages"][1], [4, 235, True, 160, 300, 5, "°C", 3])
        self.assertEqual(first["pages"][2], [4, 42, True, 0, 100, 1, "%", 13])
        self.assertEqual(first["pages"][3], [4, 3000, True, 2200, 4500, 100, "K", 3])
        self.assertEqual(first["scenes"], [4, 1, 3])

        async def send(page, action, value=0, enabled=True, seq=0):
            await client.publish(f"{ID}/homeknob/set", json.dumps(dict(
                rev=first["rev"], page=page, action=action, value=value, enabled=enabled, seq=seq,
            )).encode())

        actions = [
            (0, "power", 0, False, ("light", "turn_off", {"entity_id": "light.first"})),
            (1, "set", 245, True, ("climate", "set_temperature", {"entity_id": "climate.ac", "temperature": 24.5})),
            (1, "power", 0, False, ("climate", "set_hvac_mode", {"entity_id": "climate.ac", "hvac_mode": "off"})),
            (2, "set", 60, True, ("cover", "set_cover_position", {"entity_id": "cover.curtain", "position": 60})),
            (2, "stop", 0, True, ("cover", "stop_cover", {"entity_id": "cover.curtain"})),
            (3, "set", 3400, True, ("light", "turn_on", {"entity_id": "light.first", "color_temp_kelvin": 3400})),
            (4, "set", 55, True, ("media_player", "volume_set", {"entity_id": "media_player.speaker", "volume_level": .55})),
            (4, "power", 0, False, ("media_player", "volume_mute", {"entity_id": "media_player.speaker", "is_volume_muted": True})),
            (5, "scene", 0, True, ("scene", "turn_on", {"entity_id": "scene.home"})),
        ]
        for page, action, value, enabled, expected in actions:
            await send(page, action, value, enabled, 1)
            await self.state(client)
            self.assertEqual(self.knob.hass.services.async_call.await_args.args, expected)

        self.states["light.first"].state = "off"
        self.events["light.first"](None)
        rebound = await self.state(client)
        self.assertFalse(rebound["pages"][0][2])
        self.assertFalse(rebound["pages"][3][2])

        await send(5, "scene", 0, True, 1)
        await send(5, "scene", 2, True, 2)
        await send(1, "set", 500)
        await settle()
        self.assertEqual(self.knob.hass.services.async_call.await_count, len(actions))
        client.close()
        await settle()
        client = await self.connect(self.entry)
        await client.subscribe(f"{ID}/homeknob/state")
        await client.publish(f"{ID}/stat/connected", b"1", True)
        resumed = await self.state(client)
        self.assertNotEqual(resumed["rev"], first["rev"])
        await send(5, "scene", 0, True, 3)
        await settle()
        self.assertEqual(self.knob.hass.services.async_call.await_count, len(actions))
