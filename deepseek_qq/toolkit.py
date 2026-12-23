# -*- coding: utf-8 -*-
"""真实工具链（2026-11-19，P12）。

这一层不是提示词卡，也不是再造一套权限：
- 所有电脑动作仍走原来的 `PcBridge` → `PcPolicy` / `PcJournal`；
- 文件、桌面、浏览器、Office、系统动作都只是“能力名 → 参数”的统一入口；
- 联网、记忆、B站、画画、时间这些非电脑能力，单独注册在本层；
- 每次调用写 `data/tools.jsonl`，不记密码类参数，不把网页内容当命令。

对上暴露三件事：
    list / catalog_text()     让模型和主人看到有什么工具
    available(name)           当前环境有没有接上
    call(name, args)          执行一次，返回结构化结果（不抛给调用方）

`SkillKit` 卡里的 `tools` 只是元数据；真正的执行入口在这里，卡不能冒充工具。
"""

from __future__ import annotations

import json
import logging
import time
from dataclasses import dataclass, field
from datetime import datetime
from pathlib import Path
from typing import Any, Callable, Iterable

log = logging.getLogger(__name__)

_SECRET_HINTS = ("password", "passwd", "token", "cookie", "secret", "api_key", "apikey", "私钥")

# 这些能力必须由主人在 QQ 里再确认一次；工具循环不能自己把 confirmed 写成 true。
_FORCE_CONFIRM = {"sys.shell", "sys.service", "sys.registry", "sys.power", "app.close"}


@dataclass
class ToolSpec:
    name: str
    title: str
    desc: str
    params: dict[str, dict[str, Any]] = field(default_factory=dict)
    handler: Callable[[dict[str, Any]], Any] | None = None
    source: str = "local"          # pc / web / memory / media / system / local
    owner_only: bool = True
    max_result_chars: int = 2400


def _p(desc: str, typ: str = "string", required: bool = False,
       enum: Iterable[str] | None = None) -> dict[str, Any]:
    out: dict[str, Any] = {"type": typ, "required": bool(required), "desc": desc}
    if enum:
        out["enum"] = list(enum)
    return out


# 电脑能力：参数只写模型真正需要填的；其余交给原 PcBridge 做默认值。
_PC_SPECS: dict[str, dict[str, Any]] = {
    "file.list": {
        "title": "列目录", "desc": "列出白名单目录里的文件；只读。",
        "params": {"path": _p("目录路径；空=桌面", required=True),
                   "limit": _p("最多几条", "int")},
    },
    "file.search": {
        "title": "搜文件", "desc": "在桌面/下载/文档/图片/视频里按关键词搜文件名；只读。",
        "params": {"keyword": _p("文件名关键词", required=True),
                   "roots": _p("限定根目录名，数组", "array"),
                   "limit": _p("最多几条", "int")},
    },
    "file.read": {
        "title": "读文件", "desc": "读白名单文本文件，限 2MB/12000 字。",
        "params": {"path": _p("文件路径", required=True)},
    },
    "file.hash": {
        "title": "文件指纹", "desc": "算文件 sha256；只读。",
        "params": {"path": _p("文件路径", required=True)},
    },
    "file.organize_plan": {
        "title": "整理计划", "desc": "为桌面/下载/文档生成整理计划，不改文件。",
        "params": {"root_name": _p("desktop/downloads/documents", required=True),
                   "dest_name": _p("归档目录名")},
    },
    "file.organize_execute": {
        "title": "执行整理", "desc": "执行整理计划；会逐个文件走权限与审计，可撤销。",
        "params": {"root_name": _p("desktop/downloads/documents", required=True),
                   "dest_name": _p("归档目录名")},
    },
    "file.copy": {
        "title": "复制", "desc": "复制文件或整棵目录；拒绝 symlink 源。",
        "params": {"src": _p("源路径", required=True), "dst": _p("目标路径", required=True)},
    },
    "file.move": {
        "title": "移动", "desc": "移动文件或整棵目录；只允许同盘。",
        "params": {"src": _p("源路径", required=True), "dst": _p("目标路径", required=True)},
    },
    "file.rename": {
        "title": "重命名", "desc": "只改名字，不换目录；目标已存在时不覆盖。",
        "params": {"path": _p("原路径", required=True),
                   "new_name": _p("新文件名（不含目录）", required=True)},
    },
    "file.mkdir": {
        "title": "新建文件夹", "desc": "只建一层，父目录必须存在。",
        "params": {"path": _p("目录路径", required=True)},
    },
    "file.write": {
        "title": "新建文本", "desc": "新建 UTF-8 文本文件，限 2MB；只新建，不覆盖已有文件。",
        "params": {"path": _p("文件路径", required=True),
                   "text": _p("要写入的文本", required=True)},
    },
    "file.append": {
        "title": "追加文本", "desc": "向已有 UTF-8 文本追加内容，限 2MB；追加前快照，可撤销。",
        "params": {"path": _p("文件路径", required=True),
                   "text": _p("要追加的文本", required=True)},
    },
    "file.overwrite": {
        "title": "覆盖文本", "desc": "覆盖已有 UTF-8 文本，限 2MB；覆盖前快照，可撤销。",
        "params": {"path": _p("文件路径", required=True),
                   "text": _p("覆盖后的完整文本", required=True)},
    },
    "file.archive": {
        "title": "压缩", "desc": "把文件或目录压成 zip，可撤销。",
        "params": {"src": _p("源路径", required=True), "dst": _p("目标 zip 路径", required=True)},
    },
    "file.trash": {
        "title": "隔离", "desc": "把单个文件移到隔离区，7 天内可恢复。",
        "params": {"path": _p("文件路径", required=True)},
    },
    "file.undo": {
        "title": "撤销文件任务", "desc": "按 manifest 反向恢复最近文件任务。",
        "params": {"task_id": _p("任务 id；空=最近一次")},
    },
    "app.launch": {
        "title": "打开应用", "desc": "按可执行名或常见应用别名打开。",
        "params": {"name": _p("应用名/可执行名", required=True)},
    },
    "app.focus": {
        "title": "切换窗口", "desc": "按窗口标题切到前台。",
        "params": {"title": _p("窗口标题关键词", required=True)},
    },
    "app.close": {
        "title": "关闭应用", "desc": "关闭应用；L2 需要确认。",
        "params": {"name": _p("应用名", required=True),
                   "confirmed": _p("是否已由主人确认", "bool")},
    },
    "browser.open": {
        "title": "打开网址", "desc": "用默认浏览器打开 http(s) 网址。",
        "params": {"url": _p("http(s) URL", required=True)},
    },
    "ui.screenshot": {
        "title": "截图", "desc": "截当前屏幕，返回本地图片路径。",
        "params": {},
    },
    "ui.see": {
        "title": "看界面", "desc": "读前台窗口的 UIA 场景图，可选 OCR；先看再做。",
        "params": {"title": _p("窗口标题，空=前台"), "ocr": _p("是否 OCR", "bool"),
                   "max_nodes": _p("最多节点", "int")},
    },
    "ui.click_ref": {
        "title": "按引用点", "desc": "按场景图里的编号/ref 点击或输入；不猜坐标。",
        "params": {"ref": _p("元素 ref/编号", required=True),
                   "action": _p("click/set_text/type", required=True),
                   "text": _p("输入文本"), "title": _p("窗口标题"),
                   "snapshot_id": _p("场景快照 id")},
    },
    "ui.snapshot": {
        "title": "界面树", "desc": "导出窗口控件树，给后续按 ref 操作用。",
        "params": {"title": _p("窗口标题"), "max_depth": _p("深度", "int"),
                   "max_nodes": _p("最多节点", "int")},
    },
    "ui.act": {
        "title": "按引用执行", "desc": "按 ref 执行 click/set_text/scroll 等。",
        "params": {"ref": _p("元素 ref", required=True),
                   "action": _p("click/set_text/scroll", required=True),
                   "text": _p("输入文本"), "snapshot_id": _p("场景快照 id")},
    },
    "ui.click": {
        "title": "鼠标点击", "desc": "按坐标点击；坐标来自看过的截图，不盲猜。",
        "params": {"x": _p("x 坐标", "int", True), "y": _p("y 坐标", "int", True),
                   "button": _p("left/right/middle"), "clicks": _p("点击次数", "int")},
    },
    "ui.move": {
        "title": "鼠标移动", "desc": "移动鼠标到坐标。",
        "params": {"x": _p("x 坐标", "int", True), "y": _p("y 坐标", "int", True),
                   "duration": _p("秒", "number")},
    },
    "ui.drag": {
        "title": "鼠标拖动", "desc": "从一点拖到另一点。",
        "params": {"x1": _p("起点 x", "int", True), "y1": _p("起点 y", "int", True),
                   "x2": _p("终点 x", "int", True), "y2": _p("终点 y", "int", True),
                   "duration": _p("秒", "number"), "button": _p("left/right")},
    },
    "ui.type": {"title": "键盘输入", "desc": "向当前焦点输入文本。",
                "params": {"text": _p("文本", required=True)}},
    "ui.hotkey": {"title": "快捷键", "desc": "按组合键，例如 ctrl+s。",
                  "params": {"keys": _p("按键数组", "array", True)}},
    "ui.scroll": {"title": "滚动", "desc": "滚轮向上/向下。",
                  "params": {"amount": _p("正数向下、负数向上", "int")}},
    "ui.window": {"title": "窗口布局", "desc": "最大化/最小化/左半屏/右半屏。",
                  "params": {"action": _p("left/right/max/min/restore", required=True),
                             "title": _p("窗口标题")}},
    "ui.clipboard": {"title": "剪贴板", "desc": "读/写剪贴板；不碰密码框。",
                     "params": {"action": _p("read/write", required=True), "text": _p("写入内容")}},
    "ui.page": {"title": "读页面", "desc": "把当前浏览器页面的标题、正文、链接读出来。",
                "params": {"title": _p("窗口标题")}},
    "ui.page_click": {"title": "点页面文字", "desc": "按页面可见文字点击。",
                      "params": {"text": _p("要点的文字", required=True),
                                 "title": _p("窗口标题"), "exact": _p("精确匹配", "bool")}},
    "ui.page_type": {"title": "填页面表单", "desc": "按 label 填当前页面表单。",
                     "params": {"label": _p("字段 label", required=True),
                                "text": _p("填入文本", required=True), "title": _p("窗口标题")}},
    "browser.flow": {"title": "页面流程", "desc": "按显式动作序列跑浏览器流程。",
                     "params": {"actions": _p("动作数组", "array", True), "via": _p("uia/cdp")}},
    "browser.cdp": {
        "title": "CDP 浏览器", "desc": "标签页/打开/点击/输入/下载/上传/观察/抽取。",
        "params": {
            "action": _p("status/start/open/read/click/type/tabs/new_tab/close_tab/"
                         "activate_tab/download/upload/observe/click_index/extract",
                         required=True),
            "url": _p("网址"), "text": _p("点击文字/输入内容"),
            "label": _p("表单 label"), "title": _p("标签页标题"),
            "tab_id": _p("标签页 id"), "selector": _p("上传控件选择器"),
            "path": _p("下载目录/上传文件路径"), "query": _p("候选搜索词"),
            "index": _p("候选编号", "int"),
        },
    },
    "office.excel": {
        "title": "Excel", "desc": "读写/保存/关闭 Excel 单元格；需要 pywin32。",
        "params": {"path": _p("xlsx 路径", required=True),
                   "action": _p("read/write/save/close", required=True),
                   "sheet": _p("工作表"), "cell": _p("单元格，如 A1"), "value": _p("写入值")},
    },
    "office.word": {
        "title": "Word", "desc": "读取/替换/保存/关闭 Word；需要 pywin32。",
        "params": {"path": _p("docx 路径", required=True),
                   "action": _p("read/replace/save/close", required=True),
                   "old": _p("替换前"), "new": _p("替换后")},
    },
    "sys.service": {
        "title": "系统服务", "desc": "查询/启停服务；L3 需确认。",
        "params": {"action": _p("status/start/stop/restart", required=True),
                   "name": _p("服务名", required=True), "confirmed": _p("已确认", "bool")},
    },
    "sys.registry": {
        "title": "注册表", "desc": "读/写注册表；L3 需确认。",
        "params": {"action": _p("read/write/delete", required=True),
                   "key": _p("注册表键", required=True), "value": _p("值名"),
                   "data": _p("写入数据"), "confirmed": _p("已确认", "bool")},
    },
    "sys.power": {
        "title": "电源", "desc": "锁屏/睡眠/重启/关机；L3 需确认。",
        "params": {"action": _p("lock/sleep/reboot/shutdown", required=True),
                   "confirmed": _p("已确认", "bool")},
    },
    "sys.shell": {
        "title": "命令执行", "desc": "L4 命令；默认排队等主人确认，有灾难黑名单和超时。",
        "params": {"command": _p("命令行", required=True), "confirmed": _p("已确认", "bool")},
    },
}


def _redact(value: Any) -> Any:
    if isinstance(value, dict):
        out = {}
        for key, item in value.items():
            if any(h in str(key).lower() for h in _SECRET_HINTS):
                out[key] = "***"
            else:
                out[key] = _redact(item)
        return out
    if isinstance(value, list):
        return [_redact(x) for x in value[:20]]
    if isinstance(value, str) and len(value) > 160:
        return value[:160] + "…"
    return value


def _type_ok(value: Any, typ: str) -> bool:
    if typ == "string":
        return isinstance(value, str)
    if typ == "int":
        return isinstance(value, int) and not isinstance(value, bool)
    if typ == "number":
        return isinstance(value, (int, float)) and not isinstance(value, bool)
    if typ == "bool":
        return isinstance(value, bool)
    if typ == "array":
        return isinstance(value, list)
    if typ == "object":
        return isinstance(value, dict)
    return True


class ToolKit:
    """统一工具注册表 + 执行器。一个 Brain 一个实例即可。"""

    def __init__(
        self,
        *,
        pc_bridge: Any = None,
        web_module: Any = None,
        memory_hub: Any = None,
        draw_module: Any = None,
        llm: Any = None,
        bili_learn: Any = None,
        data_dir: str | Path | None = None,
    ):
        self.pc_bridge = pc_bridge
        self.web = web_module
        self.memory_hub = memory_hub
        self.draw = draw_module
        self.llm = llm
        self.bili_learn = bili_learn
        self.data_dir = Path(data_dir) if data_dir else Path("data")
        self.audit_path = self.data_dir / "tools.jsonl"
        self.meme_db = self.data_dir / "memewiki" / "memes.db"
        self._specs: dict[str, ToolSpec] = {}
        self._register_pc()
        self._register_extra()

    @classmethod
    def for_brain(cls, brain: Any) -> "ToolKit":
        """按 Brain 的实际组件装配；缺什么就关什么，不伪造能力。"""
        from .pc_bridge import PcBridge

        cfg = getattr(brain, "cfg", None)
        data_dir = getattr(cfg, "data_dir", None) if cfg is not None else None
        if not data_dir and cfg is not None:
            try:
                data_dir = cfg.get("bot.data_dir", "data")
            except Exception:  # noqa: BLE001
                data_dir = None
        if not data_dir:
            data_dir = Path("data")
        try:
            from . import draw as draw_module
        except Exception:  # noqa: BLE001
            draw_module = None
        return cls(
            pc_bridge=PcBridge(getattr(brain, "pc_fileops", None),
                               getattr(brain, "pc_desktop", None)),
            web_module=__import__("deepseek_qq.web", fromlist=["x"]),
            memory_hub=getattr(brain, "memory_hub", None),
            draw_module=draw_module,
            llm=getattr(brain, "llm", None),
            bili_learn=getattr(brain, "bili_learn", None),
            data_dir=data_dir,
        )

    # ------------------------------------------------------------------ 注册
    def _register_pc(self) -> None:
        for name, meta in _PC_SPECS.items():
            def handler(args: dict[str, Any], cap=name) -> Any:
                if self.pc_bridge is None:
                    return {"ok": False, "error": "电脑执行桥没接上"}
                return self.pc_bridge.call(cap, args)
            self._specs[name] = ToolSpec(
                name=name, title=str(meta["title"]), desc=str(meta["desc"]),
                params=dict(meta["params"]), handler=handler, source="pc",
            )

    def _register_extra(self) -> None:
        if self.web is not None:
            self._add("web.search", "联网搜索", "搜索网页，返回标题、链接和摘要。",
                      {"query": _p("搜索词", required=True), "count": _p("条数", "int")},
                      lambda a: {"ok": True, "results": self.web.search(
                          str(a.get("query") or ""), int(a.get("count") or 5))},
                      source="web")
            self._add("web.fetch", "读网页", "抓取一个公开网页的标题和正文。",
                      {"url": _p("http(s) URL", required=True),
                       "max_chars": _p("正文上限", "int")},
                      lambda a: {"ok": True, **self.web.fetch(
                          str(a.get("url") or ""), int(a.get("max_chars") or 4000))},
                      source="web")
            self._add("web.image_search", "搜图", "搜图片，只返回公开 http(s) 图片地址。",
                      {"query": _p("图片关键词", required=True), "count": _p("张数", "int")},
                      lambda a: {"ok": True, "urls": self.web.image_search(
                          str(a.get("query") or ""), int(a.get("count") or 8))},
                      source="web")
        if self.memory_hub is not None:
            self._add("memory.recall", "回忆", "按语义检索主人自己的长期记忆。",
                      {"query": _p("要回忆什么", required=True), "limit": _p("条数", "int")},
                      self._memory_recall, source="memory")
        if self.draw is not None and self.llm is not None:
            self._add("draw.picture", "画画", "按一句描述画一张本地小画，返回路径。",
                      {"subject": _p("画什么", required=True), "mood": _p("情绪/风格")},
                      self._draw_picture, source="media")
        if self.bili_learn is not None:
            self._add("bili.search", "B站搜索", "按关键词搜 B 站视频。",
                      {"keyword": _p("关键词", required=True), "limit": _p("条数", "int")},
                      lambda a: {"ok": True, "results": self.bili_learn.search(
                          str(a.get("keyword") or ""), int(a.get("limit") or 6))},
                      source="media")
            self._add("bili.subtitle", "B站字幕", "按 BV 号取字幕文本。",
                      {"bvid": _p("BV 号", required=True), "limit": _p("字数", "int")},
                      lambda a: {"ok": True, "text": self.bili_learn.subtitle(
                          str(a.get("bvid") or ""), int(a.get("limit") or 6000))},
                      source="media")
        if self.llm is not None:
            self._add("study.answer", "答题草稿",
                      "读当前页面题目并让模型出答案草稿；只草稿，不自动提交。",
                      {"title": _p("浏览器窗口标题，空=当前页"),
                       "via": _p("读页方式", enum=["auto", "cdp"]),
                       "text": _p("已有题目文本；给了就不再读页面"),
                       "extra": _p("额外要求/说明")},
                      self._study_answer, source="study")
        self._add("time.now", "当前时间", "返回本机当前日期时间。", {},
                  lambda a: {"ok": True, "text": datetime.now().isoformat(timespec="seconds")},
                  source="system")
        try:
            from . import memewiki

            if memewiki.available(self.meme_db):
                self._add(
                    "meme.lookup",
                    "梗百科",
                    "在本地 6792 条梗库里查一个梗的出处和用法。",
                    {"query": _p("梗名/一句话", required=True), "top": _p("条数", "int")},
                    self._meme_lookup,
                    source="local",
                )
        except Exception as exc:  # noqa: BLE001
            log.debug("梗百科工具没注册（可选功能，不影响主流程）：%s", exc)

    def _add(self, name: str, title: str, desc: str, params: dict[str, Any],
             handler: Callable[[dict[str, Any]], Any], *, source: str) -> None:
        self._specs[name] = ToolSpec(name=name, title=title, desc=desc,
                                     params=params, handler=handler, source=source)

    def _memory_recall(self, args: dict[str, Any]) -> dict[str, Any]:
        hub = self.memory_hub
        scope = hub.owner_scope()
        rows = hub.view(scope).search(str(args.get("query") or ""),
                                      limit=int(args.get("limit") or 8))
        return {"ok": True, "results": rows}

    def _meme_lookup(self, args: dict[str, Any]) -> dict[str, Any]:
        from . import memewiki

        found = memewiki.lookup(
            str(args.get("query") or ""),
            top=int(args.get("top") or 1),
            path=self.meme_db,
        )
        if not found:
            return {"ok": True, "found": False, "text": "梗库里没查到。"}
        return {
            "ok": True,
            "found": True,
            "title": found["titles"][0],
            "text": found["block"],
            "score": found["score"],
        }

    def _draw_picture(self, args: dict[str, Any]) -> dict[str, Any]:
        subject = str(args.get("subject") or "").strip()
        mood = str(args.get("mood") or "").strip()
        out_dir = self.data_dir / "drawings"
        return self.draw.draw_picture(self.llm, subject, out_dir, mood=mood)

    def _study_answer(self, args: dict[str, Any]) -> dict[str, Any]:
        from .page_digest import digest_page
        from .study_assistant import answer_current_page, answer_digest, render_study

        extra = str(args.get("extra") or "").strip()
        text = str(args.get("text") or "").strip()
        if text:
            digest = digest_page({
                "ok": True, "title": str(args.get("title") or "粘贴的题目"),
                "url": "", "text": text,
            })
            result = answer_digest(digest, self.llm, extra=extra)
        else:
            result = answer_current_page(
                self.pc_bridge, self.llm,
                title=str(args.get("title") or ""),
                via=str(args.get("via") or "auto"),
                extra=extra,
                data_dir=self.data_dir,
            )
        if not result.get("ok"):
            return result
        result["message"] = render_study(result)
        if not result.get("draft_path"):
            try:
                out_dir = self.data_dir / "study_answers"
                out_dir.mkdir(parents=True, exist_ok=True)
                path = out_dir / f"answer-{datetime.now().strftime('%Y%m%d-%H%M%S')}.md"
                path.write_text(result["message"], encoding="utf-8")
                result["draft_path"] = str(path)
            except OSError as exc:
                log.debug("答题草稿落盘失败：%s", exc)
        return result

    # ------------------------------------------------------------------ 查询
    def names(self) -> list[str]:
        return sorted(self._specs)

    def get(self, name: str) -> ToolSpec | None:
        return self._specs.get(str(name or "").strip())

    def available(self, name: str) -> bool:
        spec = self.get(name)
        if not spec:
            return False
        if spec.source == "pc":
            if spec.name.startswith("office."):
                return self._office_available()
            return bool(self.pc_bridge and self.pc_bridge.available(spec.name))
        if spec.source == "web":
            return self.web is not None
        if spec.source == "memory":
            return self.memory_hub is not None
        if spec.source == "study":
            return self.llm is not None
        if spec.source == "media":
            if spec.name.startswith("bili."):
                return bool(self.bili_learn and getattr(self.bili_learn, "available", lambda: True)())
            return bool(self.draw is not None and self.llm is not None)
        return True

    def _office_available(self) -> bool:
        """Office 不能只看 PcBridge 的 desktop：没 pywin32 时它仍是不可用的。"""
        bridge = self.pc_bridge
        if not bridge or not getattr(bridge, "desktop", None):
            return False
        office = getattr(bridge, "office", None)
        if office is not None and hasattr(office, "available"):
            try:
                return bool(office.available())
            except Exception:  # noqa: BLE001
                return False
        try:
            from .office_com import OfficeCom
            desktop = getattr(bridge, "desktop", None)
            data_dir = getattr(desktop, "data_dir", None) or (self.data_dir)
            probe = OfficeCom(getattr(desktop, "policy", None),
                              getattr(desktop, "journal", None), data_dir)
            return bool(probe.available())
        except Exception:  # noqa: BLE001
            return False

    def catalog(self, *, only_available: bool = False) -> list[dict[str, Any]]:
        rows = []
        for spec in sorted(self._specs.values(), key=lambda s: (s.source, s.name)):
            if only_available and not self.available(spec.name):
                continue
            rows.append({
                "name": spec.name, "title": spec.title, "desc": spec.desc,
                "params": spec.params, "source": spec.source,
                "available": self.available(spec.name),
            })
        return rows

    def catalog_text(self, *, full: bool = True, only_available: bool = False) -> str:
        rows = self.catalog(only_available=only_available)
        if not rows:
            return "没有接上任何工具。"
        groups: dict[str, list[str]] = {}
        for row in rows:
            mark = "✓" if row["available"] else "×"
            if full:
                ps = []
                for key, meta in row["params"].items():
                    req = "*" if meta.get("required") else ""
                    ps.append(f"{key}:{meta.get('type', 'string')}{req}")
                args = f"({', '.join(ps)})" if ps else "()"
                groups.setdefault(row["source"], []).append(
                    f"{mark} {row['name']}{args} — {row['desc']}")
            else:
                groups.setdefault(row["source"], []).append(f"{mark} {row['name']}")
        out = []
        for source in sorted(groups):
            out.append(f"【{source}】\n" + "\n".join(groups[source]))
        return "\n".join(out)

    def spec_lines(self, names: Iterable[str] | None = None) -> str:
        out = []
        for name in (names or self.names()):
            spec = self.get(name)
            if spec:
                out.append(f"{name}｜{spec.title}｜{spec.desc}")
        return "\n".join(out)

    # ------------------------------------------------------------------ 执行
    def call(self, name: str, args: dict[str, Any] | None = None) -> dict[str, Any]:
        spec = self.get(name)
        args = dict(args or {}) if isinstance(args, dict) else {}
        if spec and spec.name in _FORCE_CONFIRM:
            # 工具循环/模型不能自己把 confirmed 写成 true；必须让 PcDesktop 排队，
            # 主人在 QQ 里发 /确认电脑 后才会执行。
            args["confirmed"] = False
        if spec is None:
            err = {"ok": False, "tool": name, "error": f"未知工具：{name}",
                   "elapsed_ms": 0}
            self._audit(name, args, err)
            return err
        if not self.available(name):
            err = {"ok": False, "tool": name, "error": f"当前环境没接上工具：{name}",
                   "elapsed_ms": 0}
            self._audit(name, args, err)
            return err
        for key, meta in spec.params.items():
            if meta.get("required") and args.get(key) in (None, "", []):
                err = {"ok": False, "tool": name, "error": f"缺少参数：{key}",
                       "elapsed_ms": 0}
                self._audit(name, args, err)
                return err
            if key in args and args[key] is not None:
                typ = str(meta.get("type") or "string")
                if not _type_ok(args[key], typ):
                    err = {"ok": False, "tool": name,
                           "error": f"参数 {key} 类型应为 {typ}", "elapsed_ms": 0}
                    self._audit(name, args, err)
                    return err
        started = time.time()
        try:
            raw = spec.handler(args) if spec.handler else None
            if isinstance(raw, dict):
                result = dict(raw)
                result.setdefault("ok", True)
            else:
                result = {"ok": True, "result": raw}
        except Exception as exc:  # noqa: BLE001
            result = {"ok": False, "error": f"{type(exc).__name__}: {exc}"}
        result.setdefault("tool", name)
        result["elapsed_ms"] = int((time.time() - started) * 1000)
        result = self._trim(result, spec.max_result_chars)
        self._audit(name, args, result)
        return result

    def _trim(self, value: Any, limit: int) -> Any:
        if isinstance(value, str):
            return value[:limit] + ("…" if len(value) > limit else "")
        if isinstance(value, list):
            return [self._trim(x, limit) for x in value[:30]]
        if isinstance(value, dict):
            return {k: self._trim(v, limit) for k, v in value.items()}
        return value

    def _audit(self, name: str, args: dict[str, Any], result: dict[str, Any]) -> None:
        try:
            self.audit_path.parent.mkdir(parents=True, exist_ok=True)
            row = {
                "at": datetime.now().isoformat(timespec="seconds"),
                "tool": name,
                "args": _redact(args),
                "ok": bool(result.get("ok")),
                "elapsed_ms": result.get("elapsed_ms"),
                "error": str(result.get("error") or "")[:200],
            }
            with self.audit_path.open("a", encoding="utf-8") as fh:
                fh.write(json.dumps(row, ensure_ascii=False) + "\n")
        except Exception as exc:  # noqa: BLE001
            log.debug("工具审计写入失败：%s", exc)

    @staticmethod
    def render_result(result: dict[str, Any], *, limit: int = 500) -> str:
        if not isinstance(result, dict):
            return str(result)[:limit]
        if result.get("ok") and result.get("message"):
            return str(result["message"])[:limit]
        if result.get("ok"):
            # file.list / file.search 返回的是 entries / hits，不是 results；
            # 以前先命中 path 分支，结果只给阿明回了一个目录路径，等于没列。
            for key in ("entries", "hits", "items"):
                rows = result.get(key)
                if not isinstance(rows, list) or not rows:
                    continue
                head = str(result.get("path") or result.get("keyword") or "结果")
                count = result.get("count")
                lines = [head + (f"（共 {count} 项）" if count is not None else "")]
                for item in rows[:12]:
                    if isinstance(item, dict):
                        name = str(item.get("name") or item.get("text") or item.get("title") or "?")
                        kind = "目录" if item.get("is_dir") else ""
                        size = item.get("size")
                        extra = f" [{kind}]" if kind else ""
                        if isinstance(size, int) and not item.get("is_dir"):
                            extra += f" {size} B"
                        path = str(item.get("path") or "")
                        lines.append(f"· {name}{extra}" + (f"\n  {path}" if path else ""))
                    else:
                        lines.append(f"· {str(item)[:160]}")
                if len(rows) > 12:
                    lines.append(f"……还有 {len(rows) - 12} 项")
                return "\n".join(lines)[:limit]
            for key in ("text", "caption", "path", "url"):
                if result.get(key):
                    return str(result[key])[:limit]
            if result.get("results"):
                rows = result["results"]
                lines = []
                for item in rows[:10]:
                    if isinstance(item, dict):
                        title = item.get("title") or item.get("text") or ""
                        url = item.get("url") or item.get("link") or ""
                        lines.append(f"· {str(title)[:120]}" + (f"\n  {url}" if url else ""))
                    else:
                        lines.append(f"· {str(item)[:160]}")
                return "\n".join(lines)[:limit]
            if result.get("urls"):
                return "\n".join(str(x) for x in result["urls"][:10])[:limit]
        if result.get("error"):
            return f"没成：{result['error']}"[:limit]
        try:
            return json.dumps(result, ensure_ascii=False)[:limit]
        except Exception:  # noqa: BLE001
            return str(result)[:limit]
