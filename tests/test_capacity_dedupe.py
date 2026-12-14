"""Frame capacity, snapshot de-duplication and service isolation (1.2.1)."""
import asyncio
import json
import types
import unittest
from types import SimpleNamespace

from test_homeknob import KNOB, LAYOUT
from test_link_protocol import LINK, NEEDS_CRYPTOGRAPHY, load_link_module

SERVER = load_link_module("link_server")
RUNTIME = load_link_module("link_runtime")
CC = load_link_module("command_channel")
KEY = bytes(range(32))
IDENTITY = "homeknob_001122334455"
BASE = f"homeknob/{IDENTITY}"
TOPIC = f"{BASE}/homeknob/pages"
LEGACY_BODY = LINK.LEGACY_PANEL_FRAME
# Big5 characters the display font has.
WORDS = "一二三四五六七八九十甲乙丙丁戊己庚辛"


class FakeBroker:
    """The parts of LinkBroker a HomeKnob uses, with a controllable panel."""

    def __init__(self, frame_max=LEGACY_BODY, delivered=1):
        self.sent, self.delivered, self.frame_max = [], delivered, frame_max
        self.has_session = True

    def subscribe(self, topic_filter, deliver):
        return lambda: None

    def publish(self, topic, payload, retain=False):
        if self.delivered:
            self.sent.append(payload)
        return self.delivered

    def session(self, device_id):
        if not self.has_session:
            return None
        return SimpleNamespace(publish_limit=lambda topic: LINK.publish_data_limit(topic, self.frame_max))


def climate_state(count, label_chars=16, fan=True):
    modes = [WORDS[i % len(WORDS)] * label_chars + str(i) for i in range(count)]
    attrs = {"hvac_modes": ["off", *modes], "fan_modes": modes, "supported_features": 8 | 128 | 256,
             "temperature": 25, "min_temp": 16, "max_temp": 30, "target_temp_step": 1,
             "hvac_action": "cooling", "current_temperature": 26}
    return SimpleNamespace(state="cool", attributes=attrs)


def make_knob(pages, states, broker=None, calls=None):
    entry = SimpleNamespace(data={"device_id": IDENTITY, "base_topic": BASE},
                            options={LAYOUT.LAYOUT: pages}, entry_id="knob")
    calls = calls if calls is not None else []

    async def call(domain, service, data, blocking):
        calls.append((domain, service))

    hass = SimpleNamespace(states=SimpleNamespace(get=states.get), services=SimpleNamespace(async_call=call),
                           async_create_task=asyncio.ensure_future)
    broker = broker or FakeBroker()
    knob = KNOB.HomeKnob(hass, entry, broker)
    return knob, broker, entry


def light(index):
    return {"id": f"{index:012x}", "kind": 0, "name": WORDS[index % len(WORDS)], "entities": [f"light.l{index}"],
            "enabled": True}


def lights(count=2):
    states = {f"light.l{i}": SimpleNamespace(state="on", attributes={"supported_color_modes": ["brightness"],
                                                                     "brightness": 128}) for i in range(1, count + 1)}
    return [light(i) for i in range(1, count + 1)], states


def climate_pages(count, options=24, label_chars=16):
    pages = [{"id": f"{i:012x}", "kind": 1, "name": WORDS[i % len(WORDS)], "entities": [f"climate.c{i}"],
              "enabled": True} for i in range(1, count + 1)]
    states = {f"climate.c{i}": climate_state(options, label_chars) for i in range(1, count + 1)}
    return pages, states


def online(knob, schema=0):
    """The panel connects; with schema 1 it then reports its advanced controls."""
    knob._connected(f"{BASE}/stat/connected", b"1", False)
    if schema:
        knob.broker.sent.clear()
        knob.control_schema = schema
        knob._reset()
        knob.publish()


class FrameLimitTest(unittest.TestCase):
    def test_limits_follow_the_real_frame_overhead(self):
        # body = type 1 + flags 1 + topic length 2 + topic + data + tag 16
        topic = "homeknob/homeknob_001122334455/homeknob/pages"
        overhead = 4 + len(topic) + 16
        self.assertEqual(LINK.publish_data_limit(topic), LEGACY_BODY - overhead)
        self.assertGreater(LINK.publish_data_limit(topic), 15_000)
        self.assertEqual(LINK.publish_data_limit(topic, 70_000), LINK.MAX_PAYLOAD)
        self.assertEqual(LINK.publish_data_limit(topic, 10), 0)
        # The data limit is exact: a frame of that many bytes is LEGACY_BODY long.
        sealer = LINK.Sealer(bytes(32))
        limit = LINK.publish_data_limit(topic)
        frame = sealer.frame(LINK.TYPE_PUBLISH, LINK.publish_payload(topic, bytes(limit), False))
        self.assertEqual(len(frame) - 4, LEGACY_BODY)
        frame = sealer.frame(LINK.TYPE_PUBLISH, LINK.publish_payload(topic, bytes(limit + 1), False))
        self.assertEqual(len(frame) - 4, LEGACY_BODY + 1)
        # The largest legal frame fits the frame limit of the protocol.
        long_topic = "t/" + "x" * 253
        frame = sealer.frame(LINK.TYPE_PUBLISH, LINK.publish_payload(long_topic, bytes(LINK.MAX_PAYLOAD), False))
        self.assertEqual(len(frame) - 4, 1 + 3 + 255 + LINK.MAX_PAYLOAD + 16)
        self.assertLessEqual(len(frame) - 4, LINK.MAX_FRAME)
        with self.assertRaises(LINK.ProtocolError):
            LINK.publish_payload(topic, bytes(LINK.MAX_PAYLOAD + 1), False)
        with self.assertRaises(LINK.ProtocolError):
            LINK.parse_frame_length((LINK.MAX_FRAME + 1).to_bytes(4, "big"))
        with self.assertRaises(LINK.ProtocolError):
            LINK.parse_frame_length((0).to_bytes(4, "big"))
        with self.assertRaises(LINK.ProtocolError):
            LINK.parse_frame_length(b"\0\0")

    @NEEDS_CRYPTOGRAPHY
    def test_hello_announces_capacity_only_when_it_is_credible(self):
        def hello(**fields):
            raw = json.loads(LINK.build_hello(IDENTITY, BASE, LINK.MODE_SESSION, "0123456789abcdef", bytes(16)))
            raw.update(fields)
            return LINK.parse_hello(json.dumps(raw).encode())

        self.assertEqual(hello()["mf"], LEGACY_BODY)                    # v1.2.0 firmware
        self.assertEqual(hello(mf=70_000)["mf"], 70_000)                # new firmware
        for bad in (LEGACY_BODY, 0, -1, 70_001, "70000", 70_000.0, True, None, [70_000]):
            self.assertEqual(hello(mf=bad)["mf"], LEGACY_BODY, bad)
        pair = LINK.parse_hello(LINK.build_hello(IDENTITY, BASE, LINK.MODE_PAIR))
        self.assertNotIn("mf", pair)

    def connection(self, frame_max=LEGACY_BODY):
        server = SimpleNamespace(log_due=lambda key: True)
        link = SERVER._Connection(server, None, "peer")
        link.device_id, link.frame_max = IDENTITY, frame_max
        return link

    def queued(self, link):
        items = []
        while not link._queue.empty():
            items.append(link._queue.get_nowait())
        return items

    def test_oversized_messages_are_not_sent_to_a_panel_that_cannot_take_them(self):
        limit = LINK.publish_data_limit(TOPIC)
        legacy = self.connection()
        legacy.send_publish(TOPIC, bytes(limit), True)
        self.assertEqual(len(self.queued(legacy)), 1)
        with self.assertLogs(SERVER.__name__, "WARNING"):
            legacy.send_publish(TOPIC, bytes(limit + 1), True)
        self.assertEqual(self.queued(legacy), [])
        modern = self.connection(70_000)
        for size in (limit + 1, 22_957, LINK.MAX_PAYLOAD):
            modern.send_publish(TOPIC, bytes(size), False)
        self.assertEqual(len(self.queued(modern)), 3)
        with self.assertLogs(SERVER.__name__, "WARNING"):
            modern.send_publish(TOPIC, bytes(LINK.MAX_PAYLOAD + 1), False)
        self.assertEqual(self.queued(modern), [])


@NEEDS_CRYPTOGRAPHY
class HandshakeCapacityTest(unittest.IsolatedAsyncioTestCase):
    """Real sockets: what a panel announces decides what the Bridge sends it."""

    async def asyncSetUp(self):
        entry = SimpleNamespace(data=CC.with_pairing_key({"device_id": IDENTITY, "base_topic": BASE}, KEY),
                                options={}, entry_id="knob")
        self.runtime = RUNTIME.LinkRuntime(lambda: [entry])
        self.port = await self.runtime.server.async_start("127.0.0.1", [0])
        self.writers = []

    async def asyncTearDown(self):
        for writer in self.writers:
            writer.close()
        await self.runtime.async_stop()

    async def connect(self, **hello_fields):
        reader, writer = await asyncio.open_connection("127.0.0.1", self.port)
        self.writers.append(writer)
        nonce = bytes([2] * 16)
        hello = LINK.build_hello(IDENTITY, BASE, LINK.MODE_SESSION, CC.key_id_for_key(KEY), nonce, **hello_fields)
        writer.write(LINK.plain_frame(LINK.TYPE_HELLO, hello))
        await writer.drain()

        async def read(opener=None):
            header = await asyncio.wait_for(reader.readexactly(4), 2)
            body = await reader.readexactly(LINK.parse_frame_length(header))
            return opener.open(header, body) if opener else LINK.split_body(body)

        kind, body = await read()
        self.assertEqual(kind, LINK.TYPE_WELCOME)
        panel, bridge = LINK.session_keys(KEY, IDENTITY, BASE, nonce, bytes.fromhex(json.loads(body)["n"]))
        sealer, opener = LINK.Sealer(panel), LINK.Opener(bridge)
        writer.write(sealer.frame(LINK.TYPE_READY))
        self.assertEqual((await read(opener))[0], LINK.TYPE_READY)
        writer.write(sealer.frame(LINK.TYPE_SUBSCRIBE, TOPIC.encode()))
        await writer.drain()
        for _ in range(100):
            if self.runtime.broker.session(IDENTITY) and TOPIC in self.runtime.broker.session(IDENTITY).subscriptions:
                break
            await asyncio.sleep(0.01)
        return read, opener, writer

    async def test_a_panel_gets_what_its_buffer_holds(self):
        limit = LINK.publish_data_limit(TOPIC)
        for fields, sizes, received in (
            ({}, (6_000, limit, limit + 1, 22_957), [6_000, limit]),                 # v1.2.0 firmware
            ({"mf": 70_000}, (limit, 22_957, LINK.MAX_PAYLOAD), [limit, 22_957, LINK.MAX_PAYLOAD]),
            ({"mf": 5}, (limit, limit + 1), [limit]),                                # not credible: legacy
        ):
            with self.subTest(fields=fields):
                read, opener, writer = await self.connect(**fields)
                for size in sizes:
                    self.runtime.broker.publish(TOPIC, bytes(size))
                await asyncio.sleep(0.05)
                got = []
                for _ in received:
                    kind, payload = await read(opener)
                    self.assertEqual(kind, LINK.TYPE_PUBLISH)
                    got.append(len(LINK.parse_publish(payload)[1]))
                self.assertEqual(got, received)
                # Nothing else follows: the connection is still healthy and silent.
                writer.write(b"")
                with self.assertRaises(asyncio.TimeoutError):
                    await asyncio.wait_for(read(opener), 0.1)
                writer.close()
                self.runtime.server.disconnect(IDENTITY)
                await asyncio.sleep(0.05)

    def test_a_v120_bridge_ignores_the_new_hello_field(self):
        # The v1.2.0 parse_hello, run on a hello with "mf": unknown keys are not read.
        import subprocess, sys
        original = subprocess.run(["git", "show", "v1.2.0:custom_components/homeknob/link_protocol.py"],
                                  capture_output=True, text=True, cwd=str(__import__("pathlib").Path(__file__).parents[1]))
        if original.returncode:
            self.skipTest("tag v1.2.0 is not available")
        namespace = {"__name__": "legacy_link_protocol"}
        exec(compile(original.stdout.replace("from __future__ import annotations", ""), "v1.2.0", "exec"), namespace)
        hello = namespace["parse_hello"](LINK.build_hello(IDENTITY, BASE, LINK.MODE_SESSION, "0123456789abcdef",
                                                          bytes(16), mf=70_000))
        self.assertEqual(hello["id"], IDENTITY)
        self.assertNotIn("mf", hello)


class SnapshotCapacityTest(unittest.IsolatedAsyncioTestCase):
    def sizes(self, pages_count):
        pages, states = climate_pages(pages_count)
        knob, broker, _ = make_knob(pages, states, FakeBroker(frame_max=70_000))
        online(knob, 1)
        return len(broker.sent[-1])

    def pages_for(self, size):
        count = 1
        while self.sizes(count) < size and count < 12:
            count += 1
        return count

    def test_typical_snapshots_pass_a_v120_panel(self):
        pages, states = lights(4)
        knob, broker, _ = make_knob(pages, states)
        online(knob)
        self.assertEqual(len(broker.sent), 1)
        self.assertLess(len(broker.sent[0]), 11_000)
        self.assertIsNone(knob.publish_error)

    def test_large_snapshots_reach_new_firmware_but_not_v120(self):
        for target in (16_801, 22_957):
            count = self.pages_for(target)
            pages, states = climate_pages(count)
            legacy_broker = FakeBroker()
            legacy, _, _ = make_knob(pages, states, legacy_broker)
            with self.assertLogs(KNOB.__name__, "WARNING") as logs:
                online(legacy, 1)
                legacy.publish()
                legacy.publish()
            # Held back with an explicit reason, logged once, never offered to the panel.
            self.assertEqual(legacy_broker.sent, [])
            self.assertIn("可接收的", legacy.publish_error)
            self.assertEqual(len(logs.records), 1)
            modern_broker = FakeBroker(frame_max=70_000)
            modern, _, _ = make_knob(pages, states, modern_broker)
            online(modern, 1)
            self.assertEqual(len(modern_broker.sent), 1)
            self.assertGreaterEqual(len(modern_broker.sent[0]), target)
            self.assertIsNone(modern.publish_error)

    def test_save_is_refused_before_the_layout_is_stored(self):
        pages, states = lights(2)
        knob, broker, entry = make_knob(pages, states)
        online(knob, 1)
        big, big_states = climate_pages(self.pages_for(16_801))
        states.update(big_states)
        reason = knob.capacity_error(big)
        self.assertIn("超過旋鈕可接收", reason)
        self.assertIsNone(knob.capacity_error(pages))
        # A panel that announced more accepts the same layout.
        knob2, _, _ = make_knob(pages, states, FakeBroker(frame_max=70_000))
        online(knob2, 1)
        self.assertIsNone(knob2.capacity_error(big))
        # Offline: the last known limit, else v1.2.0.
        knob2.broker.has_session = False
        self.assertIsNone(knob2.capacity_error(big))
        knob3, _, _ = make_knob(pages, states, FakeBroker(frame_max=70_000))
        knob3.control_schema = 1
        knob3.broker.has_session = False
        self.assertIn("超過旋鈕可接收", knob3.capacity_error(big))

    def test_climate_options_beyond_the_firmware_capacity_are_refused_not_cut(self):
        pages, states = climate_pages(1, options=24, label_chars=1)
        knob, broker, _ = make_knob(pages, states, FakeBroker(frame_max=70_000))
        online(knob, 1)
        row = json.loads(broker.sent[-1])["layout"][0]
        self.assertEqual([len(group[2]) for group in row[7]], [24, 24])
        sent = len(broker.sent)
        states["climate.c1"] = climate_state(25, 1)
        knob.publish()
        self.assertEqual(len(broker.sent), sent)  # the last valid snapshot stays in force
        self.assertIn("24", knob.publish_error)
        self.assertIn("隱藏", knob.publish_error)
        self.assertIn("25", knob.capacity_error(pages))
        # Hiding the control is the user's explicit choice and is accepted.
        hidden = [dict(pages[0], hidden=["mode", "fan"])]
        self.assertIsNone(knob.capacity_error(hidden))
        states["climate.c1"] = climate_state(24, 1)
        knob.publish()
        self.assertEqual(len(broker.sent), sent)      # same as what the panel already shows
        self.assertIsNone(knob.publish_error)
        states["climate.c1"].state = "heat"
        knob.publish()
        self.assertEqual(len(broker.sent), sent + 1)

    def test_the_revision_of_a_held_back_snapshot_is_not_adopted(self):
        pages, states = lights(2)
        for page in pages:
            page["name"] = ""                      # named after the HA entity
        states["light.l1"].attributes["friendly_name"] = "客廳"
        knob, broker, _ = make_knob(pages, states)
        online(knob)
        revision, sent = knob.revision, len(broker.sent)
        states["light.l1"].attributes["friendly_name"] = "書房"
        broker.frame_max = 120                     # nothing fits
        knob.publish()
        self.assertEqual((knob.revision, len(broker.sent)), (revision, sent))
        self.assertTrue(knob.publish_error)
        broker.frame_max = LEGACY_BODY
        knob.publish()
        self.assertNotEqual(knob.revision, revision)
        self.assertEqual(json.loads(broker.sent[-1])["layout"][0][2], "書房")
        self.assertIsNone(knob.publish_error)


class DedupeTest(unittest.TestCase):
    def setUp(self):
        self.pages, self.states = lights(2)
        self.knob, self.broker, self.entry = make_knob(self.pages, self.states)

    def test_offline_does_nothing(self):
        calls = []
        original = self.knob._payload
        self.knob._payload = lambda *args: calls.append(1) or original(*args)
        self.knob.publish()
        self.knob._state_changed(None)
        self.assertEqual((calls, self.broker.sent), ([], []))

    def test_identical_content_is_sent_once(self):
        online(self.knob)
        self.assertEqual(len(self.broker.sent), 1)
        for _ in range(3):
            self.knob._state_changed(None)
        self.assertEqual(len(self.broker.sent), 1)
        # An attribute that no page shows changes nothing on the wire.
        self.states["light.l1"].attributes["effect"] = "rainbow"
        self.knob._state_changed(None)
        self.assertEqual(len(self.broker.sent), 1)
        # A shown value does.
        self.states["light.l1"].attributes["brightness"] = 200
        self.knob._state_changed(None)
        self.assertEqual(len(self.broker.sent), 2)
        self.states["light.l1"].state = "off"
        self.knob._state_changed(None)
        self.assertEqual(len(self.broker.sent), 3)
        self.assertEqual(len({json.loads(item)["rev"] for item in self.broker.sent}), 1)

    def test_reconnect_resends_even_when_nothing_changed(self):
        online(self.knob)
        first = self.broker.sent[-1]
        self.knob._connected(f"{BASE}/stat/connected", b"0", False)
        self.assertFalse(self.knob.online)
        self.knob._state_changed(None)
        self.assertEqual(len(self.broker.sent), 1)
        self.knob._connected(f"{BASE}/stat/connected", b"1", False)
        self.assertEqual(len(self.broker.sent), 2)
        self.assertEqual(json.loads(self.broker.sent[-1])["layout"], json.loads(first)["layout"])
        self.assertNotEqual(json.loads(self.broker.sent[-1])["rev"], json.loads(first)["rev"])
        # The same connection announced again (a replaced session) is also complete.
        self.knob._connected(f"{BASE}/stat/connected", b"1", False)
        self.assertEqual(len(self.broker.sent), 3)

    def test_config_change_rename_and_reload_publish(self):
        online(self.knob)
        revision = json.loads(self.broker.sent[-1])["rev"]
        self.pages[0]["name"] = "二"
        asyncio.run(self.knob.update(None, self.entry))
        snapshot = json.loads(self.broker.sent[-1])
        self.assertEqual((len(self.broker.sent), snapshot["layout"][0][2]), (2, "二"))
        self.assertNotEqual(snapshot["rev"], revision)
        # Reloading an unchanged layout is a new revision and a full snapshot.
        asyncio.run(self.knob.update(None, self.entry))
        self.assertEqual(len(self.broker.sent), 3)
        self.assertNotEqual(json.loads(self.broker.sent[-1])["rev"], snapshot["rev"])
        # An entity renamed in HA changes a page name taken from it.
        self.pages[1]["name"] = ""
        self.states["light.l2"].attributes["friendly_name"] = "客廳"
        asyncio.run(self.knob.update(None, self.entry))
        self.assertEqual(json.loads(self.broker.sent[-1])["layout"][1][2], "客廳")

    def test_a_failed_delivery_never_suppresses_the_next_one(self):
        online(self.knob)
        self.broker.delivered = 0                      # panel not subscribed yet
        self.states["light.l1"].attributes["brightness"] = 200
        self.knob._state_changed(None)
        self.assertEqual(len(self.broker.sent), 1)
        self.broker.delivered = 1
        self.knob._state_changed(None)                 # same content as the failed one
        self.assertEqual(len(self.broker.sent), 2)
        self.knob._state_changed(None)
        self.assertEqual(len(self.broker.sent), 2)

    def test_a_command_answer_is_always_sent(self):
        online(self.knob)
        self.knob.publish(force=True)
        self.assertEqual(len(self.broker.sent), 2)


class ServiceIsolationTest(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        self.pages, self.states = lights(3)
        self.pages.append({"id": "0000000000a1", "kind": 5, "name": "", "entities": ["scene.home", None, None],
                           "enabled": True})
        self.states["scene.home"] = SimpleNamespace(state="scattered", attributes={})
        self.calls, self.failures = [], []
        self.knob, self.broker, self.entry = make_knob(self.pages, self.states, calls=self.calls)
        online(self.knob)

        async def call(domain, service, data, blocking):
            if self.failures:
                raise self.failures.pop(0)
            self.calls.append((data["entity_id"], service))

        self.knob.hass.services.async_call = call

    def command(self, identity, value, **fields):
        payload = dict(rev=self.knob.revision, id=identity, action="set", value=value, enabled=True,
                       seq=0, action_id="000000000001")
        payload.update(fields)
        self.knob._command(f"{BASE}/homeknob/set", json.dumps(payload).encode(), False)

    async def test_any_failure_leaves_the_worker_running(self):
        import voluptuous
        for error in (KNOB.HomeAssistantError("boom"), ValueError("bad value"),
                      voluptuous.Invalid("extra keys not allowed"), TimeoutError("slow"),
                      RuntimeError("unexpected")):
            with self.subTest(error=type(error).__name__):
                self.calls.clear()
                self.failures[:] = [error]
                self.command("000000000001", 40)
                self.command("000000000002", 50)
                with self.assertLogs(KNOB.__name__, "WARNING") as logs:
                    await asyncio.wait_for(self.knob.worker, 2)
                # The first call failed, the second still ran, nothing is left queued.
                self.assertEqual(self.calls, [("light.l2", "turn_on")])
                self.assertFalse(self.knob.pending)
                self.assertIn("failed", logs.output[0])
                self.assertNotIn(KNOB.base_for(IDENTITY) + "KEY", logs.output[0])

    async def test_failed_scene_is_reported_as_failed(self):
        self.failures[:] = [ValueError("scene exploded")]
        self.command("0000000000a1", 0, action="scene", seq=1, action_id="000000000001")
        with self.assertLogs(KNOB.__name__, "WARNING"):
            await asyncio.wait_for(self.knob.worker, 2)
        self.assertEqual(self.knob.results["0000000000a1"], [1, False])
        self.assertEqual(json.loads(self.broker.sent[-1])["layout"][-1][8], [1, False])
        self.command("0000000000a1", 0, action="scene", seq=2, action_id="000000000001")
        await asyncio.wait_for(self.knob.worker, 2)
        self.assertEqual(self.knob.results["0000000000a1"], [2, True])
        self.assertEqual(self.calls, [("scene.home", "turn_on")])

    async def test_cancellation_is_not_swallowed(self):
        started = asyncio.Event()

        async def hang(domain, service, data, blocking):
            started.set()
            await asyncio.sleep(60)

        self.knob.hass.services.async_call = hang
        self.command("000000000001", 40)
        await asyncio.wait_for(started.wait(), 2)
        worker = self.knob.worker
        await self.knob.close()                      # Bridge unload cancels the worker
        self.assertTrue(worker.cancelled())
        self.assertFalse(self.knob.online)
        self.assertEqual(self.knob.pending, {})
        # Cancelling the task directly also ends it instead of looping on.
        self.knob.online = True
        self.knob.hass.services.async_call = hang
        started.clear()
        self.command("000000000001", 41)
        await asyncio.wait_for(started.wait(), 2)
        self.knob.worker.cancel()
        with self.assertRaises(asyncio.CancelledError):
            await self.knob.worker


if __name__ == "__main__":
    unittest.main()
