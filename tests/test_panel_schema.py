"""Run with Home Assistant installed to exercise the panel WebSocket handlers."""
from copy import deepcopy
from types import SimpleNamespace

import pytest

pytest.importorskip("homeassistant")
from custom_components.homeknob import panel
from custom_components.homeknob.homeknob_layout import LAYOUT, load_pages


def test_legacy_client_cannot_overwrite_actions():
    legacy = [{"id": "abcdef012345", "kind": 5, "name": "場景", "enabled": True,
               "entities": ["scene.home", None, "scene.night"], "scene_names": ["回家", "", "晚安"]}]
    entry = SimpleNamespace(options={LAYOUT: legacy})
    knob = SimpleNamespace(entry=entry, online=False, layout=[])
    updates = []
    hass = SimpleNamespace(
        data={"homeknob": {"entries": {"knob": knob}, "panel": panel.panel_metadata()}},
        states={"scene.home": None, "scene.night": None, "script.cinema": object()},
        config_entries=SimpleNamespace(async_update_entry=lambda _, **kwargs: updates.append(kwargs)),
    )
    replies = []
    connection = SimpleNamespace(user=SimpleNamespace(is_admin=True),
                                 send_result=lambda *args: replies.append(args),
                                 send_error=lambda *args: replies.append(args))
    pages = load_pages(entry.options)
    assert entry.options[LAYOUT] is legacy
    assert [item["id"] for item in pages[0]["actions"]] == ["000000000001", "000000000003"]
    assert [item["name"] for item in pages[0]["actions"]] == ["回家", "晚安"]
    msg = dict(id=1, device="knob", version=panel.version(pages), pages=legacy)
    panel.save(hass, connection, msg)
    assert replies[-1][1] == "schema_mismatch"
    panel.config(hass, connection, {"id": 2})
    assert replies[-1][1] == "schema_mismatch"
    panel.save(hass, connection, {**msg, "schema_version": 1})
    assert replies[-1][1] == "schema_mismatch"
    msg["schema_version"] = panel.SCHEMA_VERSION
    panel.save(hass, connection, msg)
    assert replies[-1][1] == "invalid_format"

    for field, value, code in [
        ("name", "🌙", "unsupported_character"),
        ("entity", "light.cinema", "unsupported_entity"),
        ("entity", "script.missing", "unsupported_entity"),
    ]:
        changed = deepcopy(pages)
        changed[0]["actions"][0][field] = value
        panel.save(hass, connection, {**msg, "pages": changed})
        assert replies[-1][1] == code
    assert not updates
    pages[0]["actions"].extend(
        {"id": f"{i:012x}", "name": "", "entity": "script.cinema"} for i in range(4, 10)
    )
    assert len(pages[0]["actions"]) == 8
    panel.save(hass, connection, {**msg, "pages": pages})
    assert updates[-1]["options"][LAYOUT] == pages
    panel.save(hass, connection, {**msg, "pages": [
        {**pages[0], "actions": pages[0]["actions"] + [{"id": "000000000010", "name": "", "entity": None}]}
    ]})
    assert replies[-1][1] == "invalid_format"
    assert len(updates) == 1


def test_device_settings_require_current_revision_and_authenticated_subscriber():
    sent = []
    replies = []
    settings = dict(normal=80, standby=10, dim_after=30, off_after=60, remember=True)
    knob = SimpleNamespace(
        online=True, device={**settings, "revision": 2}, base="homeknob/test",
        broker=SimpleNamespace(publish=lambda *args: sent.append(args) or 1),
    )
    hass = SimpleNamespace(data={"homeknob": {"entries": {"knob": knob}}})
    connection = SimpleNamespace(user=SimpleNamespace(is_admin=True),
                                 send_result=lambda *args: replies.append(args),
                                 send_error=lambda *args: replies.append(args))
    msg = dict(id=1, device="knob", schema_version=panel.SCHEMA_VERSION, revision=1, settings=settings)
    panel.device_save(hass, connection, msg)
    assert replies[-1][1] == "conflict"
    msg["revision"] = 2
    panel.device_save(hass, connection, {**msg, "settings": {**settings, "standby": 81}})
    assert replies[-1][1] == "invalid_format"
    assert not sent
    panel.device_save(hass, connection, msg)
    assert sent[-1][0] == "homeknob/test/homeknob/device_set"
    assert replies[-1][1] == {"revision": 3}
    knob.online = False
    panel.device_save(hass, connection, msg)
    assert replies[-1][1] == "offline"
    assert len(sent) == 1


def test_manifest_only_release_invalidates_panel_cache(tmp_path, monkeypatch):
    asset = tmp_path / "panel.js"
    font = tmp_path / "dial.woff"
    manifest = tmp_path / "manifest.json"
    asset.write_bytes(b"unchanged module")
    font.write_bytes(b"unchanged font")
    monkeypatch.setattr(panel, "ASSET", asset)
    monkeypatch.setattr(panel, "DIAL_FONT", font)
    manifest.write_text('{"version":"1.0.0-beta.1"}')
    old = panel.panel_metadata()
    manifest.write_text('{"version":"1.0.0-beta.2"}')
    new = panel.panel_metadata()
    assert new["bridge_version"] == "1.0.0-beta.2"
    assert new["frontend_version"] != old["frontend_version"]
    assert new["schema_version"] == old["schema_version"]
