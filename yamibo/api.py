"""Yamibo forum search / thread parsing."""

import html as html_lib
import re
import urllib.parse

from .net import BASE, Client, absolute

SEARCH_URL = BASE + "/search.php?mod=forum"
FORUM_URL = BASE + "/forum.php?mod=forumdisplay&fid={fid}&page={page}"
THREAD_API = BASE + "/api/mobile/index.php?module=viewthread&tid={tid}"


def strip_tags(s: str) -> str:
    s = re.sub(r"<[^>]+>", "", s or "")
    s = html_lib.unescape(s)
    return re.sub(r"\s+", " ", s).strip()


def extract_tid(text: str):
    """Extract a thread id from a URL / html snippet."""
    if not text:
        return None
    text = text.replace("&amp;", "&")
    patterns = [
        r"thread-(\d+)-\d+-\d+\.html",
        r"[?&]tid=(\d+)",
        r"/t/(\d+)",
        r"tid_(\d+)",
    ]
    for pat in patterns:
        m = re.search(pat, text)
        if m:
            return m.group(1)
    if text.strip().isdigit():
        return text.strip()
    return None


def _find_title(block: str) -> str:
    # Prefer the subject link.
    m = re.search(
        r'<a[^>]+class="[^"]*(?:s\s+xst|subject|xi2)[^"]*"[^>]*href="[^"]*thread-[^"]*"[^>]*>(.*?)</a>',
        block, re.S,
    )
    if m:
        return strip_tags(m.group(1))
    for m in re.finditer(r'<a[^>]+href="[^"]*(?:thread-\d+|viewthread)[^"]*"[^>]*>(.*?)</a>', block, re.S):
        t = strip_tags(m.group(1))
        if t:
            return t
    return ""


def parse_search_page(html: str):
    items = []
    for m in re.finditer(r'<li[^>]+class="[^"]*\bpbw\b[^"]*"[^>]*>(.*?)</li>', html, re.S):
        block = m.group(1)
        tid = extract_tid(block)
        if not tid:
            continue
        title = _find_title(block)
        items.append({"tid": tid, "title": title})
    # Fallback for other Discuz search themes.
    if not items:
        for m in re.finditer(
            r'<a[^>]+href="([^"]*thread-(\d+)-\d+-\d+\.html[^"]*)"[^>]*>(.*?)</a>',
            html, re.S,
        ):
            title = strip_tags(m.group(3))
            if title and len(title) > 1:
                items.append({"tid": m.group(2), "title": title})
    return items


def _total_pages(html: str) -> int:
    for pat in (
        r"共\s*(\d+)\s*页",
        r"page=(\d+)[^>]*>尾页",
        r"(\d+)\s*/\s*(\d+)\s*页",
    ):
        m = re.search(pat, html)
        if m:
            try:
                return max(int(x) for x in m.groups() if x)
            except Exception:
                pass
    m = re.search(r'<a[^>]+href="[^"]*page=(\d+)[^"]*"[^>]*>\s*(?:下一页|下一頁)', html)
    if m:
        return int(m.group(1)) + 1
    return 1


def _search_pages(client: Client, url: str, max_pages: int = 30):
    results = []
    page = 1
    while page <= max_pages:
        sep = "&" if "?" in url else "?"
        page_url = f"{url}{sep}page={page}"
        try:
            html = client.get_text(page_url)
        except Exception:
            break
        items = parse_search_page(html)
        results.extend(items)
        total = _total_pages(html)
        if not items or page >= total:
            break
        page += 1
    return results


def search(client: Client, keyword: str, max_pages: int = 3):
    page = client.get_text(SEARCH_URL)
    m = re.search(r'name="formhash" value="([^"]+)"', page)
    data = [
        ("srchtxt", keyword),
        ("formhash", m.group(1) if m else ""),
        ("seltableid", "0"),
        ("srchfilter", "all"),
        ("srchfrom", "0"),
        ("orderby", "dateline"),
        ("ascdesc", "desc"),
        ("srchfid[]", "30"),
        ("srchfid[]", "55"),
        ("searchsubmit", "yes"),
    ]
    resp = client.post_form(SEARCH_URL, data, no_redirect=True)
    loc = resp.headers.get("Location") or resp.headers.get("location")
    if resp.status in (301, 302, 303) and loc:
        return _search_pages(client, absolute(loc), max_pages)
    html = resp.text
    items = parse_search_page(html)
    return items


def forum_list(client: Client, fid: int = 30, page: int = 1):
    html = client.get_text(FORUM_URL.format(fid=fid, page=page))
    items = []
    for m in re.finditer(
        r'<tbody[^>]+id="(?:normalthread|stickthread)_(\d+)"[^>]*>(.*?)</tbody>',
        html, re.S,
    ):
        tid = m.group(1)
        title = _find_title(m.group(2))
        if title:
            items.append({"tid": tid, "title": title})
    return items


def html_to_text(html: str) -> str:
    if not html:
        return ""
    text = re.sub(r"<script.*?</script>", "", html, flags=re.S | re.I)
    text = re.sub(r"<style.*?</style>", "", text, flags=re.S | re.I)
    text = re.sub(r"(?i)<br\s*/?>", "\n", text)
    text = re.sub(r"(?i)</p\s*>", "\n\n", text)
    text = re.sub(r"(?i)<(p|div)[^>]*>", "", text)
    text = strip_tags(text)
    text = html_lib.unescape(text)
    text = re.sub(r"[ \t]+\n", "\n", text)
    text = re.sub(r"\n{3,}", "\n\n", text)
    return text.strip()


def thread_info(client: Client, tid: str):
    data = client.get_json(THREAD_API.format(tid=tid))
    variables = data.get("Variables") or {}
    postlist = variables.get("postlist") or []
    if not postlist:
        raise ValueError("帖子没有内容或需要登录")
    post = postlist[0]
    images = _post_images(post)
    subject = (
        (variables.get("threadinfo") or {}).get("subject")
        or (variables.get("thread") or {}).get("subject")
        or (post.get("subject") or "")
    )
    author = post.get("author") or ""
    raw_atts = post.get("attachments") or {}
    attachments = []
    for _k, v in raw_atts.items():
        fname = (v.get("filename") or "").lower()
        if str(v.get("isimage")) == "1" or fname.endswith(
                (".jpg", ".jpeg", ".png", ".gif", ".webp")):
            continue
        attachments.append({
            "aid": str(v.get("aid") or ""),
            "filename": v.get("filename") or "",
            "attachment": v.get("attachment") or "",
            "size": v.get("filesize") or "",
        })
    return {
        "tid": tid,
        "subject": strip_tags(subject) or f"帖子 {tid}",
        "author": strip_tags(author),
        "images": images,
        "content": html_to_text(post.get("message") or ""),
        "fid": str((variables.get("thread") or {}).get("fid") or ""),
        "authorid": str(post.get("authorid") or ""),
        "attachments": attachments,
    }


def _images_from_message(msg: str):
    images = []
    for m in re.finditer(r'<img[^>]+(?:file|src)="([^"]+)"', msg or ""):
        src = m.group(1)
        if any(x in src for x in ("smiley", "static/image", "attachment/common")):
            continue
        if src.startswith("http"):
            url = src
        elif src.startswith("/"):
            url = BASE + src
        elif src.startswith("data/"):
            url = f"{BASE}/{src}"
        else:
            continue
        if url not in images:
            images.append(url)
    return images


def _post_images(post):
    images = _images_from_message(post.get("message") or "")
    attachments = post.get("attachments") or {}
    keys = post.get("imagelist") or []
    for key in keys:
        att = (attachments.get(key) or {}).get("attachment")
        if att:
            url = f"{BASE}/data/attachment/forum/{att}"
            if url not in images:
                images.append(url)
    for _k, v in attachments.items():
        if str(v.get("isimage")) != "1":
            continue
        att = v.get("attachment")
        if att:
            url = f"{BASE}/data/attachment/forum/{att}"
            if url not in images:
                images.append(url)
    return images


def _leading_num(text: str):
    m = re.search(r"\d{1,3}", text or "")
    return m.group(0) if m else ""


def manga_chapters(client: Client, tid: str, max_pages: int = 3):
    """Chapter list for a manga thread: first-post TOC + author replies."""
    posts = thread_posts(client, tid, max_pages=max_pages)
    if not posts:
        return []
    authorid = posts[0].get("authorid")
    first = posts[0]
    auth = [p for p in posts if p.get("authorid") == authorid]
    chapters = []
    used = set()

    # 1) links in the first post (TOC), matched by pid or chapter number
    toc = []
    for m in re.finditer(
            r'<a[^>]+href="([^"]*(?:pid|goto)=[^"]*)"[^>]*>(.*?)</a>',
            first.get("message") or "", re.S):
        label = strip_tags(m.group(2)).strip()
        if not label or len(label) > 60:
            continue
        pm = re.search(r"pid=(\d+)", m.group(1))
        toc.append((label, pm.group(1) if pm else ""))
    for label, pid in toc:
        match = next((p for p in auth if pid and p.get("pid") == pid), None)
        if not match:
            num = _leading_num(label)
            if num:
                match = next((p for p in auth if _leading_num(p.get("subject")) == num),
                             None)
        if match and match.get("images") and match.get("pid") not in used:
            chapters.append({"label": label, "pid": match.get("pid"),
                             "images": match["images"]})
            used.add(match.get("pid"))

    # 2) plain-text TOC / author replies with images
    if not chapters:
        for p in auth:
            if not p.get("images"):
                continue
            label = (p.get("subject") or "").strip()
            if not label:
                label = f"第{len(chapters) + 1}话"
            chapters.append({"label": label, "pid": p.get("pid"),
                             "images": p["images"]})
    return chapters


def toc_chapters(client: Client, tid: str):
    """Chapter threads linked from the first post (direct links or tag pages)."""
    posts = thread_posts(client, tid, max_pages=1)
    if not posts:
        return []
    msg = posts[0].get("message") or ""
    out = []
    seen = {str(tid)}

    def add(ctid, label):
        if not ctid or ctid in seen:
            return
        label = (label or "").strip()
        if not label:
            return
        seen.add(ctid)
        disp, skey = _chapter_meta(label)
        if skey[0] == 2:
            return
        out.append({"tid": ctid, "label": disp, "number": skey})

    for m in re.finditer(
            r'<a[^>]+href="(?:https?://bbs\.yamibo\.com/)?thread-(\d+)-1-1\.html"[^>]*>(.*?)</a>',
            msg, re.S):
        add(m.group(1), strip_tags(m.group(2)))

    for m in re.finditer(r'misc\.php\?mod=tag&amp;id=(\d+)', msg):
        try:
            html = client.get_text(f"{BASE}/misc.php?mod=tag&id={m.group(1)}")
        except Exception:
            continue
        for tm in re.finditer(
                r'<a[^>]+href="(?:https?://bbs\.yamibo\.com/)?thread-(\d+)-1-1\.html"[^>]*>(.*?)</a>',
                html, re.S):
            add(tm.group(1), strip_tags(tm.group(2)))
    return out


def _chapter_meta(title: str):
    """Return (display label, sort key) with only the chapter number."""
    t = title or ""
    m = re.search(r"第\s*(\d+(?:\.\d+)?)\s*[话話章回]", t)
    if m:
        num = m.group(1)
        return num, (0, float(num))
    if "番外" in t:
        m = re.search(r"番外\s*(\d*)", t)
        n = m.group(1) if m else ""
        return (f"番外{n}" if n else "番外"), (1, float(n or 0))
    m = re.search(r"(\d+(?:\.\d+)?)\s*$", t.strip())
    if m:
        num = m.group(1)
        return num, (0, float(num))
    return t.strip()[:12], (2, 0.0)


def author_threads(client: Client, uid: str, max_pages: int = 3):
    """Threads started by a user (space topics)."""
    out = []
    seen = set()
    for page in range(1, max_pages + 1):
        try:
            html = client.get_text(
                f"{BASE}/home.php?mod=space&uid={uid}&do=thread&view=me"
                f"&type=thread&page={page}")
        except Exception:
            break
        found = 0
        for m in re.finditer(
                r'<a[^>]+href="thread-(\d+)-1-1\.html"[^>]*>(.*?)</a>',
                html, re.S):
            tid = m.group(1)
            title = strip_tags(m.group(2)).strip()
            if not title or tid in seen:
                continue
            seen.add(tid)
            out.append({"tid": tid, "title": title})
            found += 1
        if not found:
            break
    return out


def _series_key(title: str):
    s = re.sub(r"^【[^】]*】", "", title or "")
    s = re.sub(r"\[[^\]]*\]", "", s)
    s = re.sub(r"第\s*\d+\s*[话話章回]", "", s)
    s = re.sub(r"\d{1,4}", "", s)
    s = re.sub(r"[^\w\u4e00-\u9fff]", "", s)
    return s[:12]


def _group_tag(title: str):
    m = re.match(r"^\s*【([^】]+)】", title or "")
    return m.group(1) if m else ""


def _base_title(title: str):
    s = re.sub(r"^\s*【[^】]*】", "", title or "")
    s = re.sub(r"^\s*\[[^\]]*\]", "", s)
    s = re.sub(r"第\s*\d+(?:\.\d+)?\s*[话話章回]", "", s)
    s = re.sub(r"[\d&.\s]+$", "", s)
    s = re.sub(r"[^\w\u4e00-\u9fff]", "", s)
    return s[:20]


def _chapter_no(title: str):
    m = re.search(r"第\s*(\d+)\s*[话話章回]", title or "")
    if m:
        return int(m.group(1))
    m = re.search(r"(\d{1,4})\s*$", (title or "").strip())
    return int(m.group(1)) if m else 0


def author_chapters(client: Client, tid: str):
    """Same-author threads with a similar series title, used as chapters."""
    info = thread_info(client, tid)
    uid = info.get("authorid")
    if not uid:
        return []
    key = _series_key(info.get("subject") or "")
    if not key:
        return []
    threads = author_threads(client, uid)
    chapters = []
    seen = set()
    for t in threads:
        k = _series_key(t["title"])
        if not k or (key not in k and k not in key):
            continue
        if t["tid"] in seen:
            continue
        seen.add(t["tid"])
        chapters.append({"tid": t["tid"], "label": t["title"],
                         "number": _chapter_no(t["title"])})
    chapters.sort(key=lambda x: (x["number"], x["label"]))
    return chapters


def series_chapters(client: Client, tid: str):
    """Same translation group + same base title (chapter threads)."""
    info = thread_info(client, tid)
    subject = info.get("subject") or ""
    group = _group_tag(subject)
    base = _base_title(subject)
    if not base:
        return []
    try:
        items = search(client, base)
    except Exception:
        return []
    chapters = []
    seen = set()
    for it in items:
        title = it.get("title") or ""
        if group and _group_tag(title) != group:
            continue
        tb = _base_title(title)
        if not tb or (base not in tb and tb not in base):
            continue
        if it["tid"] in seen:
            continue
        seen.add(it["tid"])
        disp, skey = _chapter_meta(title)
        if skey[0] == 2:
            continue
        chapters.append({"tid": it["tid"], "label": disp, "number": skey})
    chapters.sort(key=lambda x: (x["number"], x["label"]))
    return chapters


def thread_text(client: Client, tid: str, max_pages: int = 30) -> str:
    """Collect text of all posts in a thread (for novels)."""
    parts = []
    for page in range(1, max_pages + 1):
        data = client.get_json(THREAD_API.format(tid=tid) + f"&page={page}")
        variables = data.get("Variables") or {}
        posts = variables.get("postlist") or []
        if not posts:
            break
        page_parts = []
        for post in posts:
            msg = html_to_text(post.get("message") or "")
            if msg:
                page_parts.append(msg)
        if not page_parts:
            break
        parts.append("\n\n".join(page_parts))
        thread = variables.get("thread") or {}
        replies = thread.get("replies")
        if replies is not None:
            try:
                total_pages = (int(replies) + 1 + 9) // 10
                if page >= total_pages:
                    break
            except Exception:
                pass
    return "\n\n\n".join(parts).strip()


def thread_posts(client: Client, tid: str, max_pages: int = 40):
    """All posts of a thread, in page order."""
    posts = []
    for page in range(1, max_pages + 1):
        try:
            data = client.get_json(THREAD_API.format(tid=tid) + f"&page={page}")
        except Exception:
            break
        variables = data.get("Variables") or {}
        plist = variables.get("postlist") or []
        if not plist:
            break
        for p in plist:
            posts.append({
                "pid": str(p.get("pid") or ""),
                "author": strip_tags(p.get("author") or ""),
                "authorid": str(p.get("authorid") or ""),
                "subject": strip_tags(p.get("subject") or ""),
                "text": html_to_text(p.get("message") or ""),
                "message": p.get("message") or "",
                "images": _post_images(p),
                "dateline": str(p.get("dateline") or ""),
                "number": p.get("number"),
            })
        thread = variables.get("thread") or {}
        replies = thread.get("replies")
        if replies is not None:
            try:
                total_pages = (int(replies) + 1 + 19) // 20
                if page >= total_pages:
                    break
            except Exception:
                pass
    return posts


CHAPTER_RE = re.compile(
    r"(第\s*[0-9一二三四五六七八九十百千零两]+\s*[話话章回]"
    r"|最终[话話章回]|终[章回]|尾声|后记|番外)"
)
NUM_CHAPTER_RE = re.compile(r"^\s*\d{1,3}\s*[.、．]\s*\S")


def _chapter_title(text: str):
    t = re.sub(r"^本帖最后由.*?编辑\s*", "", (text or "").strip(), count=1)
    if not t:
        return ""
    if NUM_CHAPTER_RE.match(t):
        return t.splitlines()[0].strip()[:80]
    for line in t.splitlines()[:5]:
        if CHAPTER_RE.search(line):
            return line.strip()[:80]
    return ""


def novel_chapters(client: Client, tid: str, max_pages: int = 40):
    """Build a chapter list for a novel thread.

    Prefer the forum's thread index (网页里的 threadindex 目录)；otherwise
    only the thread author's replies that look like chapters.
    """
    posts = thread_posts(client, tid, max_pages)
    if not posts:
        return []
    by_pid = {p["pid"]: p for p in posts if p["pid"]}

    toc = []
    try:
        html = client.get_text(f"{BASE}/thread-{tid}-1-1.html")
        m = re.search(r'<div id="threadindex">(.*?)</div>', html, re.S)
        if m:
            for a in re.finditer(r"<a\b([^>]*)>(.*?)</a>", m.group(1), re.S):
                attrs = a.group(1)
                label = strip_tags(a.group(2))
                pid = re.search(r'pid="(\d+)"', attrs)
                if pid and label:
                    toc.append({"title": label, "pid": pid.group(1)})
    except Exception:
        pass

    if toc:
        chapters = []
        for ch in toc:
            post = by_pid.get(ch["pid"])
            chapters.append({
                "title": ch["title"],
                "pid": ch["pid"],
                "text": post["text"] if post else "",
            })
        return chapters

    authorid = posts[0]["authorid"]
    chapters = []
    for p in posts[1:]:
        if p["authorid"] != authorid:
            continue
        title = _chapter_title(p["text"])
        if not title:
            continue
        chapters.append({"title": title, "pid": p["pid"], "text": p["text"]})
    if not chapters:
        text = "\n\n".join(p["text"] for p in posts if p["authorid"] == authorid)
        chapters = [{"title": "全文", "pid": posts[0]["pid"], "text": text}]
    return chapters


CHAPTER_RE = re.compile(r"第\s*[0-9一二三四五六七八九十百千零两]+\s*[話话章回]")


def novel_toc(client: Client, tid: str):
    """Chapter list from the forum thread index, or from links in the first post."""
    try:
        html = client.get_text(f"{BASE}/thread-{tid}-1-1.html")
    except Exception:
        return []

    # 1) Built-in thread index
    m = re.search(r'<div id="threadindex">(.*?)</div>', html, re.S)
    if m:
        toc = []
        for a in re.finditer(r"<a\b([^>]*)>(.*?)</a>", m.group(1), re.S):
            label = strip_tags(a.group(2))
            pid = re.search(r'pid="(\d+)"', a.group(1))
            if pid and label:
                toc.append({"title": label, "pid": pid.group(1)})
        if toc:
            return toc

    # 2) Table of contents written as links in the first post
    first = re.search(r'<td[^>]+class="t_f"[^>]*>(.*?)</td>', html, re.S)
    block = first.group(1) if first else html[:60000]
    toc = []
    seen = set()
    for a in re.finditer(r'<a[^>]+href="([^"]+)"[^>]*>(.*?)</a>', block, re.S):
        href = html_lib.unescape(a.group(1))
        label = strip_tags(a.group(2))
        if not label or not CHAPTER_RE.search(label):
            continue
        pid = re.search(r"[?&]pid=(\d+)", href) or re.search(r"#pid(\d+)", href)
        if not pid:
            continue
        if pid.group(1) in seen:
            continue
        seen.add(pid.group(1))
        toc.append({"title": label, "pid": pid.group(1)})
    return toc


def fetch_post_text(client: Client, tid: str, pid: str) -> str:
    """Fetch a single post by pid (used to lazy-load novel chapters)."""
    html = client.get_text(
        f"{BASE}/forum.php?mod=redirect&goto=findpost&ptid={tid}&pid={pid}"
    )
    m = re.search(r'id="postmessage_' + re.escape(str(pid)) + r'"[^>]*>(.*?)</td>', html, re.S)
    if m:
        return html_to_text(m.group(1))
    m = re.search(r'id="postmessage_\d+"[^>]*>(.*?)</td>', html, re.S)
    return html_to_text(m.group(1)) if m else ""


def attachment_links(client: Client, tid: str):
    """Map attachment aid -> download URL (token links from the thread page)."""
    import base64
    import urllib.parse as up
    try:
        html = client.get_text(f"{BASE}/thread-{tid}-1-1.html")
    except Exception:
        return {}
    links = {}
    for m in re.finditer(
        r'href="([^"]*forum\.php\?mod=attachment&amp;aid=[^"]+)"', html
    ):
        url = html_lib.unescape(m.group(1))
        if not url.startswith("http"):
            url = f"{BASE}/{url.lstrip('/')}"
        token = re.search(r"aid=([^&\"]+)", url)
        if not token:
            continue
        try:
            decoded = up.unquote(token.group(1))
            decoded += "=" * (-len(decoded) % 4)
            aid = base64.b64decode(decoded).decode("latin-1").split("|")[0]
        except Exception:
            aid = ""
        if aid:
            links[aid] = url
    return links


def decode_text(raw: bytes) -> str:
    for enc in ("utf-8-sig", "utf-8", "gb18030"):
        try:
            return raw.decode(enc)
        except Exception:
            continue
    return raw.decode("utf-8", "replace")


CHAPTER_LINE_RE = re.compile(
    r"^\s*(第\s*[0-9一二三四五六七八九十百千零两]+\s*[话章回][^\n]*"
    r"|最终[话章回][^\n]*"
    r"|终[章回][^\n]*"
    r"|尾声[^\n]*"
    r"|后记[^\n]*"
    r"|番外(?:篇)?[^\n]*)$", re.M
)


def split_txt_chapters(text: str):
    matches = list(CHAPTER_LINE_RE.finditer(text))
    if matches:
        chapters = []
        if matches[0].start() > 0:
            preface = text[:matches[0].start()].strip()
            if preface:
                chapters.append({"title": "前言", "text": preface})
        for i, m in enumerate(matches):
            end = matches[i + 1].start() if i + 1 < len(matches) else len(text)
            chapters.append({
                "title": m.group(1).strip(),
                "text": text[m.end():end].strip(),
            })
        return chapters

    text = text.strip()
    if len(text) <= 8000:
        return [{"title": "全文", "text": text}]

    # No headings: split long text into readable sections at blank lines.
    paras = re.split(r"\n\s*\n", text)
    chunks, cur, size = [], [], 0
    for para in paras:
        plen = len(para)
        if cur and size + plen > 6000:
            chunks.append("\n\n".join(cur))
            cur, size = [], 0
        cur.append(para)
        size += plen + 2
    if cur:
        chunks.append("\n\n".join(cur))
    return [{"title": f"第{i + 1}节", "text": c} for i, c in enumerate(chunks)]


def parse_epub_chapters(raw: bytes):
    import io
    import zipfile
    try:
        z = zipfile.ZipFile(io.BytesIO(raw))
        container = z.read("META-INF/container.xml").decode("utf-8", "replace")
        opf_path = re.search(r'full-path="([^"]+)"', container).group(1)
        opf = z.read(opf_path).decode("utf-8", "replace")
        base = opf_path.rsplit("/", 1)[0] if "/" in opf_path else ""
        items = dict(re.findall(r'<item[^>]+id="([^"]+)"[^>]+href="([^"]+)"', opf))
        spine = re.findall(r'<itemref[^>]+idref="([^"]+)"', opf)
    except Exception:
        return []
    chapters = []
    for idref in spine:
        href = items.get(idref)
        if not href:
            continue
        path = (base + "/" + href).lstrip("/") if base else href
        try:
            html = z.read(path).decode("utf-8", "replace")
        except Exception:
            continue
        m = re.search(r"<h[12][^>]*>(.*?)</h[12]>", html, re.S) or re.search(
            r"<title>(.*?)</title>", html, re.S)
        title = strip_tags(m.group(1)) if m else ""
        text = html_to_text(html)
        if len(text) < 20:
            continue
        chapters.append({"title": title or f"第{len(chapters) + 1}章", "text": text})
    return chapters


def attachment_chapters(client: Client, tid: str, info: dict):
    """Read .txt / .epub attachments of a thread as chapters."""
    links = attachment_links(client, tid)
    if not links:
        return []
    ref = thread_url(tid)
    for att in info.get("attachments") or []:
        url = links.get(att.get("aid"))
        if not url:
            continue
        name = (att.get("filename") or "").lower()
        try:
            raw = client.get(url, referer=ref).body
        except Exception:
            continue
        if name.endswith(".txt"):
            return split_txt_chapters(decode_text(raw))
        if name.endswith(".epub"):
            chapters = parse_epub_chapters(raw)
            if chapters:
                return chapters
    return []


def thread_url(tid: str) -> str:
    return f"{BASE}/thread-{tid}-1-1.html"


LOGIN_PAGE = BASE + "/member.php?mod=logging&action=login"


def login(client: Client, username: str, password: str,
          questionid: str = "0", answer: str = ""):
    """Log in with username/password and return the resulting Cookie header."""
    page = client.get_text(LOGIN_PAGE)
    m = re.search(r'name="formhash" value="([^"]+)"', page)
    if not m:
        raise ValueError("没有找到登录表单，论坛页面可能改版")
    formhash = m.group(1)
    m = re.search(r'action="(member\.php\?[^"]*loginsubmit=yes[^"]*)"', page)
    if not m:
        raise ValueError("没有找到登录提交地址")
    action = html_lib.unescape(m.group(1))
    data = {
        "formhash": formhash,
        "referer": BASE + "/",
        "username": username,
        "password": password,
        "questionid": questionid,
        "answer": answer,
        "cookietime": "2592000",
        "loginfield": "username",
    }
    resp = client.post_form(BASE + "/" + action, data, referer=LOGIN_PAGE)
    text = resp.text
    header = client.cookie_header()
    if "EeqY_2132_auth=" in header:
        return header
    m = re.search(r'id="messagetext"[^>]*>(.*?)</div>', text, re.S)
    if m:
        raw = re.sub(r"<script.*?</script>", "", m.group(1), flags=re.S)
        msg = strip_tags(raw)
    else:
        msg = strip_tags(text)[:150]
    raise ValueError("登录失败：" + (msg or "账号或密码错误（如设置了安全提问，请改用 Cookie 方式）"))


FAVORITE_PAGES = (
    BASE + "/home.php?mod=space&do=favorite&view=me&type=thread&page={page}",
    BASE + "/home.php?mod=space&do=favorite&view=me&page={page}",
)


def _parse_favorite_page(html: str):
    items = []
    seen = set()
    # Real favorites live in <li id="fav_..."> blocks.
    for m in re.finditer(r'<li[^>]+id="fav_\d+"[^>]*>(.*?)</li>', html, re.S):
        block = m.group(1)
        link = re.search(
            r'<a[^>]+href="(?:https?://[^"]*?/)?thread-\d+-\d+-\d+\.html"[^>]*>(.*?)</a>',
            block, re.S,
        )
        if not link:
            continue
        tid = extract_tid(link.group(0)) or None
        title = strip_tags(link.group(1))
        if not tid:
            v = re.search(r'vid="(\d+)"', block)
            tid = v.group(1) if v else None
        if not tid or not title or tid in seen:
            continue
        seen.add(tid)
        items.append({"tid": tid, "title": title})
    if items:
        return items
    # Fallback: parse thread links, but skip image-only anchors (banners).
    for m in re.finditer(
        r'<a[^>]+href="([^"]*(?:thread-\d+-\d+-\d+\.html|viewthread[^"]*tid=\d+)[^"]*)"[^>]*>(.*?)</a>',
        html, re.S,
    ):
        tid = extract_tid(m.group(1))
        if not tid or tid in seen:
            continue
        inner = m.group(2)
        if "<img" in inner.lower() and not strip_tags(inner):
            continue
        title = strip_tags(inner)
        if not title or len(title) < 2:
            continue
        seen.add(tid)
        items.append({"tid": tid, "title": title})
    return items


def _favorite_total_pages(html: str) -> int:
    for pat in (r"共\s*(\d+)\s*页", r"page=(\d+)[^>]*>尾页"):
        m = re.search(pat, html)
        if m:
            try:
                return int(m.group(1))
            except Exception:
                pass
    return 1


def add_favorite(client: Client, tid: str):
    """Add a thread to the user's forum favorites. Returns 'ok' or 'already'."""
    html = client.get_text(thread_url(tid))
    m = re.search(r'name="formhash" value="([^"]+)"', html)
    if not m:
        raise ValueError("没有找到收藏所需的 formhash，可能未登录")
    formhash = m.group(1)
    url = (
        f"{BASE}/home.php?mod=spacecp&ac=favorite&type=thread"
        f"&id={tid}&formhash={formhash}&inajax=1"
    )
    text = client.get(url).text
    if "收藏成功" in text or "succeedhandle_" in text:
        return "ok"
    if "已收藏" in text or "重复收藏" in text:
        return "already"
    msg = re.search(r'alert_(?:error|right)">(.*?)</div>', text, re.S)
    raise ValueError("收藏失败：" + (strip_tags(msg.group(1)) if msg else "未知错误"))


def my_favorites(client: Client, max_pages: int = 30):
    """Read the logged-in user's forum favorites (thread type)."""
    last_error = None
    for template in FAVORITE_PAGES:
        try:
            html = client.get_text(template.format(page=1))
        except Exception as e:  # noqa: BLE001
            last_error = e
            continue
        items = _parse_favorite_page(html)
        if not items:
            continue
        total = _favorite_total_pages(html)
        for page in range(2, min(total, max_pages) + 1):
            try:
                more = _parse_favorite_page(client.get_text(template.format(page=page)))
            except Exception:
                break
            if not more:
                break
            existing = {x["tid"] for x in items}
            items.extend([x for x in more if x["tid"] not in existing])
        return items
    if last_error:
        raise last_error
    return []

def forum_index(client: Client):
    """Top-level forums plus sub-forums from the mobile forum index."""
    try:
        data = client.get_json(f"{BASE}/api/mobile/index.php?module=forumindex")
    except Exception:
        return []
    forums = (data.get("Variables") or {}).get("forumlist") or []
    out = []
    for f in forums:
        fid = str(f.get("fid") or "")
        name = f.get("name") or f"版块 {fid}"
        subs = []
        try:
            html = client.get_text(f"{BASE}/forum.php?mod=forumdisplay&fid={fid}")
            seen = set()
            block = re.search(
                r'id="subforum_%s"(.*?)</table>' % re.escape(fid),
                html, re.S)
            scope = block.group(1) if block else ""
            for m in re.finditer(
                r'<a[^>]+href="forum-(\d+)-1\.html"[^>]*>(.*?)</a>',
                scope, re.S):
                sfid = m.group(1)
                sname = strip_tags(m.group(2)).strip()
                if not sname or sfid == fid or sfid in seen:
                    continue
                if len(sname) > 30:
                    continue
                seen.add(sfid)
                subs.append({"fid": sfid, "name": sname})
        except Exception:
            pass
        out.append({"fid": fid, "name": name, "subs": subs})
    return out


def forum_threads(client: Client, fid: str, page: int = 1):
    """Thread list for a forum page."""
    html = client.get_text(
        f"{BASE}/forum.php?mod=forumdisplay&fid={fid}&page={page}")
    threads = []
    seen = set()
    for m in re.finditer(
        r'<a[^>]+href="thread-(\d+)-1-1\.html"[^>]*>(.*?)</a>',
        html, re.S):
        tid = m.group(1)
        if tid in seen:
            continue
        title = strip_tags(m.group(2)).strip()
        if not title:
            continue
        seen.add(tid)
        threads.append({"tid": tid, "title": title})
    return threads
