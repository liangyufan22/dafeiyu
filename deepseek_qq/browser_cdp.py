# -*- coding: utf-8 -*-
"""P6 浏览器协议层（CDP，2026-11-19）。

只连本机回环地址的 Chrome/Edge DevTools：
- 读当前页标题、URL、正文；
- 按可见文字点唯一链接/按钮；
- 按标签填唯一非密码输入框；
- 导航到显式 http/https 网址。

不开远程调试就不工作；不读 cookie/localStorage，不执行用户给的任意 JS。
所有动作仍由 PcDesktop 的 PcPolicy/PcJournal 管。
"""

from __future__ import annotations

import json
import logging
import os
import subprocess
import sys
import time
from pathlib import Path
from typing import Any
from urllib.parse import urlencode, urlsplit
from urllib.request import Request, urlopen

try:
    import websocket  # websocket-client，requirements 已声明
except Exception:  # noqa: BLE001
    websocket = None  # 允许没装依赖时仍能 import 本模块，CDP 状态会报错

CDP_HOST = "127.0.0.1"
CDP_PORT = 9222
CDP_MAX_TEXT = 4000
log = logging.getLogger(__name__)


class CDPError(RuntimeError):
    pass


def _json(path: str, port: int = CDP_PORT) -> Any:
    url = f"http://{CDP_HOST}:{int(port)}{path}"
    req = Request(url, headers={"Host": f"{CDP_HOST}:{int(port)}"})
    with urlopen(req, timeout=4) as resp:  # noqa: S310 只连 loopback
        return json.loads(resp.read().decode("utf-8", "replace"))


def _json_request(path: str, *, method: str = "GET", port: int = CDP_PORT) -> Any:
    """少数 DevTools HTTP 接口要 PUT（如 /json/new）；只连 loopback。"""
    url = f"http://{CDP_HOST}:{int(port)}{path}"
    req = Request(url, headers={"Host": f"{CDP_HOST}:{int(port)}"}, method=method)
    with urlopen(req, timeout=5) as resp:  # noqa: S310 只连 loopback
        body = resp.read().decode("utf-8", "replace")
        return json.loads(body) if body.strip() else {}


def _safe_url(url: str) -> str:
    raw = str(url or "").strip()
    try:
        parts = urlsplit(raw)
    except ValueError:
        return ""
    if parts.scheme.lower() not in ("http", "https") or not parts.netloc:
        return ""
    if parts.username or parts.password:
        return ""
    return raw


def find_browser() -> str:
    """只找已安装的 Edge/Chrome，不接受用户给的任意路径。"""
    names = ("msedge.exe", "chrome.exe")
    for name in names:
        found = None
        try:
            import shutil
            found = shutil.which(name)
        except Exception:  # noqa: BLE001
            found = None
        if found:
            return found
    roots = [
        os.environ.get("PROGRAMFILES", r"C:\Program Files"),
        os.environ.get("PROGRAMFILES(X86)", r"C:\Program Files (x86)"),
        os.environ.get("LOCALAPPDATA", ""),
    ]
    rels = [
        r"Microsoft\Edge\Application\msedge.exe",
        r"Google\Chrome\Application\chrome.exe",
    ]
    for root in roots:
        if not root:
            continue
        for rel in rels:
            if Path(root, rel).is_file():
                return str(Path(root, rel))
    return ""


class CDPClient:
    """一次调用一个 websocket；不常驻连接，失败不会卡住整个 bot。"""

    def __init__(self, port: int = CDP_PORT):
        self.port = int(port)

    def status(self) -> dict[str, Any]:
        try:
            version = _json("/json/version", self.port)
            pages = self.pages()
            return {"ok": True, "browser": str(version.get("Browser") or ""),
                    "pages": pages, "port": self.port}
        except Exception as exc:  # noqa: BLE001
            return {"ok": False, "error": f"CDP 没开：{exc}", "port": self.port}

    def pages(self) -> list[dict[str, Any]]:
        rows = _json("/json/list", self.port)
        if not isinstance(rows, list):
            return []
        out = []
        for item in rows:
            if not isinstance(item, dict) or item.get("type") != "page":
                continue
            out.append({"id": str(item.get("id") or ""),
                        "title": str(item.get("title") or ""),
                        "url": str(item.get("url") or ""),
                        "ws": str(item.get("webSocketDebuggerUrl") or "")})
        return out

    def _page(self, title: str = "") -> dict[str, Any]:
        pages = self.pages()
        if not pages:
            raise CDPError("没有可用的浏览器页面")
        if title:
            needle = str(title).casefold()
            hits = [p for p in pages if needle in p["title"].casefold()
                    or needle in p["url"].casefold()]
            if not hits:
                raise CDPError(f"找不到标题含「{title}」的页面")
            return hits[0]
        # 没给标题时优先内容页，不拿 edge://sync-confirmation-dialog 当目标
        content = [p for p in pages
                   if p["url"].startswith(("http://", "https://"))]
        return content[0] if content else pages[0]

    def tabs(self) -> dict[str, Any]:
        pages = self.pages()
        return {
            "ok": True,
            "count": len(pages),
            "tabs": [{"id": p["id"], "title": p["title"], "url": p["url"]} for p in pages],
        }

    def new_tab(self, url: str = "about:blank") -> dict[str, Any]:
        safe = _safe_url(url) if str(url or "").strip() not in ("", "about:blank") else "about:blank"
        if not safe:
            return {"ok": False, "error": "新标签页只接 http/https 网址"}
        path = "/json/new?" + urlencode({"url": safe}, safe=":/?&=%#")
        try:
            page = _json_request(path, method="PUT", port=self.port)
        except Exception:
            page = _json_request(path, method="GET", port=self.port)
        if not isinstance(page, dict) or not page.get("id"):
            return {"ok": False, "error": "浏览器没有返回新标签页"}
        return {"ok": True, "id": str(page.get("id")), "title": str(page.get("title") or ""),
                "url": str(page.get("url") or safe)}

    def close_tab(self, tab_id: str) -> dict[str, Any]:
        keep = str(tab_id or "").strip()
        if not keep:
            return {"ok": False, "error": "要关哪个标签页 id"}
        try:
            _json(f"/json/close/{keep}", self.port)
        except Exception as exc:  # noqa: BLE001
            return {"ok": False, "error": f"关闭标签页失败：{exc}"}
        return {"ok": True, "message": f"关掉标签页 {keep[:24]}"}

    def activate_tab(self, tab_id: str) -> dict[str, Any]:
        keep = str(tab_id or "").strip()
        if not keep:
            return {"ok": False, "error": "要切哪个标签页 id"}
        try:
            _json(f"/json/activate/{keep}", self.port)
        except Exception as exc:  # noqa: BLE001
            return {"ok": False, "error": f"切标签页失败：{exc}"}
        return {"ok": True, "message": f"切到标签页 {keep[:24]}"}

    def set_download_dir(self, directory: str | Path) -> dict[str, Any]:
        target = str(Path(directory).expanduser().resolve())
        Path(target).mkdir(parents=True, exist_ok=True)
        page = self._page()
        self.call("Browser.setDownloadBehavior", {
            "behavior": "allow", "downloadPath": target, "eventsEnabled": True,
        }, page=page)
        return {"ok": True, "path": target}

    def upload_file(self, selector: str, file_path: str | Path) -> dict[str, Any]:
        """只按 CSS 选择器找唯一 file input；不执行任意 JS。"""
        sel = str(selector or "input[type=file]").strip()[:180]
        path = str(Path(file_path).expanduser().resolve())
        if not Path(path).is_file():
            return {"ok": False, "error": "上传文件不存在"}
        if Path(path).stat().st_size > 200 * 1024 * 1024:
            return {"ok": False, "error": "单次上传最大 200MB"}
        page = self._page()
        self.call("DOM.enable", {}, page=page)
        obj = self.call("Runtime.evaluate", {
            "expression": f"document.querySelector({json.dumps(sel)})",
            "returnByValue": False, "awaitPromise": False,
        }, page=page)
        object_id = str((obj.get("result") or {}).get("objectId") or "")
        if not object_id:
            return {"ok": False, "error": "页面没有找到这个文件选择器"}
        node = self.call("DOM.requestNode", {"objectId": object_id}, page=page)
        node_id = int(node.get("nodeId") or 0)
        if not node_id:
            return {"ok": False, "error": "文件选择器没有对应 DOM 节点"}
        self.call("DOM.setFileInputFiles", {"files": [path], "nodeId": node_id}, page=page)
        return {"ok": True, "message": f"已选择文件 {Path(path).name}"}

    def observe(self, query: str = "") -> dict[str, Any]:
        """返回可点击/可输入候选；只读，不点。"""
        page = self._page()
        needle = str(query or "").strip()
        expr = f"""(() => {{
  const wanted = {json.dumps(needle, ensure_ascii=False)};
  const norm = (s) => (s || '').replace(/\\s+/g, ' ').trim();
  const nodes = Array.from(document.querySelectorAll(
    'button,a,input,textarea,select,[role="button"],[role="link"],[contenteditable="true"]'
  )).filter(el => !el.disabled && !el.hidden && el.type !== 'password');
  const label = (el) => norm(el.innerText || el.value || el.getAttribute('aria-label') ||
    el.getAttribute('placeholder') || el.name || el.id || '');
  const rows = nodes.map((el, i) => ({{
    index: i, tag: el.tagName.toLowerCase(), type: el.type || '',
    text: label(el).slice(0, 120),
    input: ['input','textarea','select'].includes(el.tagName.toLowerCase()) ||
           el.getAttribute('contenteditable') === 'true'
  }})).filter(x => !wanted || x.text.toLowerCase().includes(wanted.toLowerCase()));
  return {{ok: true, count: rows.length, candidates: rows.slice(0, 80)}};
}})()"""
        value = self.evaluate(expr, page=page)
        if not isinstance(value, dict) or not value.get("ok"):
            return {"ok": False, "error": "页面候选读取失败"}
        return {"ok": True, "count": int(value.get("count") or 0),
                "candidates": value.get("candidates") or []}

    def click_index(self, index: int) -> dict[str, Any]:
        """按 observe 返回的 index 点击；同一查询顺序重放，不接收任意 JS/坐标。"""
        try:
            idx = int(index)
        except (TypeError, ValueError):
            return {"ok": False, "error": "index 要是数字"}
        page = self._page()
        expr = f"""(() => {{
  const idx = {idx};
  const nodes = Array.from(document.querySelectorAll(
    'button,a,input,textarea,select,[role="button"],[role="link"],[contenteditable="true"]'
  )).filter(el => !el.disabled && !el.hidden && el.type !== 'password');
  const el = nodes[idx];
  if (!el) return {{ok:false,error:'NO_MATCH'}};
  const label = (el.innerText || el.value || el.getAttribute('aria-label') || '').replace(/\\s+/g,' ').trim();
  el.click();
  return {{ok:true,tag:el.tagName,text:label.slice(0,80)}};
}})()"""
        value = self.evaluate(expr, page=page)
        if not isinstance(value, dict) or not value.get("ok"):
            return {"ok": False, "error": "这个编号没有可点击元素"}
        return {"ok": True, "message": f"点了 {value.get('text') or idx}", "tag": value.get("tag")}

    def extract(self) -> dict[str, Any]:
        """结构化抽取：标题、表单、按钮、表格；不读密码值。"""
        page = self._page()
        expr = """(() => ({
  title: document.title || '',
  url: location.href || '',
  headings: Array.from(document.querySelectorAll('h1,h2,h3')).map(x => x.innerText.trim()).filter(Boolean).slice(0,20),
  inputs: Array.from(document.querySelectorAll('input,textarea,select')).filter(x => x.type !== 'password').map(x => ({
    tag: x.tagName.toLowerCase(), type: x.type || '', label: (x.getAttribute('aria-label') || x.placeholder || x.name || x.id || '').slice(0,80),
    value: (x.value || '').slice(0,120)
  })).slice(0,40),
  buttons: Array.from(document.querySelectorAll('button,a,input[type=button],input[type=submit],[role="button"]')).map(x => ({
    text: (x.innerText || x.value || x.getAttribute('aria-label') || '').replace(/\\s+/g,' ').trim().slice(0,80)
  })).filter(x => x.text).slice(0,40),
  tables: Array.from(document.querySelectorAll('table')).slice(0,5).map(t =>
    Array.from(t.querySelectorAll('tr')).slice(0,12).map(r =>
      Array.from(r.querySelectorAll('td,th')).map(c => c.innerText.trim().slice(0,80))
    )
  )
}))()"""
        value = self.evaluate(expr, page=page)
        if not isinstance(value, dict):
            return {"ok": False, "error": "页面没有返回结构化数据"}
        return {"ok": True, **value}

    def _connect(self, page: dict[str, Any]):
        if websocket is None:
            raise CDPError("没装 websocket-client；先 pip install -r requirements.txt")
        ws_url = str(page.get("ws") or "")
        if not ws_url.startswith(f"ws://{CDP_HOST}:{self.port}/"):
            raise CDPError("页面 websocket 不在本机 CDP 端口")
        try:
            return websocket.create_connection(
                ws_url, timeout=8, suppress_origin=True,
            )
        except Exception as exc:  # noqa: BLE001
            raise CDPError(f"连浏览器调试口失败：{exc}") from exc

    def call(self, method: str, params: dict[str, Any] | None = None,
             page: dict[str, Any] | None = None) -> dict[str, Any]:
        target = page or self._page()
        ws = self._connect(target)
        try:
            payload = {"id": 1, "method": str(method), "params": params or {}}
            ws.send(json.dumps(payload, ensure_ascii=False))
            for _ in range(30):
                raw = ws.recv()
                if not raw:
                    raise CDPError("浏览器调试口断开")
                msg = json.loads(raw)
                if msg.get("id") == 1:
                    if msg.get("error"):
                        raise CDPError(str(msg["error"].get("message") or msg["error"]))
                    return dict(msg.get("result") or {})
            raise CDPError("浏览器没有回包")
        finally:
            try:
                ws.close()
            except Exception as exc:  # noqa: BLE001
                log.debug("关闭调试连接失败：%s", exc)

    def evaluate(self, expression: str, page: dict[str, Any] | None = None) -> Any:
        result = self.call("Runtime.evaluate", {
            "expression": expression, "returnByValue": True, "awaitPromise": True,
        }, page=page)
        if result.get("exceptionDetails"):
            raise CDPError(str(result["exceptionDetails"].get("text") or "页面脚本报错"))
        value = (result.get("result") or {}).get("value")
        return value

    def page_info(self, title: str = "") -> dict[str, Any]:
        page = self._page(title)
        expr = ("({title: document.title || '', url: location.href || '', "
                "text: (document.body ? document.body.innerText : '') || ''})")
        value = self.evaluate(expr, page=page)
        if not isinstance(value, dict):
            raise CDPError("页面没有返回对象")
        text = str(value.get("text") or "")[:CDP_MAX_TEXT]
        return {"ok": True, "title": str(value.get("title") or page["title"]),
                "url": str(value.get("url") or page["url"]), "text": text,
                "count": 0, "cdp": True}

    def navigate(self, url: str, title: str = "") -> dict[str, Any]:
        safe = _safe_url(url)
        if not safe:
            return {"ok": False, "error": "只接 http/https 网址（不带账号密码）"}
        page = self._page(title)
        self.call("Page.navigate", {"url": safe}, page=page)
        return {"ok": True, "message": f"导航到 {safe[:100]}", "url": safe}

    def click_text(self, text: str, title: str = "") -> dict[str, Any]:
        wanted = str(text or "").strip()
        if not wanted:
            return {"ok": False, "error": "点页面上的什么字"}
        page = self._page(title)
        expr = f"""(() => {{
  const wanted = {json.dumps(wanted, ensure_ascii=False)};
  const norm = (s) => (s || '').replace(/\\s+/g, ' ').trim();
  const nodes = Array.from(document.querySelectorAll(
    'button,a,input[type=button],input[type=submit],[role="button"]'
  ));
  const label = (el) => norm(el.innerText || el.value || el.getAttribute('aria-label') || '');
  const exact = nodes.filter(el => label(el) === wanted);
  const loose = nodes.filter(el => label(el).includes(wanted));
  const picked = exact.length ? exact : (loose.length === 1 ? loose : []);
  if (!picked.length) return {{ok:false,error:'NO_MATCH',count:loose.length}};
  if (picked.length > 1) return {{ok:false,error:'AMBIGUOUS',count:picked.length}};
  const el = picked[0];
  el.click();
  return {{ok:true,tag:el.tagName,text:label(el).slice(0,80)}};
}})()"""
        value = self.evaluate(expr, page=page)
        if not isinstance(value, dict) or not value.get("ok"):
            why = "同名元素不止一个" if (value or {}).get("error") == "AMBIGUOUS" else "页面上没找到"
            return {"ok": False, "error": why}
        return {"ok": True, "message": f"点了 {value.get('text') or wanted}",
                "tag": value.get("tag")}

    def type_text(self, label: str, text: str, title: str = "") -> dict[str, Any]:
        want = str(label or "").strip()
        body = str(text or "")
        if not body:
            return {"ok": False, "error": "要填什么"}
        if len(body) > 2000:
            return {"ok": False, "error": "一次最多填 2000 字"}
        page = self._page(title)
        expr = f"""(() => {{
  const wanted = {json.dumps(want, ensure_ascii=False)};
  const body = {json.dumps(body, ensure_ascii=False)};
  const norm = (s) => (s || '').replace(/\\s+/g, ' ').trim();
  const inputs = Array.from(document.querySelectorAll('input,textarea'))
    .filter(el => !el.disabled && !el.readOnly && el.type !== 'password');
  const label = (el) => norm(
    el.getAttribute('aria-label') || el.placeholder || el.name || el.id ||
    (el.labels && el.labels[0] ? el.labels[0].innerText : '')
  );
  const hits = wanted ? inputs.filter(el => label(el).includes(wanted)) : inputs;
  if (!hits.length) return {{ok:false,error:'NO_MATCH',count:inputs.length}};
  if (hits.length > 1) return {{ok:false,error:'AMBIGUOUS',count:hits.length}};
  const el = hits[0];
  const proto = el instanceof HTMLTextAreaElement ? HTMLTextAreaElement.prototype : HTMLInputElement.prototype;
  const setter = Object.getOwnPropertyDescriptor(proto, 'value').set;
  setter.call(el, body);
  el.dispatchEvent(new Event('input', {{bubbles:true}}));
  el.dispatchEvent(new Event('change', {{bubbles:true}}));
  return {{ok:true,label:label(el).slice(0,80)}};
}})()"""
        value = self.evaluate(expr, page=page)
        if not isinstance(value, dict) or not value.get("ok"):
            why = "输入框不唯一" if (value or {}).get("error") == "AMBIGUOUS" else "没找到输入框"
            return {"ok": False, "error": why}
        return {"ok": True, "message": f"填了 {value.get('label') or want}"}

    def wait_text(self, text: str, seconds: float = 8.0) -> dict[str, Any]:
        wanted = str(text or "").strip()
        if not wanted:
            return {"ok": False, "error": "等什么文字"}
        try:
            wait = max(0.5, min(20.0, float(seconds)))
        except (TypeError, ValueError):
            wait = 8.0
        deadline = time.monotonic() + wait
        last: dict[str, Any] = {}
        while True:
            try:
                last = self.page_info()
            except Exception as exc:  # noqa: BLE001
                last = {"ok": False, "error": str(exc)}
            if last.get("ok") and wanted.casefold() in str(last.get("text") or "").casefold():
                return {"ok": True, "message": f"看到「{wanted}」",
                        "url": last.get("url") or "", "title": last.get("title") or ""}
            if time.monotonic() >= deadline:
                break
            time.sleep(0.35)
        return {"ok": False, "error": f"等了 {int(wait)} 秒没看到「{wanted}」"}


class CDPPage:
    """给 BrowserFlow 用的适配器：方法和 PcDesktop 的页面方法同名。"""

    def __init__(self, desktop: Any):
        self.desktop = desktop

    def open_url(self, url: str) -> dict[str, Any]:
        return self.desktop.cdp_open(url)

    def page_click(self, text: str, title: str = "") -> dict[str, Any]:
        return self.desktop.cdp_click(text, title)

    def page_type(self, label: str, text: str, title: str = "") -> dict[str, Any]:
        return self.desktop.cdp_type(label, text, title)

    def page_info(self, title: str = "") -> dict[str, Any]:
        return self.desktop.cdp_info(title)


def start_browser(profile_dir: str | Path, port: int = CDP_PORT) -> dict[str, Any]:
    """用独立 profile 启一个带调试端口的 Edge/Chrome；不碰用户现有浏览器。"""
    client = CDPClient(port)
    status = client.status()
    if status.get("ok"):
        return status
    exe = find_browser()
    if not exe:
        return {"ok": False, "error": "本机没找到 Edge/Chrome"}
    profile = Path(profile_dir).expanduser().resolve()
    try:
        profile.mkdir(parents=True, exist_ok=True)
        proc = subprocess.Popen(
            [exe, f"--remote-debugging-port={int(port)}",
             "--remote-debugging-address=127.0.0.1",
             f"--user-data-dir={profile}", "--no-first-run",
             "--no-default-browser-check", "about:blank"],
            creationflags=getattr(subprocess, "CREATE_NEW_PROCESS_GROUP", 0),
        )
    except Exception as exc:  # noqa: BLE001
        return {"ok": False, "error": f"启动浏览器失败：{exc}"}
    deadline = time.monotonic() + 8
    while time.monotonic() < deadline:
        time.sleep(0.4)
        status = client.status()
        if status.get("ok"):
            status["pid"] = proc.pid
            return status
    return {"ok": False, "error": "浏览器起来了，但调试端口没通", "pid": proc.pid}
