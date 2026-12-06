"""Minimal HTTP client for bbs.yamibo.com (stdlib only)."""

import gzip
import json
import random
import time
import urllib.error
import urllib.parse
import urllib.request
import http.cookiejar

UA = (
    "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
    "(KHTML, like Gecko) Chrome/120.0.0.0 Safari/537.36"
)

BASE = "https://bbs.yamibo.com"


class NoRedirect(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, req, fp, code, msg, headers, newurl):
        return None


class Response:
    def __init__(self, status, headers, body, url):
        self.status = status
        self.headers = headers
        self.body = body
        self.url = url

    @property
    def text(self):
        import re

        charsets = []
        ctype = ""
        for k, v in self.headers.items():
            if k.lower() == "content-type":
                ctype = v
                break
        m = re.search(r"charset=([\w-]+)", ctype or "", re.I)
        if m:
            charsets.append(m.group(1))
        head = self.body[:2048].decode("ascii", "ignore")
        m = re.search(r'charset=["\']?([\w-]+)', head, re.I)
        if m:
            charsets.append(m.group(1))
        charsets += ["utf-8", "gb18030"]
        for enc in charsets:
            try:
                return self.body.decode(enc)
            except Exception:
                continue
        return self.body.decode("gb18030", "replace")


class Client:
    def __init__(self, cookie="", proxy="", timeout=30):
        self.cookie = (cookie or "").strip()
        self.proxy = (proxy or "").strip()
        self.timeout = timeout
        self.jar = http.cookiejar.CookieJar()
        handlers = [urllib.request.HTTPCookieProcessor(self.jar)]
        if self.proxy:
            handlers.append(
                urllib.request.ProxyHandler(
                    {"http": self.proxy, "https": self.proxy}
                )
            )
        self.opener = urllib.request.build_opener(*handlers)
        self.no_redirect = urllib.request.build_opener(
            *(handlers + [NoRedirect()])
        )

    def headers(self, referer=None, extra=None, minimal=False):
        if minimal:
            h = {
                "User-Agent": "YamiboReader/1.2",
                "Accept": "*/*",
                "Accept-Encoding": "gzip",
            }
        else:
            h = {
                "User-Agent": UA,
                "Accept": "text/html,application/xhtml+xml,application/xml;q=0.9,image/avif,image/webp,*/*;q=0.8",
                "Accept-Language": "zh-CN,zh;q=0.9,en;q=0.8",
                "Accept-Encoding": "gzip, deflate",
                "Referer": referer or (BASE + "/"),
                "Upgrade-Insecure-Requests": "1",
                "Sec-Fetch-Dest": "document",
                "Sec-Fetch-Mode": "navigate",
                "Sec-Fetch-Site": "same-origin",
                "sec-ch-ua": '"Chromium";v="131", "Not_A Brand";v="24"',
                "sec-ch-ua-mobile": "?0",
                "sec-ch-ua-platform": '"Windows"',
            }
        if self.cookie:
            h["Cookie"] = self.cookie
        if extra:
            h.update(extra)
        return h

    @staticmethod
    def _is_waf(e):
        try:
            server = (e.headers.get("Server") or "")
            body = e.read()
            return (
                "BAIDU_WAF" in server
                or b"BAIDU_WAF" in body
                or b"__nox" in body
            )
        except Exception:
            return False

    def request(self, url, data=None, referer=None, extra=None,
                no_redirect=False, retries=3, timeout=None, minimal=False):
        opener = self.no_redirect if no_redirect else self.opener
        last = None
        for attempt in range(retries):
            try:
                req = urllib.request.Request(
                    url, data=data, headers=self.headers(referer, extra, minimal)
                )
                with opener.open(req, timeout=timeout or self.timeout) as r:
                    body = r.read()
                    if r.headers.get("Content-Encoding") == "gzip":
                        try:
                            body = gzip.decompress(body)
                        except Exception:
                            pass
                    return Response(
                        getattr(r, "status", 200), dict(r.headers), body,
                        r.geturl(),
                    )
            except urllib.error.HTTPError as e:
                last = e
                # 302/301 without redirect: read Location
                if e.code in (301, 302, 303, 307) and no_redirect:
                    return Response(
                        e.code, dict(e.headers), b"", url
                    )
                if self._is_waf(e):
                    raise NetworkError(
                        "网站防火墙拦截（BAIDU_WAF），请在浏览器打开一次论坛完成验证，"
                        "或稍后重试/使用代理"
                    )
                if e.code == 403:
                    time.sleep(5 + attempt * 3)
                elif e.code in (400, 401, 404, 405, 429):
                    # client errors: fail fast, no retry
                    raise NetworkError(f"HTTP {e.code}")
                else:
                    time.sleep(1.5 * (attempt + 1))
            except Exception as e:
                last = e
                time.sleep(1.5 * (attempt + 1))
        raise NetworkError(str(last))

    def get(self, url, **kw):
        return self.request(url, **kw)

    def get_text(self, url, **kw):
        return self.request(url, **kw).text

    def get_json(self, url, **kw):
        return json.loads(self.request(url, **kw).text)

    def get_bytes(self, url, referer=None, **kw):
        return self.request(url, referer=referer, **kw).body

    def post_form(self, url, data, referer=None, no_redirect=False, **kw):
        if isinstance(data, dict):
            body = urllib.parse.urlencode(data).encode("utf-8")
        else:
            body = urllib.parse.urlencode(data, doseq=True).encode("utf-8")
        extra = {"Content-Type": "application/x-www-form-urlencoded"}
        return self.request(
            url, data=body, referer=referer, extra=extra,
            no_redirect=no_redirect, **kw
        )

    def cookie_header(self):
        pairs = []
        for c in self.jar:
            if "yamibo" in (c.domain or ""):
                pairs.append(f"{c.name}={c.value}")
        return "; ".join(pairs)


class NetworkError(Exception):
    pass


def absolute(url: str) -> str:
    return urllib.parse.urljoin(BASE + "/", url)
