"""Admin-only HomeKnob configuration using the existing config entries."""
import hashlib
import json
import re
from pathlib import Path

import voluptuous as vol
from homeassistant.components import panel_custom, websocket_api
from homeassistant.components.http import StaticPathConfig

from .homeknob import DEVICE_FIELDS, HomeKnob, valid_device_settings
from .homeknob_controls import ADJUST, POWER, STOP, PLAYBACK, OPEN, CLOSE, PREVIOUS, NEXT, available, capabilities, climate_options
from .homeknob_layout import DOMAINS, LAYOUT, MAX_NAME, MAX_PAGES, NAME_GLYPHS, load_pages


SCHEMA_VERSION = 3
RELOAD_MESSAGE = "面板與 Bridge 的配置版本不相容，請重新載入 Home Assistant 頁面。"
ASSET = Path(__file__).with_name("panel.js")
DIAL_FONT = ASSET.with_name("homeknob-dial.woff")


def panel_metadata():
    manifest = json.loads(ASSET.with_name("manifest.json").read_text(encoding="utf-8"))
    # A version-only release must also refresh the cached sidebar module.
    digest = hashlib.sha256(ASSET.read_bytes() + DIAL_FONT.read_bytes() +
                            b"\0" + manifest["version"].encode()).hexdigest()[:16]
    return {"bridge_version": manifest["version"], "frontend_version": digest,
            "schema_version": SCHEMA_VERSION}


def check_schema(connection, msg):
    supplied = msg.get("schema_version")
    if type(supplied) is int and supplied == SCHEMA_VERSION:
        return True
    connection.send_error(msg["id"], "schema_mismatch", RELOAD_MESSAGE)
    return False


def validate_layout(raw):
    if not isinstance(raw, list) or len(raw) > MAX_PAGES:
        return "invalid_format", f"頁面配置必須是最多 {MAX_PAGES} 頁的清單。"
    for index, page in enumerate(raw, 1):
        if not isinstance(page, dict):
            return "invalid_format", f"第 {index} 頁的配置格式不正確。"
        if type(page.get("enabled")) is not bool:
            return "invalid_format", f"第 {index} 頁的啟用狀態格式不正確。"

        names = [(f"第 {index} 頁上排標題", page.get("name"))]
        kind = page.get("kind")
        if type(kind) is not int or not 0 <= kind < len(DOMAINS):
            return "invalid_format", f"第 {index} 頁的控制類型不正確。"
        if kind == 5:
            actions = page.get("actions")
            if not isinstance(actions, list) or not 1 <= len(actions) <= 8:
                return "invalid_format", f"第 {index} 頁必須包含 1 至 8 個動作。"
            for slot, action in enumerate(actions, 1):
                if not isinstance(action, dict):
                    return "invalid_format", f"第 {index} 頁第 {slot} 個動作格式不正確。"
                names.append((f"第 {index} 頁第 {slot} 個動作名稱", action.get("name")))
            entities = [action.get("entity") for action in actions]
            domains = ("scene", "script")
        else:
            names.append((f"第 {index} 頁下排名稱", page.get("caption")))
            entities = page.get("entities")
            domains = ("light", "switch") if kind == 0 else (DOMAINS[kind],)
        for label, name in names:
            if not isinstance(name, str) or len(name) > MAX_NAME:
                return "invalid_format", f"{label}須為最多 {MAX_NAME} 字的文字。"
            invalid = next((char for char in name if char not in NAME_GLYPHS), None)
            if invalid is not None:
                return "unsupported_character", f"{label}包含不支援字元 {invalid!r}。"
        if not isinstance(entities, list):
            return "invalid_format", f"第 {index} 頁的實體配置格式不正確。"
        for entity in entities:
            if entity is None:
                continue
            if not isinstance(entity, str) or not re.fullmatch(r"[a-z0-9_]+\.[a-z0-9_]+", entity):
                return "invalid_format", f"第 {index} 頁的實體 ID 格式不正確。"
            if entity.split(".", 1)[0] not in domains:
                return "unsupported_entity", f"第 {index} 頁的實體不支援此控制：{entity}"
    if load_pages({LAYOUT: raw}) != raw:
        return "invalid_format", "頁面配置欄位不正確，或頁面／動作 ID 無效或重複。"
    return None


def version(pages):
    return hashlib.sha256(json.dumps(pages, sort_keys=True).encode()).hexdigest()


@websocket_api.websocket_command({
    vol.Required("type"): "homeknob/config", vol.Optional("schema_version"): object,
})
@websocket_api.require_admin
def config(hass, connection, msg):
    if not check_schema(connection, msg):
        return
    devices = []
    for knob in hass.data["homeknob"]["entries"].values():
        pages = load_pages(knob.entry.options)
        devices.append(dict(id=knob.entry.entry_id, name=knob.entry.title,
                            online=knob.online, pages=pages, version=version(pages),
                            device=getattr(knob, "device", None),
                            entity_names={entity: knob.entity_name(entity) for page in pages
                                          if page["kind"] != 5
                                          for entity in page["entities"] if entity},
                            error=getattr(knob, "publish_error", None),
                            warnings=list(getattr(knob, "publish_warnings", [])),
                            synced=knob.online and knob.layout == pages
                            and knob.applied_revision == knob.revision))
    entities = [{"id": state.entity_id, "name": state.name, "display": HomeKnob.display_name(state.attributes.get("friendly_name") or state.entity_id)}
                for state in hass.states.async_all() if state.domain in (*DOMAINS, "script", "switch")]
    connection.send_result(msg["id"], dict(devices=devices, entities=entities, **hass.data["homeknob"]["panel"]))


@websocket_api.websocket_command({
    vol.Required("type"): "homeknob/save", vol.Required("device"): str,
    vol.Required("version"): str, vol.Required("pages"): object,
    vol.Optional("schema_version"): object,
})
@websocket_api.require_admin
def save(hass, connection, msg):
    if not check_schema(connection, msg):
        return
    knob = hass.data["homeknob"]["entries"].get(msg["device"])
    if knob is None:
        connection.send_error(msg["id"], "not_found", "找不到設備")
        return
    original = load_pages(knob.entry.options)
    if version(original) != msg["version"]:
        connection.send_error(msg["id"], "conflict", "配置已變更，請重新載入")
        return
    pages = msg["pages"]
    if error := validate_layout(pages):
        connection.send_error(msg["id"], *error)
        return
    check = getattr(knob, "capacity_error", None)
    if check and (reason := check(pages)):
        # Checked before the layout is stored: the last valid one stays in force.
        connection.send_error(msg["id"], "capacity_exceeded", reason)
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
                    connection.send_error(msg["id"], "unsupported_entity", f"找不到實體：{entity}")
                    return
            continue
        for index, entity in enumerate(page["entities"]):
            if entity is None:
                continue
            state = hass.states.get(entity)
            caps = capabilities(kind, state) if state and kind != 5 else None
            if available(state) and (caps and caps[4] & (ADJUST | POWER | STOP | PLAYBACK | OPEN | CLOSE | PREVIOUS | NEXT)
                                     or kind == 1 and any(len(climate_options(state, key)) > 1 for key in ("mode", "fan"))):
                continue
            previous_entities = previous.get("entities", [])
            if (previous.get("kind") == kind and index < len(previous_entities)
                    and previous_entities[index] == entity):
                continue
            connection.send_error(msg["id"], "unsupported_entity", f"實體不支援此控制：{entity}")
            return
    hass.config_entries.async_update_entry(knob.entry, options={**knob.entry.options, LAYOUT: pages})
    connection.send_result(msg["id"], {"version": version(pages), "online": knob.online})


@websocket_api.websocket_command({
    vol.Required("type"): "homeknob/device_save",
    vol.Required("device"): str,
    vol.Required("revision"): int,
    vol.Required("settings"): dict,
    vol.Optional("schema_version"): object,
})
@websocket_api.require_admin
def device_save(hass, connection, msg):
    if not check_schema(connection, msg):
        return
    knob = hass.data["homeknob"]["entries"].get(msg["device"])
    if knob is None or not knob.online or knob.device is None:
        connection.send_error(msg["id"], "offline", "等待設備連線及回報設定。")
        return
    if msg["revision"] != knob.device["revision"]:
        connection.send_error(msg["id"], "conflict", "設備設定已變更，請重新載入。")
        return
    values = msg["settings"]
    if set(values) != set(DEVICE_FIELDS) or not valid_device_settings(values):
        connection.send_error(msg["id"], "invalid_format", "請檢查亮度範圍及閒置時間順序。")
        return
    payload = json.dumps({**values, "revision": msg["revision"]}, separators=(",", ":")).encode()
    if not knob.broker.publish(f"{knob.base}/homeknob/device_set", payload):
        connection.send_error(msg["id"], "offline", "設備尚未訂閱設定。")
        return
    connection.send_result(msg["id"], {"revision": (msg["revision"] % 0xFFFFFFFF) + 1})


async def register(hass):
    metadata = await hass.async_add_executor_job(panel_metadata)
    hass.data.setdefault("homeknob", {})["panel"] = metadata
    digest = metadata["frontend_version"]
    url = f"/homeknob-assets/panel-{digest}.js"
    await hass.http.async_register_static_paths([
        StaticPathConfig(url, str(ASSET), False),
        StaticPathConfig(f"/homeknob-assets/dial-{digest}.woff", str(DIAL_FONT), False),
    ])
    websocket_api.async_register_command(hass, config)
    websocket_api.async_register_command(hass, save)
    websocket_api.async_register_command(hass, device_save)
    await panel_custom.async_register_panel(
        hass, "homeknob", f"homeknob-manager-{digest}", sidebar_title="HomeKnob",
        sidebar_icon="mdi:knob", module_url=url, require_admin=True,
    )
