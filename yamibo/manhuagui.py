"""ManHuaGui (漫画柜) source, ported from venera-configs manhuagui.js."""

import html as html_lib
import json
import re
import urllib.parse
import urllib.request

from .net import Client

BASE = "https://www.manhuagui.com"
IMG_DOMAIN = "https://us.hamreus.com"
IMG_REFERER = "https://www.manhuagui.com/"

_KEY = "ABCDEFGHIJKLMNOPQRSTUVWXYZabcdefghijklmnopqrstuvwxyz0123456789+/="


def _lz_decompress_b64(data: str):
    def get(i):
        ch = data[i] if i < len(data) else ""
        return _KEY.find(ch)

    length = len(data)
    reset = 32
    dictionary = {}
    enlarge = 4
    dict_size = 4
    num_bits = 3
    result = []
    state = {"val": get(0), "pos": reset, "idx": 1}

    def read_bits(n):
        bits = 0
        power = 1
        maxp = 1 << n
        while power != maxp:
            resb = state["val"] & state["pos"]
            state["pos"] >>= 1
            if state["pos"] == 0:
                state["pos"] = reset
                state["val"] = get(state["idx"])
                state["idx"] += 1
            if resb > 0:
                bits |= power
            power <<= 1
        return bits

    nxt = read_bits(2)
    if nxt == 0:
        c = chr(read_bits(8))
    elif nxt == 1:
        c = chr(read_bits(16))
    elif nxt == 2:
        return ""
    else:
        return None
    dictionary[3] = c
    w = c
    result.append(c)
    while True:
        if state["idx"] > length:
            return ""
        code = read_bits(num_bits)
        if code == 0:
            dictionary[dict_size] = chr(read_bits(8))
            dict_size += 1
            code = dict_size - 1
            enlarge -= 1
        elif code == 1:
            dictionary[dict_size] = chr(read_bits(16))
            dict_size += 1
            code = dict_size - 1
            enlarge -= 1
        elif code == 2:
            return "".join(result)
        if enlarge == 0:
            enlarge = 1 << num_bits
            num_bits += 1
        if code in dictionary:
            entry = dictionary[code]
        elif code == dict_size:
            entry = w + w[0]
        else:
            return None
        result.append(entry)
        dictionary[dict_size] = w + entry[0]
        dict_size += 1
        enlarge -= 1
        w = entry
        if enlarge == 0:
            enlarge = 1 << num_bits
            num_bits += 1


def _enc(n, a):
    return ("" if n < a else _enc(n // a, a)) + (
        chr(n % a + 29) if n % a > 35 else "0123456789abcdefghijklmnopqrstuvwxyz"[n % a]
    )


def _split_params(s: str):
    params = []
    cur = ""
    stack = []
    for ch in s:
        if ch in "([{":
            stack.append(ch)
            cur += ch
        elif ch == ")" and stack and stack[-1] == "(":
            stack.pop()
            cur += ch
        elif ch == "]" and stack and stack[-1] == "[":
            stack.pop()
            cur += ch
        elif ch == "}" and stack and stack[-1] == "{":
            stack.pop()
            cur += ch
        elif ch == "," and not stack:
            params.append(cur.strip())
            cur = ""
        else:
            cur += ch
    if cur:
        params.append(cur.strip())
    return params


def decode_chapter(script: str):
    """Decode the packed SMH.imgData script into {files, path, sl, len}."""
    inner = script.split("}(")[1].split("))")[0]
    params = _split_params(inner)
    if len(params) < 4:
        return None
    words = _lz_decompress_b64(params[3].split("'")[1])
    if not words:
        return None
    k = words.split("|")
    p, a, c = params[0], int(params[1]), int(params[2])
    for n in range(c - 1, -1, -1):
        if n < len(k) and k[n]:
            p = re.sub(r"\b" + re.escape(_enc(n, a)) + r"\b", lambda m, v=k[n]: v, p)
    start = p.find("{")
    end = p.rfind("}")
    if start < 0 or end < 0:
        return None
    try:
        data = json.loads(p[start:end + 1])
    except Exception:
        return None
    return data


GENRES = {
    "热血": "rexue", "冒险": "maoxian", "魔幻": "mohuan", "神鬼": "shengui",
    "搞笑": "gaoxiao", "萌系": "mengxi", "爱情": "aiqing", "科幻": "kehuan",
    "魔法": "mofa", "格斗": "gedou", "武侠": "wuxia", "机战": "jizhan",
    "战争": "zhanzheng", "竞技": "jingji", "体育": "tiyu", "校园": "xiaoyuan",
    "生活": "shenghuo", "励志": "lizhi", "历史": "lishi", "伪娘": "weiniang",
    "宅男": "zhainan", "腐女": "funv", "耽美": "danmei", "百合": "baihe",
    "后宫": "hougong", "治愈": "zhiyu", "美食": "meishi", "推理": "tuili",
    "悬疑": "xuanyi", "恐怖": "kongbu", "四格": "sige", "职场": "zhichang",
    "侦探": "zhentan", "社会": "shehui", "音乐": "yinyue", "舞蹈": "wudao",
    "杂志": "zazhi", "黑道": "heidao",
}
AREAS = {
    "日本": "japan", "港台": "hongkong", "其它": "other",
    "欧美": "europe", "内地": "china", "韩国": "korea",
}
AUDIENCES = {
    "少女": "shaonv", "少年": "shaonian", "青年": "qingnian",
    "儿童": "ertong", "通用": "tongyong",
}


def _build_sections():
    sections = {"最近更新": "/update/", "排行榜": "/rank/"}
    for name, slug in GENRES.items():
        sections[f"类型·{name}"] = f"/list/{slug}/"
    for name, slug in AREAS.items():
        sections[f"地区·{name}"] = f"/list/{slug}/"
    for year in [str(y) for y in range(2026, 2009, -1)]:
        sections[f"年份·{year}"] = f"/list/{year}/"
    for label, slug in [("00年代", "200x"), ("90年代", "199x"),
                        ("80年代", "198x"), ("更早", "197x")]:
        sections[f"年份·{label}"] = f"/list/{slug}/"
    for label, path in [("日排行", "/rank/"), ("周排行", "/rank/week.html"),
                        ("月排行", "/rank/month.html"), ("总排行", "/rank/total.html")]:
        sections[f"排行·{label}"] = path
    for name, slug in AREAS.items():
        sections[f"排行·{name}"] = f"/rank/{slug}.html"
    for name, slug in AUDIENCES.items():
        sections[f"排行·{name}"] = f"/rank/{slug}.html"
    for name, slug in GENRES.items():
        sections[f"排行·{name}"] = f"/rank/{slug}.html"
    return sections


SECTIONS = _build_sections()


class ManHuaGuiSource:
    name = "漫画柜"
    key = "manhuagui"

    def __init__(self, proxy: str = ""):
        self.client = Client(proxy=proxy, timeout=30)
        self.ua = ("Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
                   "(KHTML, like Gecko) Chrome/131.0.0.0 Safari/537.36")

    def _get(self, url):
        req = urllib.request.Request(url, headers={
            "User-Agent": self.ua,
            "Accept": "text/html,application/xhtml+xml,application/xml;q=0.9,*/*;q=0.8",
            "Accept-Language": "zh-CN,zh;q=0.9,en;q=0.8",
            "Referer": IMG_REFERER,
        })
        with self.client.opener.open(req, timeout=30) as r:
            return r.read().decode("utf-8", "replace")

    def search(self, keyword: str):
        html = self._get(f"{BASE}/s/{urllib.parse.quote(keyword)}_p1.html")
        items = []
        seen = set()
        for m in re.finditer(
            r'<a[^>]+class="bcover"[^>]+href="/comic/(\d+)/"[^>]*title="([^"]*)"',
            html,
        ):
            cid = m.group(1)
            if cid in seen:
                continue
            seen.add(cid)
            title = m.group(2).strip() or f"漫画 {cid}"
            items.append({
                "id": cid,
                "title": title,
                "sub": "",
                "cover": f"https://cf.mhgui.com/cpic/b/{cid}.jpg",
            })
        if not items:
            for m in re.finditer(r'href="/comic/(\d+)/"[^>]*>([^<]{1,60})', html):
                cid = m.group(1)
                if cid in seen:
                    continue
                seen.add(cid)
                items.append({"id": cid, "title": m.group(2).strip(), "sub": ""})
        return items

    def chapters(self, comic_id: str):
        html = self._get(f"{BASE}/comic/{comic_id}/")
        sources = [html]
        # 漫画柜会把成人作品的完整章节列表压缩在 __VIEWSTATE 里，
        # 页面初始只有“开始阅读/最新章节”，需要解压后才能拿到全部章节。
        vm = re.search(r'id="__VIEWSTATE"\s+value="([^"]*)"', html)
        if vm:
            try:
                decoded = _lz_decompress_b64(vm.group(1))
                if decoded:
                    sources.append(decoded)
            except Exception:
                pass
        found = {}
        pattern = (r'href="/comic/' + re.escape(comic_id)
                   + r'/(\d+)\.html"[^>]*title="([^"]*)"')
        for source in sources:
            for m in re.finditer(pattern, source):
                ep = m.group(1)
                label = html_lib.unescape(m.group(2)).strip()
                if ep not in found or (label and not found[ep]):
                    found[ep] = label
        chapters = [{
            "id": f"{comic_id}|{ep}",
            "label": label or f"章节 {ep}",
        } for ep, label in found.items()]

        def sort_key(ch):
            m = re.search(r"(\d+(?:\.\d+)?)", ch["label"])
            if m:
                return (0, float(m.group(1)), ch["label"])
            return (1, 0.0, ch["label"])

        chapters.sort(key=sort_key)
        return chapters

    def explore(self, section: str = "最近更新"):
        path = SECTIONS.get(section)
        if not path:
            path = "/update/" if section != "排行榜" else "/rank/"
        return self._explore_path(path)

    YEAR_SLUGS = {"00年代": "200x", "90年代": "199x",
                  "80年代": "198x", "更早": "197x"}

    def explore_combo(self, genre: str = "全部", area: str = "全部",
                      year: str = "全部"):
        parts = []
        if area and area != "全部":
            parts.append(AREAS.get(area, ""))
        if genre and genre != "全部":
            parts.append(GENRES.get(genre, ""))
        if year and year != "全部":
            parts.append(self.YEAR_SLUGS.get(year, year))
        parts = [p for p in parts if p]
        path = "/list/" + "_".join(parts) + "/" if parts else "/list/"
        return self._explore_path(path)

    def _explore_path(self, path: str):
        html = ""
        for _ in range(3):
            try:
                html = self._get(BASE + path)
                break
            except Exception:
                import time
                time.sleep(2)
        if not html:
            return []
        items = []
        seen = set()
        for m in re.finditer(
            r'<a[^>]+href="/comic/(\d+)/"[^>]*>(.*?)</a>', html, re.S):
            cid = m.group(1)
            if cid in seen:
                continue
            tag = m.group(0)
            tm = re.search(r'title="([^"]+)"', tag)
            if tm:
                title = html_lib.unescape(tm.group(1)).strip()
            else:
                title = re.sub(r"<[^>]+>", "", m.group(2))
                title = html_lib.unescape(title).strip()
            if not title:
                continue
            seen.add(cid)
            items.append({
                "id": cid,
                "title": title,
                "sub": "",
                "cover": f"https://cf.mhgui.com/cpic/b/{cid}.jpg",
            })
            if len(items) >= 40:
                break
        return items

    def pages(self, chapter_id: str):
        if "|" not in chapter_id:
            return [], ""
        comic_id, ep_id = chapter_id.split("|", 1)
        url = f"{BASE}/comic/{comic_id}/{ep_id}.html"
        html = self._get(url)
        i = html.find("function(p,a,c,k,e,d)")
        if i < 0:
            return [], ""
        script = html[i:html.find("</script>", i)]
        data = decode_chapter(script)
        if not data:
            return [], ""
        files = data.get("files") or []
        path = data.get("path") or ""
        sl = data.get("sl") or {}
        try:
            suffix = f"?e={sl.get('e')}&m={sl.get('m')}"
        except Exception:
            suffix = ""
        urls = [
            IMG_DOMAIN + urllib.parse.quote(path + f, safe="/") + suffix
            for f in files
        ]
        return urls, url
