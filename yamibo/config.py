"""Application configuration and persistent settings."""

import json
import os
from pathlib import Path

APP_NAME = "YamiboReader"

DEFAULT_CONFIG = {
    "cookie": "",
    "username": "",
    "proxy": "",
    "download_dir": str(Path.home() / "Pictures" / "YamiboReader"),
    "pack_cbz": True,
    "keep_images": True,
    "rate_min": 2.0,
    "rate_max": 4.0,
    "last_tab": 0,
    "novel_prev_key": "Left",
    "novel_next_key": "Right",
    "manga_prev_key": "Control-Left",
    "manga_next_key": "Control-Right",
    "update_url": "https://api.github.com/repos/xuegaogao0217/YamiboReader/releases/latest",
}


def appdata_dir() -> Path:
    candidates = []
    base = os.environ.get("APPDATA")
    if base:
        candidates.append(Path(base) / APP_NAME)
    import sys
    if getattr(sys, "frozen", False):
        candidates.append(Path(sys.executable).resolve().parent / "data")
    candidates.append(Path(__file__).resolve().parent.parent / "data")
    for d in candidates:
        try:
            d.mkdir(parents=True, exist_ok=True)
            return d
        except Exception:
            continue
    raise RuntimeError("无法创建配置目录")


class Config:
    def __init__(self):
        self.path = appdata_dir() / "config.json"
        self.data = dict(DEFAULT_CONFIG)
        self.load()

    def load(self):
        try:
            raw = json.loads(self.path.read_text("utf-8"))
            if isinstance(raw, dict):
                self.data.update(raw)
        except Exception:
            pass

    def get(self, key, default=None):
        return self.data.get(key, DEFAULT_CONFIG.get(key, default))

    def set(self, key, value):
        self.data[key] = value

    def save(self):
        try:
            self.path.write_text(
                json.dumps(self.data, ensure_ascii=False, indent=2), "utf-8"
            )
        except Exception:
            pass


def progress_path() -> Path:
    return appdata_dir() / "progress.json"


def load_progress() -> dict:
    try:
        data = json.loads(progress_path().read_text("utf-8"))
        return data if isinstance(data, dict) else {}
    except Exception:
        return {}


def save_progress(data: dict):
    try:
        progress_path().write_text(
            json.dumps(data, ensure_ascii=False, indent=2), "utf-8"
        )
    except Exception:
        pass
