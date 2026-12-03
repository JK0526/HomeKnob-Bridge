"""Admin-only HomeKnob configuration using the existing config entries."""
import hashlib
import json
from pathlib import Path

import voluptuous as vol
from homeassistant.components import panel_custom, websocket_api
from homeassistant.components.http import StaticPathConfig

from .homeknob import HomeKnob
from .homeknob_controls import capabilities
from .homeknob_layout import DOMAINS, LAYOUT, MAX_PAGES, load_pages


def version(pages):
    return hashlib.sha256(json.dumps(pages, sort_keys=True).encode()).hexdigest()


@websocket_api.websocket_command({vol.Required("type"): "homeknob/config"})
@websocket_api.require_admin
def config(hass, connection, msg):
    devices = []
    for knob in hass.data["homeknob"]["entries"].values():
        pages = load_pages(knob.entry.options)
        devices.append(dict(id=knob.entry.entry_id, name=knob.entry.title,
                            online=knob.online, pages=pages, version=version(pages),
                            synced=knob.online and knob.layout == pages
                            and knob.applied_revision == knob.revision))
    entities = [{"id": state.entity_id, "name": state.name, "display": HomeKnob.display_name(state.name)}
                for state in hass.states.async_all() if state.domain in (*DOMAINS, "script")]
    connection.send_result(msg["id"], dict(devices=devices, entities=entities))


@websocket_api.websocket_command({
    vol.Required("type"): "homeknob/save", vol.Required("device"): str,
    vol.Required("version"): str, vol.Required("pages"): list,
})
@websocket_api.require_admin
def save(hass, connection, msg):
    knob = hass.data["homeknob"]["entries"].get(msg["device"])
    if knob is None:
        connection.send_error(msg["id"], "not_found", "找不到設備")
        return
    original = load_pages(knob.entry.options)
    if version(original) != msg["version"]:
        connection.send_error(msg["id"], "conflict", "配置已變更，請重新載入")
        return
    raw = msg["pages"]
    pages = load_pages({LAYOUT: raw}) if len(raw) <= MAX_PAGES else []
    if len(raw) > MAX_PAGES or pages != raw:
        connection.send_error(msg["id"], "invalid_format", "頁面配置或字型不支援")
        return
    old = {page["id"]: page for page in original}
    for page in pages:
        kind = page["kind"]
        previous = old.get(page["id"], {})
        if kind == 5:
            old_actions = {item["id"]: item["entity"] for item in previous.get("actions", [])}
            for item in page["actions"]:
                entity = item["entity"]
                if entity and not hass.states.get(entity) and old_actions.get(item["id"]) != entity:
                    connection.send_error(msg["id"], "unsupported", f"找不到實體：{entity}")
                    return
            continue
        for index, entity in enumerate(page["entities"]):
            if entity is None:
                continue
            state = hass.states.get(entity)
            caps = capabilities(kind, state) if state and kind != 5 else None
            if state and (kind == 5 or caps and caps[4] & 7):
                continue
            previous_entities = previous.get("entities", [])
            if (previous.get("kind") == kind and index < len(previous_entities)
                    and previous_entities[index] == entity):
                continue
            connection.send_error(msg["id"], "unsupported", f"實體不支援此控制：{entity}")
            return
    hass.config_entries.async_update_entry(knob.entry, options={**knob.entry.options, LAYOUT: pages})
    connection.send_result(msg["id"], {"version": version(pages), "online": knob.online})


async def register(hass):
    await hass.http.async_register_static_paths([
        StaticPathConfig("/homeknob-assets/panel.js", str(Path(__file__).with_name("panel.js")), False)
    ])
    websocket_api.async_register_command(hass, config)
    websocket_api.async_register_command(hass, save)
    await panel_custom.async_register_panel(
        hass, "homeknob", "homeknob-manager", sidebar_title="HomeKnob",
        sidebar_icon="mdi:knob", module_url="/homeknob-assets/panel.js", require_admin=True,
    )
