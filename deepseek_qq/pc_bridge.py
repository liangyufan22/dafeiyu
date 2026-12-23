# -*- coding: utf-8 -*-
"""P1 执行桥（2026-11-19）。

把 `MacroStep.cap` 翻译成现有的 `PcFileOps` / `PcDesktop` 调用。
这里不自己实现权限：所有动作都必须经过原层的 `PcPolicy` 和 `PcJournal`；
桥只负责“能力名 → 方法”，找不到就 fail closed，不猜。
"""

from __future__ import annotations

import logging
from typing import Any

log = logging.getLogger(__name__)

# 只登记真实存在的能力；复合动作单独放在下面。
_DIRECT = {
    "file.list", "file.search", "file.read", "file.hash", "file.organize_plan",
    "file.copy", "file.move", "file.rename", "file.mkdir", "file.write", "file.append", "file.overwrite", "file.archive", "file.trash", "file.undo",
    "app.launch", "app.focus", "app.close", "browser.open",
    "ui.screenshot", "ui.click", "ui.move", "ui.drag", "ui.type", "ui.hotkey",
    "ui.scroll", "ui.window", "ui.clipboard", "ui.snapshot", "ui.act", "ui.page",
    "ui.page_click", "ui.page_type", "ui.see", "ui.click_ref",
    "browser.flow", "browser.cdp", "office.excel", "office.word",
    "sys.service", "sys.registry", "sys.power", "sys.shell",
}
_COMPOSITE = {"file.organize_execute"}


def _args(raw: Any) -> dict[str, Any]:
    return dict(raw) if isinstance(raw, dict) else {}


class PcBridge:
    """一个 Brain 一实例；执行器可以复用同一组 ops/desktop。"""

    def __init__(self, fileops: Any = None, desktop: Any = None, office: Any = None):
        self.fileops = fileops
        self.desktop = desktop
        self.office = office

    def available(self, cap: str) -> bool:
        cap = str(cap or "").strip()
        if cap.startswith("file.") or cap in _COMPOSITE:
            if not self.fileops:
                return False
        if cap in _DIRECT:
            if cap.startswith(("app.", "ui.", "sys.", "browser.")) and not self.desktop:
                return False
            return True
        if cap in _COMPOSITE:
            return True
        return False

    def call(self, cap: str, args: dict[str, Any] | None = None) -> dict[str, Any]:
        """执行一条原子能力；失败返回 ok=False，不抛给执行器。"""
        cap = str(cap or "").strip()
        args = _args(args)
        if not cap:
            return {"ok": False, "error": "宏步骤没有 cap"}
        try:
            if cap == "file.list":
                return self._need_fileops().list_dir(args.get("path") or "", int(args.get("limit") or 200))
            if cap == "file.search":
                return self._need_fileops().search(
                    str(args.get("keyword") or ""),
                    roots=args.get("roots") if isinstance(args.get("roots"), list) else None,
                    limit=int(args.get("limit") or 50),
                )
            if cap == "file.read":
                return self._need_fileops().read_text(args.get("path") or "")
            if cap == "file.hash":
                return self._need_fileops().hash_file(args.get("path") or "")
            if cap == "file.organize_plan":
                return self._need_fileops().plan_organize(
                    str(args.get("root_name") or "desktop"),
                    str(args.get("dest_name") or "大肥鱼归档"),
                )
            if cap == "file.organize_execute":
                ops = self._need_fileops()
                plan = args.get("plan")
                if not isinstance(plan, dict) or not plan.get("ok"):
                    plan = ops.plan_organize(
                        str(args.get("root_name") or "desktop"),
                        str(args.get("dest_name") or "大肥鱼归档"),
                    )
                if not plan.get("ok"):
                    return plan
                return ops.execute_plan(plan)
            if cap == "file.copy":
                return self._need_fileops().copy(args.get("src") or "", args.get("dst") or "")
            if cap == "file.move":
                return self._need_fileops().move(args.get("src") or "", args.get("dst") or "")
            if cap == "file.rename":
                return self._need_fileops().rename(
                    args.get("path") or "", args.get("new_name") or ""
                )
            if cap == "file.mkdir":
                return self._need_fileops().mkdir(args.get("path") or "")
            if cap == "file.write":
                return self._need_fileops().write_text(
                    args.get("path") or "", str(args.get("text") or "")
                )
            if cap == "file.append":
                return self._need_fileops().append_text(
                    args.get("path") or "", str(args.get("text") or "")
                )
            if cap == "file.overwrite":
                return self._need_fileops().overwrite_text(
                    args.get("path") or "", str(args.get("text") or "")
                )
            if cap == "file.archive":
                return self._need_fileops().archive(args.get("src") or "", args.get("dst") or "")
            if cap == "file.trash":
                return self._need_fileops().trash(args.get("path") or "")
            if cap == "file.undo":
                return self._need_fileops().undo(str(args.get("task_id") or ""))
            if cap == "app.launch":
                return self._need_desktop().open_app(str(args.get("name") or ""))
            if cap == "browser.open":
                return self._need_desktop().open_url(str(args.get("url") or ""))
            if cap == "app.focus":
                return self._need_desktop().focus(str(args.get("title") or ""))
            if cap == "app.close":
                return self._need_desktop().close_app(str(args.get("name") or ""),
                                                     confirmed=bool(args.get("confirmed")))
            if cap == "ui.screenshot":
                return self._need_desktop().screenshot()
            if cap == "ui.click":
                return self._need_desktop().click(
                    int(args.get("x") or 0), int(args.get("y") or 0),
                    button=str(args.get("button") or "left"),
                    clicks=int(args.get("clicks") or 1),
                )
            if cap == "ui.move":
                return self._need_desktop().move(
                    int(args.get("x") or 0), int(args.get("y") or 0),
                    duration=float(args.get("duration") or 0.15),
                )
            if cap == "ui.drag":
                return self._need_desktop().drag(
                    int(args.get("x1") or 0), int(args.get("y1") or 0),
                    int(args.get("x2") or 0), int(args.get("y2") or 0),
                    duration=float(args.get("duration") or 0.35),
                    button=str(args.get("button") or "left"),
                )
            if cap == "ui.type":
                return self._need_desktop().type_text(str(args.get("text") or ""))
            if cap == "ui.hotkey":
                keys = args.get("keys") or []
                return self._need_desktop().hotkey([str(x) for x in keys])
            if cap == "ui.scroll":
                return self._need_desktop().scroll(int(args.get("amount") or 3))
            if cap == "ui.window":
                return self._need_desktop().window(
                    str(args.get("action") or "left"), str(args.get("title") or "")
                )
            if cap == "ui.clipboard":
                return self._need_desktop().clipboard(
                    str(args.get("action") or "read"), str(args.get("text") or "")
                )
            if cap == "ui.snapshot":
                return self._need_desktop().snapshot(
                    str(args.get("title") or ""),
                    int(args.get("max_depth") or 6),
                    int(args.get("max_nodes") or 150),
                )
            if cap == "ui.see":
                return self._need_desktop().see(
                    str(args.get("title") or ""), ocr=bool(args.get("ocr")),
                    max_nodes=int(args.get("max_nodes") or 120),
                )
            if cap == "ui.click_ref":
                return self._need_desktop().click_ref(
                    str(args.get("ref") or ""), str(args.get("action") or "click"),
                    str(args.get("text") or ""), str(args.get("title") or ""),
                    str(args.get("snapshot_id") or ""),
                )
            if cap == "ui.page":
                return self._need_desktop().page_info(str(args.get("title") or ""))
            if cap == "ui.page_click":
                return self._need_desktop().page_click(
                    str(args.get("text") or ""), str(args.get("title") or ""),
                    exact=bool(args.get("exact")),
                )
            if cap == "ui.page_type":
                return self._need_desktop().page_type(
                    str(args.get("label") or ""), str(args.get("text") or ""),
                    str(args.get("title") or ""),
                )
            if cap == "browser.cdp":
                desktop = self._need_desktop()
                action = str(args.get("action") or "").strip().lower()
                if action in ("status", "状态"):
                    return desktop.cdp_status()
                if action in ("start", "启动"):
                    return desktop.cdp_start()
                if action in ("info", "页面", "read", "读取"):
                    if action in ("read", "读取"):
                        return desktop.cdp_read(str(args.get("title") or ""))
                    return desktop.cdp_info(str(args.get("title") or ""))
                if action in ("open", "打开"):
                    return desktop.cdp_open(str(args.get("url") or ""))
                if action in ("click", "点击"):
                    return desktop.cdp_click(str(args.get("text") or ""),
                                              str(args.get("title") or ""))
                if action in ("type", "输入"):
                    return desktop.cdp_type(str(args.get("label") or ""),
                                            str(args.get("text") or ""),
                                            str(args.get("title") or ""))
                if action in ("tabs", "标签页", "列表"):
                    return desktop.cdp_tabs()
                if action in ("new_tab", "新标签页", "开标签"):
                    return desktop.cdp_new_tab(str(args.get("url") or "about:blank"))
                if action in ("close_tab", "关标签页"):
                    return desktop.cdp_close_tab(str(args.get("tab_id") or ""))
                if action in ("activate_tab", "切标签页"):
                    return desktop.cdp_activate_tab(str(args.get("tab_id") or ""))
                if action in ("download", "下载目录"):
                    return desktop.cdp_download(str(args.get("path") or ""))
                if action in ("upload", "上传"):
                    return desktop.cdp_upload(str(args.get("selector") or "input[type=file]"),
                                               str(args.get("path") or ""))
                if action in ("observe", "候选", "看"):
                    return desktop.cdp_observe(str(args.get("query") or ""))
                if action in ("click_index", "按编号点击"):
                    return desktop.cdp_click_index(int(args.get("index") or 0))
                if action in ("extract", "结构化", "抽取"):
                    return desktop.cdp_extract()
                return {"ok": False, "error": f"browser.cdp 不认识动作：{action}"}
            if cap == "browser.flow":
                from .browser_flow import BrowserFlow
                via = str(args.get("via") or "").strip().lower()
                if via == "cdp":
                    from .browser_cdp import CDPPage
                    return BrowserFlow(CDPPage(self._need_desktop())).run(args.get("actions"))
                return BrowserFlow(self._need_desktop()).run(args.get("actions"))
            if cap == "ui.act":
                return self._need_desktop().element(
                    str(args.get("ref") or ""), str(args.get("action") or "click"),
                    str(args.get("text") or ""), str(args.get("snapshot_id") or ""),
                )
            if cap == "sys.service":
                return self._need_desktop().service(
                    str(args.get("action") or "status"), str(args.get("name") or ""),
                    confirmed=bool(args.get("confirmed")),
                )
            if cap == "sys.registry":
                return self._need_desktop().registry(
                    str(args.get("action") or "read"), str(args.get("key") or ""),
                    str(args.get("value") or ""), str(args.get("data") or ""),
                    confirmed=bool(args.get("confirmed")),
                )
            if cap == "sys.power":
                return self._need_desktop().power(
                    str(args.get("action") or ""), confirmed=bool(args.get("confirmed"))
                )
            if cap == "sys.shell":
                return self._need_desktop().shell(
                    str(args.get("command") or ""), confirmed=bool(args.get("confirmed"))
                )
            if cap in ("office.excel", "office.word"):
                office = self.office
                if office is None:
                    data_dir = getattr(self.desktop, "data_dir", None)
                    if data_dir is None:
                        return {"ok": False, "error": "Office 适配器没接上"}
                    from .office_com import OfficeCom
                    policy = getattr(self.desktop, "policy", None)
                    journal = getattr(self.desktop, "journal", None)
                    office = OfficeCom(policy, journal, data_dir)
                    self.office = office
                return office.call(cap, args)
        except Exception as exc:  # noqa: BLE001
            log.warning("执行桥调用失败 %s：%s", cap, exc)
            return {"ok": False, "error": f"{type(exc).__name__}: {exc}", "cap": cap}
        return {"ok": False, "error": f"执行桥不认识这个能力：{cap}", "cap": cap}

    def _need_fileops(self) -> Any:
        if self.fileops is None:
            raise RuntimeError("文件管家没接上")
        return self.fileops

    def _need_desktop(self) -> Any:
        if self.desktop is None:
            raise RuntimeError("桌面控制没接上")
        return self.desktop
