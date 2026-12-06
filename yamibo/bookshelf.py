"""Bookshelf for non-Yamibo sources."""

import json
import time
from pathlib import Path

from .config import appdata_dir

MAX_ITEMS = 500


def _path() -> Path:
    return appdata_dir() / "bookshelf.json"


def load() -> list:
    try:
        data = json.loads(_path().read_text("utf-8"))
        return data if isinstance(data, list) else []
    except Exception:
        return []


def save(items: list):
    try:
        _path().write_text(
            json.dumps(items[:MAX_ITEMS], ensure_ascii=False, indent=2), "utf-8"
        )
    except Exception:
        pass


def key_of(source: str, manga_id: str) -> str:
    return f"{source}:{manga_id}"


def add(entry: dict):
    entry = dict(entry)
    entry.setdefault("added", int(time.time()))
    key = key_of(entry["source"], entry["id"])
    entry["key"] = key
    items = [x for x in load() if x.get("key") != key]
    items.insert(0, entry)
    save(items)


def remove(key: str):
    save([x for x in load() if x.get("key") != key])


def update(key: str, **fields):
    items = load()
    for item in items:
        if item.get("key") == key:
            item.update(fields)
            break
    save(items)


def get(key: str):
    for item in load():
        if item.get("key") == key:
            return item
    return None
