# -*- coding: utf-8 -*-
"""电脑管家入口（2026-11-18，v0.2）。

接这几条线：
- `/管家`：给她一张只读世界卡；
- `/找文件`：只读搜文件名；
- `/读文件`：只读白名单文本，限 2MB/12000 字，不执行内容；
- `/整理桌面`、`/整理下载`、`/整理文档`：默认 L1 自动整理，直接执行并给回执；
  加“预览”只出计划，再用 `/确认电脑` 执行，保留“先看后做”的能力；
- `/隔离`：单文件移入隔离区，L1 自动；不永久删除，至少 7 天内可 `/恢复隔离`；
- `/恢复隔离`：按最近一次隔离 manifest 恢复；
- `/复制`、`/移动`、`/新建文件夹`、`/重命名`、`/压缩`：单文件/目录 L1，命令本身就是确认，做完可 `/撤销`；
- `/撤销`：按 manifest 反向恢复最近一次文件任务；
- `pc_watch` tick：每 60 秒刷新缓存，只在信号变化时写日志；
- 审计：每次动作都记，失败也记。

不做：
- 不永久删除、不跨盘移动；L3/L4 只在主人显式开启后生效；
- 不打开密码框、不支付、不绕过权限；桌面/系统动作全部审计。
"""

from __future__ import annotations

import logging
import json
import re
from datetime import datetime, timedelta
from pathlib import Path
from typing import Any

from .pc_world import friendly_error, human_count, human_size
from .pc_desktop import payload_hash

log = logging.getLogger(__name__)

# 电脑命令清单：供出口分流使用；不引入任何 Brain 依赖，避免循环 import。
PC_COMMANDS = frozenset({
    "管家", "电脑", "butler", "pc",
    "截图", "截屏", "screenshot",
    "看屏幕", "看画面", "屏幕", "画面", "screen", "observe",
    "场景", "视觉", "scene", "see", "引用", "按编号",
    "能力", "capabilities",
    "工具", "tools", "tool",
    "答题", "答题草稿", "做题", "studyanswer",
    "工程", "电脑项目", "pcproject",
    "找文件", "搜文件", "找",
    "读文件", "看文件", "readfile",
    "复制", "拷贝", "copy",
    "移动", "move",
    "鼠标", "mouse", "双击", "右键", "右击", "左键", "拖动", "拖到", "拖拽", "drag",
    "键盘", "keyboard",
    "新建文件夹", "建文件夹", "mkdir",
    "重命名", "改名", "rename",
    "压缩", "打包", "archive", "zip",
    "隔离", "移入隔离区", "trash",
    "恢复隔离", "restore", "恢复",
    "整理桌面", "整理桌面文件", "tidy桌面",
    "整理下载", "整理下载文件", "tidy下载",
    "整理文档", "整理文档文件", "tidy文档",
    "撤销", "undo",
    "确认电脑", "确认", "取消电脑", "取消执行",
    "整", "动手", "开整", "算了", "别动", "先别",
})

# 口头确认只认很短、很明确的词；别的句子还是交给正常聊天/意图门。
PC_QUICK_CONFIRM = frozenset({"整", "整吧", "动手", "开整", "就整", "干吧", "弄吧", "确认"})
PC_QUICK_CANCEL = frozenset({"算了", "别动", "先别", "不要了", "停", "取消"})

_PC_KEY_ALIASES = {
    "回车": "enter", "return": "enter", "退格": "backspace",
    "空格": "space", "空格键": "space", "esc": "escape",
}


def _pc_click_options(text: str) -> tuple[str, int]:
    """把“双击/右键/左键”读成 click 参数；默认左键单击。"""
    raw = str(text or "").lower()
    button = "right" if ("右键" in raw or "右击" in raw) else "left"
    clicks = 2 if "双击" in raw else 1
    return button, clicks


def is_pc_quick_word(text: str) -> bool:
    raw = str(text or "").strip().strip("。！!，, ")
    return raw in PC_QUICK_CONFIRM or raw in PC_QUICK_CANCEL


def is_pc_command(text: str) -> bool:
    """判断一条 `/` 命令是否属于电脑管家；用于给回执开 pc 出口通道。"""
    raw = str(text or "").lstrip("/／").strip()
    name = raw.split(maxsplit=1)[0].split("：", 1)[0] if raw else ""
    return name in PC_COMMANDS


class BrainPcMixin:
    """给 Brain 加电脑管家命令和只读巡检。"""

    def _pc_desktop_reply(self, result: dict[str, Any]) -> str:
        if result.get("need_confirm"):
            return self._pc_desktop_queue(result)
        if result.get("ok"):
            return str(result.get("message") or result.get("text") or "好了")
        return "没成——" + friendly_error(result.get("error") or result.get("message") or "不知道为啥")

    def _pc_desktop_queue(self, result: dict[str, Any]) -> str:
        """不可逆动作落 pending_pc，回「整」再执行；参数一变就失效。"""
        desktop = getattr(self, "pc_desktop", None)
        state = getattr(getattr(self, "store", None), "state", None)
        if desktop is None or not isinstance(state, dict):
            return "这一步要先确认，但我这边状态存不下，先别做。"
        cap = str(result.get("cap") or "")
        args = result.get("args") if isinstance(result.get("args"), dict) else {}
        desc = str(result.get("desc") or "这一步")
        pending = {
            "kind": "desktop",
            "cap": cap,
            "args": args,
            "desc": desc,
            "hash": payload_hash(cap, args),
            "expires_at": (datetime.now() + timedelta(minutes=5)).isoformat(timespec="seconds"),
        }
        state["pending_pc"] = pending
        self._pc_save()
        return (f"{desc}——这一步不可逆，我不自己动手。\n"
                "回「整」或 /确认电脑 才执行；5 分钟内有效，回「算了」或 /取消电脑 就停。")

    def _pc_send_screenshot(self, event: Any, result: dict[str, Any]) -> str:
        """把截图真正发回 QQ；之前 `/电脑 截图` 只回了“截好了”，图没发。"""
        if event is None or not result.get("ok"):
            return ""
        path = str(result.get("path") or "")
        if not path:
            return ""
        onebot = getattr(self, "onebot", None)
        if onebot is None:
            return ""
        try:
            if bool(getattr(event, "is_group", False)) and getattr(event, "group_id", None):
                onebot.send_group_image(event.group_id, path)
            else:
                onebot.send_private_image(event.user_id, path)
            return ""
        except Exception as exc:  # noqa: BLE001
            log.warning("截图发不出去：%s", exc)
            return f"\n图没发出去：{friendly_error(str(exc))}"

    def cmd_pc_screen(self, arg: str = "", event: Any = None) -> str:
        """看一眼屏幕并读出来；只认主人私聊。"""
        if event is None:
            return "私聊里再看屏幕。"
        if bool(getattr(event, "is_group", False)):
            return "群里我不看屏幕；你要看，私聊我。"
        owner = int(getattr(self, "owner_qq", 0) or 0)
        if owner and int(getattr(event, "user_id", 0) or 0) != owner:
            return "这个只认主人。"
        observer = getattr(self, "screen_observer", None)
        if observer is None:
            return "屏幕观察还没接上。"
        raw = str(arg or "").strip()
        if "字" in raw or "文字" in raw:
            mode = "ocr"
        elif "画面" in raw or "看" in raw:
            mode = "summary"
        else:
            mode = "both"
        try:
            result = observer.observe(mode=mode)
        except Exception as exc:  # noqa: BLE001
            log.warning("看屏幕失败：%s", exc)
            return f"屏幕没看成：{friendly_error(str(exc))}"
        if not result.get("ok"):
            return str(result.get("error") or "屏幕没看成")
        text = observer.render(result)
        if "截" in raw or "图" in raw:
            extra = self._pc_send_screenshot(event, result)
            if extra:
                text += extra
        return text

    def pc_screen_intent(self, text: str, event: Any = None) -> str | None:
        """把“你看下我屏幕/屏幕上是什么”接成真实观察；不命中就不抢聊天。"""
        if event is None or bool(getattr(event, "is_group", False)):
            return None
        owner = int(getattr(self, "owner_qq", 0) or 0)
        if owner and int(getattr(event, "user_id", 0) or 0) != owner:
            return None
        raw = str(text or "").strip()
        if not (
            raw.startswith(("看屏幕", "看看屏幕", "看一下屏幕", "看下屏幕",
                            "看下我屏幕", "看我的屏幕"))
            or re.search(
                r"(你|帮我|给我|帮忙|麻烦).{0,8}(屏幕|画面)"
                r"|(看看|看一下|查看|能看到|看见|看下).{0,10}(屏幕|画面)"
                r"|(屏幕|画面).{0,8}(什么|啥|内容|什么样)",
                raw,
            )
        ):
            return None
        return self.cmd_pc_screen(raw, event)

    def pc_control_intent(self, text: str, event: Any = None) -> str | None:
        """把明确的主人口头鼠标/键盘指令接成真实动作；不命中就不抢聊天。

        只认“带坐标/带明确动作”的短句，避免把“点一下这个想法”当成鼠标。
        """
        if event is None or bool(getattr(event, "is_group", False)):
            return None
        owner = int(getattr(self, "owner_qq", 0) or 0)
        if owner and int(getattr(event, "user_id", 0) or 0) != owner:
            return None
        raw = str(text or "").strip()
        if not raw or len(raw) > 240:
            return None
        norm = re.sub(r"[\s，,、]+", " ", raw.replace("：", ":").replace("＋", "+")).strip()

        m = re.match(
            r"^(?:把)?(?:鼠标)?(?:移到|移动到|挪到|移动)\s*(?:到)?\s*(-?\d+)\s+(-?\d+)\s*$",
            norm,
        )
        if m:
            return self._cmd_pc_desktop(f"移动 {m.group(1)} {m.group(2)}", event)

        m = re.match(
            r"^(?:把|帮我)?(?:鼠标)?从\s*(-?\d+)\s+(-?\d+)\s+"
            r"(?:拖到|拖拽到|拖动到|拖)\s*(-?\d+)\s+(-?\d+)",
            norm,
        )
        if m:
            return self._cmd_pc_desktop(
                f"拖动 {m.group(1)} {m.group(2)} {m.group(3)} {m.group(4)}", event
            )

        m = re.match(
            r"^(?:把|帮我)?(?:鼠标)?(?:拖动|拖到|拖拽|拖)\s*(?:从)?\s*"
            r"(-?\d+)\s+(-?\d+)\s+(?:到)?\s*(-?\d+)\s+(-?\d+)",
            norm,
        )
        if m:
            return self._cmd_pc_desktop(
                f"拖动 {m.group(1)} {m.group(2)} {m.group(3)} {m.group(4)}", event
            )

        m = re.match(
            r"^(?:帮我|给我)?(?:用)?(?:鼠标)?"
            r"(双击|右键|右击|左键|单击|点击|点一下|点)(?:一下|击|点击|点)?"
            r"\s*(?:在)?\s*(-?\d+)\s+(-?\d+)",
            norm,
        )
        if m:
            return self._cmd_pc_desktop(f"{m.group(1)} {m.group(2)} {m.group(3)}", event)

        m = re.match(
            r"^(?:帮我|给我|在当前窗口|在这里)?(?:输入|打字|写入)"
            r"(?:一下)?\s*(?::|\s)\s*(.+)",
            raw,
        )
        if m:
            return self._cmd_pc_desktop(f"输入 {m.group(1).strip()}", event)

        m = re.match(
            r"^(?:帮我|给我)?(?:按|按下|按键|快捷键)\s*(?:一下)?\s*"
            r"([a-zA-Z]+(?:\s*\+\s*[a-zA-Z]+)*|回车|退格|空格键?|esc)\s*$",
            norm,
            re.I,
        )
        if m:
            keys = re.sub(r"\s+", "", m.group(1)).lower()
            keys = _PC_KEY_ALIASES.get(keys, keys)
            return self._cmd_pc_desktop(f"按键 {keys}", event)

        m = re.match(
            r"^(?:滚|滚动|滚一下|滚一下屏幕)\s*(向上|向下|上|下)?\s*(-?\d+)?\s*$",
            norm,
        )
        if m:
            amount = m.group(2) or "3"
            if m.group(1) in ("向下", "下"):
                amount = f"-{str(amount).lstrip('-')}"
            return self._cmd_pc_desktop(f"滚动 {amount}", event)
        return None

    def _cmd_pc_desktop(self, arg: str = "", event: Any = None) -> str:
        """`/电脑 打开/看/点/输入/按键/服务/注册表/电源/执行`：桌面与整机控制。"""
        desktop = getattr(self, "pc_desktop", None)
        if desktop is None:
            return "桌面控制还没接上。"
        text = str(arg or "").strip()
        if not text:
            return desktop.capabilities()
        head, _, rest = text.partition(" ")
        act = head.strip().lower()
        body = rest.strip()
        if act in ("看", "界面", "inspect"):
            result = desktop.inspect()
            if not result.get("ok"):
                return self._pc_desktop_reply(result)
            active = result.get("active") or "没看清"
            lines = [f"前台是「{active}」，现在开着{human_count(int(result.get('count') or 0))}个窗口。"]
            for item in (result.get("windows") or [])[:12]:
                title = str(item.get("title") or "")[:50]
                if title:
                    lines.append(f"- {title}")
            return "\n".join(lines)
        if act in ("窗口", "窗口列表", "windows"):
            if not body or body.strip().lower() in ("列表", "看", "list", "inspect"):
                return self._cmd_pc_desktop("看", event)
            sub, _, title = body.partition(" ")
            return self._pc_desktop_reply(desktop.window(sub.strip(), title.strip()))
        if act in ("布局", "窗口布局", "layout"):
            sub, _, title = body.partition(" ")
            return self._pc_desktop_reply(desktop.window(sub.strip() or "left", title.strip()))
        if act in ("剪贴板", "clipboard", "粘贴板"):
            sub, _, text = body.partition(" ")
            return self._pc_desktop_reply(desktop.clipboard(sub.strip() or "read", text))
        if act in ("快照", "树", "snapshot", "uia"):
            result = desktop.snapshot(body)
            if not result.get("ok"):
                return self._pc_desktop_reply(result)
            nodes = result.get("nodes") or []
            lines = [str(result.get("message") or "读完了"),
                     f"用 ref 操作；快照 120 秒内有效，动作后旧 ref 失效。"]
            for item in nodes[:18]:
                mark = " [密码框，不碰]" if item.get("password") else ""
                lines.append(f"- {item.get('ref')} [{item.get('type')}] "
                             f"{item.get('name') or '(无名)'}{mark}")
            if len(nodes) > 18:
                lines.append(f"……还有{human_count(len(nodes) - 18)}个节点没列出来")
            return "\n".join(lines)
        if act in ("场景", "see", "视觉", "scene", "观察"):
            from .scene_graph import render_scene
            result = desktop.see(body)
            if not result.get("ok"):
                return self._pc_desktop_reply(result)
            return render_scene(result) + "\n用 /电脑 引用 <ref> 操作；场景编号只在本次快照有效。"
        if act in ("引用", "ref", "click_ref", "按编号"):
            parts = body.split(maxsplit=2)
            if not parts:
                return "用法：/电脑 引用 <ref> [点击/输入 内容]"
            return self._pc_desktop_reply(desktop.click_ref(parts[0], "click",
                                                            parts[1] if len(parts) > 1 else ""))
        if act in ("元素", "element", "act", "ref"):
            parts = body.split(maxsplit=2)
            if len(parts) < 2:
                return "用法：/电脑 元素 点击 快照里的ref [文本]"
            action_words = {"点击", "点", "click", "输入", "写", "type", "聚焦", "focus",
                            "展开", "expand", "收起", "collapse", "选择", "select",
                            "勾选", "toggle", "改", "set_value"}
            if parts[0].lower() in action_words:
                sub, ref, text = parts[0], parts[1], (parts[2] if len(parts) > 2 else "")
            else:
                ref, sub = parts[0], parts[1]
                text = parts[2] if len(parts) > 2 else ""
            return self._pc_desktop_reply(desktop.element(ref, sub, text))
        if act in ("截图", "截屏", "screenshot"):
            result = desktop.screenshot()
            if result.get("ok"):
                return self._pc_desktop_reply(result) + self._pc_send_screenshot(event, result)
            return self._pc_desktop_reply(result)
        if act in ("看屏幕", "看画面", "屏幕", "画面", "observe", "screen"):
            return self.cmd_pc_screen(text, event)
        if act in ("打开", "开", "launch"):
            if body.lower().startswith(("http://", "https://")):
                return self._pc_desktop_reply(desktop.open_url(body))
            return self._pc_desktop_reply(desktop.open_app(body))
        if act in ("页面", "网页", "page", "web"):
            result = desktop.page_info(body)
            if not result.get("ok"):
                return self._pc_desktop_reply(result)
            lines = [f"页面：{result.get('title') or '(没读到标题)'}"]
            if result.get("url"):
                lines.append(f"地址：{result['url']}")
            text = str(result.get("text") or "").strip()
            if text:
                lines.append("可见文字：\n" + text[:800])
            return "\n".join(lines)
        if act in ("页面点击", "点页面", "pageclick", "page_click"):
            return self._pc_desktop_reply(desktop.page_click(body))
        if act in ("页面输入", "填页面", "pagetype", "page_type"):
            label, _, value = body.partition("=")
            if not value:
                label, _, value = body.partition(" ")
            return self._pc_desktop_reply(desktop.page_type(label.strip(), value.strip()))
        if act in ("流程", "flow", "脚本", "script"):
            from .browser_flow import BrowserFlow, parse_script
            try:
                actions = parse_script(body)
            except ValueError as exc:
                return f"流程没编好：{exc}\n用法：/电脑 流程 打开 https://... | 点击 登录 | 看到 首页"
            result = BrowserFlow(desktop).run(actions)
            return self._pc_flow_text(result)
        if act in ("切换", "切到", "聚焦", "focus"):
            return self._pc_desktop_reply(desktop.focus(body))
        if act in ("鼠标", "mouse"):
            return self._cmd_pc_desktop(body, event) if body else desktop.capabilities()
        if act in ("键盘", "keyboard"):
            return self._cmd_pc_desktop(body, event) if body else desktop.capabilities()
        if act in ("移动", "移到", "移动到", "挪到", "move"):
            nums = re.findall(r"-?\d+", body)
            if len(nums) < 2:
                return "用法：/电脑 移动 800 450（鼠标移到这个坐标）"
            return self._pc_desktop_reply(desktop.move(int(nums[0]), int(nums[1])))
        if act in ("拖动", "拖到", "拖拽", "拖", "drag"):
            nums = re.findall(r"-?\d+", body)
            if len(nums) < 4:
                return "用法：/电脑 拖动 100 100 400 300（起点和终点）"
            button, _ = _pc_click_options(text)
            return self._pc_desktop_reply(
                desktop.drag(int(nums[0]), int(nums[1]), int(nums[2]), int(nums[3]),
                             button=button)
            )
        if act in ("点击", "点", "click", "双击", "右键", "右击", "左键", "单击", "点一下"):
            nums = re.findall(r"-?\d+", body)
            if len(nums) < 2:
                return "用法：/电脑 点击 800 450（可加 双击/右键）"
            button, clicks = _pc_click_options(text)
            return self._pc_desktop_reply(
                desktop.click(int(nums[0]), int(nums[1]), button=button, clicks=clicks)
            )
        if act in ("输入", "打字", "写入", "type"):
            return self._pc_desktop_reply(desktop.type_text(body))
        if act in ("按键", "快捷键", "按下", "按", "hotkey"):
            keys = [k.strip().lower() for k in re.split(r"[+\s]+", body) if k.strip()]
            keys = [_PC_KEY_ALIASES.get(k, k) for k in keys]
            return self._pc_desktop_reply(desktop.hotkey(keys))
        if act in ("滚动", "滚", "scroll"):
            nums = re.findall(r"-?\d+", body)
            amount = int(nums[0]) if nums else 3
            if any(w in body for w in ("向下", "往下", "下滚")):
                amount = -abs(amount)
            elif any(w in body for w in ("向上", "往上", "上滚")):
                amount = abs(amount)
            return self._pc_desktop_reply(desktop.scroll(amount))
        if act in ("关闭", "关掉", "关", "close"):
            return self._pc_desktop_reply(desktop.close_app(body))
        if act in ("服务", "service"):
            sub, _, name = body.partition(" ")
            return self._pc_desktop_reply(desktop.service(sub or "status", name.strip()))
        if act in ("注册表", "registry"):
            sub, _, tail = body.partition(" ")
            key, _, tail2 = tail.partition(" ")
            value, _, data = tail2.partition(" ")
            return self._pc_desktop_reply(desktop.registry(sub or "read", key, value, data))
        if act in ("电源", "power"):
            return self._pc_desktop_reply(desktop.power(body))
        if act in ("执行", "命令", "shell", "run"):
            return self._pc_desktop_reply(desktop.shell(body))
        if act in ("cdp", "调试", "debug"):
            sub, _, rest = body.partition(" ")
            sub = sub.strip().lower()
            if sub in ("状态", "status", ""):
                result = desktop.cdp_status()
                if not result.get("ok"):
                    return self._pc_desktop_reply(result) + "\n先发 /电脑 CDP 启动 开隔离浏览器。"
                pages = result.get("pages") or []
                lines = [f"CDP 通了：{result.get('browser') or '浏览器'}"]
                for page in pages[:6]:
                    lines.append(f"- {page.get('title') or '(无标题)'}｜{page.get('url') or ''}")
                return "\n".join(lines)
            if sub in ("启动", "start", "开"):
                return self._pc_desktop_reply(desktop.cdp_start())
            if sub in ("页面", "info", "看"):
                result = desktop.cdp_info(rest.strip())
                if not result.get("ok"):
                    return self._pc_desktop_reply(result)
                return f"页面：{result.get('title')}\n地址：{result.get('url')}\n" \
                       f"正文：{str(result.get('text') or '')[:800]}"
            if sub in ("读取", "提取", "read", "digest"):
                result = desktop.cdp_read(rest.strip())
                if not result.get("ok"):
                    return self._pc_desktop_reply(result)
                from .page_digest import render_digest
                tail = f"\n已保存：{result.get('path')}" if result.get("path") else ""
                return render_digest(result) + tail
            if sub in ("标签", "标签页", "tabs"):
                result = desktop.cdp_tabs()
                if not result.get("ok"):
                    return self._pc_desktop_reply(result)
                lines = [f"CDP 标签页 {result.get('count')} 个："]
                for tab in (result.get("tabs") or [])[:8]:
                    lines.append(f"- {tab.get('id')}｜{tab.get('title') or '(无标题)'}｜{tab.get('url') or ''}")
                return "\n".join(lines)
            if sub in ("新标签", "新标签页", "newtab"):
                return self._pc_desktop_reply(desktop.cdp_new_tab(rest.strip() or "about:blank"))
            if sub in ("关标签", "关标签页", "closetab"):
                return self._pc_desktop_reply(desktop.cdp_close_tab(rest.strip()))
            if sub in ("切标签", "切标签页", "activatetab"):
                return self._pc_desktop_reply(desktop.cdp_activate_tab(rest.strip()))
            if sub in ("下载", "download"):
                return self._pc_desktop_reply(desktop.cdp_download(rest.strip()))
            if sub in ("上传", "upload"):
                selector, _, path = rest.partition("=")
                if not path:
                    selector, _, path = rest.partition(" ")
                return self._pc_desktop_reply(
                    desktop.cdp_upload(selector.strip() or "input[type=file]", path.strip()))
            if sub in ("候选", "observe", "看元素"):
                result = desktop.cdp_observe(rest.strip())
                if not result.get("ok"):
                    return self._pc_desktop_reply(result)
                lines = [f"页面候选 {result.get('count')} 个："]
                for item in (result.get("candidates") or [])[:12]:
                    lines.append(f"[{item.get('index')}] {item.get('tag')}｜{item.get('text') or '(无文字)'}")
                return "\n".join(lines)
            if sub in ("按编号", "clickindex", "点编号"):
                nums = re.findall(r"\d+", rest)
                return self._pc_desktop_reply(
                    desktop.cdp_click_index(int(nums[0]) if nums else 0))
            if sub in ("抽取", "结构化", "extract"):
                result = desktop.cdp_extract()
                if not result.get("ok"):
                    return self._pc_desktop_reply(result)
                return ("页面结构化：\n" + json.dumps(
                    {"title": result.get("title"), "inputs": result.get("inputs"),
                     "buttons": result.get("buttons"), "tables": result.get("tables")},
                    ensure_ascii=False)[:1200])
            if sub in ("打开", "open", "导航", "goto"):
                return self._pc_desktop_reply(desktop.cdp_open(rest.strip()))
            if sub in ("点击", "click", "点"):
                return self._pc_desktop_reply(desktop.cdp_click(rest.strip()))
            if sub in ("输入", "填", "fill", "type"):
                label, _, value = rest.partition("=")
                if not value:
                    label, _, value = rest.partition(" ")
                return self._pc_desktop_reply(desktop.cdp_type(label.strip(), value.strip()))
            if sub in ("流程", "flow"):
                from .browser_cdp import CDPPage
                from .browser_flow import BrowserFlow, parse_script
                try:
                    actions = parse_script(rest.strip())
                except ValueError as exc:
                    return f"CDP 流程没编好：{exc}"
                return self._pc_flow_text(BrowserFlow(CDPPage(desktop)).run(actions))
            return "用法：/电脑 CDP 状态｜启动｜页面｜读取｜打开 URL｜点击 文字｜输入 标签=内容｜流程 ..."
        if act in ("权限", "能力", "capabilities"):
            return desktop.capabilities()
        return ("用法：/电脑 看｜场景 标题｜元素 点击 ref｜引用 ref｜截图｜页面 标题｜打开 应用/网址｜"
                "页面点击 文字｜页面输入 标签=内容｜流程 打开 URL | 点击 文字 | 看到 文字｜切换 标题｜"
                "移动 x y｜点击 x y（可加 双击/右键）｜拖动 x1 y1 x2 y2｜输入 文本｜"
                "按键 ctrl+s｜滚动 n｜窗口 左半 标题｜剪贴板 读/写 文本｜关闭 应用｜"
                "服务 状态 名称｜注册表 读/写 HKCU\\...｜电源 锁屏/睡眠/重启/关机/取消｜执行 命令｜权限｜"
                "CDP 状态/启动/页面/读取/打开/点击/输入/流程/标签/新标签/关标签/切标签/下载/上传/候选/按编号/抽取\n"
                "也可直接说：鼠标移到 800 450｜双击 800 450｜从 100 100 拖到 400 300｜输入 你好｜按 ctrl+s。\n"
                "关应用/服务/注册表/电源/命令要回「整」或 /确认电脑 才执行，5 分钟内有效。")

    def _pc_flow_text(self, result: dict) -> str:
        if not result.get("ok"):
            return f"流程停在第 {result.get('step') or '?'} 步：{result.get('error') or '失败'}"
        lines = [f"流程走完 {result.get('steps')} 步。"]
        if result.get("title"):
            lines.append(f"页面：{result['title']}")
        if result.get("url"):
            lines.append(f"地址：{result['url']}")
        for item in (result.get("log") or [])[-8:]:
            lines.append(f"- 第{item.get('step')}步 {item.get('kind')}："
                         f"{item.get('message') or '好'}")
        return "\n".join(lines)

    def cmd_pc_butler(self, arg: str = "", event: Any = None) -> str:
        """`/管家`、`/电脑`：返回只读世界卡；`/管家 审计`看动作；`/管家 权限`看能力。"""
        world = getattr(self, "pc_world", None)
        if world is None:
            return "电脑模块还没接上。"
        action = str(arg or "").strip()
        low = action.lower()
        head = low.split(maxsplit=1)[0] if low else ""
        if low in ("能力", "capabilities", "功能", "功能列表"):
            from . import capability_manifest
            policy = getattr(self, "pc_policy", None)
            return capability_manifest.render_overview(policy=policy, include_pc=True)
        if low.startswith(("能力 ", "capabilities ")):
            from . import capability_manifest
            policy = getattr(self, "pc_policy", None)
            return capability_manifest.render_detail(action.partition(" ")[2].strip(), policy=policy)
        if head in ("看", "窗口", "窗口列表", "布局", "窗口布局", "剪贴板", "界面", "inspect", "截图", "截屏", "screenshot",
                    "快照", "树", "snapshot", "uia", "场景", "视觉", "scene", "see", "引用", "按编号", "元素", "element", "act", "ref",
                    "打开", "开", "launch", "切换", "切到", "聚焦", "focus",
                    "鼠标", "mouse", "移动", "移到", "移动到", "挪到",
                    "拖动", "拖到", "拖拽", "拖", "drag",
                    "点击", "点", "click", "双击", "右键", "右击", "左键", "单击", "点一下",
                    "键盘", "keyboard", "输入", "打字", "写入", "type",
                    "按键", "快捷键", "按下", "按", "hotkey",
                    "滚动", "滚", "scroll", "关闭", "关掉", "关", "close",
                    "服务", "service", "注册表", "registry", "电源", "power",
                    "执行", "命令", "shell", "run", "权限", "能力", "capabilities",
                    "看屏幕", "看画面", "屏幕", "画面", "screen", "observe",
                    "页面", "网页", "page", "web", "页面点击", "点页面",
                    "页面输入", "填页面", "流程", "flow", "脚本", "script",
                    "cdp", "调试", "debug"):
            return self._cmd_pc_desktop(action, event)
        if low in ("审计", "记录", "journal", "audit"):
            journal = getattr(self, "pc_journal", None)
            if journal is None:
                return "审计模块还没接上。"
            try:
                journal.record(
                    cap="pc.journal.read", level="L0", result="ok",
                    summary="查看电脑审计", caller="dialog", evidence="cmd_pc_butler",
                )
                rows = journal.tail_text(10)
            except Exception as exc:  # noqa: BLE001
                log.exception("读电脑审计失败")
                return f"审计读取失败：{type(exc).__name__}: {exc}"
            return "电脑审计（最近 10 条）：\n" + (rows or "还没有电脑动作记录。")
        if low in ("权限", "permission", "permissions"):
            policy = getattr(self, "pc_policy", None)
            if policy is None:
                return "权限模块还没接上。"
            return "电脑权限：\n" + policy.describe()
        try:
            snap = world.snapshot(force=True)
            text = world.render(snap)
        except Exception as exc:  # noqa: BLE001
            log.exception("生成世界卡失败")
            text = f"世界卡生成失败：{type(exc).__name__}: {exc}"
            snap = {"enabled": False}
        try:
            journal = getattr(self, "pc_journal", None)
            if journal is not None:
                journal.record(
                    cap="pc.world.read",
                    level="L0",
                    result="ok" if snap.get("enabled") else "error",
                    summary="查看电脑世界卡",
                    args={"arg": str(arg or "")[:80]},
                    caller="dialog",
                    evidence="cmd_pc_butler",
                )
        except Exception:  # noqa: BLE001
            log.debug("审计写入失败（世界卡仍返回）", exc_info=True)
        return text

    # ---------- v0.2 文件管家 ----------

    def _pc_save(self) -> None:
        try:
            self._save_state()
        except Exception:  # noqa: BLE001
            log.debug("pc 状态保存失败", exc_info=True)

    def _pending_pc(self) -> dict[str, Any] | None:
        state = getattr(getattr(self, "store", None), "state", {})
        pending = state.get("pending_pc") if isinstance(state, dict) else None
        return pending if isinstance(pending, dict) else None

    def _clear_pending_pc(self) -> None:
        state = getattr(getattr(self, "store", None), "state", None)
        if isinstance(state, dict):
            state.pop("pending_pc", None)
            self._pc_save()

    @staticmethod
    def _pc_where(path_text: str) -> str:
        parts = [p for p in str(path_text or "").replace("\\", "/").split("/") if p]
        for part in parts:
            low = part.lower()
            if low == "desktop":
                return "桌面"
            if low == "downloads":
                return "下载"
            if low == "documents":
                return "文档"
        return "文件夹"

    def cmd_pc_find(self, arg: str = "") -> str:
        """`/找文件 关键词`：只读搜索桌面/下载/文档/图片/视频。"""
        ops = getattr(self, "pc_fileops", None)
        if ops is None:
            return "文件管家还没接上。"
        policy = getattr(self, "pc_policy", None)
        if policy is not None and not policy.enabled():
            return "电脑能力关着（bot.pc.enabled）"
        keyword = str(arg or "").strip()
        if not keyword:
            return "用法：/找文件 发票（会搜桌面/下载/文档/图片/视频）"
        result = ops.search(keyword, limit=30)
        if not result.get("ok"):
            return f"没搜成——{friendly_error(result.get('error'))}。"
        hits = result.get("hits") or []
        if not hits:
            return f"没找到文件名带「{keyword}」的东西。"
        lines = [f"找到{human_count(len(hits))}个（只按文件名找，不翻内容）："]
        for item in hits[:12]:
            where = {"desktop": "桌面", "downloads": "下载", "documents": "文档",
                     "pictures": "图片", "videos": "视频"}.get(
                         str(item.get("root") or ""), self._pc_where(item.get("path")))
            lines.append(f"- {item.get('name')}，在{where}，{human_size(item.get('size') or 0)}")
        if len(hits) > 12:
            lines.append(f"……还有{human_count(len(hits) - 12)}个没列出来")
        return "\n".join(lines)

    def cmd_pc_read(self, arg: str = "") -> str:
        """`/读文件 路径`：只读白名单文本，限 2MB/12000 字。"""
        ops = getattr(self, "pc_fileops", None)
        if ops is None:
            return "文件管家还没接上。"
        policy = getattr(self, "pc_policy", None)
        if policy is not None and not policy.enabled():
            return "电脑能力关着（bot.pc.enabled）"
        path = str(arg or "").strip()
        if not path:
            return "用法：/读文件 文档/笔记.md（只接文本/代码/日志）"
        result = ops.read_text(path)
        if not result.get("ok"):
            return f"没读成——{friendly_error(result.get('error'))}。"
        text = str(result.get("text") or "")
        name = Path(str(result.get("path") or path)).name or "这个文件"
        header = f"文件内容（只读）——{name}\n"
        if result.get("truncated"):
            header += f"（太长了，我只看了前一段，原文有 {human_count(result.get('chars'))} 字）\n"
        return header + text[:4000]

    def cmd_pc_tidy_desktop(self, arg: str = "") -> str:
        """`/整理桌面`：默认 L1 自动；加上“预览”只看计划。"""
        return self._cmd_pc_tidy("desktop", arg)

    def cmd_pc_tidy_downloads(self, arg: str = "") -> str:
        """`/整理下载`：默认 L1 自动；加上“预览”只看计划。"""
        return self._cmd_pc_tidy("downloads", arg)

    def cmd_pc_tidy_documents(self, arg: str = "") -> str:
        """`/整理文档`：默认 L1 自动；加上“预览”只看计划。"""
        return self._cmd_pc_tidy("documents", arg)

    def _cmd_pc_tidy(self, root_name: str, arg: str = "") -> str:
        ops = getattr(self, "pc_fileops", None)
        if ops is None:
            return "文件管家还没接上。"
        policy = getattr(self, "pc_policy", None)
        if policy is not None and not policy.enabled():
            return "电脑能力关着（bot.pc.enabled）"
        plan = ops.plan_organize(root_name=root_name)
        if not plan.get("ok"):
            return f"整理计划没生成：{plan.get('error')}"
        if not plan.get("actions"):
            return "这个目录已经很干净，没有要移动的文件。"
        preview = str(arg or "").strip().lower() in (
            "预览", "计划", "看计划", "preview", "plan", "dry-run", "dryrun",
        )
        if preview:
            # 只显式预览时才落 pending；默认仍然是自动执行，不出确认卡。
            plan["kind"] = "organize"
            plan["expires_at"] = (datetime.now() + timedelta(minutes=5)).isoformat(timespec="seconds")
            state = getattr(getattr(self, "store", None), "state", None)
            if isinstance(state, dict):
                state["pending_pc"] = plan
                self._pc_save()
            return ops.render_plan(plan)
        # 自动执行前清掉可能残留的旧预览，避免 /确认电脑 又执行一遍。
        self._clear_pending_pc()
        result = ops.execute_plan(plan)
        if result.get("task_id"):
            self._pc_set_undo(str(result["task_id"]))
        label = {"desktop": "桌面", "downloads": "下载", "documents": "文档"}.get(
            root_name, root_name)
        counts = plan.get("counts") or {}
        counts_text = "、".join(f"{k}{human_count(v)}个" for k, v in counts.items())
        moved = int(result.get("moved") or 0)
        head = f"{label}我收拾完了——{human_count(moved)}个文件归位"
        if counts_text:
            head += f"（{counts_text}）"
        return head + "\n" + ops.render_receipt(result)

    def cmd_pc_trash(self, arg: str = "") -> str:
        """`/隔离 路径`：L1 自动隔离单文件；`/隔离 清理`预览，`确认`进系统回收站。"""
        ops, err = self._pc_ops()
        if not ops:
            return err
        text = str(arg or "").strip()
        if text.startswith(("清理", "到期", "cleanup")):
            tail = text[2:].strip() if text.startswith("清理") else text
            if tail in ("确认", "确定", "执行", "confirm", "yes"):
                result = ops.clean_expired_trash(confirmed=True)
                if result.get("need_confirm"):
                    return result.get("error") or "还要再确认一次"
                if not result.get("ok"):
                    return f"清理没成——{friendly_error(result.get('error'))}。"
                return (f"清完了——{result.get('cleaned', 0)} 个到期文件进了系统回收站，"
                        f"没永久删除；失败 {result.get('failed', 0)} 个。")
            return ops.render_expired_trash(ops.expired_trash())
        path = text
        if not path:
            return ("用法：/隔离 下载/旧安装包.exe（单文件，L1 自动；可 /恢复隔离）\n"
                    "或 /隔离 清理 预览，查看满 7 天的隔离文件。")
        if "<" in path or ">" in path:
            return ("这是占位符，不是真实文件名。把尖括号换成实际文件，例如 "
                    "/隔离 下载/临时文件.txt（只接单文件，不接目录）。")
        result = ops.trash(path)
        if result.get("task_id"):
            self._pc_set_undo(str(result["task_id"]))
        return ops.render_trash_receipt(result)

    def cmd_pc_confirm(self) -> str | None:
        """消费 `pending_pc`；没有就返回 None，交给旧 `/确认电脑`。"""
        pending = self._pending_pc()
        if not pending:
            return None
        try:
            expires = datetime.fromisoformat(str(pending.get("expires_at") or ""))
            if datetime.now() > expires:
                self._clear_pending_pc()
                return "这个计划过期了，重新发一次。"
        except ValueError:
            self._clear_pending_pc()
            return "这个计划时间不对，重新发一次。"
        kind = str(pending.get("kind") or "")
        if kind == "desktop":
            desktop = getattr(self, "pc_desktop", None)
            if desktop is None:
                self._clear_pending_pc()
                return "桌面控制还没接上。"
            result = desktop.execute_pending(pending)
            self._clear_pending_pc()
            return self._pc_desktop_reply(result)
        ops = getattr(self, "pc_fileops", None)
        if ops is None:
            return "文件管家还没接上。"
        if kind == "trash":
            self._clear_pending_pc()
            result = ops.trash(str(pending.get("path") or ""))
            if result.get("task_id"):
                self._pc_set_undo(str(result["task_id"]))
            return ops.render_trash_receipt(result)
        root_name = str(pending.get("root_name") or "desktop")
        task_id = str(pending.get("task_id") or "")
        label = {"desktop": "桌面", "downloads": "下载", "documents": "文档"}.get(
            root_name, root_name)
        self._clear_pending_pc()
        result = ops.execute_plan(pending)
        if result.get("task_id"):
            self._pc_set_undo(str(result["task_id"]))
        if not result.get("ok"):
            text = ops.render_receipt(result)
            return f"{label}这边——{text}"
        return ops.render_receipt(result)

    def cmd_pc_cancel(self) -> str | None:
        """取消 `pending_pc`；没有就返回 None，交给旧 `/取消电脑`。"""
        pending = self._pending_pc()
        if not pending:
            return None
        kind = str(pending.get("kind") or "")
        if kind == "desktop":
            label = str(pending.get("desc") or "这一步")
        elif kind == "trash":
            label = "隔离"
        else:
            label = {"desktop": "桌面整理", "downloads": "下载整理", "documents": "文档整理"}.get(
                str(pending.get("root_name") or ""), "整理")
        self._clear_pending_pc()
        if kind == "desktop":
            return f"好，{label}取消了，没动。"
        return f"好，{label}取消了，文件没动。"

    def cmd_pc_undo(self, arg: str = "") -> str:
        """`/撤销`：按 manifest 反向恢复最近一次文件任务。"""
        ops = getattr(self, "pc_fileops", None)
        if ops is None:
            return "文件管家还没接上。"
        task_id = str(arg or "").strip()
        if not task_id:
            state = getattr(getattr(self, "store", None), "state", {})
            task_id = str((state or {}).get("pc_undo") or "")
        if not task_id:
            # 工具层（/工具、/工程）也会写 manifest，但没有经过命令层的
            # `pc_undo` 状态；没有聊天记录时回落到 manifest 的 last.json。
            task_id = ops.last_task_id() if hasattr(ops, "last_task_id") else ""
        if not task_id:
            return "现在没有可撤销的电脑任务。"
        result = ops.undo(task_id)
        if not result.get("ok"):
            return f"没撤销成——{friendly_error(result.get('error') or '没有可恢复的文件')}。"
        state = getattr(getattr(self, "store", None), "state", None)
        if isinstance(state, dict):
            state.pop("pc_undo", None)
            self._pc_save()
        done = result.get("done") or []
        skipped = result.get("skipped") or []
        lines = [f"撤销完成——{human_count(len(done))} 个文件回到原位了。"]
        if skipped:
            lines.append("没动的：" + "；".join(
                f"{x['name']}（{friendly_error(x['why'])}）" for x in skipped[:3]))
        return "\n".join(lines)

    def cmd_pc_restore(self, arg: str = "") -> str:
        """`/恢复隔离`：恢复最近一次隔离任务，等价于对隔离 manifest 执行撤销。"""
        return self.cmd_pc_undo(arg)

    def _pc_ops(self) -> tuple[Any | None, str]:
        ops = getattr(self, "pc_fileops", None)
        if ops is None:
            return None, "文件管家还没接上。"
        policy = getattr(self, "pc_policy", None)
        if policy is not None and not policy.enabled():
            return None, "电脑能力关着（bot.pc.enabled）"
        return ops, ""

    def _pc_set_undo(self, task_id: str) -> None:
        task_id = str(task_id or "").strip()
        if not task_id:
            return
        state = getattr(getattr(self, "store", None), "state", None)
        if isinstance(state, dict):
            state["pc_undo"] = task_id
            self._pc_save()

    @staticmethod
    def _pc_transfer_parts(arg: str) -> tuple[str, str] | None:
        text = str(arg or "").strip()
        for sep in (" -> ", " → ", " 到 ", " 至 ", "->", "→"):
            if sep not in text:
                continue
            left, right = text.split(sep, 1)
            left, right = left.strip(), right.strip()
            if left and right:
                return left, right
        return None

    def _pc_action_receipt(self, label: str, result: dict[str, Any]) -> str:
        if not result.get("ok"):
            return f"{label}没成——{friendly_error(result.get('error'))}。要不要我换个名字再试？"
        task_id = str(result.get("task_id") or "")
        if task_id:
            self._pc_set_undo(task_id)
        if label == "新建文件夹":
            name = Path(str(result.get("path") or "")).name or "新文件夹"
            return f"新建文件夹好了——{name} 这个新文件夹建起来了。\n想反悔就跟我说 /撤销。"
        src_name = Path(str(result.get("src") or "")).name or "它"
        dst_name = Path(str(result.get("dst") or "")).name or "新位置"
        note = {
            "复制": "原来那份还在原处，没动。",
            "移动": "原来的位置已经腾出来了。",
            "重命名": "原来的名字已经换成新的了。",
        }.get(label, "这一步办妥了。")
        return (f"{label}好了——{src_name} 已经到 {dst_name}。\n"
                f"{note}想反悔跟我说声 /撤销。")

    def cmd_pc_copy(self, arg: str = "") -> str:
        """`/复制 源 到 目标`：单文件 L1 复制，直接执行，可 /撤销。"""
        ops, err = self._pc_ops()
        if not ops:
            return err
        parts = self._pc_transfer_parts(arg)
        if not parts:
            return "用法：/复制 桌面/图片.jpg 到 文档/图片.jpg"
        return self._pc_action_receipt("复制", ops.copy(*parts))

    def cmd_pc_move(self, arg: str = "") -> str:
        """`/移动 源 到 目标`：单文件 L1 移动，只允许同盘。"""
        ops, err = self._pc_ops()
        if not ops:
            return err
        parts = self._pc_transfer_parts(arg)
        if not parts:
            return "用法：/移动 桌面/旧.txt 到 文档/旧.txt（只允许同盘）"
        return self._pc_action_receipt("移动", ops.move(*parts))

    def cmd_pc_mkdir(self, arg: str = "") -> str:
        """`/新建文件夹 路径`：只建一层，父目录必须存在。"""
        ops, err = self._pc_ops()
        if not ops:
            return err
        target = str(arg or "").strip()
        if not target:
            return "用法：/新建文件夹 桌面/发票"
        return self._pc_action_receipt("新建文件夹", ops.mkdir(target))

    def cmd_pc_rename(self, arg: str = "") -> str:
        """`/重命名 源 为 新名`：只改名字，不移动目录。"""
        ops, err = self._pc_ops()
        if not ops:
            return err
        text = str(arg or "").strip()
        parts = re.split(r"\s+为\s+|->|→", text, maxsplit=1)
        if len(parts) != 2 or not parts[0].strip() or not parts[1].strip():
            return "用法：/重命名 桌面/图片.jpg 为 新名字.jpg"
        return self._pc_action_receipt("重命名", ops.rename(parts[0].strip(), parts[1].strip()))

    def cmd_pc_archive(self, arg: str = "") -> str:
        """`/压缩 源 到 目标.zip`：单文件或目录压成 zip，L1 可撤销。"""
        ops, err = self._pc_ops()
        if not ops:
            return err
        parts = self._pc_transfer_parts(arg)
        if not parts:
            return "用法：/压缩 桌面/资料 到 文档/资料.zip（目标要 .zip）"
        result = ops.archive(*parts)
        if result.get("task_id"):
            self._pc_set_undo(str(result["task_id"]))
        return ops.render_archive_receipt(result)

    def pc_goal_intent(self, text: str, event: Any = None, decision: Any = None) -> str | None:
        """把“复杂电脑目标”接成自动工程预览；只在明确多步句子上多调一次模型。

        这不是新命令，也不是绕过权限：只做路由，建完仍是未执行的预览，
        主人确认后才走 /工程 自动确认。
        """
        if event is None or bool(getattr(event, "is_group", False)):
            return None
        owner = int(getattr(self, "owner_qq", 0) or 0)
        if owner and int(getattr(event, "user_id", 0) or 0) != owner:
            return None
        raw = str(text or "").strip()
        if not raw or raw.startswith(("/", "／")):
            return None
        try:
            from .pc_goal_router import PcGoalRouter
            router = PcGoalRouter(getattr(self, "llm", None))
            if not router.should_consider(raw):
                return None
            intent = decision.to_dict() if hasattr(decision, "to_dict") else decision
            route = router.route(raw, intent=intent)
        except Exception as exc:  # noqa: BLE001
            log.debug("电脑目标路由失败，交回原链路：%s", exc)
            return None
        if (str(route.get("kind") or "") != "complex_pc"
                or float(route.get("confidence") or 0) < router.threshold
                or not str(route.get("goal") or "").strip()):
            return None
        goal = str(route.get("goal") or "").strip()
        if not goal:
            return None
        prefix = (
            f"我判断这是多步电脑目标（把握 {float(route.get('confidence') or 0):.2f}）。"
            "先给你建自动工程预览，不马上动电脑。\n"
        )
        sketch = route.get("sketch") if isinstance(route.get("sketch"), list) else []
        if sketch:
            prefix += "任务草图（执行中可调整）：\n"
            for idx, item in enumerate(sketch[:8], 1):
                title = str((item or {}).get("title") or "")
                check = str((item or {}).get("check") or "")
                prefix += f"{idx}. {title}" + (f"｜验收：{check}" if check else "") + "\n"
        if route.get("needs_user") and route.get("question"):
            prefix += f"还缺：{route['question']}\n"
        try:
            auto_prefix = "自动 cdp " if route.get("browser") else "自动 "
            preview = self.cmd_pc_project(f"{auto_prefix}{goal}", event)
        except Exception as exc:  # noqa: BLE001
            return f"自动工程没建起来：{friendly_error(str(exc))}"
        # 把草图写进任务本身，执行时模型能看到；写失败不影响预览。
        match = re.search(r"job-\d{8}-\d{6}-[0-9a-f]{6}", str(preview or ""))
        if match and sketch:
            try:
                from .agent_runtime import JobStore
                data_dir = getattr(self.cfg, "data_dir", None)
                if data_dir is None:
                    data_dir = self.cfg.get("bot.data_dir", "data")
                store = JobStore(Path(data_dir))
                job = store.find(match.group(0))
                if job:
                    job["sketch"] = [
                        {"title": str((x or {}).get("title") or "")[:120],
                         "check": str((x or {}).get("check") or "")[:160]}
                        for x in sketch[:8]
                    ]
                    job["plan_hint"] = "；".join(
                        f"{i}. {x.get('title')}" + (f"（验收：{x.get('check')}）" if x.get("check") else "")
                        for i, x in enumerate(job["sketch"], 1)
                    )[:800]
                    store.save(job)
            except Exception as exc:  # noqa: BLE001
                log.debug("任务草图落盘失败，不影响执行：%s", exc)
        return prefix + preview

    def cmd_pc_answer(self, arg: str = "", event: Any = None) -> str:
        """`/答题`：读当前页面题目，出答案草稿；不填、不提交。"""
        if event is not None:
            if bool(getattr(event, "is_group", False)):
                return "答题草稿只在私聊里出；群里不读你的页面。"
            owner = int(getattr(self, "owner_qq", 0) or 0)
            if owner and int(getattr(event, "user_id", 0) or 0) != owner:
                return "这个只认主人。"
        raw = str(arg or "").strip()
        via = "auto"
        if raw.lower().startswith(("cdp ", "用cdp ", "用 cdp ")):
            via = "cdp"
            raw = raw.split(" ", 1)[1].strip()
        try:
            from .toolkit import ToolKit
            toolkit = ToolKit.for_brain(self)
            result = toolkit.call("study.answer", {"title": raw, "via": via})
        except Exception as exc:  # noqa: BLE001
            log.warning("答题草稿失败：%s", exc)
            return f"答题草稿没出来：{friendly_error(str(exc))}"
        if not result.get("ok"):
            err = str(result.get("error") or "")
            if any(x in err.lower() for x in ("urlopen", "cdp", "页面", "读不到", "refused")):
                return ("答题草稿没出来：当前页面没读到。先把学习通页面打开、登录好，"
                        "再发 /答题；登录/验证码你来，我不碰。")
            return f"答题草稿没出来：{friendly_error(err or '页面读不到')}"
        try:
            from .study_assistant import render_study
            return str(result.get("message") or render_study(result))
        except Exception:  # noqa: BLE001
            return str(result.get("message") or "草稿出来了，但渲染失败，见 data/study_answers。")

    def cmd_pc_project(self, arg: str = "", event: Any = None) -> str:
        """`/工程`：项目预览入口；P0 只生成计划，不执行任何动作。

        不覆盖现有 `/任务`（写作任务）和 `/项目`（自改工程）：
        - `/工程 计划 <目标>` 建一个电脑工作项目，出任务图/验收/预算；
        - `/工程 列表` / `/工程 状态 <id>` 查看；
        - 没有子命令时，把整句当目标，仍然只出预览。
        """
        if event is not None:
            if bool(getattr(event, "is_group", False)):
                return "群里不出工程计划；要排工程，私聊我。"
            owner = int(getattr(self, "owner_qq", 0) or 0)
            if owner and int(getattr(event, "user_id", 0) or 0) != owner:
                return "这个只认主人。"
        raw = str(arg or "").strip()
        head, _, rest = raw.partition(" ")
        head_l = head.lower()
        try:
            from .project_stack import ProjectStack
            data_dir = getattr(self.cfg, "data_dir", None)
            if data_dir is None:
                data_dir = self.cfg.get("bot.data_dir", "data")
            stack = ProjectStack(Path(data_dir))
        except Exception as exc:  # noqa: BLE001
            log.warning("工程档案打不开：%s", exc)
            return f"工程档案打不开：{friendly_error(str(exc))}"

        if not raw or head_l in ("帮助", "help"):
            return (
                "工程命令：\n"
                "/工程 计划 <目标>   生成任务图和验收标准，只预览，不执行\n"
                "/工程 计划 CDP <目标> 页面目标用 CDP 流程规划（需先 /电脑 CDP 启动）\n"
                "/工程 列表          看最近的工程\n"
                "/工程 状态 <id>     看某个工程\n"
                "/工程 执行 <id>     预览宏步骤，不动手\n"
                "/工程 确认 <id>     真正执行；每步都要过验收\n"
                "/工程 继续 <id>     从暂停/等待处续跑\n"
                "/工程 自动 <目标>  通用自动任务：观察-决策-执行-验收，每轮一个动作\n"
                "/工程 自动确认 <id> 真正开跑自动任务\n"
                "/工程 自动继续 <id> 自动任务续跑\n"
                "/工程 自动状态 <id> 看自动任务进度/门/历史\n"
                "/工程 自动列表       看自动任务\n"
                "/工程 技能          看已验收技能库\n"
                "/工程 技能 复用 <id> 用技能回放新任务\n"
                "/工程 评测          跑 10 个端到端门禁用例\n"
                "/工程 轨迹 <id>     看检查点与最后动作\n"
                "/工程 暂停 <id>     暂停工程\n"
                "/工程 取消 <id>     取消工程\n"
                "执行会走原 PcPolicy/PcJournal；没有宏步骤的任务不会猜着跑。"
            )
        if head_l in ("执行", "run", "execute"):
            return self._cmd_pc_project_run(rest, event, confirmed=False)
        if head_l in ("确认", "confirm"):
            return self._cmd_pc_project_run(rest, event, confirmed=True)
        if head_l in ("继续", "resume"):
            return self._cmd_pc_project_run(rest, event, confirmed=True, resume=True)
        if head_l in ("自动", "auto", "autotask") or head_l.startswith(
                ("自动确认", "自动继续", "自动状态", "自动列表", "自动取消", "自动执行")
        ) or head_l in ("技能", "技能库", "评测", "轨迹"):
            return self._cmd_pc_auto(raw, event)
        if head_l in ("暂停", "pause"):
            project = stack.find(rest)
            if not project:
                return "没找到这个工程。"
            stack.set_status(project["project_id"], "paused")
            return f"工程 {project['project_id']} 已暂停。"
        if head_l in ("取消", "cancel"):
            project = stack.find(rest)
            if not project:
                return "没找到这个工程。"
            stack.set_status(project["project_id"], "cancelled")
            return f"工程 {project['project_id']} 已取消，已完成的产物不动。"
        if head_l in ("列表", "list"):
            return stack.list_text()
        if head_l in ("状态", "status", "查看"):
            return stack.status_text(rest)
        if head_l in ("计划", "新建", "plan", "create"):
            goal = rest.strip()
        else:
            goal = raw
        if not goal:
            return "要做什么：/工程 计划 把 Q4 资料整理成汇报 PPT"
        owner = int(getattr(self, "owner_qq", 0) or 0)
        if not owner and event is not None:
            owner = int(getattr(event, "user_id", 0) or 0)
        try:
            from .pc_procedures import compile_goal
            from .project_stack import infer_domain
            quick_tasks = compile_goal(goal, fileops=getattr(self, "pc_fileops", None), owner=owner)
            if not quick_tasks and infer_domain(goal) == "web":
                via = ""
                if goal.lower().startswith(("cdp ", "用cdp ", "用 cdp ")):
                    via = "cdp"
                    goal = goal.split(" ", 1)[1].strip()
                from .web_planner import build_task, plan_goal, render_plan
                page = None
                desktop = getattr(self, "pc_desktop", None)
                if desktop is not None:
                    try:
                        page = (desktop.cdp_info() if via == "cdp"
                                else desktop.page_info())
                    except Exception as exc:  # noqa: BLE001
                        log.debug("规划时读当前页面失败：%s", exc)
                plan = plan_goal(goal, getattr(self, "llm", None), page=page, via=via)
                if plan.get("ok"):
                    task = build_task(goal, plan, owner=owner)
                    project = stack.create(goal, owner=owner, tasks=[task])
                    return stack.render(project) + "\n\n" + render_plan(goal, plan)
                return (f"页面计划没生成：{plan.get('error') or '未知原因'}\n"
                        "可以直接给显式流程：/电脑 CDP 流程 打开 URL | 点击 文字 | 看到 文字；"
                        "或给出完整 https:// 链接后再 /工程 计划。")
            project = stack.create(goal, owner=owner, tasks=quick_tasks or None)
            return stack.render(project)
        except Exception as exc:  # noqa: BLE001
            log.warning("工程计划生成失败：%s", exc)
            return f"工程计划没生成：{friendly_error(str(exc))}"

    def _cmd_pc_auto(self, raw: str = "", event: Any = None) -> str:
        """`/工程 自动*`：通用观察-决策-执行-验收运行时。"""
        try:
            from .agent_runtime import AgentRuntime, JobStore, render_job
            from .toolkit import ToolKit
            data_dir = getattr(self.cfg, "data_dir", None)
            if data_dir is None:
                data_dir = self.cfg.get("bot.data_dir", "data")
            store = JobStore(Path(data_dir))
            runtime = AgentRuntime(
                store, ToolKit.for_brain(self),
                getattr(self, "pc_desktop", None), getattr(self, "llm", None),
            )
        except Exception as exc:  # noqa: BLE001
            log.warning("自动任务运行时接不上：%s", exc)
            return f"自动任务运行时接不上：{friendly_error(str(exc))}"

        text = str(raw or "").strip()
        head, _, tail = text.partition(" ")
        head_l = head.casefold()
        if head_l in ("技能", "技能库", "skills"):
            if not tail.strip():
                return runtime.skill_bank.render()
            sub, _, target = tail.partition(" ")
            if sub.casefold() in ("复用", "replay", "用") and target.strip():
                skill = runtime.skill_bank.get(target.strip())
                if not skill:
                    return "没找到这个技能。发 `/工程 技能` 看列表。"
                job = runtime.start(str(skill.get("goal_pattern") or skill.get("name")),
                                    mode=str(skill.get("mode") or "auto"),
                                    replay_skill_id=str(skill.get("skill_id")))
                return runtime.preview(job) + f"\n\n任务 ID：{job['job_id']}"
            return runtime.skill_bank.render()
        if head_l in ("轨迹", "timeline", "checkpoint"):
            job = store.find(tail.strip())
            if not job:
                return "没找到这个自动任务。"
            cp = runtime.checkpoints.load(str(job.get("job_id") or ""))
            lines = [render_job(job, limit=8)]
            if cp:
                lines.append("检查点：" + json.dumps(cp, ensure_ascii=False)[:500])
            return "\n".join(lines)
        if head_l in ("评测", "eval", "benchmark"):
            try:
                from .eval_suite import run_suite, render_suite
                result = run_suite()
                return render_suite(result)
            except Exception as exc:  # noqa: BLE001
                return f"评测没跑成：{friendly_error(str(exc))}"
        if head_l in ("自动", "auto", "autotask"):
            if not tail.strip():
                return ("自动任务：/工程 自动 <目标> 先建；"
                        "/工程 自动确认 <id> 开跑；/工程 自动继续 <id> 续跑。")
            sub, _, target = tail.partition(" ")
            sub_l = sub.casefold()
        else:
            sub = head_l[2:]
            sub_l = sub
            target = tail.strip()

        if sub_l in ("列表", "list", "ls"):
            rows = store.all()[:8]
            if not rows:
                return "还没有自动任务。发 `/工程 自动 <目标>` 建一个。"
            lines = ["最近的自动任务："]
            for item in rows:
                lines.append(f"· [{item.get('status')}] {item.get('goal')}"
                             f"（{item.get('job_id')}，第 {item.get('cycle')} 轮）")
            return "\n".join(lines)
        if sub_l in ("状态", "status", "看", "查看"):
            job = store.find(target)
            if not job:
                return "没找到这个自动任务。发 `/工程 自动列表` 看最近的。"
            return render_job(job)
        if sub_l in ("取消", "cancel"):
            job = store.find(target)
            if not job:
                return "没找到这个自动任务。"
            job["status"] = "cancelled"
            store.save(job)
            return f"自动任务 {job['job_id']} 已取消，已完成产物不动。"
        if sub_l in ("执行", "run", "预览", "preview"):
            job = store.find(target)
            if not job:
                return "没找到这个自动任务。"
            return str(runtime.run(job["job_id"], confirmed=False).get("message"))

        goal = target.strip() if sub_l in ("确认", "confirm", "继续", "resume") else tail.strip()
        if sub_l in ("确认", "confirm", "继续", "resume"):
            job = store.find(target)
            if not job:
                return "没找到这个自动任务。"
            try:
                report = runtime.run(
                    job["job_id"], confirmed=True,
                    resume=sub_l in ("继续", "resume"),
                )
            except Exception as exc:  # noqa: BLE001
                log.warning("自动任务执行异常：%s", exc)
                return f"自动任务跑的时候卡住了：{friendly_error(str(exc))}"
            body = render_job(store.get(job["job_id"]) or job)
            message = str(report.get("message") or "")
            if report.get("status") == "waiting_user":
                message += "\n处理完后发 /工程 自动继续 <id>；门不会自己过。"
            elif report.get("status") == "paused":
                message += "\n想接着跑发 /工程 自动继续 <id>。"
            return body + ("\n" + message if message else "")

        # 新任务
        mode = "auto"
        low = goal.casefold()
        if low.startswith(("cdp ", "用cdp ", "用 cdp ")):
            mode = "cdp"
            goal = goal.split(" ", 1)[1].strip()
        if not goal:
            return "要做什么：/工程 自动 打开学习通，进入计算机网络作业并保存草稿"
        try:
            job = runtime.start(goal, mode=mode)
        except Exception as exc:  # noqa: BLE001
            return f"自动任务建不起来：{friendly_error(str(exc))}"
        return runtime.preview(job) + f"\n\n任务 ID：{job['job_id']}"

    def _cmd_pc_project_run(self, target: str, event: Any = None, *,
                            confirmed: bool = False, resume: bool = False,
                            max_steps: int = 0) -> str:
        """`/工程 执行/确认/继续`：预览或真正跑；只用现有 PC 权限层。

        `max_steps` 给自主意识用：只跑一小步就停，避免她一口气把整个工程跑完。
        """
        if event is not None:
            if bool(getattr(event, "is_group", False)):
                return "群里不跑工程；要跑私聊我。"
            owner = int(getattr(self, "owner_qq", 0) or 0)
            if owner and int(getattr(event, "user_id", 0) or 0) != owner:
                return "这个只认主人。"
        try:
            from .goal_runner import ProjectRunner, render_report
            from .pc_bridge import PcBridge
            from .pc_verify import DesktopVerifier
            from .project_stack import ProjectStack
            data_dir = getattr(self.cfg, "data_dir", None)
            if data_dir is None:
                data_dir = self.cfg.get("bot.data_dir", "data")
            stack = ProjectStack(Path(data_dir))
        except Exception as exc:  # noqa: BLE001
            return f"执行器接不上：{friendly_error(str(exc))}"
        project = stack.find(str(target or "").strip())
        if not project:
            return "没找到这个工程。发 `/工程 列表` 看最近的。"
        bridge = PcBridge(getattr(self, "pc_fileops", None), getattr(self, "pc_desktop", None))
        runner = ProjectRunner(
            stack, bridge,
            base_dir=Path(getattr(self, "root_dir", Path.cwd())),
            verifier=DesktopVerifier(getattr(self, "pc_desktop", None)),
        )
        try:
            report = runner.run(
                project["project_id"], confirmed=confirmed, resume=resume,
                max_steps=max_steps,
            )
        except Exception as exc:  # noqa: BLE001
            log.warning("工程执行异常：%s", exc)
            return f"工程跑的时候卡住了：{friendly_error(str(exc))}"
        if report.get("status") == "preview":
            return str(report.get("message") or runner.preview(project["project_id"]))
        head = render_report(report)
        if report.get("status") == "waiting_user":
            head += "\n处理完后发 /工程 继续 <id>；人工门和需确认的动作不会自己过。"
        elif report.get("status") == "paused":
            head += "\n想接着跑发 /工程 继续 <id>。"
        elif report.get("status") == "failed":
            head += "\n停在具体失败步骤，先看 /工程 状态 <id> 或审计，不会自动重跑。"
        return head

    def pc_intent_reply(self, text: str) -> str | None:
        """把明确的电脑任务句接到文件管家；只出计划/只读，不直接写。

        只处理少数高确定性的说法，避免把“我想整理心情”当电脑任务。
        """
        raw = str(text or "").strip()
        if not raw:
            return None
        quick = raw.strip().strip("。！!，, ")
        if quick in PC_QUICK_CONFIRM:
            result = self.cmd_pc_confirm()
            return result if result is not None else "现在没有等我动手的电脑计划。"
        if quick in PC_QUICK_CANCEL:
            result = self.cmd_pc_cancel()
            return result if result is not None else "现在没有排队的电脑任务。"
        if re.search(r"(整理|收拾|归档|归类).{0,6}(桌面|桌面文件)", raw):
            return self.cmd_pc_tidy_desktop()
        if re.search(r"(整理|收拾|归档|归类).{0,6}(下载|下载文件)", raw):
            return self.cmd_pc_tidy_downloads()
        if re.search(r"(撤销|恢复).{0,4}(刚才|上一次|上一步|整理)", raw):
            return self.cmd_pc_undo()
        if re.search(r"(找|搜|查找).{0,8}(文件|文件夹)", raw):
            keyword = re.sub(r".*(找|搜|查找)", "", raw)
            keyword = re.sub(r"(帮我|帮忙|一下|文件|文件夹|叫|名字|是|吧|。|，|,|！|!|？|\?)", "", keyword)
            keyword = keyword.strip()
            if keyword:
                return self.cmd_pc_find(keyword)
        return None

    def pc_watch_tick(self, now: datetime | None = None) -> dict[str, Any]:
        """后台只读巡检：刷新缓存、记录信号变化；不发消息、不调模型。"""
        world = getattr(self, "pc_world", None)
        if world is None:
            return {"ok": False, "reason": "no_pc_world"}
        if not world.enabled():
            return {"ok": False, "reason": "disabled"}
        try:
            snap = world.snapshot(force=True)
            alerts = world.alerts(snap)
        except Exception as exc:  # noqa: BLE001
            log.debug("pc_watch 失败：%s", exc)
            return {"ok": False, "reason": type(exc).__name__}
        last = getattr(self, "_pc_alerts_last", None)
        if alerts != last:
            self._pc_alerts_last = alerts
            if alerts:
                log.info("电脑世界信号：%s", "；".join(alerts))
        due: dict[str, Any] = {"count": 0}
        ops = getattr(self, "pc_fileops", None)
        if ops is not None:
            try:
                due = ops.expired_trash(days=7, limit=50)
                if int(due.get("count") or 0):
                    # 只记日志和状态，不主动发 QQ；用户发 /隔离 清理 预览 自己看。
                    log.info("隔离区有 %s 个满 7 天的文件，等主人确认清理",
                             due.get("count"))
            except Exception as exc:  # noqa: BLE001
                log.debug("隔离到期检查失败：%s", exc)
        return {"ok": True, "alerts": alerts, "as_of": snap.get("as_of"),
                "trash_due": int(due.get("count") or 0)}
