"""Reading history persistence."""

import json
import time
from pathlib import Path

from .config import appdata_dir

MAX_ITEMS = 300


def _path() -> Path:
    return appdata_dir() / "history.json"


def _log(msg: str):
    try:
        p = appdata_dir() / "history-log.txt"
        with open(p, "a", encoding="utf-8") as f:
            f.write(time.strftime("%Y-%m-%d %H:%M:%S ") + msg + "\n")
    except Exception:
        pass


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
        _log(f"saved {len(items)} -> {_path()}")
    except Exception as e:  # noqa: BLE001
        _log(f"SAVE ERROR {e!r} -> {_path()}")


def upsert(entry: dict):
    """Add or move an entry to the top, then persist."""
    entry = dict(entry)
    entry["time"] = int(time.time())
    _log(f"upsert key={entry.get('key')!r}")
    items = [x for x in load() if x.get("key") != entry.get("key")]
    items.insert(0, entry)
    save(items)


def get(key: str):
    for item in load():
        if item.get("key") == key:
            return item
    return None


def clear():
    save([])
