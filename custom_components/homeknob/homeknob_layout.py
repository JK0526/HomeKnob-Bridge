"""HomeKnob page schema, validation and migration."""
import re
import secrets
from collections.abc import Mapping

from .homeknob_controls import FIELDS, PAGE_KEYS
from .homeknob_glyphs import NAME_GLYPHS

LAYOUT = "homeknob_pages"
MAX_PAGES = 12
MAX_NAME = 24
TEMPLATES = ("燈光亮度", "冷氣控制", "窗簾控制", "燈光色溫", "音量控制", "場景控制")
DOMAINS = tuple(FIELDS.values())[:6]
ID = re.compile(r"[0-9a-f]{12}")


def valid_name(name):
    return isinstance(name, str) and len(name) <= MAX_NAME and all(ch in NAME_GLYPHS for ch in name)


def _entity(value, domain):
    return value if isinstance(value, str) and re.fullmatch(rf"{domain}\.[a-z0-9_]+", value) else None


def load_pages(options):
    if LAYOUT not in options:
        return load_pages({LAYOUT: [{
            "id": f"{kind + 1:012x}", "kind": kind, "name": "", "caption": "", "enabled": True,
            "entities": [_entity(options.get(key), "(?:light|switch)" if kind == 0 else DOMAINS[kind]) for key in
                         (PAGE_KEYS[kind:kind + 1] if kind < 5 else PAGE_KEYS[5:])],
        } for kind in range(len(TEMPLATES))]})
    raw = options[LAYOUT]
    if not isinstance(raw, (list, tuple)):
        return []
    pages = []
    ids = set()
    for page in raw:
        if not isinstance(page, Mapping):
            continue
        identity, kind = page.get("id"), page.get("kind")
        if (not isinstance(identity, str) or not ID.fullmatch(identity) or identity in ids
                or type(kind) is not int or not 0 <= kind < len(TEMPLATES)):
            continue
        name, entities = page.get("name"), page.get("entities")
        if not isinstance(entities, (list, tuple)):
            entities = []
        count = 3 if kind == 5 else 1
        pages.append({
            "id": identity, "kind": kind, "name": name if valid_name(name) else "",
            "caption": page.get("caption", "") if valid_name(page.get("caption", "")) else "",

            "enabled": page.get("enabled") is True,
            "entities": [_entity(entities[i], "(?:light|switch)" if kind == 0 else DOMAINS[kind]) if i < len(entities) else None
                         for i in range(count)],
        })
        if kind in (0, 1, 4) and isinstance(page.get("hidden"), (list, tuple)):
            valid = {0: ("cct",), 1: ("mode", "fan"), 4: ("previous", "playback", "next")}[kind]
            pages[-1]["hidden"] = [key for key in valid if key in page["hidden"]]
        ids.add(identity)
        if kind == 5:
            actions = page.get("actions")
            if not isinstance(actions, (list, tuple)):
                aliases = page.get("scene_names", [])
                if not isinstance(aliases, (list, tuple)):
                    aliases = []
                actions = [{"id": f"{i+1:012x}", "name": aliases[i] if i < len(aliases) else "",
                            "entity": entities[i]} for i in range(min(3, len(entities))) if entities[i]]
            normalized = []
            action_ids = set()
            for action in actions[:8]:
                if not isinstance(action, Mapping):
                    continue
                aid = action.get("id")
                if not isinstance(aid, str) or not ID.fullmatch(aid) or aid in action_ids:
                    continue
                action_ids.add(aid)
                target = action.get("entity")
                label = action.get("name", "")
                normalized.append({"id": aid, "name": label if valid_name(label) else "",
                                   "entity": _entity(target, "(?:scene|script)")})
            pages[-1].pop("entities")
            pages[-1].pop("caption")
            pages[-1]["actions"] = normalized or [{"id": "000000000001", "name": "", "entity": None}]
        if len(pages) == MAX_PAGES:
            break
    return pages


def new_id(pages):
    ids = {page["id"] for page in pages}
    while (identity := secrets.token_hex(6)) in ids:
        pass
    return identity
