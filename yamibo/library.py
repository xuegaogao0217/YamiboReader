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


def scan_library(root: Path, max_depth: int = 4):
    """Return books: [{name, path, chapters: [{name, path, kind}]}].

    Supports flat and grouped (<source>/<book>/<chapter>) layouts.
    If a chapter folder and a same-named .cbz both exist, the .cbz wins.
    """
    books = []
    if not root or not root.is_dir():
        return books

    def visit(path: Path, depth: int):
        if depth > max_depth:
            return
        chapter_map = {}
        if images_in_dir(path):
            chapter_map[path.name] = {"name": path.name, "path": path,
                                      "kind": "dir"}
        for sub in sorted(path.iterdir(), key=lambda p: natural_key(p.name)):
            if sub.is_dir():
                if images_in_dir(sub):
                    chapter_map[sub.name] = {"name": sub.name, "path": sub,
                                             "kind": "dir"}
            elif sub.suffix.lower() == ".cbz":
                chapter_map[sub.stem] = {"name": sub.stem, "path": sub,
                                         "kind": "cbz"}
        if chapter_map:
            chapters = sorted(chapter_map.values(),
                              key=lambda c: natural_key(c["name"]))
            books.append({"name": path.name, "path": path,
                          "chapters": chapters})
            return
        for sub in sorted(path.iterdir(), key=lambda p: natural_key(p.name)):
            if sub.is_dir():
                visit(sub, depth + 1)

    for entry in sorted(root.iterdir(), key=lambda p: natural_key(p.name)):
        if entry.is_dir():
            if (entry.name in ("_internal", "__pycache__", "assets")
                    or entry.name.startswith(("_backup", "YamiboReader-"))):
                continue
            visit(entry, 0)
        elif entry.is_file() and entry.suffix.lower() == ".cbz":
            books.append({
                "name": entry.stem,
                "path": entry,
                "chapters": [{"name": entry.stem, "path": entry, "kind": "cbz"}],
            })

    dedup = {}
    for book in books:
        key = (str(book["path"].parent).lower(), book["name"])
        old = dedup.get(key)
        if old is None or str(book["path"]).lower().endswith(".cbz"):
            dedup[key] = book
    return sorted(dedup.values(), key=lambda b: natural_key(b["name"]))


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
