"""A small caching seam.

`Cache` is the interface every caller depends on; `FileCache` is the default
backend (one JSON file per key, atomic writes, optional TTL) and `NullCache`
disables caching without changing call sites. Keys are opaque strings; values
are text or bytes.
"""
import base64
import hashlib
import json
import os
import time


class Cache:
    """The seam: get returns None on a miss, set stores a value."""

    def get(self, key):
        raise NotImplementedError

    def set(self, key, value, ttl=None):
        raise NotImplementedError


class NullCache(Cache):
    def get(self, key):
        return None

    def set(self, key, value, ttl=None):
        pass


class FileCache(Cache):
    def __init__(self, root, ttl=24 * 3600):
        self.root, self.ttl = root, ttl

    def _path(self, key):
        h = hashlib.sha256(key.encode()).hexdigest()
        return os.path.join(self.root, h[:2], h[2:] + ".json")

    def get(self, key):
        try:
            with open(self._path(key), encoding="utf-8") as f:
                entry = json.load(f)
        except (FileNotFoundError, json.JSONDecodeError):
            return None
        if entry.get("expires_at") and entry["expires_at"] < time.time():
            return None
        if entry.get("encoding") == "base64":
            return base64.b64decode(entry["value"])
        return entry.get("value")

    def set(self, key, value, ttl=None):
        ttl = self.ttl if ttl is None else ttl
        path = self._path(key)
        os.makedirs(os.path.dirname(path), exist_ok=True)
        entry = {"expires_at": (time.time() + ttl) if ttl else None}
        if isinstance(value, bytes):
            entry.update(encoding="base64", value=base64.b64encode(value).decode())
        else:
            entry.update(encoding="text", value=value)
        tmp = path + ".tmp"
        with open(tmp, "w", encoding="utf-8") as f:
            json.dump(entry, f)
        os.replace(tmp, path)  # atomic: readers never see a half-written entry


def make_cache(enabled=True, root=None, ttl=None):
    if not enabled:
        return NullCache()
    root = root or os.environ.get("SIFT_CACHE_DIR") or os.path.join(
        os.path.expanduser("~"), ".cache", "sift")
    return FileCache(root, ttl if ttl is not None else 24 * 3600)
