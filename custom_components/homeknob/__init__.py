"""HomeKnob local encrypted connection and per-device page bindings."""
from homeassistant.const import EVENT_HOMEASSISTANT_STOP
from homeassistant.helpers import config_validation as cv, device_registry as dr

from .homeknob import HomeKnob, base_for
from .homeknob_layout import LAYOUT, load_pages
from .link_runtime import LinkRuntime

DOMAIN = "homeknob"
CONFIG_SCHEMA = cv.config_entry_only_config_schema(DOMAIN)


async def async_setup(hass, config):
    await ensure_runtime(hass)
    from .panel import register
    await register(hass)
    return True


async def ensure_runtime(hass):
    domain = hass.data.setdefault(DOMAIN, {"entries": {}})
    if "link" not in domain:
        runtime = LinkRuntime(lambda: hass.config_entries.async_entries(DOMAIN))
        domain["link"] = runtime
        await runtime.async_start()

        async def stop(event):
            await runtime.async_stop()

        hass.bus.async_listen_once(EVENT_HOMEASSISTANT_STOP, stop)
    return domain["link"]


async def async_setup_entry(hass, entry):
    identity = entry.data.get("device_id")
    if not base_for(identity) or entry.data.get("base_topic") != base_for(identity):
        return False
    runtime = await ensure_runtime(hass)
    dr.async_get(hass).async_get_or_create(
        config_entry_id=entry.entry_id, identifiers={(DOMAIN, identity)},
        name=entry.title, manufacturer="HomeKnob", model="HomeKnob",
    )
    if LAYOUT not in entry.options:
        hass.config_entries.async_update_entry(entry, options={**entry.options, LAYOUT: load_pages(entry.options)})
    knob = HomeKnob(hass, entry, runtime.broker)
    hass.data[DOMAIN]["entries"][entry.entry_id] = knob
    entry.async_on_unload(entry.add_update_listener(knob.update))
    return True


async def async_unload_entry(hass, entry):
    domain = hass.data[DOMAIN]
    knob = domain["entries"].pop(entry.entry_id, None)
    if knob is not None:
        await knob.close()
    domain["link"].server.disconnect(entry.data.get("device_id"))
    return True
