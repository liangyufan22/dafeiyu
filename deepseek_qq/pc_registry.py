# -*- coding: utf-8 -*-
"""PC 能力目录（2026-11-18，v0.2）。

这里登记"她将来能对电脑做什么"，实现层按 `id` 注册；
权限层按 `level` 判断，界面层按 `available` 显示"已接/未接"。
2026-11-18 v0.2 第一段：文件 L0 查询与 L1 可逆动作已接；L2 隔离区已接，按用户 2026-11-19 指令改为 L1 自动；L3 仍未接。

层级约定：
- L0 只读：看世界、看审计、看指标，永不需要确认；
- L1 可逆：新建、复制、移动、重命名到白名单目录，可撤销；
- L2 破坏可恢复：删除到回收站、覆盖前备份，需要确认；
- L3 系统级：服务、计划任务、注册表、驱动、防火墙、UAC，默认关闭；
- L4 完全托管：桌面输入、任意命令、系统级写操作；必须 allow_l4 显式开启，全部审计，永久删除/密码/支付/绕过权限不接。
"""

from __future__ import annotations

from typing import Any

CAPS: dict[str, dict[str, Any]] = {
    "pc.world.read": {
        "title": "电脑世界卡",
        "desc": "只读汇总前台窗口、窗口数、桌面/下载计数、磁盘和内存。",
        "level": "L0",
        "owner": "pc",
        "available": True,
    },
    "pc.journal.read": {
        "title": "审计查询",
        "desc": "读 data/pc/journal.jsonl，看她做过什么、谁批准的。",
        "level": "L0",
        "owner": "pc",
        "available": True,
    },
    "task.gate": {
        "title": "任务/玩笑门",
        "desc": "判断一句话是任务、玩笑还是闲聊；只分类，不执行。",
        "level": "L0",
        "owner": "dialog",
        "available": True,
    },
    "sys.metrics": {
        "title": "系统指标",
        "desc": "CPU、内存、磁盘、进程数等只读指标。",
        "level": "L0",
        "owner": "pc",
        "available": True,
    },
    "file.list": {
        "title": "列目录",
        "desc": "在白名单根下列目录，默认不递归、不读内容。",
        "level": "L0",
        "owner": "pc",
        "available": True,
    },
    "file.search": {
        "title": "找文件",
        "desc": "按文件名/扩展名在白名单根下搜索。",
        "level": "L0",
        "owner": "pc",
        "available": True,
    },
    "file.read": {
        "title": "读文本",
        "desc": "读白名单内的文本/代码/日志，限 2MB、12000 字，敏感路径拒绝。",
        "level": "L0",
        "owner": "pc",
        "available": True,
    },
    "file.hash": {
        "title": "文件指纹",
        "desc": "算 md5/sha256，用于去重和审计，不读内容语义。",
        "level": "L0",
        "owner": "pc",
        "available": True,
    },
    "file.organize_plan": {
        "title": "整理预演",
        "desc": "扫描目录并按分类生成移动清单，不执行。",
        "level": "L0",
        "owner": "pc",
        "available": True,
    },
    "file.copy": {
        "title": "复制",
        "desc": "白名单内复制单文件，冲突时拒绝覆盖。",
        "level": "L1",
        "owner": "pc",
        "available": True,
    },
    "file.move": {
        "title": "移动/重命名",
        "desc": "白名单内移动或重命名，保留原路径记录以便撤销。",
        "level": "L1",
        "owner": "pc",
        "available": True,
    },
    "file.rename": {
        "title": "重命名",
        "desc": "只改文件/目录名字，不换目录；和移动共用撤销清单。",
        "level": "L1",
        "owner": "pc",
        "available": True,
    },
    "file.mkdir": {
        "title": "新建目录",
        "desc": "在白名单根下新建目录。",
        "level": "L1",
        "owner": "pc",
        "available": True,
    },
    "file.write": {
        "title": "新建文本",
        "desc": "在白名单内新建 UTF-8 文本文件，限 2MB；只新建，不覆盖已有文件。",
        "level": "L1",
        "owner": "pc",
        "available": True,
    },
    "file.append": {
        "title": "追加文本",
        "desc": "向白名单内已有 UTF-8 文本追加内容，限 2MB；追加前快照，可撤销。",
        "level": "L1",
        "owner": "pc",
        "available": True,
    },
    "file.overwrite": {
        "title": "覆盖文本",
        "desc": "覆盖白名单内已有 UTF-8 文本，限 2MB；覆盖前快照，撤销不会覆盖后续改动。",
        "level": "L1",
        "owner": "pc",
        "available": True,
    },
    "file.undo": {
        "title": "撤销文件动作",
        "desc": "按 manifest 反向移动/恢复，只撤自己做过的事。",
        "level": "L1",
        "owner": "pc",
        "available": True,
    },
    "file.trash": {
        "title": "移入隔离区",
        "desc": "把单文件移入 data/pc/trash，不永久删除；L1 自动，至少 7 天内可恢复。",
        "level": "L1",
        "owner": "pc",
        "available": True,
    },
    "file.restore": {
        "title": "从隔离区恢复",
        "desc": "按 manifest 把隔离文件恢复到原路径；不覆盖原位置。",
        "level": "L1",
        "owner": "pc",
        "available": True,
    },
    "file.trash_clean": {
        "title": "清理到期隔离",
        "desc": "列出满 7 天的隔离文件；显式确认后移入系统回收站，不永久删除。",
        "level": "L2",
        "owner": "pc",
        "available": True,
    },
    "file.archive": {
        "title": "压缩/归档",
        "desc": "把白名单内单文件或目录压成 zip，不覆盖，可撤销。",
        "level": "L1",
        "owner": "pc",
        "available": True,
    },
    "app.launch": {
        "title": "打开应用",
        "desc": "从常见应用白名单启动；不执行任意命令。",
        "level": "L1",
        "owner": "pc",
        "available": True,
    },
    "browser.open": {
        "title": "打开网页",
        "desc": "打开显式给出的 http/https 网址；只走默认浏览器，不接 file/javascript，不碰账号密码。",
        "level": "L1",
        "owner": "pc",
        "available": True,
    },
    "app.focus": {
        "title": "切换窗口",
        "desc": "按标题关键词把窗口切到前台；找不到就不动。",
        "level": "L2",
        "owner": "pc",
        "available": True,
    },
    "app.close": {
        "title": "关闭应用",
        "desc": "按进程名关闭应用；可能丢未保存内容，只在主人显式命令时执行并记审计。",
        "level": "L2",
        "owner": "pc",
        "available": True,
    },
    "ui.inspect": {
        "title": "界面观察",
        "desc": "列窗口、前台标题、屏幕尺寸，只读。",
        "level": "L0",
        "owner": "pc",
        "available": True,
    },
    "ui.screenshot": {
        "title": "屏幕截图",
        "desc": "截当前屏幕存到 data/computer，返回路径；只在主人私聊触发。",
        "level": "L0",
        "owner": "pc",
        "available": True,
    },
    "ui.observe": {
        "title": "看屏幕画面",
        "desc": "截图后用视觉模型和 OCR 读画面；只主人私聊，黑屏不读，不碰密码/支付窗口。",
        "level": "L0",
        "owner": "pc",
        "available": True,
    },
    "ui.click": {
        "title": "鼠标点击",
        "desc": "按屏幕坐标左键/右键/双击；坐标越界拒绝，全部审计。",
        "level": "L2",
        "owner": "pc",
        "available": True,
    },
    "ui.move": {
        "title": "鼠标移动",
        "desc": "把鼠标移到指定屏幕坐标；不点击，坐标越界拒绝，全部审计。",
        "level": "L2",
        "owner": "pc",
        "available": True,
    },
    "ui.drag": {
        "title": "鼠标拖拽",
        "desc": "按住左/右键从起点拖到终点；起终点越界拒绝，全部审计。",
        "level": "L2",
        "owner": "pc",
        "available": True,
    },
    "ui.type": {
        "title": "界面输入",
        "desc": "向当前前台窗口输入文本；不主动读剪贴板内容。",
        "level": "L2",
        "owner": "pc",
        "available": True,
    },
    "ui.hotkey": {
        "title": "快捷键",
        "desc": "按下白名单内组合键（复制/粘贴/保存/切换等）。",
        "level": "L2",
        "owner": "pc",
        "available": True,
    },
    "ui.scroll": {
        "title": "滚动",
        "desc": "在当前鼠标位置上下滚动。",
        "level": "L2",
        "owner": "pc",
        "available": True,
    },
    "ui.window": {
        "title": "窗口布局",
        "desc": "按标题找窗口，左/右半屏、上半/下半、最大化/最小化/还原/居中；可逆，不关窗。",
        "level": "L2",
        "owner": "pc",
        "available": True,
    },
    "ui.snapshot": {
        "title": "界面树快照",
        "desc": "读 Windows UIA 树，返回 snapshot_id 和元素 ref；只读、不抢焦点。",
        "level": "L2",
        "owner": "pc",
        "available": True,
    },
    "ui.see": {
        "title": "场景图观察",
        "desc": "UIA + 可选 OCR，返回带编号的元素表；只读，不点。",
        "level": "L2",
        "owner": "pc",
        "available": True,
    },
    "ui.page": {
        "title": "读网页页面",
        "desc": "从前台浏览器 UIA 读标题、地址栏和可见文字；只读，不点、不输入；地址栏凭据会被抹掉。",
        "level": "L2",
        "owner": "pc",
        "available": True,
    },
    "ui.page_click": {
        "title": "点页面文字",
        "desc": "按页面可见文字找唯一元素再点击；同名多匹配、密码框都拒绝。",
        "level": "L2",
        "owner": "pc",
        "available": True,
    },
    "ui.page_type": {
        "title": "填页面输入框",
        "desc": "按标签找唯一输入框填值；密码框、多匹配、找不到都拒绝。",
        "level": "L2",
        "owner": "pc",
        "available": True,
    },
    "browser.flow": {
        "title": "页面流程",
        "desc": "按显式脚本顺序打开/点击/填写/等待；最多 20 步，任一步失败就停；可指定 via=cdp。",
        "level": "L2",
        "owner": "pc",
        "available": True,
    },
    "browser.cdp": {
        "title": "浏览器调试协议",
        "desc": "本机 CDP：读页面、导航、按文字点击、按标签填写、保存页面读取；不读 cookie，不执行任意 JS；需先开调试浏览器。",
        "level": "L2",
        "owner": "pc",
        "available": True,
    },
    "ui.act": {
        "title": "元素动作",
        "desc": "按快照 ref 点击/输入/展开/选择；快照过期或同名多匹配时拒绝。",
        "level": "L2",
        "owner": "pc",
        "available": True,
    },
    "ui.click_ref": {
        "title": "按场景编号操作",
        "desc": "按 ui.see 场景图 ref 操作；不接收屏幕坐标，密码框拒绝。",
        "level": "L2",
        "owner": "pc",
        "available": True,
    },
    "ui.clipboard": {
        "title": "剪贴板",
        "desc": "读/写剪贴板文本，限 4000 字，只接文本，不把内容写审计。",
        "level": "L2",
        "owner": "pc",
        "available": True,
    },
    "office.excel": {
        "title": "Excel 单元格",
        "desc": "打开工作簿读/写单元格并保存；路径过 PcPolicy，禁宏。",
        "level": "L2",
        "owner": "pc",
        "available": True,
    },
    "office.word": {
        "title": "Word 查找替换",
        "desc": "打开文档读取/查找替换并保存；路径过 PcPolicy，禁宏。",
        "level": "L2",
        "owner": "pc",
        "available": True,
    },
    "sys.service": {
        "title": "系统服务",
        "desc": "查看/启停服务；默认关闭，需 L3 显式开启。",
        "level": "L3",
        "owner": "pc",
        "available": True,
    },
    "sys.registry": {
        "title": "注册表",
        "desc": "读写 HKCU 指定键；HKLM/驱动/防火墙不接。",
        "level": "L3",
        "owner": "pc",
        "available": True,
    },
    "sys.power": {
        "title": "电源",
        "desc": "锁屏/睡眠/重启/关机；重启和关机默认延迟 30 秒，可取消。",
        "level": "L3",
        "owner": "pc",
        "available": True,
    },
    "sys.shell": {
        "title": "执行命令",
        "desc": "L4 完全托管：执行主人明确给出的命令，带超时、审计和灾难命令黑名单；不接密码/支付/永久删除。",
        "level": "L4",
        "owner": "pc",
        "available": True,
    },
}


def get(cap: str) -> dict[str, Any] | None:
    """按 id 取能力；未知返回 None。"""
    return CAPS.get(str(cap or "").strip())


def all() -> list[dict[str, Any]]:
    """所有能力，按 level + id 排序，方便面板展示。"""
    return [dict(item, id=key) for key, item in sorted(CAPS.items(), key=lambda kv: (kv[1]["level"], kv[0]))]


def ids() -> list[str]:
    return sorted(CAPS)


def by_level(level: str) -> list[dict[str, Any]]:
    want = str(level or "").strip().upper()
    return [item for item in all() if item["level"] == want]


def available() -> list[dict[str, Any]]:
    return [item for item in all() if item.get("available")]


def summarize() -> dict[str, Any]:
    """给面板/提示词用的轻量统计。"""
    rows = all()
    counts: dict[str, int] = {}
    for item in rows:
        counts[item["level"]] = counts.get(item["level"], 0) + 1
    return {
        "total": len(rows),
        "available": sum(1 for item in rows if item.get("available")),
        "levels": counts,
    }
