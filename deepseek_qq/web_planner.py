# -*- coding: utf-8 -*-
"""P7 页面目标规划器（2026-11-19）。

把“打开学习通，进计算机网络作业”这种目标，变成一条可预览的页面流程：
- 只允许 open/click/type/wait 四种动作；
- 网址只能来自用户目标或已知站点别名，避免模型编 URL；
- 密码框一律拒绝；
- 输出仍是“计划”，必须再走 /工程 确认 才执行。

它不回答作业、不自动提交、不处理验证码。模型只负责提出步骤，确定性校验负责拒绝乱来。
"""

from __future__ import annotations

import json
import logging
import re
from typing import Any
from urllib.parse import urlsplit

from .browser_flow import MAX_ACTIONS, parse_script
from .goal_stack import GoalTask, MacroStep, new_task
from .llm import parse_json

log = logging.getLogger(__name__)

MAX_PLAN_ACTIONS = min(12, MAX_ACTIONS)

# 只认这些明确站点；没给网址、又不在表里，就要求主人补网址。
SITE_ALIASES: dict[str, tuple[str, ...]] = {
    "学习通": ("chaoxing.com", "chaoxing.com"),
    "超星": ("chaoxing.com",),
    "学习通网页": ("chaoxing.com",),
    "b站": ("bilibili.com",),
    "哔哩哔哩": ("bilibili.com",),
    "github": ("github.com",),
    "知乎": ("zhihu.com",),
    "小红书": ("xiaohongshu.com",),
    "qq邮箱": ("mail.qq.com",),
    "邮箱": ("mail.qq.com", "mail.163.com"),
    "淘宝": ("taobao.com",),
    "京东": ("jd.com",),
}

PASSWORD_WORDS = ("密码", "password", "passwd", "口令")
SUBMIT_WORDS = ("提交", "交卷", "submit", "确认提交", "保存并提交")


def _host(url: str) -> str:
    try:
        return (urlsplit(url).hostname or "").lower()
    except ValueError:
        return ""


def _urls_in(text: str) -> list[str]:
    return re.findall(r"https?://[^\s，。；;、）)]+", str(text or ""), re.I)


def _allowed_hosts(goal: str) -> set[str]:
    hosts: set[str] = set()
    for url in _urls_in(goal):
        host = _host(url)
        if host:
            hosts.add(host)
            if host.startswith("www."):
                hosts.add(host[4:])
            parts = host.split(".")
            if len(parts) >= 3:
                hosts.add(".".join(parts[-2:]))
    low = str(goal or "").casefold()
    for name, aliases in SITE_ALIASES.items():
        if name.casefold() in low:
            hosts.update(aliases)
    return hosts


def _allowed_host(host: str, allowed: set[str]) -> bool:
    host = str(host or "").lower()
    if not host:
        return False
    for item in allowed:
        if host == item or host.endswith("." + item):
            return True
    return False


def _clean_action(raw: Any) -> dict[str, str] | None:
    if not isinstance(raw, dict):
        return None
    kind = str(raw.get("kind") or "").strip().lower()
    if kind in ("open", "打开", "打开网址"):
        url = str(raw.get("url") or "").strip()
        if not url:
            return None
        return {"kind": "open", "url": url}
    if kind in ("click", "点击", "点"):
        text = str(raw.get("text") or "").strip()
        if not text or len(text) > 120:
            return None
        return {"kind": "click", "text": text}
    if kind in ("type", "输入", "填"):
        label = str(raw.get("label") or "").strip()
        text = str(raw.get("text") or "").strip()
        if not label or not text or len(text) > 2000:
            return None
        return {"kind": "type", "label": label, "text": text}
    if kind in ("wait", "看到", "等待"):
        text = str(raw.get("text") or "").strip()
        if not text or len(text) > 200:
            return None
        return {"kind": "wait", "text": text}
    return None


def validate_plan(raw: Any, goal: str, *, via: str = "") -> dict[str, Any]:
    """把模型输出变成受限动作列表；任何不确定都返回 ok=False。"""
    if not isinstance(raw, dict):
        return {"ok": False, "error": "模型没有返回 JSON 对象"}
    if raw.get("ok") is False:
        return {"ok": False, "error": str(raw.get("reason") or "模型说这目标做不了")[:200]}
    rows = raw.get("actions")
    if not isinstance(rows, list) or not rows:
        return {"ok": False, "error": "计划没有动作"}
    if len(rows) > MAX_PLAN_ACTIONS:
        return {"ok": False, "error": f"页面计划最多 {MAX_PLAN_ACTIONS} 步"}
    actions: list[dict[str, str]] = []
    allowed = _allowed_hosts(goal)
    for index, row in enumerate(rows, 1):
        action = _clean_action(row)
        if not action:
            return {"ok": False, "error": f"第 {index} 步动作不合法"}
        if action["kind"] == "open":
            host = _host(action["url"])
            if not host or not _allowed_host(host, allowed):
                return {"ok": False,
                        "error": f"第 {index} 步网址不在目标/已知站点白名单里：{host or action['url'][:60]}"}
            if urlsplit(action["url"]).username or urlsplit(action["url"]).password:
                return {"ok": False, "error": f"第 {index} 步网址带账号密码，拒绝"}
        if action["kind"] == "type":
            low = (action["label"] + " " + action["text"]).casefold()
            if any(word in low for word in PASSWORD_WORDS):
                return {"ok": False, "error": f"第 {index} 步涉及密码，拒绝自动填写"}
        actions.append(action)

    # 先做一次静态语法检查，保证执行层能认。
    try:
        script = " | ".join(
            f"打开 {a['url']}" if a["kind"] == "open" else
            f"点击 {a['text']}" if a["kind"] == "click" else
            f"输入 {a['label']}={a['text']}" if a["kind"] == "type" else
            f"看到 {a['text']}"
            for a in actions
        )
        parse_script(script)
    except ValueError as exc:
        return {"ok": False, "error": f"动作串不成流程：{exc}"}

    expect = str(raw.get("expect") or "").strip()
    if not expect:
        waits = [a["text"] for a in actions if a["kind"] == "wait"]
        expect = waits[-1] if waits else ""
    if not expect:
        return {"ok": False, "error": "缺少最终验收文字（expect）"}
    if len(expect) > 200:
        return {"ok": False, "error": "最终验收文字太长"}
    if not any(a["kind"] == "open" for a in actions):
        return {"ok": False, "error": "页面计划至少要先打开一个网址"}
    return {"ok": True, "actions": actions, "expect": expect,
            "notes": str(raw.get("notes") or "")[:300], "via": via}


def _login_index(actions: list[dict[str, str]]) -> int:
    """找第一个“登录/登陆/sign in”动作；找不到返回 -1。"""
    for index, action in enumerate(actions):
        text = str(action.get("text") or "").casefold()
        if action.get("kind") == "click" and any(
                word in text for word in ("登录", "登陆", "sign in", "log in", "login")):
            return index
        if action.get("kind") == "wait" and any(
                word in text for word in ("登录页", "扫码登录", "sign in", "login")):
            return index
    return -1


def _login_wait(action: dict[str, str]) -> bool:
    if action.get("kind") != "wait":
        return False
    text = str(action.get("text") or "").casefold()
    return any(word in text for word in ("登录", "登陆", "扫码", "sign in", "login"))


def _submit_index(actions: list[dict[str, str]]) -> int:
    """找第一个提交动作；返回下标，找不到 -1。"""
    for index, action in enumerate(actions):
        if action.get("kind") != "click":
            continue
        text = str(action.get("text") or "").casefold()
        if any(word in text for word in SUBMIT_WORDS):
            return index
    return -1


def _flow_step(step_id: str, title: str, actions: list[dict[str, str]],
               via: str, verify: dict[str, Any]) -> MacroStep:
    return MacroStep(
        id=step_id, title=title, cap="browser.flow",
        args={"actions": actions, "via": via}, level="L2", verify=dict(verify),
    )


def build_task(goal: str, plan: dict[str, Any], *, owner: int = 0,
               gate_login: bool = True) -> GoalTask:
    """把通过校验的计划包成任务；登录和提交前各切一道人工门。"""
    actions = plan.get("actions") or []
    expect = str(plan.get("expect") or "")
    via = str(plan.get("via") or "")
    verify = {"type": "page_text_contains", "text": expect, "wait_seconds": 10}
    if via == "cdp":
        verify["cdp"] = True

    steps: list[MacroStep] = []
    remaining = list(actions)
    title = "页面流程"

    # 1) 登录门：到点击登录为止；不把“等二维码”留到登录后。
    cut = _login_index(remaining) if gate_login else -1
    if cut >= 0:
        before = [a for a in remaining[:cut + 1] if not _login_wait(a)]
        after = [a for a in remaining[cut + 1:] if not _login_wait(a)]
        if before and after:
            steps.append(_flow_step(
                "s1", f"打开登录页（{len(before)} 步）", before, via,
                {"type": "manual",
                 "detail": "确认登录页已打开；登录完成后发 /工程 继续"},
            ))
            remaining = after
            title = "页面流程（含登录门）"

    # 2) 提交门：提交动作本身放到人工门之后；门前的动作先跑完让你检查。
    submit = _submit_index(remaining)
    if submit >= 0:
        before = remaining[:submit]
        after = remaining[submit:]
        if before and after:
            steps.append(_flow_step(
                f"s{len(steps) + 1}", f"提交前草稿（{len(before)} 步）", before, via,
                {"type": "manual",
                 "detail": "检查页面填写/草稿；确认要提交后再发 /工程 继续"},
            ))
            remaining = after
        elif after:
            # 登录后马上就是提交、没有草稿动作：单独插一道空人工门。
            steps.append(MacroStep(
                id=f"s{len(steps) + 1}", title="提交前确认", kind="human_gate",
                verify={},
            ))
            remaining = after
        if "提交门" not in title:
            title = title.replace("（含登录门）", "（含登录门、提交门）") \
                if "（含登录门）" in title else title + "（含提交门）"

    # 3) 最后一段：如果前面没有切出人工门，就整段执行；否则是登录/提交后的动作。
    if remaining:
        steps.append(_flow_step(
            f"s{len(steps) + 1}", f"最后流程（{len(remaining)} 步）", remaining, via,
            verify,
        ))

    # 兜底：所有计划动作都被门吃掉时，至少保留完整流程，不能变成空任务。
    if not steps:
        steps.append(_flow_step("s1", f"页面流程（{len(actions)} 步）", actions, via, verify))

    task = new_task(
        goal, owner=owner, title=title, steps=[step.to_dict() for step in steps],
        success_criteria=[dict(verify)],
        budget=None,
    )
    task.task_id = "t1"
    return task



def _prompt(goal: str, page: dict[str, Any] | None) -> list[dict[str, str]]:
    allowed = sorted(_allowed_hosts(goal))
    context = ""
    if isinstance(page, dict) and page.get("ok"):
        context = (f"\n当前页面：{str(page.get('title') or '')[:80]}"
                   f"\n当前地址：{str(page.get('url') or '')[:200]}"
                   f"\n页面文字：{str(page.get('text') or '')[:800]}")
    aliases = "、".join(sorted(SITE_ALIASES))
    return [
        {"role": "system", "content": (
            "你是电脑页面流程规划器。只输出一个 JSON 对象，不要解释。\n"
            "格式：{\"ok\":true,\"actions\":[...],\"expect\":\"页面最终必须出现的文字\","
            "\"notes\":\"可选\"}；做不了就 {\"ok\":false,\"reason\":\"...\"}。\n"
            "动作只允许：{\"kind\":\"open\",\"url\":\"http(s)网址\"}、"
            "{\"kind\":\"click\",\"text\":\"可见文字\"}、"
            "{\"kind\":\"type\",\"label\":\"输入框标签\",\"text\":\"内容\"}、"
            "{\"kind\":\"wait\",\"text\":\"等待出现的文字\"}。\n"
            f"最多 {MAX_PLAN_ACTIONS} 步，第一动作必须是 open。\n"
            "网址只能来自用户目标里的 URL 或已知站点；不允许编造网址。"
            f"已知站点：{aliases}。\n"
            "不要规划密码、验证码、支付、自动提交；不确定就 ok:false。"
            "不要写作业答案，只规划页面导航。"
        )},
        {"role": "user", "content": (
            f"目标：{goal[:500]}"
            f"\n白名单 host：{', '.join(allowed) if allowed else '无（目标里没有网址，必须 ok:false）'}"
            f"{context}"
        )},
    ]


def plan_goal(goal: str, llm: Any, *, page: dict[str, Any] | None = None,
              via: str = "") -> dict[str, Any]:
    """让模型提出计划，再经确定性校验；任何一步不合规都拒绝。"""
    raw_goal = str(goal or "").strip()
    if not raw_goal:
        return {"ok": False, "error": "目标是空的"}
    if not _allowed_hosts(raw_goal):
        return {"ok": False, "error": "目标里没有可识别的网址；请给出 https:// 开头的链接，"
                                      "或说明是学习通/B站/GitHub 等已知站点"}
    if llm is None or not hasattr(llm, "chat"):
        return {"ok": False, "error": "模型没接上，不能做目标规划；可直接用 /电脑 CDP 流程"}
    messages = _prompt(raw_goal, page)
    try:
        raw = llm.chat(messages, purpose="task", json_mode=True,
                       temperature=0.2, max_tokens=900, timeout=35)
    except TypeError:
        raw = llm.chat(messages, purpose="task", json_mode=True,
                       temperature=0.2, max_tokens=900)
    except Exception as exc:  # noqa: BLE001
        log.warning("页面规划模型调用失败：%s", exc)
        return {"ok": False, "error": f"模型调用失败：{exc}"}
    data = parse_json(str(raw or ""))
    if not data:
        return {"ok": False, "error": "模型没给出合法 JSON"}
    return validate_plan(data, raw_goal, via=via)


def render_plan(goal: str, plan: dict[str, Any]) -> str:
    if not plan.get("ok"):
        return f"页面计划没生成：{plan.get('error') or '未知原因'}"
    lines = [f"【页面计划】{goal[:80]}", "只出计划，未执行。"]
    for index, action in enumerate(plan.get("actions") or [], 1):
        kind = action.get("kind")
        if kind == "open":
            body = action.get("url")
        elif kind == "click":
            body = action.get("text")
        elif kind == "type":
            body = f"{action.get('label')}={action.get('text')}"
        else:
            body = action.get("text")
        lines.append(f"{index}. {kind}：{body}")
    lines.append(f"最终验收：页面出现「{plan.get('expect')}」")
    if plan.get("notes"):
        lines.append(f"备注：{plan['notes']}")
    if _login_index(plan.get("actions") or []) >= 0:
        lines.append("登录门：第一段只打开登录页；你登录完成后发 /工程 继续，才走后面的页面。")
    if _submit_index(plan.get("actions") or []) >= 0:
        lines.append("提交门：提交动作会拆到最后；先跑草稿并停下，你发 /工程 继续 才点提交。")
    lines.append("下一步：/工程 确认 <工程ID> 才执行；登录/验证码/提交前仍会停。")
    return "\n".join(lines)
