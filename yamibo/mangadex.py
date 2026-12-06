"""MangaDex test source (public API, no login)."""

import urllib.parse

from .net import Client

API = "https://api.mangadex.org"
LANG = ("zh", "zh-hk", "zh-tw", "en")


class MdxClient:
    """Wrap Client to use MangaDex-friendly minimal headers."""

    def __init__(self, base: Client):
        self.base = base

    def get_json(self, url):
        return self.base.get_json(url, minimal=True)

    def get(self, url, **kw):
        return self.base.get(url, minimal=True, **kw)

    def get_bytes(self, url, **kw):
        return self.base.get_bytes(url, minimal=True, **kw)


def search(client: Client, keyword: str, limit: int = 20):
    q = urllib.parse.quote(keyword)
    data = client.get_json(
        f"{API}/manga?title={q}&limit={limit}&includes[]=cover_art&order[relevance]=desc"
    )
    return _items(data)


EXPLORE_ORDER = {
    "热门": "followedCount",
    "最近更新": "latestUploadedChapter",
    "高分": "rating",
}


def explore(client: Client, section: str = "热门", limit: int = 20):
    order = EXPLORE_ORDER.get(section, "followedCount")
    data = client.get_json(
        f"{API}/manga?limit={limit}&order[{order}]=desc&includes[]=cover_art"
        "&contentRating[]=safe&contentRating[]=suggestive"
    )
    return _items(data)


def _items(data):
    items = []
    for m in data.get("data") or []:
        attrs = m.get("attributes") or {}
        titles = attrs.get("title") or {}
        title = (
            titles.get("zh") or titles.get("zh-hk") or titles.get("zh-tw")
            or titles.get("en") or next(iter(titles.values()), "")
        )
        items.append({
            "id": m.get("id"),
            "title": title or "未命名",
            "year": attrs.get("year"),
            "status": attrs.get("status"),
            "cover": _cover_url(m),
        })
    return items


def _cover_url(m):
    for rel in m.get("relationships") or []:
        if rel.get("type") == "cover_art":
            file = (rel.get("attributes") or {}).get("fileName")
            if file:
                return f"https://uploads.mangadex.org/covers/{m.get('id')}/{file}.256.jpg"
    return ""


def chapters(client: Client, manga_id: str):
    langs = "&".join(f"translatedLanguage[]={x}" for x in LANG)
    data = client.get_json(
        f"{API}/manga/{manga_id}/feed?{langs}"
        "&order[chapter]=asc&limit=500&includes[]=scanlation_group"
    )
    items = []
    for c in data.get("data") or []:
        a = c.get("attributes") or {}
        num = (a.get("chapter") or "").strip()
        name = (a.get("title") or "").strip()
        lang = a.get("translatedLanguage") or ""
        label = f"第{num}话" if num else "章节"
        if name:
            label += f" {name}"
        if lang:
            label += f" [{lang}]"
        items.append({"id": c.get("id"), "label": label})
    return items


def pages(client: Client, chapter_id: str):
    data = client.get_json(f"{API}/at-home/server/{chapter_id}")
    base = data.get("baseUrl")
    chapter = data.get("chapter") or {}
    h = chapter.get("hash")
    files = chapter.get("data") or []
    if not (base and h and files):
        return []
    return [f"{base}/data/{h}/{f}" for f in files]
