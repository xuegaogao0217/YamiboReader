"""CopyManga (拷贝漫画) source, ported from venera-configs copy_manga.js."""

import base64
import hashlib
import hmac
import json
import random
import string
import time
import urllib.parse
import urllib.request

from .net import Client

BASE = "https://api.copy2000.online"
SECRET = base64.b64decode("M2FmMDg1OTAzMTEwMzJlZmUwNjYwNTUwYTA1NjNhNTM=")
UA = "COPY/3.0.6"


def _rand(n: int) -> str:
    return "".join(random.choices(string.ascii_lowercase + string.digits, k=n))


class CopyMangaSource:
    name = "拷贝漫画"
    key = "copy_manga"

    def __init__(self, proxy: str = ""):
        self.client = Client(proxy=proxy, timeout=30)
        self.reset()

    def reset(self):
        """Regenerate device fingerprints (Venera's 重置设备指纹池)."""
        self.deviceinfo = f"{random.randint(1000000, 9999999)}V-{random.randint(1000, 9999)}"
        self.device = (
            f"{random.choice(string.ascii_uppercase)}"
            f"{random.choice(string.ascii_uppercase)}"
            f"{random.randint(0, 9)}"
            f"{random.choice(string.ascii_uppercase)}."
            f"{random.randint(0, 999999):06d}."
            f"{random.randint(0, 9999):04d}"
        )
        self.pseudoid = _rand(16)
        return self.deviceinfo

    def _headers(self):
        ts = str(int(time.time()))
        sig = hmac.new(SECRET, ts.encode(), hashlib.sha256).hexdigest()
        return {
            "User-Agent": UA,
            "source": "copyApp",
            "deviceinfo": self.deviceinfo,
            "platform": "3",
            "referer": "com.copymanga.app-3.0.6",
            "version": "3.0.6",
            "device": self.device,
            "pseudoid": self.pseudoid,
            "Accept": "application/json",
            "region": "0",
            "authorization": "Token",
            "umstring": "b4c89ca4104ea9a97750314d791520ac",
            "x-auth-timestamp": ts,
            "x-auth-signature": sig,
        }

    def _get(self, path):
        url = BASE + path
        req = urllib.request.Request(url, headers=self._headers())
        with self.client.opener.open(req, timeout=30) as r:
            body = r.read()
            if r.headers.get("Content-Encoding") == "gzip":
                import gzip
                body = gzip.decompress(body)
            data = json.loads(body.decode("utf-8", "replace"))
        if data.get("code") not in (None, 0, 200) and data.get("message"):
            raise ValueError(
                "拷贝漫画：" + str(data["message"])
                + "（可在设置点“重置拷贝漫画指纹”）"
            )
        return data

    def search(self, keyword: str, limit: int = 30):
        q = urllib.parse.quote(keyword)
        data = self._get(
            f"/api/v3/search/comic?limit={limit}&offset=0&q={q}&q_type=")
        items = []
        for c in (data.get("results") or {}).get("list") or []:
            author = ""
            if isinstance(c.get("author"), list) and c["author"]:
                author = c["author"][0].get("name") or ""
            items.append({
                "id": c.get("path_word"),
                "title": c.get("name") or "未命名",
                "sub": author,
                "cover": c.get("cover") or "",
            })
        return items

    def chapters(self, manga_id: str):
        data = self._get(
            f"/api/v3/comic2/{manga_id}?in_mainland=true&request_id=&platform=3")
        results = data.get("results") or {}
        groups = results.get("groups") or {}
        chapters = []
        for g in groups.values():
            path = g.get("path_word")
            if not path:
                continue
            cd = self._get(
                f"/api/v3/comic/{manga_id}/group/{path}/chapters"
                f"?limit=100&offset=0&in_mainland=true&request_id=")
            for e in (cd.get("results") or {}).get("list") or []:
                chapters.append({
                    "id": f"{manga_id}|{e.get('uuid')}",
                    "label": e.get("name") or "章节",
                })
        return chapters

    def pages(self, chapter_id: str):
        if "|" not in chapter_id:
            return []
        manga, uuid = chapter_id.split("|", 1)
        data = self._get(
            f"/api/v3/comic/{manga}/chapter2/{uuid}"
            f"?in_mainland=true&request_id=")
        ch = ((data.get("results") or {}).get("chapter")) or {}
        urls = [e.get("url") for e in ch.get("contents") or [] if e.get("url")]
        orders = ch.get("words") or []
        if orders and len(orders) == len(urls):
            fixed = [None] * len(urls)
            for i, order in enumerate(orders):
                if 0 <= order < len(fixed):
                    fixed[order] = urls[i]
            urls = [u for u in fixed if u]
        return urls
