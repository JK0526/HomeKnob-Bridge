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
