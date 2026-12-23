# -*- coding: utf-8 -*-
"""斜杠命令：/头像 /签名 /昵称 等

从 `brain.py` 拆出来的 mixin（纯搬家，逻辑没改）。`Brain` 继承它，
所以这里的每个方法仍然能直接用 `self.xxx` 访问别的模块里的能力。
要改功能就在这里改；别把方法搬回 brain.py——那边只留装配和核心状态。
"""

from __future__ import annotations

import logging
import random
import re
import time
from datetime import datetime, timedelta
from pathlib import Path
from typing import Any

from . import bili_url
from . import bili_pond
from .bili_voice import make_learn_reply, status_line, tool_summary
from . import aesthetic, curriculum, meme, web
from . import office
from .onebot import MessageEvent, OneBotError
from .persona import effective_interests, effective_traits, mood_sentence
from .web import WebError
log = logging.getLogger(__name__)
from .brain_util import (
    HELP_TEXT,
    clean_reply,
    clean_task_reply,
    compact_chat,
    compute_typing_delay,
    human_gap,
    in_quiet_hours,
    parse_iso,
    split_bubbles,
)
from . import safe_errors as _se  # 会说话（2026-11-15 第 15 批）


class BrainCommandsCore:
    """`/命令` 分发本体（969 行，暂不拆）。"""

    def _handle_command(self, text: str, event: MessageEvent | None = None) -> str | None:
        command, _, arg = text[1:].partition(" ")
        command = command.strip().lower()
        arg = arg.strip()

        # 主人明确要求删掉的能力：不再保留入口，也不解释成“权限没开”。
        if command in ("附身", "抢鼠标", "possess", "捣乱", "mischief",
                       "玩游戏", "玩一局", "play", "游戏"):
            return "这个功能已经删了。"
        # 身体：桌面大肥鱼能看、能陪、能睡；键鼠动作已按主人要求关闭。
        # 只认主人，群里不接；键鼠动作仍走 PcDesktop/PcPolicy/PcJournal。
        body_cmds = {"身体", "body", "偷看", "peek",
                     "醒来", "醒醒", "wake", "过来", "come", "回去", "靠边", "角落", "corner",
                     "桌宠", "pet", "摸摸", "摸头", "摸摸头", "抚摸", "pethead",
                     "求摸", "askpet", "ask_pet", "松手", "放开", "release",
                     "趴下", "冬眠", "body-sleep"}
        if command in body_cmds:
            if event is not None:
                is_owner = int(getattr(event, "user_id", 0) or 0) == int(getattr(self, "owner_qq", 0) or 0)
                if not is_owner or bool(getattr(event, "is_group", False)):
                    return "身体只认主人私聊。"
            body = getattr(self, "pet_body", None)
            if body is None:
                return "身体层还没接上。"
            if command in ("身体", "body"):
                if arg.strip() in ("决策", "日志", "decision", "decisions"):
                    return body.decisions_text()
                return body.describe()
            if command in ("桌宠", "pet"):
                sub = arg.strip().lower()
                if sub in ("开", "on", "show", "显示", "出来"):
                    result = body.set_visible(True)
                    return result.get("message") or ("开不了：%s" % (result.get("error") or "未知原因"))
                if sub in ("关", "off", "hide", "隐藏", "藏起来"):
                    result = body.set_visible(False)
                    return result.get("message") or ("关不了：%s" % (result.get("error") or "未知原因"))
                if sub in ("开关", "toggle", "切换"):
                    result = body.set_visible(not body.visible())
                    return result.get("message") or ("切不了：%s" % (result.get("error") or "未知原因"))
                if sub in ("过来", "come"):
                    result = body.come_here()
                    return result.get("message") or ("过不来：%s" % (result.get("error") or "未知原因"))
                if sub in ("回去", "靠边", "角落", "corner"):
                    result = body.go_corner()
                    return result.get("message") or ("回不去：%s" % (result.get("error") or "未知原因"))
                return body.presence_text()
            if command in ("摸摸", "摸头", "摸摸头", "抚摸", "pethead"):
                result = body.pet_head(source="qq")
                if not result.get("ok"):
                    return "摸不到：%s" % (result.get("error") or "未知原因")
                return result.get("message") or "摸到了，她动了一下。"
            if command in ("求摸", "askpet", "ask_pet"):
                result = body.maybe_ask_for_pet(force=True, reason="qq")
                if not result.get("ok"):
                    return "她开不了口：%s" % (result.get("error") or result.get("skipped") or "未知原因")
                return result.get("message") or "她这会儿没开口。"
            if command in ("偷看", "peek"):
                result = body.look(reason="主人让我看屏幕。")
                if not result.get("ok"):
                    return "没看成：%s" % (result.get("error") or "未知原因")
                return "看到了：%s" % (str(result.get("text") or "")[:500] or "（一片空白）")
            if command in ("松手", "放开", "release"):
                return body.release().get("message") or "松手了。"
            if command in ("过来", "come"):
                result = body.come_here()
                if not result.get("ok"):
                    return "过不来：%s" % (result.get("error") or "未知原因")
                return result.get("message") or "我挪到你手边了。"
            if command in ("回去", "靠边", "角落", "corner"):
                result = body.go_corner()
                if not result.get("ok"):
                    return "回不去：%s" % (result.get("error") or "未知原因")
                return result.get("message") or "我回角落待着了。"
            if command in ("趴下", "冬眠", "body-sleep"):
                return body.sleep().get("message") or "趴下了。"
            if command in ("醒来", "醒醒", "wake"):
                return body.wake().get("message") or "醒了。"

        if command in ("最小版", "minimal", "minpress"):
            try:
                from . import minimal_press as mp
            except Exception as exc:  # 导入失败也要说清
                return "最小版加载失败：%s" % exc
            if not arg:
                return "用法：/最小版 你好 ｜ /最小版 1+2*3 ｜ /最小版 今天吃啥吗"
            r = mp.handle(arg)
            if not r.ok:
                return "没处理成：%s" % r.text
            return "%s（route=%s steps=%s）" % (r.text, r.route, "→".join(r.steps))

        if command in ("笔记", "笔记页", "notes"):
            try:
                from .notes import NotesStore

                store = NotesStore()
                store.ensure()
                pages = sorted(store.root.glob("*.md"), key=lambda x: x.stat().st_mtime, reverse=True)
            except Exception as exc:  # noqa: BLE001
                return "笔记页读不出来：%s" % type(exc).__name__
            if not pages:
                return "笔记页还是空的"
            rows = ["笔记页 %s 张：" % len(pages)]
            for i, p in enumerate(pages[:10], 1):
                rows.append("%s. %s" % (i, p.stem))
            return chr(10).join(rows)
        if command in ("删笔记", "delnote"):
            title = arg.strip()
            if not title:
                return "要删哪一页？/删笔记 标题"
            try:
                from .notes import NotesStore

                gone = NotesStore().delete_page(title)
            except Exception as exc:  # noqa: BLE001
                return "删不掉：%s" % type(exc).__name__
            return "删掉了「%s」" % title if gone else "没有「%s」这一页" % title

        if command in ("课程", "课本", "教材", "学科", "curriculum"):
            stage = curriculum.detect_stage(arg)
            subject = curriculum.detect_subject(arg)
            if arg and (stage or subject):
                return curriculum.detail(stage, subject) or "课程库里没找到，试试 /课程 初中 数学"
            return curriculum.catalog(arg)
        if command in ("检查清单", "核对", "checklist", "核对清单"):
            from . import action_plan
            goal, _, body = arg.partition("|")
            src = body.strip() or goal.strip()
            if not src:
                return "格式：/检查清单 目标|攻略正文（正文省略则把目标当正文拆）"
            return action_plan.build_checklist(src, goal.strip())
        if command in ("拆片", "真假", "落地", "hype", "噱头"):
            from . import hype_check
            if not arg:
                return "格式：/真假 演示视频描述文字（我判断真落地还是概念噱头）"
            r = hype_check.judge(arg)
            ev = "；".join(r["evidence"][:5]) if r["evidence"] else "没抓到达标信号"
            return f"【{r['verdict']}】落地分 {r['score']}\n依据：{ev}"
        if command in ("清单", "攻略", "计划", "plan"):
            from . import action_plan
            goal, _, body = arg.partition("|")
            src = body.strip() or goal.strip()
            if not src:
                return "格式：/清单 目标|攻略正文（正文省略则把目标当正文拆）"
            return action_plan.build_plan(src, goal.strip())
        if command in ("help", "帮助", "?", "？"):
            return HELP_TEXT
        if command in ("表格", "excel", "xlsx"):
            title, header, rows = self._parse_table_arg(arg)
            if not rows:
                return "格式：/表格 标题|列1,列2|第一行数据,第二行数据（用 | 分组，逗号分列）"
            try:
                path = office.make(
                    {"type": "xlsx", "title": title,
                     "sheets": [{"name": "Sheet1", "header": header, "rows": rows}]},
                    self.office_dir,
                )
            except office.OfficeError as exc:
                return f"表格没做出来：{exc}"
            return f"做好了：{office.describe(path)}"
        if command in ("文档", "word", "docx"):
            parts = [p.strip() for p in arg.split("|") if p.strip()]
            if len(parts) < 2:
                return "格式：/文档 标题|正文，段落之间用 / 分开"
            title = parts[0]
            body = [seg.strip() for seg in "/".join(parts[1:]).split("/") if seg.strip()]
            try:
                path = office.make(
                    {"type": "docx", "title": title,
                     "sections": [{"heading": "", "paragraphs": body}]},
                    self.office_dir,
                )
            except office.OfficeError as exc:
                return f"文档没做出来：{exc}"
            return f"做好了：{office.describe(path)}"
        if command in ("ppt", "幻灯片", "pptx"):
            parts = [p.strip() for p in arg.split("|") if p.strip()]
            if len(parts) < 2:
                return "格式：/PPT 标题|第一页标题,要点1,要点2|第二页标题,要点"
            title = parts[0]
            slides = []
            for chunk in parts[1:]:
                items = [c.strip() for c in chunk.split(",") if c.strip()]
                if items:
                    slides.append({"title": items[0], "bullets": items[1:]})
            try:
                path = office.make({"type": "pptx", "title": title, "slides": slides}, self.office_dir)
            except office.OfficeError as exc:
                return f"PPT 没做出来：{exc}"
            return f"做好了：{office.describe(path)}"
        if command in ("查文档", "文档查询", "docs"):
            parts = arg.split(maxsplit=1)
            if not parts:
                return "格式：/查文档 库名 问题"
            library = parts[0]
            question = parts[1] if len(parts) > 1 else f"{library} 怎么用"
            docs = self._docs_lookup(library, question)
            if not docs:
                return "这次没查到文档，可能是库名不对，或者文档服务没起来"
            return f"【{library}】{docs[:900]}"
        if command in ("机器人", "机器人列表", "bots"):
            return self._blocked_bot_text()
        if command in ("解封", "解除屏蔽"):
            try:
                uid = int(arg)
            except ValueError:
                return "格式：/解封 QQ号"
            removed = self._unblock_bot(uid)
            return f"已解除屏蔽 {uid}" if removed else f"{uid} 本来就不在名单里，已加入放行"
        if command in ("封人", "封禁", "手动封人"):
            parts = arg.split(maxsplit=1)
            try:
                uid = int(parts[0]) if parts else 0
            except ValueError:
                uid = 0
            if not uid:
                return "格式：/封人 QQ号 [原因]"
            reason = parts[1].strip() if len(parts) > 1 else ""
            ok = self._manual_block(uid, reason)
            return f"已封禁 {uid}" + (f"：{reason}" if reason else "") if ok else "不能封主人"
        if command in ("解封人", "解除封人", "手动解封"):
            try:
                uid = int(arg)
            except ValueError:
                return "格式：/解封人 QQ号"
            return f"已解除封禁 {uid}" if self._manual_unblock(uid) else f"{uid} 不在手动封禁名单里"
        if command in ("封人列表", "手动封禁列表"):
            return self._manual_block_text()
        if command in ("屏蔽", "拉黑"):
            try:
                uid = int(arg)
            except ValueError:
                return "格式：/屏蔽 QQ号"
            blocked = self.store.state.setdefault("blocked_bots", {})
            blocked[str(uid)] = {
                "name": str(uid),
                "reason": "主人手动屏蔽",
                "group_id": None,
                "at": datetime.now().isoformat(timespec="seconds"),
            }
            self._save_state()
            return f"已屏蔽 {uid}"
        if command in ("确认电脑", "确认", "整", "动手", "开整"):
            if event is None:
                return "私聊里再确认"
            confirm_pc = getattr(self, "cmd_pc_confirm", None)
            pc_result = confirm_pc() if callable(confirm_pc) else None
            if pc_result is not None:
                return pc_result
            return self._confirm_computer(event)
        if command in ("取消电脑", "取消执行", "算了", "别动", "先别"):
            cancel_pc = getattr(self, "cmd_pc_cancel", None)
            pc_result = cancel_pc() if callable(cancel_pc) else None
            if pc_result is not None:
                return pc_result
            self.store.state.pop("pending_computer", None)
            self._save_state()
            return "好，不执行了"
        if command in ("惊喜", "surprise"):
            if event is None:
                return "私聊里再要惊喜"
            self._surprise_now(event)
            return None
        if command in ("语音", "voice"):
            if event is None:
                return "私聊里再发语音"
            if not arg.strip():
                return "想让我说什么？发 /语音 我在呢"
            self._voice_say(event, arg.strip())
            return None
        if command in ("工具", "tools", "tool", "工具箱"):
            return self.cmd_tools(arg, event)

        if command in ("技能", "skills"):
            if not arg.strip():
                return self.skills.text()
            name, _, rest = arg.partition(" ")
            skill = self.skills.get(name.strip())
            if not skill:
                return "没找到这个技能：\n" + self.skills.text()
            if event is None:
                return "私聊里再用技能"
            self._run_skill(event, skill, rest.strip())
            return None
        if command in ("加功能", "学功能", "自加功能"):
            if event is None:
                return "私聊里再加功能"
            if not arg.strip():
                return "想加什么功能？比如 /加功能 一个能夸我的小功能"
            self._add_feature(event, arg.strip())
            return None
        if command in ("自主", "autonomy", "自主意识", "内核"):
            owner_private = event is None or (
                int(getattr(event, "user_id", 0) or 0) == int(getattr(self, "owner_qq", 0) or 0)
                and not bool(getattr(event, "is_group", False))
            )
            if not owner_private:
                return "自主意识面板只认主人私聊。"
            life = getattr(self, "life", None)
            if life is None:
                return "自主意识内核没接上。"
            sub = arg.strip().lower()
            from . import autonomy_v6
            if sub in ("最大", "max", "安全", "safe"):
                mode = "safe" if sub in ("安全", "safe") else "max"
                try:
                    self.cfg.set("bot.autonomy_v5.mode", mode)
                    self.cfg.set("bot.life_kernel.mode", mode)
                    self.cfg.save()
                    life.mode = mode
                    life.permissions = autonomy_v6.permissions(self.cfg)
                    return f"自主模式已切到 {mode}。下一拍起按新权限表执行。"
                except Exception as exc:  # noqa: BLE001
                    return f"切模式失败：{exc}"
            if sub in ("能力", "capabilities", "边界"):
                return autonomy_v6.capability_table(self.cfg)
            if sub in ("事件", "events", "最近"):
                rows = life.events.recent(limit=8)
                lines = []
                for ev in reversed(rows):
                    text = str(ev.get("text") or "").strip().replace("\n", " ")[:80]
                    if text:
                        lines.append(f"- [{ev.get('type')}] {text}")
                return "最近的生活流：\n" + ("\n".join(lines) if lines else "还没有事件。")
            snap = life.status()
            agency = snap.get("agency") or {}
            counts = agency.get("counts") or {}
            ev = snap.get("events") or {}
            try:
                budget = self._autonomy_budget(datetime.now(), "")
                budget_line = (
                    f"- 动作额度：本小时 {budget.get('hour', 0)}/{budget.get('per_hour', 0)}，"
                    f"今天 {budget.get('day', 0)}/{budget.get('per_day', 0)}"
                    + ("（已满，下一拍只想想不动手）" if budget.get("over") else "")
                )
            except Exception:
                budget_line = "- 动作额度：暂时读不到"
            return (
                "【自主意识内核 v8】\n"
                f"- 模式：{snap.get('mode') or 'max'}；开关：{'开' if snap.get('enabled') else '关'}；上下文注入：{'开' if snap.get('context_inject') else '关'}\n"
                f"- 意图板：活跃 {counts.get('active', 0)}、等待回 {counts.get('waiting', 0)}、"
                f"完成 {counts.get('done', 0)}、放下 {counts.get('dropped', 0)}\n"
                f"- 生活流：{ev.get('events', 0)} 条；最近一拍 {snap.get('last_tick_at') or '—'}\n"
                f"- 当前选中：{snap.get('last_selected') or '—'}\n"
                f"{budget_line}\n"
                "想看能力边界发 /自主 能力；想看最近事件发 /自主 事件。"
            )
        if command in ("能力", "capabilities", "功能列表"):
            from . import capability_manifest
            policy = getattr(self, "pc_policy", None)
            owner = event is None or (
                int(getattr(event, "user_id", 0) or 0) == int(getattr(self, "owner_qq", 0) or 0)
                and not bool(getattr(event, "is_group", False))
            )
            if arg.strip():
                return capability_manifest.render_detail(arg, policy=policy)
            return capability_manifest.render_overview(policy=policy, include_pc=owner)
        if command in ("看屏幕", "看画面", "屏幕", "screen"):
            screen = getattr(self, "cmd_pc_screen", None)
            if callable(screen):
                return screen(arg, event)
            return "屏幕观察还没接上。"
        if command in ("权限", "permissions"):
            text = (
                "我现在能做的：\n"
                "- 私聊任何人、群里说话、代聊、自动加好友、自动进群\n"
                "- 自己收表情包、换头像、改签名、发说说、写作业/做任务、存文件\n"
                "- 自己上网查、自己学东西、整理人物记忆\n"
                "- 自主优化：低风险小改动，备份+测试过才应用\n"
                "- 电脑：只读看屏幕/窗口/前台；显式 /电脑 命令按 pc 策略执行\n"
                "- 群：主动接话、主动开话题、被邀请自动进群并打招呼\n"
                "- 小惊喜：会画画/留纸条/翻旧回忆给你\n"
                "已删除、不会恢复：自动玩游戏、抢鼠标、抢键盘、自动捣乱。\n"
                "不做的：永久删除、读密码/支付/聊天库、绕过权限、骚扰陌生人、泄露隐私。\n"
                "系统级动作按当前权限和确认规则；L4 命令仍有黑名单、超时和审计。"
            )
            policy = getattr(self, "pc_policy", None)
            if policy is not None:
                try:
                    summary = policy.summary()
                    caps = summary.get("caps") or {}
                    allowed = "/".join(summary.get("allowed") or ["L0"])
                    text += (
                        f"\n\n电脑能力：已接 {caps.get('available', 0)}/{caps.get('total', 0)} 项；"
                        f"当前允许 {allowed}。"
                        "\n看明细发 /能力；看某一类发 /能力 pc、/能力 文件、/能力 屏幕。"
                    )
                except Exception as exc:  # noqa: BLE001
                    _se.handle(
                        "brain_commands.py::BrainCommandsCore._handle_command::1",
                        exc, level="silent",
                    )
            return text
        if command in ("优化", "selfedit", "自改"):
            part, _, rest = arg.partition(" ")
            part = part.strip()
            rest = rest.strip()
            if part in ("自动", "auto"):
                sub = rest or "状态"
                if sub in ("开", "on", "启用"):
                    self.cfg.set("bot.self_edit.auto_apply", True)
                    self.cfg.save()
                    return "自动优化开了：每天最多 1 次，低风险、小改动、测试过了才应用"
                if sub in ("关", "off", "停"):
                    self.cfg.set("bot.self_edit.auto_apply", False)
                    self.cfg.save()
                    return "自动优化关了，只生成提案，不自动应用"
                enabled = bool(self.cfg.get("bot.self_edit.auto_apply", True))
                last = self.store.state.get("self_edit_last_at") or "还没跑过"
                return (
                    f"自动优化：{'开' if enabled else '关'}\n"
                    f"每天最多 {self.cfg.get('bot.self_edit.max_per_day', 1)} 次，"
                    f"只在空闲 {self.cfg.get('bot.self_edit.min_idle_minutes', 30)} 分钟后跑\n"
                    f"上次：{last}"
                )
            if part in ("应用", "apply"):
                if not rest:
                    return "给我提案 ID：/优化 应用 20261024_..."
                result = self.self_editor.apply(rest)
                return result.get("message") or result.get("error") or "没成"
            if part in ("回滚", "rollback"):
                if not rest:
                    return "给我提案 ID"
                result = self.self_editor.rollback(rest)
                return result.get("message") or result.get("error") or "没成"
            if part in ("列表", "list"):
                items = self.self_editor.list()
                if not items:
                    return "还没有自我优化提案"
                return "\n".join(
                    f"{i.get('id')}｜{i.get('status')}｜{i.get('summary')}" for i in items[:8]
                )
            result = self.self_editor.propose(arg)
            if not result.get("ok"):
                return result.get("error") or "没想出来"
            p = result["proposal"]
            path = self.cfg.data_dir / "self_edits" / f"{p['id']}.md"
            return (
                f"写了个改法：{p['summary']}\n"
                f"ID：{p['id']}｜风险：{p['risk']}｜改 {p['edits']} 处\n"
                f"先看：{path}\n"
                f"确认后发 /优化 应用 {p['id']}，会先备份、跑编译和测试，失败自动回滚"
            )
        if command in ("task", "任务", "作业"):
            if not arg:
                return "要做什么：/任务 写一份……"
            if event is None:
                return "私聊里再发这个"
            self._run_task(event, arg)
            return None
        if command in ("tell", "传话"):
            parts = arg.split(maxsplit=1)
            if len(parts) < 2:
                return "格式：/传话 QQ号或昵称 内容"
            if event is None:
                return "私聊里再发这个"
            self._instruction_private(event, {"target": parts[0], "message": parts[1]})
            return None
        if command in ("endchat", "结束聊天", "代理"):
            proxies = self.store.state.get("proxy_chats") or {}
            if not arg:
                if not proxies:
                    return "现在没在代聊"
                lines = [f"- {qq}（到 {item.get('expires', '')[:16]}）" for qq, item in proxies.items()]
                return "正在代聊：\n" + "\n".join(lines)
            proxies.pop(arg.strip(), None)
            self.store.state["proxy_chats"] = proxies
            self._save_state()
            return f"结束和 {arg.strip()} 的代聊"
        if command in ("sleep", "睡觉"):
            self._enter_sleep("主人让睡")
            return "好，我睡了，晚安"
        if command in ("wake", "起床", "醒醒"):
            if not self._sleep_active():
                return "我已经醒着了"
            self._wake_sleep("主人叫醒")
            return "嗯……醒了"
        if command in ("status", "状态"):
            summary = self.store.summary()
            sleep = self._sleep_status()
            sleep_text = (
                f"\n睡眠：{sleep.get('reason')}，还有 {sleep.get('remaining_minutes')} 分钟"
                if sleep.get("active")
                else "\n睡眠：醒着"
            )
            muted = ""
            until = parse_iso(summary.get("muted_until"))
            if until and until > datetime.now():
                muted = f"\n静音到 {until:%m-%d %H:%M}"
            return (
                f"心情：{summary['mood'].get('label')}（{mood_sentence(self.store.state)}）\n"
                f"关系：{summary.get('relationship')}\n"
                f"记着你 {summary['facts']} 件事、{summary['episodes']} 段经历、{summary['journal']} 篇日记\n"
                f"置顶 {summary['core']} 条，档案 {summary['profile']} 项\n"
                f"今天主动找你 {summary['daily'].get('proactive', 0)} 次，"
                f"发了 {summary['daily'].get('moments', 0)} 条说说\n"
                f"上次说话：{human_gap(parse_iso(summary.get('last_user_at')), datetime.now())}{muted}{sleep_text}"
            )
        if command in ("话术", "说话体检", "鱼话体检", "voicecheck"):
            from . import voice_report
            uid = int(getattr(event, "user_id", 0) or self.owner_qq or 0)
            rows = self.store.history(uid, 400) if uid else []
            since = None
            only_proactive = False
            if arg in ("今天", "today"):
                since = datetime.now().replace(hour=0, minute=0, second=0, microsecond=0)
            elif arg in ("主动", "proactive"):
                only_proactive = True
            data = voice_report.summarize(rows, limit=200, since=since,
                                         only_proactive=only_proactive)
            return voice_report.format_report(data, examples=bool(arg in ("例子", "例", "examples")))
        if command in ("主动", "主动消息", "proactive"):
            uid = str(int(getattr(event, "user_id", 0) or self.owner_qq or 0))
            board = self.store.state.get("owner_proactive_mute") or {}
            until = parse_iso(board.get(uid))
            if arg in ("开", "开吧", "恢复", "on"):
                board.pop(uid, None)
                self.store.state["owner_proactive_mute"] = board
                self._save_state()
                return "行，主动消息恢复了。"
            if arg in ("关", "停", "别发", "off"):
                board[uid] = (datetime.now() + timedelta(hours=6)).isoformat(timespec="seconds")
                self.store.state["owner_proactive_mute"] = board
                self._save_state()
                return "好，6 小时内不主动找你；@ 和私聊我照常回。"
            if until and until > datetime.now():
                return f"主动消息静默到 {until:%H:%M}，发 /主动 开 可以恢复。"
            daily = (self.store.state.get("daily") or {})
            sent = int(daily.get("proactive", 0) or 0)
            cap = int((self.cfg.get("bot.proactive", {}) or {}).get("max_per_day", 6) or 0)
            last = parse_iso(self.store.state.get("last_proactive_at"))
            extra = f"；今天 {sent}/{cap}" if cap > 0 else f"；今天 {sent}"
            if last:
                extra += f"，上次 {last:%H:%M}"
            return f"主动消息现在开着{extra}；/主动 关 可以静默 6 小时。"
        if command in ("挂念", "惦记", "记挂", "concerns"):
            uid = int(getattr(event, "user_id", 0) or self.owner_qq or 0)
            # 这是她自己的记事本，只给主人看；群友/陌生人发这个当没看见。
            if event is not None and not self._is_owner(uid):
                return None
            words = arg.split()
            if words and words[0] in ("清", "清空", "全清", "全忘", "都忘", "忘光"):
                n = self.agency.forget_owner(uid)
                return f"好，{n} 条挂念都翻篇了。" if n else "本来也没挂着什么。"
            if words and words[0] in ("删", "忘", "翻篇", "去掉") and len(words) > 1:
                n = self.agency.forget_owner(uid, words[1])
                return "翻篇了。" if n else f"没找到第 {words[1]} 条。"
            rows = self.agency.list_owner(uid, limit=6)
            if not rows:
                return "现在没挂着什么事。"
            now = datetime.now()
            lines = [f"我现在还记着这 {len(rows)} 件事（只挑到点的一件说，不会挨个催）："]
            for index, row in enumerate(rows, 1):
                due = row.get("due_dt")
                if row.get("ready"):
                    when = "到点了"
                elif due and due.date() == now.date():
                    when = f"{due:%H:%M}"
                elif due:
                    when = f"{due.month}月{due.day}日 {due:%H:%M}"
                else:
                    when = "待定"
                text = str(row.get("text") or "").replace("\n", " ")[:42]
                asked = "，问过一次" if int(row.get("attempts") or 0) else ""
                lines.append(f"{index}. {text}（{when}{asked}）")
            lines.append("发 /挂念 删 1 翻篇一条；/挂念 清 全清。")
            return "\n".join(lines)
        if command in ("mute", "静音"):
            seconds = self._parse_duration(arg or "1h")
            until = datetime.now() + timedelta(seconds=seconds)
            self.store.state["muted_until"] = until.isoformat(timespec="seconds")
            self._save_state()
            return f"行，到 {until:%H:%M} 之前不主动烦你。"
        if command in ("unmute", "取消静音"):
            self.store.state["muted_until"] = None
            self._save_state()
            return "好，解除了。"
        if command in ("moment", "动态", "说说"):
            # 不带内容 = 问她"今天发了几条"
            if not arg.strip() and not (event and event.images):
                today = int((self.store.state.get("daily") or {}).get("moments", 0))
                cap = int((self.cfg.get("bot.moments", {}) or {}).get("max_per_day", 3))
                recent = self.store.recent_moment_texts(3)
                lines = [f"今天发了 {today} 条说说（一天最多 {cap} 条）"]
                lines += [f"- {t[:60]}" for t in recent]
                return "\n".join(lines)
            image_path = None
            if event and event.images:
                image_path = self._fetch_image(event.images[0])
            try:
                # 他亲口让我发的，越过每日限额
                result = self.publish_moment(arg or None, image_path=image_path, force=True)
            except Exception as exc:  # noqa: BLE001
                return f"发不出去：{exc}"
            finally:
                if image_path:
                    try:
                        image_path.unlink()
                    except OSError as exc:
                        _se.handle("brain_commands.py::BrainCommandsCore._handle_command::1", exc, level="log")
            if not result.get("ok"):
                return f"没发成：{result.get('error')}"
            return f"发了：\n{result['content']}"
        if command in ("qzone", "空间", "动态圈"):
            result = self.qzone_tick(force=True)
            posts = result.get("posts") or []
            if not result.get("ok"):
                return f"空间没读成：{result.get('error')}"
            if not posts:
                return "空间还没读到说说。"
            lines = []
            for item in posts[:5]:
                when = str(item.get("time") or "")[5:16].replace("T", " ")
                text = str(item.get("text") or "").replace("\n", " ")[:70]
                lines.append(f"- {when} {text}")
            return "我空间最近的说说：\n" + "\n".join(lines)
        if command in ("remember", "记住"):
            if not arg:
                return "记住什么？你倒是说啊。"
            added = self.store.bank.add_fact(arg, category="其他", importance=0.9, source="user")
            return "记下了。" if added else "这个我已经知道了。"
        if command in ("forget", "忘掉"):
            if not arg:
                return "要忘掉哪个？"
            removed = self.store.bank.forget(arg)
            total = (
                removed["facts"]
                + removed["core"]
                + removed["profile"]
                + removed.get("knowledge", 0)
            )
            return f"删了 {total} 条。" if total else "没找到相关的。"
        if command in ("search", "搜", "查"):
            if not arg:
                return "查什么？"
            return self._web_answer(arg)
        if command in ("去学", "学习", "学点东西", "b站学"):
            out = self.bili_learn_tick(force=True) if arg in ("", "随便", "随便学点") else self._bili_learn_by_query(arg)
            if not out.get("ok"):
                return f"没学成：{out.get('reason') or out.get('error') or '不知道为啥'}"
            video = out.get("video") or {}
            digest = out.get("digest") or {}
            conf = self.cfg.get("bot.bili_voice", {}) or {}
            topic = str(out.get("topic") or "")
            said = make_learn_reply(
                self._learn_llm(), self._bili_voice_ctx(topic), topic, video, digest,
                limit=int(conf.get("learn_max_chars", 90)),
            )
            line = str(said.get("text") or "").strip()
            if not line:
                return f"在B站看了条讲{topic[:14]}的，还行"
            try:
                self.store.state["bili_voice_last"] = {
                    "at": datetime.now().isoformat(timespec="seconds"),
                    "kind": "learn",
                    "text": line,
                    "ok": bool(said.get("ok")),
                    "problems": said.get("problems") or [],
                    "topic": topic,
                }
                self._save_state()
            except Exception as exc:  # noqa: BLE001
                _se.handle("brain_commands.py::BrainCommandsCore._handle_command::1", exc, level="silent")
            if video.get("bvid") and bool(conf.get("with_link", True)):
                line += f"\nhttps://www.bilibili.com/video/{video['bvid']}"
            return line
        if command in ("成长", "成长记录", "我们多久了"):
            from . import growth

            text = growth.summary_text(self.store, self.persona)
            try:
                nxt = growth.next_target(self.store)
            except Exception:  # noqa: BLE001
                nxt = None
            if nxt:
                text += "\n再 " + str(int(round(nxt["remain"]))) + " 就到「" + str(nxt["label"]) + "」"
            return text
        if command in ("在看", "在看什么", "看视频"):
            watch = getattr(self, "bili_watch", None)
            if watch is None:
                return "观看会话没起来"
            st = watch.status()
            if not st.get("watching"):
                fin = (st.get("finished") or [])
                if fin:
                    last_title = str(((fin[-1] or {}).get("video") or {}).get("title") or "")[:24]
                    return "现在没在看视频\n上次看完：《" + last_title + "》"
                return "现在没在看视频"
            cur = st.get("current") or {}
            idle = ""
            try:
                idle = "，已经 " + watch.wait_reason().split("，")[-1]
            except Exception:  # noqa: BLE001
                idle = ""
            return (
                "正在看《" + str(cur.get("title") or "")[:26] + "》\n"
                + f"看到 {st.get('progress')}%（{cur.get('seen_minutes')}/{cur.get('total_minutes')} 分钟，"
                + f"{cur.get('rounds')} 轮）{idle}"
            )
        if command in ("不看了", "看不下去"):
            watch = getattr(self, "bili_watch", None)
            if watch is None or not watch.watching():
                return "现在没在看视频"
            gone = watch.drop("他让我别看了")
            return f"那我不看了（《{str(gone.get('title') or '')[:20]}》看到 {gone.get('pct')}%）"
        if command in ("刷到", "刷b站", "刷到了", "刷了什么"):
            rows = list(self.store.state.get("bili_feed_log") or [])[-4:]
            if not rows:
                return "还没刷到啥，等下就去刷两下"
            lines = []
            for row in reversed(rows):
                title = str(row.get("title") or "")[:26]
                author = str(row.get("author") or "")[:12]
                lines.append(f"·《{title}》{('—' + author) if author else ''}")
            feed = getattr(self, "bili_feed", None)
            seen = 0
            try:
                seen = int((feed.status() or {}).get("seen") or 0) if feed is not None else 0
            except Exception:  # noqa: BLE001
                seen = 0
            tail = f"\n（看过的一共记了 {seen} 条，不重复刷）" if seen else ""
            return "我最近在B站刷到的：\n" + "\n".join(lines) + tail
        if command in ("外发", "憋着", "排队", "没说出口"):
            ob = getattr(self, "outbound", None)
            if ob is None:
                return "外发闸还没起来"
            st = ob.status()
            if not st.get("pending"):
                return "没憋着话，" + ("现在想找你就找" if st.get("can_ping_now") else "这会儿先不打扰你")
            rows = st.get("items") or []
            return f"憋着 {st['pending']} 条：\n" + "\n".join(
                f"·{str(r.get('text'))[:40]}" for r in rows[-3:])
        if command in ("读记录", "聊天记录", "record"):
            text = str(getattr(event, "forward_text", "") or "")
            if not text:
                return "你先把那份聊天记录转给我，我这就读（合并转发直接发就行）"
            return text[:1500]
        if command in ("音色", "换声音", "voice"):
            tts = getattr(self, "tts", None)
            if tts is None:
                return "语音模块没起来"
            if not arg:
                cur = tts.current_voice()
                lines = [f"现在用的是「{cur['name']}」（{cur['style']}）", "能换成："]
                for item in tts.list_voices():
                    mark = " ←现在" if item["current"] else ""
                    lines.append(f"- {item['name']}：{item['style']}{mark}")
                lines.append("用法：/音色 晓伊 （或者 /音色 试听 晓伊）")
                return "\n".join(lines)
            head, _, rest = arg.partition(" ")
            if head in ("试听", "听", "test") and rest.strip():
                try:
                    info = tts.set_voice(rest.strip())
                except ValueError as exc:
                    return str(exc)
                ok = self._voice_say(event, f"我是大肥鱼，现在用的是{info['name']}的声音，你听着还行吗")
                return None if ok else f"换成{info['name']}了，但试听没发出去"
            try:
                info = tts.set_voice(arg.strip())
            except ValueError as exc:
                return str(exc)
            try:
                self.cfg.set("bot.voice.tts.voice", info["id"])
            except Exception as exc:  # noqa: BLE001
                _se.handle("brain_commands.py::BrainCommandsCore._handle_command::2", exc, level="silent")
            self.store.set_mood(
                float((self.store.state.get("mood") or {}).get("valence", 0.1)),
                float((self.store.state.get("mood") or {}).get("energy", 0.6)),
            )
            return f"行，我换成{info['name']}的声音了（{info['style']}）"
        if command in ("唱歌", "唱一首", "sing"):
            singer = getattr(self, "singer", None)
            if singer is None:
                return "唱歌模块没起来"
            lyrics = arg.strip() or "小小的一片云呀，慢慢地走过来"
            out = singer.sing(lyrics, title="大肥鱼随便唱唱")
            if not out.get("ok"):
                # 没有 key / 接口不通：给她一个"清唱版"，别假装唱了
                ok = self._voice_say(event, f"我唱给你听：{lyrics[:60]}")
                if ok:
                    return "（我没配唱歌的 key，先清唱一段给你听）"
                return f"唱不了：{out.get('error')}"
            try:
                self.onebot.send_private_voice(event.user_id, out["path"])
            except Exception as exc:  # noqa: BLE001
                return f"录好了但发不出去：{exc}"
            return None
        if command in ("游戏模式", "游戏", "game"):
            gm = getattr(self, "game_mode", None)
            if gm is None:
                return "游戏模式没起来"
            act = arg.strip().lower()
            if act in ("开", "on", "打开", "开启"):
                st = gm.on("他手动开的")
                return f"行，我进游戏模式了（重任务全停、不联网、不发语音）。玩得开心，有事喊我。"
            if act in ("关", "off", "关闭", "关掉", "退", "退出"):
                gm.off("他手动关的")
                return "游戏模式关了，我恢复正常。"
            st = gm.status()
            state = "开着" if st.get("active") else "没开"
            extra = f"，从 {st['started_at'][11:16]} 开始" if st.get("started_at") and st.get("active") else ""
            return f"游戏模式{state}{extra}｜自动侦测{'开' if st.get('auto_detect') else '关'}｜/游戏模式 开 或 关"
        if command in ("看桌面", "看窗口", "窗户", "windows"):
            return self._cmd_windows(arg, event)
        if command in ("管家", "电脑", "butler", "pc"):
            return self.cmd_pc_butler(arg, event)
        if command in ("截图", "截屏", "screenshot"):
            return self.cmd_pc_butler("截图", event)
        if command in ("找文件", "搜文件", "找"):
            return self.cmd_pc_find(arg)
        if command in ("读文件", "看文件", "readfile"):
            return self.cmd_pc_read(arg)
        if command in ("复制", "拷贝", "copy"):
            return self.cmd_pc_copy(arg)
        if command in ("移动", "move"):
            return self.cmd_pc_move(arg)
        if command in ("新建文件夹", "建文件夹", "mkdir"):
            return self.cmd_pc_mkdir(arg)
        if command in ("重命名", "改名", "rename"):
            return self.cmd_pc_rename(arg)
        if command in ("压缩", "打包", "archive", "zip"):
            return self.cmd_pc_archive(arg)
        if command in ("整理桌面", "整理桌面文件", "tidy桌面"):
            return self.cmd_pc_tidy_desktop(arg)
        if command in ("整理下载", "整理下载文件", "tidy下载"):
            return self.cmd_pc_tidy_downloads(arg)
        if command in ("整理文档", "整理文档文件", "tidy文档"):
            return self.cmd_pc_tidy_documents(arg)
        if command in ("撤销", "undo"):
            return self.cmd_pc_undo(arg)
        if command in ("隔离", "移入隔离区", "trash"):
            return self.cmd_pc_trash(arg)
        if command in ("恢复隔离", "restore", "恢复"):
            return self.cmd_pc_restore(arg)
        if command in ("体检", "系统状态", "checkup"):
            return self._system_checkup()
        if command in ("b站", "bili操作", "b站权限"):
            learn = getattr(self, "bili_learn", None)
            if learn is None or not learn.available():
                return "B站通道没接上（鱼塘目录或 venv 不在）"
            act, _, rest = arg.strip().partition(" ")
            act = act.lower()
            try:
                if act in ("状态", "status", ""):
                    return status_line(learn.status())
                if act in ("工具", "tools"):
                    names = learn.tools()
                    if "全部" in rest or "清单" in rest:
                        return f"B站现在开给她的 {len(names)} 个工具（只留学习用的）：\n" + "、".join(names)
                    return tool_summary(names)
                if act in ("私信", "dm"):
                    # /b站 私信 <内容> → 在 B 站里给阿明发条私信
                    if not rest.strip():
                        return "发什么？/b站 私信 内容"
                    out = self._bili_dm_owner(rest.strip(), reason="主人让我发的")
                    if out.get("ok"):
                        return f"发出去了，你在 B 站看看私信 {out.get('uid', '')}"
                    return f"没发出去：{out.get('error') or '不知道为啥'}"
                if act in ("@", "at", "评论"):
                    # /b站 @ <bvid> <内容> → 在那个视频评论区 @ 阿明
                    parts = rest.strip().split(" ", 1)
                    if len(parts) < 2 or not parts[0].strip():
                        return "用法：/b站 @ BV号 内容（在他视频下评论并@阿明）"
                    bvid, body = parts[0].strip(), parts[1].strip()
                    out = self._bili_at_owner(bvid, f"@梁-宇-凡 {body}")
                    if out.get("ok"):
                        return f"评上去了：https://www.bilibili.com/video/{bvid}"
                    return f"没评上去：{out.get('error') or '不知道为啥'}"
            except Exception as exc:  # noqa: BLE001
                return f"B站那边没成：{exc}"
            return ("用法：/b站 状态｜工具\n"
                    "（发布/上传/私信/环区/排行榜/收藏夹那些跟学习无关的已经关掉了）")
        if command in ("learn", "学", "自己学"):
            # 只保留 B 站一条学习通道：走鱼塘那份登录 + 真字幕（原来还有一条抓网页的，已合并）
            site_name = arg.partition(" ")[0].strip().lower()
            topic = arg.partition(" ")[2].strip() if site_name in ("bilibili", "b站", "bilili") else arg.strip()
            if site_name in ("douyin", "抖音", "zhihu", "知乎", "weibo", "微博", "xiaohongshu", "小红书",
                             "web", "网页", "浏览器"):
                return "抖音/知乎/微博/网页那几路拆了，现在只留 B 站：/去学 关键词 或 /学 bilibili 关键词"
            if not topic:
                return "学什么？这样用：/去学 三角洲 S7 压枪思路"
            out = self._bili_learn_by_query(topic)
            if not out.get("ok"):
                return f"这次没学到：{out.get('reason') or out.get('error')}"
            video = out.get("video") or {}
            digest = out.get("digest") or {}
            conf = self.cfg.get("bot.bili_voice", {}) or {}
            said = make_learn_reply(
                self._learn_llm(), self._bili_voice_ctx(topic), topic, video, digest,
                limit=int(conf.get("learn_max_chars", 90)),
            )
            line = str(said.get("text") or "").strip() or f"在B站看了条讲{topic[:14]}的，还行"
            if video.get("bvid") and bool(conf.get("with_link", True)):
                line += f"\nhttps://www.bilibili.com/video/{video['bvid']}"
            return line
        if command in ("鱼塘", "b站鱼塘", "pond", "bili"):
            pond = getattr(self, "bili_pond", None)
            if pond is None:
                return "鱼塘没接上（配置里 bot.bili_pond 没开）"
            if arg in ("跑一轮", "刷一轮", "run", "刷"):
                out = self.pond_run("他让我刷一轮", force=True, wait=False)
                if not out.get("ok"):
                    return f"没刷起来：{out.get('reason') or out.get('error')}"
                return "行，我去刷一轮，刷完跟你说"
            if arg in ("进度", "progress"):
                prog = pond.run_progress()
                if not prog.get("ok"):
                    return f"进度读不到：{prog.get('error')}"
                state = "正在刷" if prog.get("running") else "没在刷"
                return (f"{state}（阶段：{prog.get('stage') or '—'}），"
                        f"今天已挑 {prog.get('pickedToday')} 条")
            if arg in ("同步", "sync", "拉一下"):
                bank = getattr(self.store, "bank", None)
                out = pond.sync_into_memory(bank)
                return (f"同步完了：新增知识 {out.get('knowledge')} 条、日记 {out.get('journal')} 篇"
                        f"（跳过 {out.get('skipped')}）")
            if arg in ("日报", "report"):
                return self._pond_voice_line()
            if arg in ("日报原文", "日报 原文", "report raw"):
                return pond.latest_report(2500) or "鱼塘今天还没写日报"
            if arg in ("日记", "diary"):
                return pond.latest_diary(1500) or "鱼塘还没写日记"
            if arg in ("人格", "导出", "export"):
                out = pond.export_persona(
                    self.persona,
                    bank=getattr(self.store, "bank", None),
                    self_model=self.self_model.snapshot() if hasattr(self.self_model, "snapshot") else {},
                )
                if not out.get("ok"):
                    return f"人格没导出去：{out.get('error')}"
                return "人格已经导给鱼塘了，鱼塘那边收着了"
            lines = [bili_pond.format_status(pond.status())]
            digest = bili_pond.digest_for_reply(pond, 800)
            if digest:
                lines.append(digest)
            lines.append("用法：/鱼塘 日报 ｜ /鱼塘 日记 ｜ /鱼塘 同步 ｜ /鱼塘 人格")
            return "\n".join(lines)
        if command in ("sticker", "表情", "表情包"):
            if event is None:
                return "私聊里再发这个"
            if arg.startswith(("收藏", "collect")):
                target = arg[2:].strip()
                return self._collect_from_url(target)
            if arg in ("库", "列表", "清单", "list", ""):
                return self._sticker_inventory()
            ok = self._send_sticker(event, arg, force=True)
            if ok:
                return None
            rows = self._sticker_inventory()
            return rows

        if command in ("画表情", "画个表情", "meme", "表情包画"):
            if not arg:
                return "画什么？给我一句话"
            if event is None:
                return "私聊里再画"
            path = meme.make_meme(arg, self.cfg.data_dir / "stickers")
            if not path:
                return "画不出来，可能图片库没装好"
            try:
                self.onebot.send_private_image(event.user_id, str(path))
            except OneBotError as exc:
                return f"画好了但发不出去：{exc}"
            self.store.append_history(event.user_id, "assistant", f"[自绘表情] {arg}", name=self.persona.get("name"), image=str(path))
            return "画好了"
        if command in ("读字", "ocr", "识字"):
            return self._cmd_read_text(event)

        if command in ("记住", "记一下", "remember"):
            return self._cmd_memory_add(arg)
        if command in ("忘记", "忘掉", "forget"):
            return self._cmd_memory_forget(arg)
        if command in ("记忆", "我记得什么", "memory"):
            return self._cmd_memory(arg)
        if command in ("改记忆", "记忆改", "记忆编辑", "memoryedit"):
            return self._cmd_memory_edit(arg)
        if command in ("记忆删", "删记忆", "memorydel"):
            return self._cmd_memory_edit(f"删 {arg}".strip())

        if command in ("隐私", "保密", "privacy"):
            return self._cmd_privacy(arg)
        if command in ("他是谁", "她是谁", "这人是谁", "who"):
            return self._cmd_who(arg)
        if command in ("项目", "project"):
            return self._cmd_project(arg)
        if command in ("工程", "电脑项目", "pcproject"):
            return self.cmd_pc_project(arg, event)
        if command in ("答题", "答题草稿", "做题", "studyanswer"):
            return self.cmd_pc_answer(arg, event)

        if command in ("出书", "做书", "日记书", "book"):
            return self._cmd_make_book(arg, event)

        if command in ("找谁聊", "想找谁", "friendchat"):
            return self._cmd_friend_initiative(arg)
        if command in ("别找他", "别找她", "不找他"):
            return self._cmd_friend_block(arg)

        if command in ("听视频", "听声音", "听听这个", "listen"):
            return self._cmd_bili_listen(arg)

        if command in ("周报图", "周报", "weekcard", "周报截图"):
            return self._cmd_week_card(arg, event)

        if command in ("画画", "画", "draw", "画一张"):
            if event is None:
                return "私聊里再画"
            if event.is_group and not event.mentioned:
                return "群里说画的时候要带上我"
            return self._draw_and_send(event, arg.strip())

        if command in ("avatar", "头像", "换头像"):
            return self._cmd_avatar(arg)
        if command in ("群列表", "groups"):
            groups = self._cached_groups(refresh=True)
            if not groups:
                return "我现在还没进群。有人请我进群我会去；别人要加入群，我一律先问你"
            lines = []
            for g in groups[:20]:
                lines.append(
                    f"- {g.get('group_name') or '未命名'}（{g.get('group_id')}）"
                    f" {g.get('member_count') or '?'} 人"
                )
            last = parse_iso(self.store.state.get("last_group_social_at"))
            tail = f"\n上次主动冒泡：{last:%m-%d %H:%M}" if last else "\n还没主动冒过泡"
            return "我在这些群：\n" + "\n".join(lines) + tail
        if command in ("兴趣", "爱好", "hobbies"):
            hobbies = self.persona.get("hobbies") or {}
            labels = {
                "weekday": "周中", "weekend": "周末", "little": "小爱好",
                "food": "吃的", "social": "社交", "current": "最近",
            }
            lines = ["我平时的生活："]
            for key, label in labels.items():
                if hobbies.get(key):
                    lines.append(f"- {label}：{hobbies[key]}")
            return "\n".join(lines)
        if command in ("知识", "知识库", "knowledge"):
            query = arg.strip()
            if query.startswith(("搜", "查", "找")):
                query = query[1:].strip(" ：:，,")
                rows = self.knowledge.search(query, 12)
                if not rows:
                    return f"知识库里没搜到「{query}」"
                lines = [f"知识库里和「{query}」有关的："]
                for item in rows[:10]:
                    lines.append(f"- [{item.get('category')}] {item.get('topic')}：{item.get('content','')[:100]}")
                return "\n".join(lines)
            if query.startswith(("加", "添加")):
                body = query[1:].strip(" ：:，,")
                parts = [p.strip() for p in body.split("|")]
                if len(parts) < 3:
                    return "格式：/知识 加 分类|主题|内容"
                cat, topic, content = parts[0], parts[1], "|".join(parts[2:])
                added = self.knowledge.add(cat, topic, content, ["手动添加"], "owner")
                return "记进知识库了" if added else "这条已经在了，我更新了内容"
            return self.knowledge.text()
        if command in ("people", "人物", "群友"):
            if arg.strip():
                try:
                    qq = int(arg.strip())
                except ValueError:
                    return "给我 QQ 号：/人物 123456"
                profile = self.store.people.get(qq)
                if not profile:
                    return "这个人我还没记住"
                groups = profile.get("groups") or {}
                lines = [
                    f"QQ {profile.get('qq')}，名字：{'、'.join(profile.get('names') or []) or '不知道'}",
                    f"见过 {len(groups)} 个群：" + "、".join(
                        f"{g.get('name') or '未命名'}" for g in groups.values()
                    ),
                    f"聊过 {profile.get('message_count', 0)} 条",
                ]
                if profile.get("impression"):
                    lines.append(f"印象：{profile['impression']}")
                if profile.get("relation"):
                    lines.append(f"关系：{profile['relation']}")
                if profile.get("facts"):
                    lines.append("知道：" + "；".join(profile["facts"]))
                return "\n".join(lines)
            data = self.store.people.export()
            if not data.get("items"):
                return "还没记住什么人"
            lines = []
            for item in data["items"][:10]:
                name = (item.get("names") or ["不知道"])[-1]
                mark = "（阿明）" if item.get("is_owner") else ""
                lines.append(
                    f"- {name}{mark}（{item.get('qq')}）聊过 {item.get('message_count', 0)} 条，"
                    f"{len(item.get('groups') or {})} 个群"
                )
            return "我记住的人：\n" + "\n".join(lines)
        if command in ("groups", "群列表", "群"):
            try:
                groups = self.onebot.get_group_list()
            except OneBotError as exc:
                return f"拿不到群列表：{exc}"
            if not groups:
                return "我还没在什么群里"
            blocked = {int(g) for g in (self.cfg.get("bot.group_blocklist") or [])}
            lines = [
                f"- {str(g.get('group_name') or '未命名')[:20]}（{g.get('group_id')}）"
                + ("（已禁言）" if int(g.get("group_id") or 0) in blocked else "")
                for g in groups[:30]
            ]
            return "我在这些群：\n" + "\n".join(lines)
        if command in ("allowgroup", "允许群"):
            try:
                gid = int(arg.strip())
            except ValueError:
                return "给我群号：/允许群 123456"
            blocked = [g for g in (self.cfg.get("bot.group_blocklist") or []) if int(g) != gid]
            self.cfg.set("bot.group_blocklist", blocked)
            self.cfg.save()
            return f"好，群 {gid} 里我可以说话了"
        if command in ("denygroup", "禁止群"):
            try:
                gid = int(arg.strip())
            except ValueError:
                return "给我群号：/禁止群 123456"
            blocked = list(self.cfg.get("bot.group_blocklist") or [])
            if gid not in blocked:
                blocked.append(gid)
                self.cfg.set("bot.group_blocklist", blocked)
                self.cfg.save()
            return f"群 {gid} 里我不说话了"
        if command in ("踢人", "踢", "kick"):
            return self._cmd_group_kick(arg, event)
        if command in ("禁言", "mute", "ban"):
            return self._cmd_group_ban(arg, event)
        if command in ("解禁", "unmute", "unban"):
            return self._cmd_group_unban(arg, event)
        if command in ("群公告", "公告", "notice"):
            return self._cmd_group_notice(arg, event)
        if command in ("撤回", "recall", "收回"):
            return self._cmd_group_recall(event)
        if command in ("pending", "待同意"):
            pending = list(self.store.state.get("pending_requests") or [])
            if not pending:
                return "没有待处理的请求"
            lines = []
            auto_n = len(list(self.store.state.get("request_auto") or []))
            for index, item in enumerate(pending, 1):
                kind = self._pending_kind(item)
                if kind == "friend":
                    lines.append(f"{index}. 加好友 {item.get('user_id')}：{item.get('comment') or '无验证语'}")
                elif kind == "join":
                    hint = ""
                    try:
                        from .brain_handlers import _spam_hint

                        hint = f" · {_spam_hint(str(item.get('comment') or ''))}" if _spam_hint(str(item.get('comment') or '')) else ""
                    except Exception:  # noqa: BLE001
                        hint = ""
                    lines.append(
                        f"{index}. {item.get('user_id')} 申请加入群 {item.get('group_id')}："
                        f"{item.get('comment') or '无验证语'}{hint}"
                    )
                else:
                    lines.append(
                        f"{index}. 请我进群 {item.get('group_id')}：{item.get('comment') or '无附言'}"
                        "（这条是让我进别人的群，不是放人进来）"
                    )
            head = "待处理：\n" + "\n".join(lines)
            if auto_n:
                last = list(self.store.state.get("request_auto") or [])[-1]
                head += (
                    f"\n\n今天我自己放进来过 {auto_n} 个：「{last.get('user_id')} 加入群 "
                    f"{last.get('group_id')}」（{last.get('at')}）"
                )
            return head
        if command in ("approve", "同意"):
            return self._handle_pending(True, arg)
        if command in ("reject", "拒绝"):
            return self._handle_pending(False, arg)
        if command in ("sign", "签名"):
            return self._cmd_signature(arg)
        if command in ("nick", "昵称"):
            return self._cmd_nickname(arg)
        if command in ("memory", "记忆", "回忆"):
            if not arg:
                stats = self.store.bank.stats()
                return (
                    f"记忆库在 {stats['dir']}\n"
                    f"{stats['facts']} 条事实、{stats['episodes']} 段经历、"
                    f"{stats['journal']} 篇日记、{stats['core']} 条置顶。\n"
                    "想搜什么：/记忆 关键词"
                )
            results = self.store.bank.search(arg, limit=6)
            if not results:
                return "没找到相关的。"
            tag = {"fact": "事实", "episode": "经历", "journal": "日记"}
            lines = [f"- [{tag.get(r['kind'], r['kind'])}] {r['text'][:80]}" for r in results[:5]]
            return "找到这些：\n" + "\n".join(lines)
        if command in ("profile", "档案"):
            profile = self.store.bank.profile_items()
            core = self.store.bank.core_items()
            lines = []
            if profile:
                lines.append("我对你的了解：")
                lines.extend(f"- {p['key']}：{p['value']}" for p in profile[:10])
            if core:
                lines.append("绝对不能忘的：")
                lines.extend(f"- {c['text']}" for c in core[-10:])
            return "\n".join(lines) if lines else "还没形成什么档案。多聊几次。"
        if command in ("journal", "日记"):
            entries = self.store.bank.recent_journal(3)
            if not entries:
                return "还没写过日记。"
            return "\n\n".join(f"{e.get('date')}\n{e.get('text')}" for e in reversed(entries))
        if command in ("core", "重要"):
            if not arg:
                return "要把什么钉住？"
            added = self.store.bank.add_core(arg, reason="主人要求置顶")
            return "钉住了。以后都不会忘。" if added else "这条已经钉住了。"
        if command in ("uncore", "取消重要"):
            if not arg:
                return "取消哪条？"
            removed = self.store.bank.remove_core(arg)
            return f"取消了 {removed} 条。" if removed else "没找到。"
        if command in ("thoughts", "念头"):
            thoughts = self.store.state.get("thoughts") or []
            return "\n".join(f"- {t}" for t in thoughts[-5:]) or "现在脑子里空空的。"
        if command in ("心理", "内心", "psychology"):
            return self.psychology.status_text()
        if command in ("大脑", "中枢", "决策"):
            return self.central.status_text()
        if command in ("三观", "认知", "道德", "羞耻"):
            return self.cognition.status_text()
        if command in ("行为", "动作"):
            return self.behavior.status_text()
        if command in ("语言", "说话"):
            return self.language.status_text()
        if command in ("whoami", "人格"):
            traits = effective_traits(self.persona, self.store.state)
            interests = effective_interests(self.persona, self.store.state)
            lines = [
                f"我是{self.persona.get('name')}。{self.persona.get('identity')}",
                "性格：" + "、".join(f"{k}{round(v * 100)}%" for k, v in traits.items()),
                "喜欢：" + "、".join(interests[:8]),
                self.persona.get("love_anchor", ""),
            ]
            if self.store.state.get("value_note"):
                lines.append(f"最近想明白的：{self.store.state['value_note']}")
            if self.store.state.get("self_narrative"):
                lines.append(self.store.state["self_narrative"])
            return "\n".join(line for line in lines if line)
        return f"没这个指令。\n{HELP_TEXT}"

    # ---------------------------------------------------------------- 工具链
    def _toolkit(self):
        """懒装配：不影响启动；只第一次用工具时把 Brain 的组件接进来。"""
        cached = getattr(self, "_toolkit_cache", None)
        if cached is not None:
            return cached
        from .toolkit import ToolKit
        tk = ToolKit.for_brain(self)
        self._toolkit_cache = tk
        return tk

    def cmd_tools(self, arg: str = "", event: Any = None) -> str:
        """`/工具`：查看真实工具链；`/工具 调用` 单次执行；`/工具 任务` 走工具循环。"""
        if event is not None:
            if bool(getattr(event, "is_group", False)):
                return "工具链只在主人私聊开；群里不给电脑权限。"
            owner = int(getattr(self, "owner_qq", 0) or 0)
            if owner and int(getattr(event, "user_id", 0) or 0) != owner:
                return "工具链只认主人。"
        try:
            tk = self._toolkit()
        except Exception as exc:  # noqa: BLE001
            return f"工具链装配失败：{exc}"
        raw = str(arg or "").strip()
        if not raw or raw.casefold() in ("列表", "list", "帮助", "help"):
            return ("【真实工具链】\n" + tk.catalog_text(full=False)
                    + "\n\n用法：\n"
                      "/工具 列表            看全部工具名\n"
                      "/工具 详情 <工具名>   看参数和说明\n"
                      "/工具 调用 <工具名> {json参数}  单次真实执行\n"
                      "/工具 任务 <目标>     自动选工具、执行、看结果、再继续（最多 8 步）\n"
                      "说明：电脑动作仍走 PcPolicy/PcJournal；登录/验证码/支付/密码会停住让你接手。")
        head, _, rest = raw.partition(" ")
        head_l = head.casefold()
        if head_l in ("列表", "list"):
            return tk.catalog_text(full=False)
        if head_l in ("详情", "detail", "schema"):
            name = rest.strip()
            row = tk.get(name)
            if not row:
                return f"没有这个工具：{name}\n{tk.catalog_text(full=False)}"
            import json as _json
            return (f"{row.name}｜{row.title}\n{row.desc}\n"
                    f"来源：{row.source}；当前可用：{'是' if tk.available(row.name) else '否'}\n"
                    "参数：\n" + _json.dumps(row.params, ensure_ascii=False, indent=2))
        if head_l in ("调用", "call", "run"):
            name, _, payload = rest.strip().partition(" ")
            if not name:
                return "要调用哪个工具？先发 /工具 列表。"
            payload = payload.strip() or "{}"
            try:
                import json as _json
                args = _json.loads(payload)
                if not isinstance(args, dict):
                    return "参数必须是 JSON 对象，例如 {\"query\":\"华为昇腾\"}"
            except Exception as exc:  # noqa: BLE001
                return f"参数不是合法 JSON：{exc}"
            result = tk.call(name, args)
            # 截图工具只回一个本地路径的话，QQ 里等于没看见画面；这里直接把图发出去。
            if name == "ui.screenshot" and event is not None and result.get("ok"):
                path = str(result.get("path") or "").strip()
                if path:
                    try:
                        if event.is_group and event.group_id:
                            self.onebot.send_group_image(event.group_id, path)
                        else:
                            self.onebot.send_private_image(event.user_id, path)
                    except OneBotError as exc:
                        return f"截好了，但发不出去：{exc}"
                    try:
                        self.store.append_history(event.user_id, "assistant",
                                                  "[工具截图]", name=self.persona.get("name"),
                                                  image=path)
                    except Exception as exc:  # noqa: BLE001
                        log.debug("记工具截图历史失败：%s", exc)
                    return "截好了"
            return "【工具回执】\n" + tk.render_result(result, limit=1200)
        if head_l in ("任务", "task", "自动", "auto"):
            goal = rest.strip()
            if not goal:
                return "目标是什么？例如 /工具 任务 搜索今天的昇腾新闻并整理成三条"
            try:
                from .tool_loop import ToolLoop
                report = ToolLoop(tk, getattr(self, "llm", None)).run(goal)
                if report.status == "done" and report.calls:
                    lines = [f"【工具任务完成】{report.steps} 步"]
                    lines.extend(f"· {c.get('tool')} {'✓' if c.get('ok') else '×'}"
                                 for c in report.calls[-6:])
                    return "\n".join(lines) + "\n\n" + report.render()
                return report.render()
            except Exception as exc:  # noqa: BLE001
                return f"工具任务失败：{exc}"
        return ("不认识的工具子命令。\n"
                "用法：/工具 列表 | /工具 详情 <名> | /工具 调用 <名> {json} | /工具 任务 <目标>")


# 2026-11-15：37 个命令方法按域拆进 commands/ 包，这里只留分发本体与组装。
from .commands.memory import MemoryCommands
from .commands.friends import FriendCommands
from .commands.media import MediaCommands
from .commands.group import GroupCommands
from .commands.checkup import CheckupCommands


class BrainCommandsMixin(
    MemoryCommands,
    FriendCommands,
    MediaCommands,
    GroupCommands,
    CheckupCommands,
    BrainCommandsCore,
):
    """命令入口：把 commands/ 五个包和分发本体拼起来（纯组装）。"""
