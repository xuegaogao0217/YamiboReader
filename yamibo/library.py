"""Local library scanning and page sources (folders / CBZ)."""

import re
import zipfile
from pathlib import Path

IMAGE_EXTS = {".jpg", ".jpeg", ".png", ".webp", ".gif", ".bmp"}


def natural_key(s: str):
    return [int(t) if t.isdigit() else t.lower() for t in re.split(r"(\d+)", s)]


def images_in_dir(path: Path):
    if not path.is_dir():
        return []
    return sorted(
        [f for f in path.iterdir() if f.is_file() and f.suffix.lower() in IMAGE_EXTS],
        key=lambda p: natural_key(p.name),
    )


def scan_library(root: Path):
    """Return books: [{name, path, chapters: [{name, path, kind}]}]."""
    books = []
    if not root or not root.is_dir():
        return books
    for entry in sorted(root.iterdir(), key=lambda p: natural_key(p.name)):
        if entry.is_dir():
            direct = images_in_dir(entry)
            chapters = []
            if direct:
                chapters.append({"name": entry.name, "path": entry, "kind": "dir"})
            for sub in sorted(entry.iterdir(), key=lambda p: natural_key(p.name)):
                if sub.is_dir() and images_in_dir(sub):
                    chapters.append({"name": sub.name, "path": sub, "kind": "dir"})
                elif sub.is_file() and sub.suffix.lower() == ".cbz":
                    chapters.append({"name": sub.stem, "path": sub, "kind": "cbz"})
            if chapters:
                books.append({"name": entry.name, "path": entry, "chapters": chapters})
        elif entry.is_file() and entry.suffix.lower() == ".cbz":
            books.append({
                "name": entry.stem,
                "path": entry,
                "chapters": [{"name": entry.stem, "path": entry, "kind": "cbz"}],
            })
    return books


class LocalSource:
    """Pages from a chapter folder or a CBZ file."""

    def __init__(self, chapter):
        self.chapter = chapter
        self.kind = chapter["kind"]
        self.path = Path(chapter["path"])
        if self.kind == "cbz":
            with zipfile.ZipFile(self.path) as z:
                self.names = sorted(
                    [n for n in z.namelist()
                     if n.lower().endswith(tuple(IMAGE_EXTS)) and not n.endswith("/")],
                    key=natural_key,
                )
        else:
            self.names = [p.name for p in images_in_dir(self.path)]
            self.files = images_in_dir(self.path)

    def __len__(self):
        return len(self.names)

    def get(self, index: int) -> bytes:
        if index < 0 or index >= len(self.names):
            raise IndexError(index)
        if self.kind == "cbz":
            with zipfile.ZipFile(self.path) as z:
                return z.read(self.names[index])
        return self.files[index].read_bytes()


class OnlineSource:
    """Lazily fetched pages for online sources."""

    def __init__(self, client, images, cache_limit=12, referer=None):
        self.client = client
        self.images = list(images)
        self.cache = {}
        self.order = []
        self.cache_limit = cache_limit
        self.referer = referer

    def __len__(self):
        return len(self.images)

    def get(self, index: int) -> bytes:
        if index in self.cache:
            return self.cache[index]
        if index < 0 or index >= len(self.images):
            raise IndexError(index)
        if self.referer:
            data = self.client.get_bytes(self.images[index], referer=self.referer)
        else:
            data = self.client.get_bytes(self.images[index])
        self.cache[index] = data
        self.order.append(index)
        while len(self.order) > self.cache_limit:
            old = self.order.pop(0)
            self.cache.pop(old, None)
        return data
