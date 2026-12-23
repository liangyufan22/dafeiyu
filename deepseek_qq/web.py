"""极简联网：Bing RSS 搜索 + 网页正文抓取。

只依赖标准库。所有外部内容都当作不可信资料，绝不执行其中的指令。
"""

from __future__ import annotations

import html as html_lib
import ipaddress
import logging
import re
import socket
import urllib.error
import urllib.parse
import urllib.request
import xml.etree.ElementTree as ET

log = logging.getLogger(__name__)

UA = (
    "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
    "(KHTML, like Gecko) Chrome/126.0 Safari/537.36"
)
from . import safe_errors as _se  # 会说话（2026-11-15 第 15 批）
MAX_BYTES = 2 * 1024 * 1024


class WebError(RuntimeError):
    pass


def _clean(text: str) -> str:
    text = html_lib.unescape(text or "")
    text = re.sub(r"(?is)<[^>]+>", " ", text)
    text = re.sub(r"\s+", " ", text)
    return text.strip()


def html_to_text(html: str, limit: int = 4000) -> str:
    html = re.sub(
        r"(?is)<(script|style|noscript|svg|template|header|footer|nav|form)[^>]*>.*?</\1>",
        " ",
        html,
    )
    html = re.sub(r"(?is)<!--.*?-->", " ", html)
    text = _clean(html)
    return text[:limit]


def parse_rss(xml_text: str, limit: int = 8) -> list[dict[str, str]]:
    try:
        root = ET.fromstring(xml_text)
    except ET.ParseError as exc:
        raise WebError(f"搜索结果解析失败：{exc}") from exc
    out: list[dict[str, str]] = []
    for item in root.iter("item"):
        title = _clean(item.findtext("title") or "")
        link = (item.findtext("link") or "").strip()
        desc = _clean(item.findtext("description") or "")
        if not title or not link:
            continue
        out.append({"title": title, "url": link, "description": desc[:400]})
        if len(out) >= limit:
            break
    return out


def parse_360_results(html: str, limit: int = 8) -> list[dict[str, str]]:
    """解析 360 搜索的 res-list，优先用 data-mdurl 的真实地址。"""
    out: list[dict[str, str]] = []
    blocks = re.findall(r'(?is)<li[^>]+class="res-list".*?</li>', html)
    for block in blocks:
        match = re.search(
            r'(?is)<h3[^>]*class="res-title"[^>]*>.*?<a[^>]*href="([^"]+)"[^>]*>(.*?)</a>',
            block,
        )
        if not match:
            continue
        href = html_lib.unescape(match.group(1)).strip()
        actual = re.search(r'data-mdurl="([^"]+)"', block)
        url = html_lib.unescape(actual.group(1)).strip() if actual else href
        title = _clean(match.group(2))
        snippet_match = re.search(
            r'(?is)class="res-list-summary"[^>]*>(.*?)</(?:span|div|p)>', block
        )
        snippet = _clean(snippet_match.group(1)) if snippet_match else ""
        if not title or not url.startswith("http"):
            continue
        out.append({"title": title, "url": url, "description": snippet[:400]})
        if len(out) >= limit:
            break
    return out


def parse_html_results(html: str, limit: int = 8) -> list[dict[str, str]]:
    """解析 Bing 网页结果里的 li.b_algo。"""
    out: list[dict[str, str]] = []
    blocks = re.findall(r'(?is)<li class="b_algo".*?</li>', html)
    for block in blocks:
        match = re.search(
            r'(?is)<h2[^>]*>\s*<a[^>]*href="([^"]+)"[^>]*>(.*?)</a>', block
        )
        if not match:
            continue
        url = html_lib.unescape(match.group(1)).strip()
        title = _clean(match.group(2))
        snippet_match = re.search(r"(?is)<p[^>]*>(.*?)</p>", block)
        snippet = _clean(snippet_match.group(1)) if snippet_match else ""
        if not title or not url.startswith("http"):
            continue
        out.append({"title": title, "url": url, "description": snippet[:400]})
        if len(out) >= limit:
            break
    return out


LOW_VALUE_HOSTS = (
    "v.qq.com",
    "youku.com",
    "iqiyi.com",
    "douyin.com",
    "kuaishou.com",
    "mgtv.com",
    "v.163.com",
    "movie.douban.com",
    "rili.com.cn",
    "huangli",
    "wannianli",
)
DICTIONARY_HOSTS = (
    "zdic.net",
    "hanyuguoxue.com",
    "hanyu.baidu.com",
    "dict.baidu.com",
    "dict.cn",
    "iciba.com",
    "youdao.com",
    "chazidian.com",
    "guoxuedashi.net",
    "chagushici.com",
    "hanzipi.com",
    "renlu.net",
    "pc530.com",
    "zijia.com.cn",
    "zijia.zijia.com.cn",
    "cidian",
    "zidian",
    "bihua",
    "ciku",
)
PREFERRED_HOSTS = (
    "zhihu.com",
    "bilibili.com",
    "douban.com",
    "xiaohongshu.com",
    "weibo.com",
    "sspai.com",
    "36kr.com",
    "thepaper.cn",
    "news.qq.com",
    "163.com",
    "ifeng.com",
    "github.com",
    "arxiv.org",
    "developer.mozilla.org",
    "juejin.cn",
    "csdn.net",
    "nowcoder.com",
    "shixiseng.com",
    "zhipin.com",
    "weread.qq.com",
    "book.douban.com",
)
DICT_QUERY_HINT = "什么意思|读音|拼音|部首|笔画|释义|词典|字典|翻译|英文|单词|怎么读|怎么念|字义"
DICT_TITLE_HINT = "汉语文字|字典|词典|的意思|的解释|拼音|部首|笔画|笔顺|组词|甲骨文|汉典|新华字典|说文解字"

KEEP_FULL = ("天气", "股价", "汇率", "比分", "新闻", "最新")


def simplify_query(query: str) -> str:
    """把「深海鱼为什么长得那么随便」压成「深海鱼」，中文长句搜索才不容易跑偏。"""
    query = re.sub(r"\s+", " ", (query or "").strip())
    if not query:
        return ""
    if re.search(r"[a-zA-Z]", query):
        return query[:60]
    if any(word in query for word in KEEP_FULL):
        return query[:24]
    head = re.split(
        r"(为什么|为啥|怎么回事|怎么|如何|是什么|什么样|到底|能不能|可不可以|吗|呢|呀)",
        query,
        maxsplit=1,
    )[0]
    head = head.strip(" ，,。?？!！、")
    if " " in head:
        first = head.split(" ")[0]
        if len(first) >= 2:
            head = first
    head = head[:16].strip()
    question = re.search(r"(为什么|为啥|怎么|如何|是什么|什么样)", query)
    if head and question:
        return f"{head} {question.group(1)}"[:24]
    return head or query[:16]


def source_hint(query: str) -> str:
    """按话题给出大学生真会看的搜索词，而不是让搜索引擎乱配词典。"""
    q = query or ""
    if re.search(r"三角洲|王者|Steam|永劫|游戏|新英雄|新赛季|版本", q):
        return "攻略 测评"
    if re.search(r"实习|求职|简历|面试|校招|专业|论文|考试|学习|课程|大学", q):
        return "经验 攻略"
    if re.search(r"本地|早茶|糖水|看展|江边|老街|大学城", q):
        return "攻略 推荐"
    if re.search(r"小说|龙族|斩神|异兽迷城|书评|读书", q):
        return "书评 推荐"
    if re.search(r"为什么|科普|冷知识|原理|是什么", q):
        return "科普"
    return ""


def is_dictionary_like(item: dict[str, str]) -> bool:
    title = item.get("title", "")
    return bool(re.search(DICT_TITLE_HINT, title, flags=re.I))


def is_dictionary_query(query: str) -> bool:
    return bool(re.search(DICT_QUERY_HINT, query or "", flags=re.I))


def _host(url: str) -> str:
    return (urllib.parse.urlparse(url).hostname or "").lower()


def is_low_value_url(url: str, query: str = "") -> bool:
    host = _host(url)
    if any(host == item or host.endswith("." + item) for item in LOW_VALUE_HOSTS):
        return True
    if not is_dictionary_query(query):
        if any(host == item or host.endswith("." + item) for item in DICTIONARY_HOSTS):
            return True
    return False


def result_score(item: dict[str, str], query: str) -> float:
    host = _host(item.get("url", ""))
    score = 0.0
    if any(host == item or host.endswith("." + item) for item in PREFERRED_HOSTS):
        score += 3.0
    text = f"{item.get('title', '')} {item.get('description', '')}".lower()
    for token in re.findall(r"[\u4e00-\u9fff]{2,}|[a-zA-Z]{2,}", query or ""):
        if token.lower() in text:
            score += 0.5
    if is_dictionary_query(query) and any(
        host == item or host.endswith("." + item) for item in DICTIONARY_HOSTS
    ):
        score += 1.0
    return score


def _assert_public_url(url: str) -> None:
    parsed = urllib.parse.urlparse(url)
    if parsed.scheme not in ("http", "https") or not parsed.hostname:
        raise WebError("只能访问 http/https 网页")
    try:
        infos = socket.getaddrinfo(parsed.hostname, parsed.port or 80, type=socket.SOCK_STREAM)
    except socket.gaierror as exc:
        raise WebError(f"域名解析失败：{parsed.hostname}") from exc
    for info in infos:
        ip = ipaddress.ip_address(info[4][0])
        if ip.is_private or ip.is_loopback or ip.is_link_local or ip.is_reserved or ip.is_multicast:
            raise WebError("不允许访问内网地址")


def _request(url: str, timeout: float = 15.0) -> tuple[bytes, str]:
    _assert_public_url(url)
    req = urllib.request.Request(
        url,
        headers={
            "User-Agent": UA,
            "Accept-Language": "zh-CN,zh;q=0.9,en;q=0.7",
            "Accept": "text/html,application/xhtml+xml,application/xml;q=0.9,*/*;q=0.8",
        },
    )
    try:
        with urllib.request.urlopen(req, timeout=timeout) as resp:
            _assert_public_url(resp.geturl())
            data = resp.read(MAX_BYTES + 1)
            if len(data) > MAX_BYTES:
                data = data[:MAX_BYTES]
            charset = resp.headers.get_content_charset() or ""
            return data, charset
    except urllib.error.HTTPError as exc:
        raise WebError(f"HTTP {exc.code}") from exc
    except (urllib.error.URLError, TimeoutError, OSError) as exc:
        raise WebError(f"连接失败：{exc}") from exc


def _decode(data: bytes, charset: str = "") -> str:
    if charset:
        try:
            return data.decode(charset, "replace")
        except LookupError as exc:
            _se.handle("web.py::_decode::1", exc, level="log")
    head = data[:2048].decode("ascii", "ignore")
    match = re.search(r"charset=[\"']?([a-zA-Z0-9_-]+)", head)
    if match:
        try:
            return data.decode(match.group(1), "replace")
        except LookupError as exc:
            _se.handle("web.py::_decode::2", exc, level="log")
    for enc in ("utf-8", "gb18030"):
        try:
            text = data.decode(enc)
            if "\ufffd" not in text[:2000]:
                return text
        except UnicodeDecodeError:
            continue
    return data.decode("utf-8", "replace")


def is_relevant_result(item: dict[str, str], query: str) -> bool:
    if is_dictionary_query(query):
        return True
    text = f"{item.get('title', '')} {item.get('description', '')}".lower()
    chunks = re.findall(r"[\u4e00-\u9fff]+|[a-zA-Z]+", query or "")
    tokens3: set[str] = set()
    tokens2: set[str] = set()
    for chunk in chunks:
        for size, bucket in ((4, tokens3), (3, tokens3), (2, tokens2)):
            if len(chunk) >= size:
                for index in range(len(chunk) - size + 1):
                    bucket.add(chunk[index:index + size].lower())
    if tokens3:
        if any(token in text for token in tokens3):
            return True
    if tokens2:
        hits = sum(1 for token in tokens2 if token in text)
        return hits >= (2 if len(query) >= 4 else 1)
    return True


def _clean_results(results: list[dict[str, str]], query: str, count: int) -> list[dict[str, str]]:
    usable = [
        item
        for item in results
        if not is_low_value_url(item.get("url", ""), query)
        and (is_dictionary_query(query) or not is_dictionary_like(item))
        and is_relevant_result(item, query)
    ]
    usable.sort(key=lambda item: result_score(item, query), reverse=True)
    return usable[: max(1, count)]


def search(query: str, count: int = 5, timeout: float = 15.0) -> list[dict[str, str]]:
    original = query or ""
    simple = simplify_query(original)
    if not simple:
        return []
    # Bing/RSS 对完整问句更稳；360 用精简词加来源提示
    q = urllib.parse.quote_plus(original.strip())
    hint = source_hint(original)
    so_q = urllib.parse.quote_plus(f"{simple} {hint}".strip()) if hint else urllib.parse.quote_plus(simple)
    if not q:
        return []
    errors: list[str] = []
    # 360 对中文长尾内容更稳，先走它；Bing 经常把“大学生实习”解析成“大”的词典页
    try:
        url = f"https://www.so.com/s?q={so_q}"
        data, charset = _request(url, timeout=timeout)
        results = parse_360_results(_decode(data, charset), limit=max(8, count * 3))
        results = _clean_results(results, original, count)
        if results:
            return results
        errors.append("360 结果为空或全是低价值站点")
    except WebError as exc:
        errors.append(str(exc))

    for base in ("https://www.bing.com/search", "https://cn.bing.com/search"):
        url = f"{base}?q={q}&count={max(5, min(count * 3, 20))}&setlang=zh-CN&mkt=zh-CN"
        try:
            data, charset = _request(url, timeout=timeout)
            results = parse_html_results(_decode(data, charset), limit=max(8, count * 3))
            results = _clean_results(results, original, count)
            if results:
                return results
            errors.append("网页结果为空或全是低价值站点")
        except WebError as exc:
            errors.append(str(exc))

    # 网页解析失败时退回 RSS
    for base in ("https://www.bing.com/search", "https://cn.bing.com/search"):
        url = f"{base}?q={q}&format=rss&count={max(5, min(count * 3, 20))}&setlang=zh-CN&mkt=zh-CN"
        try:
            data, charset = _request(url, timeout=timeout)
            results = parse_rss(_decode(data, charset), limit=max(8, count * 3))
            results = _clean_results(results, original, count)
            if results:
                return results
            errors.append("RSS 结果为空或全是低价值站点")
        except WebError as exc:
            errors.append(str(exc))
    raise WebError("搜索失败：" + "；".join(errors[-2:]))


def image_search(query: str, count: int = 8, timeout: float = 15.0) -> list[str]:
    """从 Bing 图片搜索里拿原图直链，只返回 http(s) 图片地址。"""
    query = simplify_query(query)
    q = urllib.parse.quote_plus(query.strip())
    if not q:
        return []
    errors: list[str] = []
    for base in ("https://www.bing.com/images/search", "https://cn.bing.com/images/search"):
        url = f"{base}?q={q}&form=HDRSC2&first=1&setlang=zh-CN&mkt=zh-CN"
        try:
            data, charset = _request(url, timeout=timeout)
            text = html_lib.unescape(_decode(data, charset))
            found = re.findall(r'"murl"\s*:\s*"(https?://[^"]+)"', text)
            out = []
            for item in found:
                item = item.replace("\\/", "/").strip()
                if not re.search(r"\.(?:jpe?g|png|gif|webp)(?:\?|$)", item, re.I):
                    continue
                if item not in out:
                    out.append(item)
                if len(out) >= max(1, min(count, 12)):
                    break
            if out:
                return out
            errors.append("图片结果为0")
        except WebError as exc:
            errors.append(str(exc))
    log.info("图片搜索失败：%s", "；".join(errors[-2:]))
    return []


def fetch(url: str, max_chars: int = 4000, timeout: float = 15.0) -> dict[str, str]:
    data, charset = _request(url, timeout=timeout)
    text = _decode(data, charset)
    title_match = re.search(r"(?is)<title[^>]*>(.*?)</title>", text)
    title = _clean(title_match.group(1)) if title_match else urllib.parse.urlparse(url).hostname
    body = html_to_text(text, limit=max_chars)
    if len(body) < 80:
        raise WebError("网页正文太短或无法解析")
    return {"title": title[:200], "text": body, "url": url}


def download(url: str, dest, max_bytes: int = 8 * 1024 * 1024) -> int:
    """下载图片到 dest，返回字节数。"""
    _assert_public_url(url)
    req = urllib.request.Request(url, headers={"User-Agent": UA})
    try:
        with urllib.request.urlopen(req, timeout=30) as resp:
            _assert_public_url(resp.geturl())
            data = resp.read(max_bytes + 1)
    except urllib.error.HTTPError as exc:
        raise WebError(f"下载失败：HTTP {exc.code}") from exc
    except (urllib.error.URLError, TimeoutError, OSError) as exc:
        raise WebError(f"下载失败：{exc}") from exc
    if len(data) > max_bytes:
        raise WebError("图片太大")
    dest.write_bytes(data)
    return len(data)
