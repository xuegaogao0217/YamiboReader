"""Komiic source, ported from venera-configs komiic.js."""

import json
import urllib.request

from .net import Client

API = "https://komiic.com/api/query"
UA = "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/131.0.0.0 Safari/537.36"


class RefererClient:
    """Wrap a client so every image request uses a fixed Referer."""

    def __init__(self, base: Client, referer: str):
        self.base = base
        self.referer = referer

    def get(self, url, **kw):
        return self.base.get(url, referer=self.referer, **kw)

    def get_bytes(self, url, **kw):
        return self.base.get_bytes(url, referer=self.referer, **kw)


class KomiicSource:
    name = "Komiic"
    key = "komiic"

    def __init__(self, proxy: str = ""):
        self.client = Client(proxy=proxy, timeout=30)

    def _query(self, payload):
        req = urllib.request.Request(
            API,
            data=json.dumps(payload).encode("utf-8"),
            headers={
                "Content-Type": "application/json",
                "Accept": "application/json",
                "User-Agent": UA,
            },
        )
        with self.client.opener.open(req, timeout=30) as r:
            data = json.loads(r.read().decode("utf-8", "replace"))
        if data.get("errors"):
            raise ValueError(data["errors"][0].get("message") or "Komiic 查询失败")
        return data.get("data") or {}

    def search(self, keyword: str):
        data = self._query({
            "operationName": "searchComicAndAuthorQuery",
            "variables": {"keyword": keyword},
            "query": (
                "query searchComicAndAuthorQuery($keyword: String!) {"
                " searchComicsAndAuthors(keyword: $keyword) {"
                " comics { id title imageUrl __typename } __typename } }"
            ),
        })
        comics = ((data.get("searchComicsAndAuthors") or {}).get("comics")) or []
        return [
            {"id": str(c.get("id")), "title": c.get("title") or "未命名",
             "sub": "", "cover": c.get("imageUrl") or ""}
            for c in comics
        ]

    def chapters(self, comic_id: str):
        data = self._query({
            "operationName": "chapterByComicId",
            "variables": {"comicId": comic_id},
            "query": (
                "query chapterByComicId($comicId: ID!) {"
                " chaptersByComicId(comicId: $comicId) { id serial type __typename } }"
            ),
        })
        chapters = []
        for c in data.get("chaptersByComicId") or []:
            label = c.get("serial") or ""
            if c.get("type") and c["type"] != "book":
                label = f"{label} [{c['type']}]"
            chapters.append({
                "id": f"{comic_id}|{c.get('id')}",
                "label": label or f"章节 {c.get('id')}",
            })
        return chapters

    def explore(self, section: str = "最近更新"):
        if section == "热门":
            operation = "hotComics"
            query = (
                "query hotComics($pagination: Pagination!) {"
                " hotComics(pagination: $pagination) { id title imageUrl __typename } }"
            )
            order = "VIEWS"
        else:
            operation = "recentUpdate"
            query = (
                "query recentUpdate($pagination: Pagination!) {"
                " recentUpdate(pagination: $pagination) { id title imageUrl __typename } }"
            )
            order = "DATE_UPDATED"
        last = None
        for _ in range(3):
            try:
                data = self._query({
                    "operationName": operation,
                    "variables": {"pagination": {
                        "limit": 20, "offset": 0, "orderBy": order,
                        "status": "", "asc": True}},
                    "query": query,
                })
                break
            except Exception as e:  # noqa: BLE001
                last = e
                import time
                time.sleep(2)
        else:
            raise last or ValueError("Komiic 浏览失败")
        arr = data.get(operation) or []
        return [
            {"id": str(c.get("id")), "title": c.get("title") or "未命名",
             "sub": "", "cover": c.get("imageUrl") or ""}
            for c in arr
        ]

    def pages(self, chapter_id: str):
        if "|" not in chapter_id:
            return [], ""
        comic_id, ep_id = chapter_id.split("|", 1)
        data = self._query({
            "operationName": "imagesByChapterId",
            "variables": {"chapterId": ep_id},
            "query": (
                "query imagesByChapterId($chapterId: ID!) {"
                " imagesByChapterId(chapterId: $chapterId) { id kid __typename } }"
            ),
        })
        images = data.get("imagesByChapterId") or []
        urls = [f"https://komiic.com/api/image/{i.get('kid')}" for i in images if i.get("kid")]
        referer = f"https://komiic.com/comic/{comic_id}/chapter/{ep_id}/images/all"
        return urls, referer
