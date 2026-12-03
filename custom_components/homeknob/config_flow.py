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
from .homeknob_layout import LAYOUT, load_pages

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
