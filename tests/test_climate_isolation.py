"""One climate option list above the panel's capacity hides only that list (1.2.1-beta.2)."""
import json
import unittest
from types import SimpleNamespace

from test_capacity_dedupe import (BASE, FakeBroker, KNOB, LEGACY_BODY, LINK, climate_pages, climate_state,
                                   lights, make_knob, online)

LIMIT = KNOB.MAX_CLIMATE_OPTIONS


def build(climates=1, options=24, label=4, frame=70_000, light_count=2):
    pages, states = climate_pages(climates, options=options, label_chars=label)
    light_pages, light_states = lights(light_count)
    for page in light_pages:                      # distinct ids from the climate pages
        page["id"] = "0000000000f" + page["id"][-1]
    pages += light_pages
    states.update(light_states)
    knob, broker, entry = make_knob(pages, states, FakeBroker(frame_max=frame))
    online(knob, 1)
    return knob, broker, pages, states


def rows(broker):
    return {row[0]: row for row in json.loads(broker.sent[-1])["layout"]}


def groups(row):
    return [len(group[2]) for group in row[7]]


def brightness(broker):
    return [row[3][1] for row in json.loads(broker.sent[-1])["layout"] if row[1] == 0]


class ClimateIsolationTest(unittest.TestCase):
    def test_23_24_25_options(self):
        for count, hidden in ((23, False), (24, False), (25, True)):
            with self.subTest(count=count):
                knob, broker, pages, states = build(options=count)
                self.assertEqual(len(broker.sent), 1)               # always a snapshot
                row = rows(broker)["000000000001"]
                self.assertEqual(groups(row), [0, 0] if hidden else [count, count])
                self.assertEqual(len(knob.publish_warnings), 2 if hidden else 0)
                self.assertEqual(row[3][0], 4)                       # the page itself stays READY
                # Lights keep syncing either way.
                states["light.l1"].attributes["brightness"] = 255
                knob._state_changed(None)
                self.assertEqual(brightness(broker)[0], 100)

    def test_no_truncation_and_other_controls_intact(self):
        knob, broker, pages, states = build(options=25)
        row = rows(broker)["000000000001"]
        self.assertEqual(groups(row), [0, 0])                        # not the first 24
        # Power, temperature, title and flags are the same as for a legal list.
        legal_knob, legal_broker, _, _ = build(options=24)
        legal = rows(legal_broker)["000000000001"]
        for index in (0, 1, 2, 3, 4, 5, 6):
            self.assertEqual(row[index], legal[index], index)
        self.assertEqual([g[0] for g in row[7]], [g[0] for g in legal[7]])   # titles of both groups

    def test_one_group_over_the_limit_the_other_kept(self):
        pages, states = climate_pages(1, options=24, label_chars=1)
        state = climate_state(24, 1)
        state.attributes["fan_modes"] = state.attributes["fan_modes"] + ["x1", "x2"]   # 26 fan modes
        states["climate.c1"] = state
        knob, broker, entry = make_knob(pages, states, FakeBroker(frame_max=70_000))
        online(knob, 1)
        self.assertEqual(groups(rows(broker)["000000000001"]), [24, 0])
        (warning,) = knob.publish_warnings
        for text in ("風量", "26", str(LIMIT), "climate.c1", knob.base):
            self.assertIn(text, warning)

    def test_one_page_over_the_limit_the_others_kept(self):
        pages, states = climate_pages(3, options=24, label_chars=1)
        states["climate.c2"] = climate_state(30, 1)
        knob, broker, entry = make_knob(pages, states, FakeBroker(frame_max=70_000))
        online(knob, 1)
        found = rows(broker)
        self.assertEqual(groups(found["000000000001"]), [24, 24])
        self.assertEqual(groups(found["000000000002"]), [0, 0])
        self.assertEqual(groups(found["000000000003"]), [24, 24])
        self.assertEqual(len(knob.publish_warnings), 2)

    def test_lights_keep_updating_during_overflow(self):
        knob, broker, pages, states = build(options=25)
        for value, expected in ((255, 100), (128, 50), (51, 20)):
            states["light.l1"].attributes["brightness"] = value
            knob._state_changed(None)
            self.assertEqual(brightness(broker)[0], expected)
        self.assertTrue(knob.warnings)

    def test_first_connection_and_reconnects_during_overflow(self):
        knob, broker, pages, states = build(options=25)
        topic = f"{BASE}/stat/connected"
        for _ in range(3):
            broker.sent.clear()
            knob._connected(topic, b"0", False)
            knob._connected(topic, b"1", False)       # control schema 0 until the panel reports
            self.assertEqual(len(broker.sent), 1)
            knob.control_schema = 1
            knob._reset()
            knob.publish()
            self.assertEqual(groups(rows(broker)["000000000001"]), [0, 0])
        self.assertEqual(len(knob.warnings), 2)

    def test_recovery_restores_options_and_clears_warnings(self):
        knob, broker, pages, states = build(options=24)
        sent = len(broker.sent)
        for cycle in range(4):                         # repeated overflow / recovery
            with self.subTest(cycle=cycle):
                states["climate.c1"] = climate_state(25, 4)
                knob._state_changed(None)
                self.assertEqual(groups(rows(broker)["000000000001"]), [0, 0])
                self.assertEqual(len(knob.publish_warnings), 2)
                states["climate.c1"] = climate_state(24, 4)
                knob._state_changed(None)             # identical to the pre-overflow message
                self.assertEqual(groups(rows(broker)["000000000001"]), [24, 24])
                self.assertEqual(knob.publish_warnings, [])
        # Every change was sent: nothing was swallowed by de-duplication.
        self.assertEqual(len(broker.sent), sent + 8)

    def test_warning_is_logged_once_and_again_after_it_cleared(self):
        knob, broker, pages, states = build(options=24)
        with self.assertLogs(KNOB.__name__, "WARNING") as logs:
            states["climate.c1"] = climate_state(25, 4)
            for _ in range(5):
                knob._state_changed(None)
                knob.publish(force=True)
        self.assertEqual(len(logs.records), 2)           # one per group, not per publish
        states["climate.c1"] = climate_state(24, 4)
        knob._state_changed(None)
        with self.assertLogs(KNOB.__name__, "WARNING") as logs:
            states["climate.c1"] = climate_state(26, 4)
            knob._state_changed(None)
        self.assertEqual(len(logs.records), 2)           # a new episode is reported again
        self.assertIn("26", logs.records[0].getMessage())

    def test_user_hidden_group_is_not_a_warning(self):
        pages, states = climate_pages(1, options=30, label_chars=1)
        pages[0]["hidden"] = ["mode", "fan"]
        knob, broker, entry = make_knob(pages, states, FakeBroker(frame_max=70_000))
        online(knob, 1)
        self.assertEqual(knob.publish_warnings, [])

    def test_save_is_not_blocked_by_an_option_list(self):
        pages, states = climate_pages(1, options=25, label_chars=1)
        knob, broker, entry = make_knob(pages, states, FakeBroker(frame_max=70_000))
        online(knob, 1)
        self.assertIsNone(knob.capacity_error(pages))

    def test_legacy_firmware_gets_the_same_isolation_and_the_size_guard_still_holds(self):
        knob, broker, pages, states = build(options=25, label=1, frame=LEGACY_BODY)
        self.assertEqual(groups(rows(broker)["000000000001"]), [0, 0])
        self.assertLessEqual(len(broker.sent[-1]), LINK.publish_data_limit(f"{BASE}/homeknob/pages"))
        big_knob, big_broker, _, _ = build(climates=6, options=24, label=16, frame=LEGACY_BODY)
        self.assertEqual(big_broker.sent, [])             # whole-frame overflow is still held back
        self.assertIn("可接收的", big_knob.publish_error)

    def test_counters_and_dedupe_do_not_block_recovery(self):
        knob, broker, pages, states = build(options=25)
        sent = knob.stats["sent"]
        knob._state_changed(None)
        knob._state_changed(None)
        self.assertEqual((knob.stats["sent"], knob.stats["deduped"]), (sent, 2))
        states["climate.c1"] = climate_state(24, 4)
        knob._state_changed(None)
        self.assertEqual(knob.stats["sent"], sent + 1)
        self.assertEqual(groups(rows(broker)["000000000001"]), [24, 24])


if __name__ == "__main__":
    unittest.main()
