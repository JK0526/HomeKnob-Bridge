"""Discovery, number-comparison pairing, and HomeKnob page configuration."""
import asyncio
import ipaddress
import os
import socket

import aiohttp
import voluptuous as vol
from homeassistant import config_entries
from homeassistant.helpers import selector
from homeassistant.helpers.aiohttp_client import async_get_clientsession

from . import DOMAIN, ensure_runtime
from .command_channel import with_pairing_key
from .homeknob import base_for
from .homeknob_controls import capabilities
from .homeknob_layout import DOMAINS, LAYOUT, MAX_PAGES, TEMPLATES, load_pages, new_id, valid_name

LINK_PATH = "/api/homeknob/link"


def source_ipv4(target):
    override = os.environ.get("HOMEKNOB_ADVERTISE_HOST")
    if override:
        return str(ipaddress.IPv4Address(override))
    with socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as connection:
        connection.connect((target, 80))
        return connection.getsockname()[0]


def legacy_layout(entries, device_id):
    for entry in entries:
        if entry.data.get("device_kind") == "homeknob" and entry.data.get("device_id") == device_id:
            return load_pages(entry.options)
    return load_pages({})


async def wait_event(event):
    try:
        await asyncio.wait_for(event.wait(), timeout=120)
    except TimeoutError:
        pass


class HomeKnobConfigFlow(config_entries.ConfigFlow, domain=DOMAIN):
    VERSION = 1

    @staticmethod
    def async_get_options_flow(config_entry):
        return HomeKnobOptions()

    async def async_step_zeroconf(self, discovery_info):
        props = discovery_info.properties
        identity = props.get("device_id")
        if not base_for(identity) or props.get("pair") != "1":
            return self.async_abort(reason="pair_closed")
        addresses = [str(address) for address in discovery_info.ip_addresses if address.version == 4]
        if not addresses:
            return self.async_abort(reason="cannot_connect")
        self.host = addresses[0]
        self.identity = identity
        self.context["title_placeholders"] = {"name": f"HomeKnob-{identity[-4:].upper()}"}
        await self.async_set_unique_id(identity)
        # Discovery (or an explicit manual-IP submission) already identifies
        # the device. Start the protected exchange immediately; the six-digit
        # comparison remains the user's confirmation before any key is saved.
        return await self.async_step_confirm({})

    async def async_step_user(self, user_input=None):
        errors = {}
        if user_input is not None:
            try:
                self.host = str(ipaddress.IPv4Address(user_input["host"].strip()))
                client = async_get_clientsession(self.hass)
                async with client.get(f"http://{self.host}{LINK_PATH}", allow_redirects=False,
                                      timeout=aiohttp.ClientTimeout(total=5)) as response:
                    response.raise_for_status()
                    info = await response.json()
                self.identity = info.get("device_id") if isinstance(info, dict) else None
                if not base_for(self.identity):
                    errors["base"] = "cannot_connect"
                elif info.get("pair") is not True:
                    errors["base"] = "pair_closed"
                else:
                    await self.async_set_unique_id(self.identity)
                    return await self.async_step_confirm({})
            except (ValueError, aiohttp.ClientError, TimeoutError):
                errors["base"] = "cannot_connect"
        return self.async_show_form(step_id="user", data_schema=vol.Schema({
            vol.Required("host"): selector.TextSelector(),
        }), errors=errors)

    async def async_step_confirm(self, user_input=None):
        error = {}
        if user_input is not None:
            runtime = await ensure_runtime(self.hass)
            if runtime.port is None:
                return self.async_abort(reason="cannot_connect")
            self.pending = runtime.begin_setup(self.identity, base_for(self.identity), "homeknob")
            try:
                host = await self.hass.async_add_executor_job(source_ipv4, self.host)
                client = async_get_clientsession(self.hass)
                async with client.post(
                    f"http://{self.host}{LINK_PATH}", json={
                        "host": host, "port": runtime.port, "base": base_for(self.identity),
                    }, timeout=aiohttp.ClientTimeout(total=5), allow_redirects=False,
                ) as response:
                    if response.status != 200:
                        error["base"] = "pair_closed" if response.status == 403 else "cannot_connect"
            except (ValueError, OSError, aiohttp.ClientError, TimeoutError):
                error["base"] = "cannot_connect"
            if not error:
                self.task = self.hass.async_create_task(wait_event(self.pending.prompted))
                return await self.async_step_link_wait()
            self.pending.close()
        return self.async_show_form(step_id="confirm", errors=error,
                                    description_placeholders={"host": self.host})

    async def async_step_link_wait(self, user_input=None):
        if not self.task.done():
            return self.async_show_progress(step_id="link_wait", progress_action="link_wait",
                                            progress_task=self.task)
        return self.async_show_progress_done(next_step_id="number" if self.pending.number else "failed")

    async def async_step_number(self, user_input=None):
        if self.pending.failure:
            return await self.async_step_failed()
        if user_input is None:
            return self.async_show_form(
                step_id="number", description_placeholders={"number": self.pending.number},
                data_schema=vol.Schema({vol.Required("matches", default=False): selector.BooleanSelector()}),
            )
        if not user_input.get("matches"):
            self.pending.answer(False)
            return await self.async_step_failed()
        self.pending.answer(True)
        self.task = self.hass.async_create_task(wait_event(self.pending.finished))
        return await self.async_step_link_finish()

    async def async_step_link_finish(self, user_input=None):
        if not self.task.done():
            return self.async_show_progress(step_id="link_finish", progress_action="link_finish",
                                            progress_task=self.task)
        return self.async_show_progress_done(next_step_id="created" if self.pending.key else "failed")

    async def async_step_created(self, user_input=None):
        key = self.pending.key
        data = with_pairing_key({"device_id": self.identity, "base_topic": base_for(self.identity)}, key)
        # Keep the pending key until the entry exists, including fast panel reconnects.
        existing = next((entry for entry in self.hass.config_entries.async_entries(DOMAIN)
                         if entry.unique_id == self.identity), None)
        if existing is not None:
            self.hass.config_entries.async_update_entry(existing, data=data)
            self.pending.close()
            return self.async_abort(reason="paired_again")
        options = {LAYOUT: legacy_layout(self.hass.config_entries.async_entries("tab5_lvgl"), self.identity)}
        asyncio.get_running_loop().call_later(10, self.pending.close)
        return self.async_create_entry(title=f"HomeKnob-{self.identity[-4:].upper()}",
                                       data=data, options=options)

    async def async_step_failed(self, user_input=None):
        self.pending.close()
        return self.async_abort(reason="pair_failed")


class HomeKnobOptions(config_entries.OptionsFlow):
  async def async_step_init(self, user_input=None):
    return await self.async_step_homeknob(user_input)

  async def async_step_homeknob(self, user_input=None):
    self._knob_original = load_pages(self.config_entry.options)
    self._knob_pages = load_pages(self.config_entry.options)
    menu = []
    if len(self._knob_pages) < MAX_PAGES:
      menu.append("homeknob_add")
    if self._knob_pages:
      menu.extend(("homeknob_edit", "homeknob_remove"))
    return self.async_show_menu(step_id="homeknob", menu_options=menu)

  def _knob_page_selector(self):
    choices = [{"value": page["id"],
                "label": f'{i + 1}. {page["name"] or TEMPLATES[page["kind"]]}'
                         + ("" if page["enabled"] else "（停用）")}
               for i, page in enumerate(self._knob_pages)]
    return selector.SelectSelector(selector.SelectSelectorConfig(options=choices))

  async def async_step_homeknob_add(self, user_input=None):
    if len(self._knob_pages) >= MAX_PAGES:
      return self.async_abort(reason="homeknob_limit")
    if user_input is not None:
      kind = int(user_input["kind"])
      count = 3 if kind == 5 else 1
      self._knob_target = {"id": new_id(self._knob_pages), "kind": kind,
                           "name": "", "enabled": True, "entities": [None] * count}
      return await self.async_step_homeknob_page()
    return self.async_show_form(step_id="homeknob_add", data_schema=vol.Schema({
      vol.Required("kind"): selector.SelectSelector(selector.SelectSelectorConfig(
        options=[{"value": str(i), "label": label} for i, label in enumerate(TEMPLATES)])),
    }))

  async def async_step_homeknob_edit(self, user_input=None):
    if user_input is not None:
      page = next((page for page in self._knob_pages if page["id"] == user_input.get("page")), None)
      if page is None:
        return self.async_abort(reason="homeknob_stale")
      self._knob_target = page
      return await self.async_step_homeknob_page()
    return self.async_show_form(step_id="homeknob_edit", data_schema=vol.Schema({
      vol.Required("page"): self._knob_page_selector(),
    }))

  async def async_step_homeknob_remove(self, user_input=None):
    if user_input is not None:
      self._knob_pages = [p for p in self._knob_pages if p["id"] != user_input.get("page")]
      return self._save_homeknob_pages()
    return self.async_show_form(step_id="homeknob_remove", data_schema=vol.Schema({
      vol.Required("page"): self._knob_page_selector(),
    }))

  async def async_step_homeknob_page(self, user_input=None):
    page = self._knob_target
    kind = page["kind"]
    old_position = next((i for i, p in enumerate(self._knob_pages) if p["id"] == page["id"]),
                        len(self._knob_pages))
    position_count = len(self._knob_pages) + (old_position == len(self._knob_pages))
    keys = ("scene_home", "scene_away", "scene_night") if kind == 5 else ("entity",)
    domain = DOMAINS[kind]
    errors = {}
    if user_input is not None:
      name = user_input.get("name", "").strip()
      if not valid_name(name):
        errors["name"] = "homeknob_name"
      targets = [user_input.get(key) for key in keys]
      for key, entity in zip(keys, targets):
        if not entity:
          continue
        if not isinstance(entity, str) or not entity.startswith(f"{domain}."):
          errors[key] = "homeknob_unsupported"
          continue
        state = self.hass.states.get(entity)
        if kind < 5 and state is not None and state.state not in ("unknown", "unavailable"):
          supported = capabilities(kind, state)
          if not supported or not supported[4] & 7:
            errors[key] = "homeknob_unsupported"
      if not errors:
        position = int(user_input["position"]) - 1
        self._knob_pages = [p for p in self._knob_pages if p["id"] != page["id"]]
        self._knob_pages.insert(position, {**page, "name": name, "enabled": user_input["enabled"],
                                          "entities": targets})
        return self._save_homeknob_pages()
    fields = {
      vol.Optional("name", description={"suggested_value": page["name"]}): selector.TextSelector(),
      vol.Required("enabled", default=page["enabled"]): selector.BooleanSelector(),
      vol.Required("position", default=str(old_position + 1)): selector.SelectSelector(
        selector.SelectSelectorConfig(options=[str(i + 1) for i in range(position_count)])),
    }
    for key, current in zip(keys, page["entities"]):
      field = (vol.Optional(key, description={"suggested_value": current}) if current
               else vol.Optional(key))
      fields[field] = selector.EntitySelector(selector.EntitySelectorConfig(domain=[domain]))
    return self.async_show_form(step_id="homeknob_page", data_schema=vol.Schema(fields), errors=errors)

  def _save_homeknob_pages(self):
    if load_pages(self.config_entry.options) != self._knob_original:
      return self.async_abort(reason="homeknob_stale")
    return self.async_create_entry(title="", data={**self.config_entry.options, LAYOUT: self._knob_pages})
