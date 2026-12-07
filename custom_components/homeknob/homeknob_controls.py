"""Translate HomeKnob pages into HA capabilities and service calls."""
import math
import zlib

LIGHT = "homeknob_light"
FIELDS = {
    LIGHT: "light", "homeknob_ac": "climate", "homeknob_curtain": "cover",
    "homeknob_kelvin": "light", "homeknob_volume": "media_player",
    "homeknob_scene_home": "scene", "homeknob_scene_away": "scene",
    "homeknob_scene_night": "scene",
}
PAGE_KEYS = tuple(FIELDS)
OFFLINE, UNBOUND, UNSUPPORTED, UNAVAILABLE, READY = range(5)
ADJUST, POWER, STOP, MOVING, PLAYBACK, PLAYING = 1, 2, 4, 8, 16, 32
MEDIA_PAUSE, MEDIA_PLAY = 1, 16384
OPEN, CLOSE, PREVIOUS, NEXT, OPENING, CLOSING, COVER_CLOSED = (1 << bit for bit in range(6, 13))


def dimmable(state):
    modes = state.attributes.get("supported_color_modes") if state else None
    return bool(modes and set(modes) - {"onoff", "unknown"})


def numeric(value, scale=1):
    if type(value) not in (int, float) or abs(value) > 100000 or not math.isfinite(value):
        return None
    return round(value * scale)


CLIMATE_LABELS = {
    "cool": "冷房", "heat": "暖房", "dry": "除濕", "fan_only": "送風", "auto": "自動",
    "heat_cool": "冷暖", "low": "低速", "medium": "中速", "high": "高速", "quiet": "靜音",
}


def climate_options(state, action):
    attrs = state.attributes
    if action == "fan" and not (attrs.get("supported_features") or 0) & 8:
        return []
    key = "hvac_modes" if action == "mode" else "fan_modes"
    return list(dict.fromkeys(item for item in attrs.get(key) or ()
                              if isinstance(item, str) and item and (action != "mode" or item != "off")))


def climate_token(option):
    return zlib.crc32(option.encode()) & 0x7FFFFFFF


def capabilities(page, state):
    """Return min, max, step, unit, flags, value, enabled."""
    attrs = state.attributes
    features = attrs.get("supported_features") or 0
    if page == 0:
        adjusts = dimmable(state)
        if not adjusts and not ("onoff" in (attrs.get("supported_color_modes") or ()) or getattr(state, "domain", None) == "switch"):
            return None
        return (0, 100, 1, "%" if adjusts else "", POWER | (ADJUST if adjusts else 0),
                numeric(attrs.get("brightness"), 100 / 255) if adjusts else None, state.state == "on")
    if page == 1:
        unit = attrs.get("temperature_unit")
        if unit is None:
            unit = attrs.get("unit_of_measurement")
        if unit not in (None, "°C", "°F"):
            return None
        lo, hi = numeric(attrs.get("min_temp"), 10), numeric(attrs.get("max_temp"), 10)
        step = numeric(attrs.get("target_temp_step"), 10) or (10 if unit == "°F" else 5)
        modes = attrs.get("hvac_modes") or []
        flags = POWER if ((features & 384) == 384 or ("off" in modes and any(m != "off" for m in modes))) else 0
        if lo is not None and hi is not None and lo < hi and 0 < step <= hi - lo and features & 1 and numeric(attrs.get("temperature"), 10) is not None:
            flags |= ADJUST
        else:
            lo, hi, step = 0, 1, 1
        return lo, hi, step, unit or "°C", flags, numeric(attrs.get("temperature"), 10), state.state != "off"
    if page == 2:
        flags = (ADJUST if features & 4 else 0) | (STOP if features & 8 else 0)
        if state.state in ("opening", "closing"):
            flags |= MOVING
        flags |= (OPEN if features & 1 else 0) | (CLOSE if features & 2 else 0)
        flags |= {"opening": OPENING, "closing": CLOSING, "closed": COVER_CLOSED}.get(state.state, 0)
        value = numeric(attrs.get("current_position")) if flags & ADJUST else None
        return 0, 100, 1, "%", flags, value, True
    if page == 3 and "color_temp" in (attrs.get("supported_color_modes") or []):
        lo = numeric(attrs.get("min_color_temp_kelvin"))
        hi = numeric(attrs.get("max_color_temp_kelvin"))
        if lo is None or hi is None or not 0 < lo < hi:
            return None
        step = numeric(attrs.get("color_temp_kelvin_step")) or 100
        return lo, hi, max(1, min(step, hi - lo)), "K", ADJUST | POWER, numeric(attrs.get("color_temp_kelvin")), state.state == "on"
    if page == 4:
        flags = (ADJUST if features & 4 else 0) | (POWER if features & 8 else 0)
        playing = state.state in ("playing", "buffering")
        if playing:
            flags |= PLAYING
        if features & (MEDIA_PAUSE if playing else MEDIA_PLAY):
            flags |= PLAYBACK
        if state.state not in ("off", "standby"):
            flags |= (PREVIOUS if features & 16 else 0) | (NEXT if features & 32 else 0)
        muted = attrs.get("is_volume_muted") is True
        return 0, 100, 1, "%", flags, numeric(attrs.get("volume_level"), 100) if flags & ADJUST else None, not muted
    return None


def available(state, *, scene=False):
    return state is not None and state.state != "unavailable" and (scene or state.state != "unknown")


def slot_state(entity, state):
    if not entity:
        return UNBOUND
    return READY if available(state, scene=True) else UNAVAILABLE


def page_state(page, entity, state, *, advanced=False):
    if not entity:
        return [UNBOUND]
    if not available(state):
        return [UNAVAILABLE]
    caps = capabilities(page, state)
    climate_only = advanced and page == 1 and any(len(climate_options(state, key)) > 1 for key in ("mode", "fan"))
    if not caps or not (climate_only or caps[4] & (ADJUST | POWER | STOP | PLAYBACK | OPEN | CLOSE | PREVIOUS | NEXT)):
        return [UNSUPPORTED]
    lo, hi, step, unit, flags, value, enabled = caps
    if value is not None and not lo <= value <= hi:
        value = None
    result = [READY, value, enabled, lo, hi, step, unit, flags & 15]
    if page == 4:
        result.extend((flags & (PLAYBACK | PLAYING), int(state.attributes.get("supported_features") or 0)))
    return (result, flags & ~63) if advanced else result


def service_for(page, action, value, enabled, state):
    caps = capabilities(page, state)
    if not caps:
        return None
    lo, hi, step, _, flags, _, _ = caps
    attrs = state.attributes
    if action == "set" and (not flags & ADJUST or not lo <= value <= hi):
        return None
    if action == "power" and not flags & POWER:
        return None
    if action == "stop":
        return ("cover", "stop_cover", {}) if page == 2 and flags & STOP else None
    if action in ("open", "close"):
        required = OPEN if action == "open" else CLOSE
        return ("cover", f"{action}_cover", {}) if page == 2 and flags & required else None
    if action in ("previous", "next"):
        required = PREVIOUS if action == "previous" else NEXT
        return ("media_player", f"media_{action}_track", {}) if page == 4 and flags & required else None
    if page == 0 or page == 3:
        if action == "power":
            return getattr(state, "domain", "light"), "turn_on" if enabled else "turn_off", {}
        if page == 0 and (not enabled or value == 0):
            return "light", "turn_off", {}
        key = "brightness_pct" if page == 0 else "color_temp_kelvin"
        return "light", "turn_on", {key: value}
    if page == 1:
        if action in ("mode", "fan"):
            options = climate_options(state, action)
            matches = [item for item in options if climate_token(item) == value]
            if len(options) < 2 or len(matches) != 1:
                return None
            return (("climate", "set_hvac_mode", {"hvac_mode": matches[0]}) if action == "mode"
                    else ("climate", "set_fan_mode", {"fan_mode": matches[0]}))
        if action == "set":
            return "climate", "set_temperature", {"temperature": value / 10}
        features = attrs.get("supported_features") or 0
        if features & (256 if enabled else 128):
            return "climate", "turn_on" if enabled else "turn_off", {}
        modes = attrs.get("hvac_modes") or []
        mode = next((m for m in ("cool", "heat_cool", "auto", "heat", "dry", "fan_only") if m in modes), None)
        return ("climate", "set_hvac_mode", {"hvac_mode": mode if enabled else "off"}) if mode else None
    if page == 2:
        return ("cover", "set_cover_position", {"position": value}) if flags & ADJUST and caps[5] is not None else None
    if page == 4:
        if action == "playback":
            required = MEDIA_PLAY if enabled else MEDIA_PAUSE
            if flags & PLAYBACK and enabled != bool(flags & PLAYING) and (attrs.get("supported_features") or 0) & required:
                return "media_player", "media_play" if enabled else "media_pause", {}
            return None
        if action == "power":
            return "media_player", "volume_mute", {"is_volume_muted": not enabled}
        return "media_player", "volume_set", {"volume_level": value / 100}
    return None
