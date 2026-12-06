"""Download thread images and pack them into CBZ."""

import os
import random
import re
import time
import zipfile
from pathlib import Path

from . import api
from .net import Client

_BAD = re.compile(r'[\\/:*?"<>|]+')


def safe_name(name: str, fallback: str = "untitled") -> str:
    name = _BAD.sub("_", (name or "").strip())
    name = name.strip(" .")
    return name[:120] or fallback


def download_images(client: Client, images, dest: Path, rate_min=2.0,
                    rate_max=4.0, progress_cb=None, stop_flag=None,
                    referer=None):
    dest.mkdir(parents=True, exist_ok=True)
    total = len(images)
    failed = []
    for i, url in enumerate(images, 1):
        if stop_flag is not None and stop_flag():
            return False, failed
        if progress_cb:
            progress_cb(i - 1, total, f"下载图片 {i}/{total}")
        filename = dest / f"{i:04d}.jpg"
        ok = False
        for attempt in range(3):
            try:
                if referer:
                    data = client.get_bytes(url, referer=referer)
                else:
                    data = client.get_bytes(url)
                if data and len(data) > 256:
                    filename.write_bytes(data)
                    ok = True
                    break
            except Exception:
                time.sleep(3 + attempt * 2)
        if not ok:
            failed.append((i, url, str(filename)))
        time.sleep(random.uniform(rate_min, rate_max))
    if progress_cb:
        progress_cb(total, total, f"完成 {total - len(failed)}/{total}")
    return True, failed


def pack_cbz(folder: Path, cbz_path: Path):
    cbz_path.parent.mkdir(parents=True, exist_ok=True)
    with zipfile.ZipFile(cbz_path, "w", zipfile.ZIP_STORED) as z:
        for f in sorted(folder.iterdir()):
            if f.is_file() and f.suffix.lower() in (".jpg", ".jpeg", ".png", ".webp", ".gif"):
                z.write(f, f.name)


def download_single(client: Client, tid: str, root: Path, pack_cbz=True,
                    keep_images=True, rate=(2.0, 4.0), progress_cb=None,
                    stop_flag=None):
    """Download one thread as a standalone book."""
    info = api.thread_info(client, tid)
    subject = info["subject"]
    images = info["images"]
    if not images:
        raise ValueError("这个帖子没有图片（可能需要登录或不是漫画帖）")
    folder = root / safe_name(subject)
    ok, failed = download_images(
        client, images, folder, rate[0], rate[1], progress_cb, stop_flag,
        referer=api.BASE + "/"
    )
    cbz = None
    # If some pages failed, keep the image folder so they can be retried;
    # pack/delete only after a complete download.
    if ok and pack_cbz and not failed:
        cbz = root / (safe_name(subject) + ".cbz")
        pack_cbz(folder, cbz)
        if not keep_images:
            for f in folder.iterdir():
                f.unlink()
            folder.rmdir()
    return {"subject": subject, "folder": folder, "cbz": cbz,
            "failed": failed, "cancelled": not ok}


def download_chapter(client: Client, tid: str, series: str, chapter: str,
                     root: Path, pack_cbz=True, keep_images=True,
                     rate=(2.0, 4.0), progress_cb=None, stop_flag=None):
    """Download one thread as a chapter of a series."""
    info = api.thread_info(client, tid)
    images = info["images"]
    if not images:
        raise ValueError("这个帖子没有图片（可能需要登录或不是漫画帖）")
    series_dir = root / safe_name(series)
    folder = series_dir / safe_name(chapter)
    ok, failed = download_images(
        client, images, folder, rate[0], rate[1], progress_cb, stop_flag
    )
    cbz = None
    if ok and pack_cbz:
        cbz = series_dir / (safe_name(chapter) + ".cbz")
        pack_cbz(folder, cbz)
        if not keep_images:
            for f in folder.iterdir():
                f.unlink()
            folder.rmdir()
    return {"subject": info["subject"], "folder": folder, "cbz": cbz, "failed": failed}
