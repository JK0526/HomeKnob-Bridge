"""Storage and key-ID derivation for the upstream pairing v2 key."""
import hashlib
import hmac
import re

KEY = "command_pairing_key"
KDF_SALT = b"HomeTiles command pairing v2"


def entry_pairing_key(entry):
    value = entry.data.get(KEY)
    return bytes.fromhex(value) if isinstance(value, str) and re.fullmatch(r"[a-fA-F0-9]{64}", value) else None


def with_pairing_key(values, pairing_key):
    if len(pairing_key) != 32:
        raise ValueError("invalid pairing key")
    return {**values, KEY: pairing_key.hex()}


def key_id_for_key(pairing_key):
    if pairing_key is None or len(pairing_key) != 32:
        return None
    prk = hmac.new(KDF_SALT, pairing_key, hashlib.sha256).digest()
    return hmac.new(prk, b"key-id\x01", hashlib.sha256).digest()[:8].hex()
