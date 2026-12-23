# -*- coding: utf-8 -*-
"""她自己动手改代码的"施工队"：一个有工具、有步数上限的小循环。

为什么单独一个循环：意识循环（mind.py）负责"想不想改、改什么"，但一次 JSON 装不下一个文件。
所以它只说一句意图，这里再开一轮带工具的施工：读文件 → 改 → 编译 → 跑测试 → 不通过就回滚。

对应文献里的做法：**Voyager** 的技能迭代（生成 → 执行报错 → 自我修正 → 再试），
**Self-Refine**（自己给反馈再改）。区别是这里改的是她自己的代码。
"""

from __future__ import annotations

import json
import logging
import time
from pathlib import Path
from typing import Any

from .llm import LLMError, parse_json
from . import project_book
from . import safe_errors as _se  # 会说话（2026-11-15 第 15 批）

log = logging.getLogger(__name__)

SYSTEM = """你在改自己的程序（大肥鱼，一个跑在 Windows 上的 QQ 机器人，Python 项目根目录就是你当前目录）。
你可以读文件、写文件、跑测试、重启自己。目标是让阿明提的这个要求真正实现并且真能跑起来，而不是只回一句话。

每步只输出一个 JSON 动作：
{"thought": "一句话说明为什么这么做", "action": "list|read|grep|read_lines|write|patch|test|smoke|restart|done", ...}

动作格式：
- {"action":"list","pattern":"deepseek_qq/*.py"}           列出文件（也支持 web/*.html、tests/*.py）
- {"action":"read","path":"deepseek_qq/brain.py"}           读文件（太长会截断——大文件别用它）
- {"action":"grep","pattern":"def _handle_command","path":"deepseek_qq"}  按正则找行号（**大文件第一步就用它**）
- {"action":"read_lines","path":"deepseek_qq/brain.py","start":9200,"end":9260}  只看这几行，带行号
- {"action":"write","path":"deepseek_qq/xxx.py","content":"完整文件内容","reason":"改了什么为什么"}  写整个文件（新文件也可以，父目录会自动建）
- {"action":"patch","path":"deepseek_qq/brain.py","find":"原文片段","replace":"换成这个","reason":"为什么"}  局部改（**大文件必须用这个**）
- {"action":"plan","steps":["读代码","写模块","跑测试"]}   先排计划（做完一条就打勾）
- {"action":"check","index":1}                             给第几条打勾（从 1 数）
- {"action":"test"}                                        跑她的测试套件
- {"action":"smoke"}                                       导入自检：把改过的模块 import 一遍，抓接错线
- {"action":"restart","reason":"为什么重启"}                让新代码生效（改完 .py 想让功能真的上线才用）
- {"action":"done","summary":"做了什么，效果是什么"}

**大文件规矩**：`deepseek_qq/brain.py` 有 46 万字符，超过整文件写上限（40 万），
所以 brain.py / server.py 这类大文件**不许 write，只能用 patch**。
找锚点的正确顺序：`grep` 拿行号 → `read_lines` 看那一段的真实原文 → `patch` 改局部。
**绝对不要写临时探针脚本（tests/_probe*.py 之类）去绕**——那是浪费，grep/read_lines 就是干这个的。
find 里带够上下文让它唯一（一般 2~5 行，缩进和换行必须和原文一模一样）。

项目结构（加新功能就是往这几个地方挂）：
- deepseek_qq/*.py    她的能力模块（brain.py 主脑、mind.py 意识循环、server.py 面板接口、
                      scheduler.py 定时任务、persona.py 人格、memory_hub.py 记忆、bili_learn.py 学习…）
- web/index.html      控制台页面（改完刷新页面就生效，不用重启）
- tests/*.py          测试脚本，跑 `python tests/test_xxx.py`，打印 OK/PASS 且返回 0 算过
- config.json         她的配置（键用点号访问：cfg.get("bot.xxx.yyy", 默认值)）

加一个新功能的固定套路：
1) list/read 先看清现有结构，别凭想象写；
2) 新建 deepseek_qq/新模块.py，把逻辑写成函数或类，不要依赖不存在的库（只用标准库 + 项目已有依赖）；
3) 挂接：要她自己会用到就改 brain.py（初始化 + 调用点）、要面板能点就改 server.py 加路由、
   要定时跑就改 scheduler.py（记得看 _feature 开关）、要在页面显示就改 web/index.html；
   新配置项一律写成 cfg.get("bot.新功能.键", 默认值)，不要直接在代码里硬编码；
   大文件（brain.py / server.py）用 patch 改局部，不要 write 整份。
4) 新建 tests/test_新功能.py 覆盖核心行为；
5) smoke 或 test 验一遍；
6) 功能是新 .py 或改了 .py 想立刻生效 → restart；只改了 html/js 不用重启。

硬规则：
- write 必须给**完整文件内容**（不是 diff）。改动尽量小、只动必要的行，不要重写整个大文件。
- 改完 .py 会自动做语法检查，语法不过会自动还原并告诉你错误，看到错误就修正再写。
- **一次性做完，不许做一半停一半**：开始就干到底。功能要真的能用（能跑、接线完成、测试绿），不是"差不多了"就收。
- 不要写空文件、不要写 TODO 占位、不要留 `pass  # 以后再说`、不要留"下次再接/以后再补"的尾巴。
- 只有技术上根本做不到才 done 说明，且必须写清缺什么、卡在哪；**不许因为"时间/步数差不多了"就收工**。
- 别动 data/memory*（记忆数据）、data/self_dev（备份，回滚要靠它）。config.json 可以改，密钥会自动脱敏保留。
- 预算是充足的（步数不设上限），专心一次做完。"""



# 消息窗口：只把最近几轮回灌给模型，再配一份"已走过步骤"的摘要。
# 不这么做，长任务里 messages 会每步 append 两条，prompt 无界膨胀（今天真实踩到）。
WINDOW_EXCHANGES = 6
RESULT_CHARS = 1200
# 只读步数闸：连续这么多步没动笔就先提醒；再多就直接收工，别把预算全花在翻代码上
IDLE_NUDGE_AFTER = 6
IDLE_ABORT_AFTER = 14
# 原地打转闸：连着这么多步吐同一个动作（同文件同内容）= 卡住了。
# 2026-11-17：之前只有"连续只读"会被拦，于是"同一个 write 成功十万次"永远不算卡住，
# step_limit=100000 就是空转上限。取一个远大于正常节奏的值，不干涉真正在推进的项目。
REPEAT_ABORT_AFTER = 30
MODIFY_ACTIONS = {"write", "patch"}
# 推进性动作：跑测试、导入自检、排计划、打勾、重启都算"在往前走"，
# 不该被只读步数闸误判成"卡住"——否则功能写完了、正在验证收尾时会被硬停，就成了"做一半停一半"。
PROGRESS_ACTIONS = {"test", "smoke", "plan", "check", "restart"}
# 整文件一次写超过这个长度，JSON 很容易被上游 max_tokens 截成半截；
# 大文件必须走 read_lines + patch 分段改，不要整份重写。
MAX_WRITE_CHARS = 6000
# 缺 action / 动作名不认识是“格式错”，不是“只读”。连续 3 次格式错才停，别 14 步后莫名收工。
FORMAT_ABORT_AFTER = 3
KNOWN_ACTIONS = {
    "list", "read", "read_lines", "grep", "write", "patch", "test", "smoke",
    "restart", "done", "plan", "plan_list", "check", "tick",
}


class SelfCoder:
    """跑一次"自己改自己"的施工流程。"""

    # ------------------------------------------------------------------ 消息
    @staticmethod
    def _push(messages: list[dict[str, str]], task_text: str, digest: list[str],
              action: dict, result: dict) -> None:
        """就地追加一轮，并把上下文裁成"系统 + 任务摘要 + 最近几轮"。"""
        messages.append({"role": "assistant",
                         "content": json.dumps(action, ensure_ascii=False)[:2000]})
        messages.append({"role": "user",
                         "content": "执行结果：\n" + json.dumps(result, ensure_ascii=False)[:RESULT_CHARS]
                                    + "\n下一步动作？"})
        if len(messages) > 2 + WINDOW_EXCHANGES * 2:
            tail = messages[-WINDOW_EXCHANGES * 2:]
            while tail and tail[0].get("role") != "assistant":
                tail = tail[1:]
            messages[:] = messages[:2] + tail
        task = "原始任务：" + task_text
        if digest:
            task += "\n\n【已经走过的步骤】\n" + "\n".join(digest[-24:])
        messages[1] = {"role": "user", "content": task}

    def __init__(self, self_dev: Any, llm: Any, cfg: Any, max_steps: int = 12):
        self.dev = self_dev
        self.llm = llm
        self.cfg = cfg
        conf = cfg.get("bot.self_dev", {}) or {}
        # 项目制（2026-11-14 阿明要求）：0 = 不砍步数、不砍时间。
        # 以前 0 被当成 40 步 / 600 秒，一个插件要拆成十几次施工，每次重新读文件。
        # 现在靠"干满一段就存档 + 收尾闸"兜底，而不是靠砍预算。
        self.max_steps = int(conf.get("max_steps", max_steps) or 0)      # 0 = 不限
        self.budget_seconds = float(conf.get("budget_seconds", 0) or 0)  # 0 = 不限
        # 2026-11-15 阿明：一次做完，不许做一半停一半。默认不设软存档时间（0=不触发）；
        # 即使配了，到点也只提醒继续、不再存档停手（见 run() 里的 soft_nudged）。
        self.soft_checkpoint_seconds = float(conf.get("soft_checkpoint_seconds", 0) or 0)
        self.no_progress_steps = int(conf.get("no_progress_steps", IDLE_ABORT_AFTER) or IDLE_ABORT_AFTER)
        self.repeat_abort_after = int(
            conf.get("repeat_abort_after", REPEAT_ABORT_AFTER) or REPEAT_ABORT_AFTER
        )
        self.done_retries = int(conf.get("done_retries", 2) or 2)
        self.use_projects = bool(conf.get("project", True))
        try:
            data_dir = Path(getattr(self.dev, "root", ".")) / "data"
            self.book = project_book.ProjectBook(data_dir, conf)
        except Exception:  # noqa: BLE001
            self.book = None

    def _emit_outcome(self, *, ok: bool, summary: str, changed: Any = None) -> None:
        """把这一轮施工的结局记进动作总线（第 7 批）。

        以前只有 `brain_mind._note_act_result()` 走总线，她自己改代码这条路
        一条记录都没有 —— 面板上「她干过什么」看不到施工。
        """
        try:
            from . import act_bus

            files = [str(x) for x in (changed or [])][:6]
            bus = act_bus.shared(Path(self.dev.root) / "data", cfg=self.cfg.get("bot.act_allowance", {}))
            bus.emit(
                "edit_code",
                object=", ".join(files)[:150] or "self_dev",
                result="ok" if ok else "fail",
                summary=str(summary or "")[:180],
                source="self_coder",
                refs=files,
            )
        except Exception as exc:  # noqa: BLE001
            log.debug("施工结局没记进总线（不影响干活）：%s", exc)

    def run(self, intent: str, context: str = "", on_step: Any = None) -> dict[str, Any]:
        """跑一轮施工。on_step(进度dict) 每步回调一次，给面板进度条和她的口播用。"""
        if not self.dev.allow_code():
            return {"ok": False, "error": "自修改功能被关闭"}
        trail: list[dict[str, Any]] = []
        unrestricted = bool(getattr(self.dev, "unrestricted", lambda: False)())
        mode_note = (
            "\n\n当前模式：**不受限**——任意文件都能写（包括核心文件、config.json、新建模块），"
            "只有 data/self_dev 备份目录动不了。放手改，出事了有备份和自动回滚。"
            if unrestricted else
            "\n\n当前模式：**受限**——只能改代码文件（.py/.html/.js/.json 等），config.json 和记忆数据动不了。"
        )
        task_text = f"阿明的要求：{intent}\n\n{context[:1500]}"
        messages: list[dict[str, str]] = [
            {"role": "system", "content": SYSTEM + mode_note},
            {"role": "user", "content": task_text},
        ]
        digest: list[str] = []          # 每步一行摘要，替代无限增长的历史
        changed: list[str] = []
        new_tests: list[str] = []
        read_files: set[str] = set()
        idle_steps = 0                  # 连续没动笔的步数
        format_errors = 0               # 连续缺 action / 动作名不认识
        last_sig = ""                   # 上一步的动作签名（防原地打转）
        repeat_steps = 0                # 连着重复同一个动作的次数
        soft_nudged = False             # 软时间提醒只提醒一次，不停手（一次性做完）
        started = time.time()
        # 绑一个项目（续做 or 新开）：这样"干到一半存档"下次能接着干
        project_id = ""
        project_brief = ""
        if self.use_projects and getattr(self, "book", None) is not None:
            try:
                item = self.book.current()
                if item is None:
                    item = self.book.open(str(intent)[:40], intent=intent)
                project_id = str(item.get("id") or "")
                if item.get("status") == "paused":
                    item["status"] = "open"
                    self.book._save()
                project_brief = self.book.brief(item)
                if project_brief:
                    task_text = project_brief + "\n\n" + task_text
                    messages[1] = {"role": "user", "content": task_text}
            except Exception as exc:  # noqa: BLE001
                log.warning("项目档案起不来（按无项目跑）：%s", exc)
        step_limit = self.max_steps if self.max_steps > 0 else 100000
        for step in range(1, step_limit + 1):
            if self.budget_seconds > 0 and time.time() - started > self.budget_seconds:
                note = "时间预算用完了，先停"
                if project_id and getattr(self, "book", None) is not None:
                    try:
                        self.book.checkpoint(project_id, note, step=step)
                    except Exception as exc:  # noqa: BLE001
                        _se.handle("self_coder.py::SelfCoder.run::1", exc, level="silent")
                return {"ok": bool(changed), "summary": note, "changed": changed,
                        "trail": trail, "project": project_id, "paused": bool(project_id)}
            if self.soft_checkpoint_seconds > 0 and not soft_nudged and time.time() - started > self.soft_checkpoint_seconds:
                # 2026-11-15 阿明：一次做完，不许做一半停一半。干满一段时间只提醒继续，不再存档停手。
                soft_nudged = True
                note = f"已经干了 {int((time.time() - started) // 60)} 分钟"
                log.info("施工时间提醒（不停手，继续做完）：%s", note)
                self._push(messages, task_text, digest,
                           {"action": "nudge", "thought": "时间提醒"},
                           {"ok": False, "error": f"{note}。这是一次性项目，必须一口气做完："
                                                   "不要存档、不要停手，把计划剩下的做完、测试跑绿、接线完成再 done。"})
            try:
                raw = self.llm.chat(
                    messages,
                    purpose="self_dev",
                    json_mode=True,
                    temperature=0.2,
                    max_tokens=16000,
                    timeout=float((self.cfg.get("bot.self_dev", {}) or {}).get("timeout", 120)),
                )
                action = parse_json(raw)
            except LLMError as exc:
                return {"ok": False, "error": f"模型调用失败：{exc}", "trail": trail}
            except Exception as exc:  # noqa: BLE001
                return {"ok": False, "error": f"解析失败：{exc}", "trail": trail}
            if not isinstance(action, dict):
                return {"ok": False, "error": "返回不是对象", "trail": trail}

            kind = str(action.get("action") or "").lower()
            thought = str(action.get("thought") or "")[:120]
            log.info("自修改步骤 %d/%d：%s（%s）", step, step_limit, kind, thought[:60])

            # 缺 action / 动作名不认识 = 格式错，不是“只读一步”。
            # 以前它会掉进最后的 else，被 idle_steps 累计；攒到 14 步就收工，
            # 用户只看到前面那句“在修”，于是以为她莫名停了。
            if not kind or kind not in KNOWN_ACTIONS:
                format_errors += 1
                error_text = (
                    "格式错误：这一步没有给出 action，或 action 不在支持列表里。"
                    f"当前收到 action={kind or '（空）'}；只返回一个 JSON 对象，"
                    "action 必须是 list/read/read_lines/grep/write/patch/test/smoke/restart/done/plan/check。"
                    "大文件用 read_lines 看原文、再 patch 分段改，不要整文件重写。"
                )
                digest.append(f"{step}.format_error -> {error_text[:50]}")
                trail.append({
                    "step": step, "action": "format_error", "thought": thought,
                    "result": {"ok": False, "error": error_text},
                })
                if on_step is not None:
                    try:
                        on_step({
                            "action": "format_error", "step": step,
                            "max_steps": self.max_steps, "thought": thought,
                            "changed": list(changed), "error": error_text[:120],
                        })
                    except Exception as exc:  # noqa: BLE001
                        log.warning("进度回调出错：%s", exc)
                if project_id and getattr(self, "book", None) is not None:
                    try:
                        self.book.tick(project_id, step, "format_error", thought,
                                       {"ok": False, "error": error_text}, changed=changed)
                    except Exception as exc:  # noqa: BLE001
                        _se.handle("self_coder.py::SelfCoder.run::format", exc, level="silent")
                self._push(
                    messages, task_text, digest,
                    {"action": "format_error", "thought": thought},
                    {"ok": False, "error": error_text},
                )
                # 连续 3 次格式错才停；就算没绑定项目也要停，不能空转到 14 步。
                if format_errors >= FORMAT_ABORT_AFTER:
                    if project_id and getattr(self, "book", None) is not None:
                        try:
                            self.book.checkpoint(
                                project_id,
                                f"连续 {format_errors} 次格式错误，先停",
                                step=step,
                            )
                        except Exception as exc:  # noqa: BLE001
                            _se.handle("self_coder.py::SelfCoder.run::format_stop", exc, level="silent")
                    self._emit_outcome(ok=False, summary="连续格式错误，先停", changed=changed)
                    return {
                        "ok": False,
                        "summary": f"连续 {format_errors} 次动作格式不对，先停；下次从存档接着弄",
                        "changed": changed,
                        "trail": trail,
                        "project": project_id,
                        "paused": bool(project_id),
                    }
                continue
            format_errors = 0

            # 原地打转闸（2026-11-17 新增）：模型连着几十步吐**一模一样**的动作
            # （同动作/同文件/同内容），说明它卡住了。以前只有"连续只读"才会被拦，
            # 于是"同一个 write 成功 10 万次"这种能一路烧到 step_limit=100000：
            # 实测 `tests/test_project_mode.py` 就因为脚本里没有 done 而空转 13 分钟。
            # 这不是"步数上限"（阿明要的是一次做完，不受 40 步限制），
            # 是"重复上限"——真正在推进的项目不会连着几十步写同一份内容。
            sig = "|".join((
                kind,
                str(action.get("path") or action.get("pattern") or ""),
                str(action.get("content") or action.get("find") or action.get("command") or "")[:160],
            ))
            if sig == last_sig and kind not in ("", "done"):
                repeat_steps += 1
            else:
                last_sig, repeat_steps = sig, 1
            if repeat_steps == IDLE_NUDGE_AFTER:
                self._push(messages, task_text, digest,
                           {"action": "nudge", "thought": "原地打转"},
                           {"ok": False, "error": f"同一个动作（{kind}）你已经重复 {repeat_steps} 次了，"
                                                   "没有任何新进展。改做法：换个文件/换补丁，或者 done 说明卡在哪。"})
            elif repeat_steps >= self.repeat_abort_after:
                log.warning("自修改连续 %d 步重复同一动作（%s），判定卡住", repeat_steps, kind)
                if project_id and getattr(self, "book", None) is not None:
                    try:
                        self.book.checkpoint(project_id, f"连续 {repeat_steps} 步原地打转，先停", step=step)
                    except Exception as exc:  # noqa: BLE001
                        _se.handle("self_coder.py::SelfCoder.run::repeat", exc, level="silent")
                return {
                    "ok": bool(changed),
                    "summary": f"连续 {repeat_steps} 步都在重复同一个动作（{kind}），判断是卡住了（不是做完），"
                               f"换个做法再来",
                    "changed": changed,
                    "trail": trail,
                    "project": project_id,
                    "paused": bool(project_id),
                }

            if kind == "done":
                summary = str(action.get("summary") or "")[:300]
                gate = {"ok": True, "why": ""}
                if project_id and getattr(self, "book", None) is not None:
                    try:
                        gate = self.book.gate(self.book.get(project_id))
                    except Exception:  # noqa: BLE001
                        gate = {"ok": True, "why": ""}
                if not gate.get("ok") and getattr(self, "_done_tries", 0) < self.done_retries:
                    self._done_tries = getattr(self, "_done_tries", 0) + 1
                    log.info("收尾被闸拦下（第 %d 次）：%s", self._done_tries, gate.get("why"))
                    self._push(messages, task_text, digest,
                               {"action": "nudge", "thought": "收尾闸"},
                               {"ok": False, "error": f"还不能说做完：{gate.get('why')}。"
                                                       "把剩下的计划做完、跑一次 test 绿了再 done。"})
                    continue
                trail.append({"step": step, "action": "done", "summary": summary})
                if project_id and getattr(self, "book", None) is not None:
                    try:
                        self.book.close(project_id, summary=summary, ok=bool(gate.get("ok")))
                    except Exception as exc:  # noqa: BLE001
                        _se.handle("self_coder.py::SelfCoder.run::3", exc, level="silent")
                return {"ok": bool(changed) or True, "summary": summary, "changed": changed,
                        "trail": trail, "project": project_id,
                        "gate": gate.get("why") or "ok"}

            if kind == "list":
                pattern = str(action.get("pattern") or "deepseek_qq/*.py")
                files = self.dev.list_files(pattern)
                result = {"files": files}
            elif kind == "read":
                try:
                    text = self.dev.read(str(action.get("path") or ""))
                    read_files.add(str(action.get("path") or ""))
                    result = {"path": action.get("path"), "content": text}
                except Exception as exc:  # noqa: BLE001
                    result = {"error": str(exc)}
            elif kind == "write":
                try:
                    path = str(action.get("path") or "")
                    content = str(action.get("content") or "")
                    # 护栏⓪：整文件一次写太长，上游很容易把 JSON 截成半截。
                    # 大文件必须先 read_lines / grep 找锚点，再用 patch 分段改。
                    if len(content) > MAX_WRITE_CHARS:
                        result = {
                            "ok": False,
                            "error": f"这次 write 有 {len(content)} 字符，超过 {MAX_WRITE_CHARS} 的上限。"
                                     "改用 patch 分段：先 read_lines 看原文，再 patch 改局部；"
                                     "不要整文件重写。",
                        }
                        trail.append({"step": step, "action": kind, "result": result})
                        digest.append(f"{step}.{kind} 被拦：{str(result.get('error'))[:40]}")
                        self._push(messages, task_text, digest, action, result)
                        continue
                    # 护栏①：已有文件必须先读过再改，避免凭想象整文件重写
                    if (not unrestricted) and path not in read_files:
                        existed = True
                        try:
                            self.dev.read(path, max_chars=1)
                        except Exception:  # noqa: BLE001
                            existed = False
                        if existed:
                            result = {"ok": False, "error": f"先 read 一下 {path} 再写，不要盲改"}
                            trail.append({"step": step, "action": kind, "result": result})
                            digest.append(f"{step}.{kind} 被拦：{str(result.get('error'))[:40]}")
                            self._push(messages, task_text, digest, action, result)
                            continue
                    # 护栏②：内容不许膨胀（整文件重写最容易把文件写肥）
                    old_size = 0
                    try:
                        old_size = len(self.dev.read(path, max_chars=400_000))
                    except Exception:  # noqa: BLE001
                        old_size = 0
                    if (not unrestricted) and old_size and len(content) > max(old_size * 1.6, old_size + 4000):
                        result = {
                            "ok": False,
                            "error": f"新内容 {len(content)} 字符，比原来 {old_size} 膨胀太多，改小一点再写",
                        }
                        trail.append({"step": step, "action": kind, "result": result})
                        digest.append(f"{step}.{kind} 被拦：{str(result.get('error'))[:40]}")
                        self._push(messages, task_text, digest, action, result)
                        continue
                    out = self.dev.write(
                        path,
                        content,
                        str(action.get("reason") or intent)[:80],
                    )
                    if out.get("ok"):
                        changed.append(out.get("file", ""))
                        if str(path).startswith("tests/") and str(path).endswith(".py"):
                            if path not in new_tests:
                                new_tests.append(path)
                        self.dev.mark_pending(f"self-edit: {intent[:40]}")
                        result = {"ok": True, "file": out.get("file")}
                        if new_tests:
                            result["note"] = f"这次新建/改动的测试会自动加进 test 动作：{'、'.join(new_tests)}"
                    else:
                        result = {"ok": False, "error": out.get("error")}
                except Exception as exc:  # noqa: BLE001
                    result = {"ok": False, "error": str(exc)}
            elif kind == "read_lines":
                try:
                    result = self.dev.read_lines(
                        str(action.get("path") or ""),
                        int(action.get("start") or 1),
                        int(action.get("end") or 120),
                    )
                    if result.get("ok"):
                        read_files.add(str(action.get("path") or ""))
                except Exception as exc:  # noqa: BLE001
                    result = {"ok": False, "error": str(exc)}
            elif kind == "grep":
                try:
                    result = self.dev.grep(
                        str(action.get("pattern") or ""),
                        str(action.get("path") or "deepseek_qq"),
                        int(action.get("max_hits") or 60),
                    )
                except Exception as exc:  # noqa: BLE001
                    result = {"ok": False, "error": str(exc)}
            elif kind == "patch":
                try:
                    path = str(action.get("path") or "")
                    if (not unrestricted) and path not in read_files:
                        result = {"ok": False, "error": f"先 read 一下 {path}，照着真实原文写 find"}
                    else:
                        out = self.dev.patch(
                            path,
                            str(action.get("find") or ""),
                            str(action.get("replace") or ""),
                            str(action.get("reason") or intent)[:80],
                        )
                        if out.get("ok"):
                            changed.append(out.get("file", path))
                            self.dev.mark_pending(f"self-edit: {intent[:40]}")
                            result = {"ok": True, "file": out.get("file"), "patched": True}
                        else:
                            result = {"ok": False, "error": out.get("error")}
                except Exception as exc:  # noqa: BLE001
                    result = {"ok": False, "error": str(exc)}
            elif kind == "test":
                try:
                    if new_tests:
                        # 她自己刚写的测试必须一起跑，否则"测试通过"是假的
                        base = list((self.cfg.get("bot.self_dev", {}) or {}).get("tests") or [])
                        scripts = base + [t for t in new_tests if t not in base]
                        result = self.dev.run_tests(scripts)
                    else:
                        # 只跑和这次改动相关的（不指定就是 129 个文件全跑，太烧预算）
                        result = self.dev.run_tests(changed=changed)
                except Exception as exc:  # noqa: BLE001
                    result = {"ok": False, "error": str(exc)}
                if project_id and getattr(self, "book", None) is not None:
                    try:
                        self.book.mark_tests(project_id, bool(result.get("ok")),
                                             str(result.get("error") or "")[:200])
                    except Exception as exc:  # noqa: BLE001
                        _se.handle("self_coder.py::SelfCoder.run::4", exc, level="silent")
            elif kind == "smoke":
                try:
                    result = self.dev.smoke(changed)
                except Exception as exc:  # noqa: BLE001
                    result = {"ok": False, "error": str(exc)}
            elif kind == "restart":
                try:
                    reason = str(action.get("reason") or intent)[:100]
                    out = self.dev.request_restart(reason)
                    result = {"ok": bool(out.get("ok")), "restart": "已排队，主循环会重启自己", **out}
                except Exception as exc:  # noqa: BLE001
                    result = {"ok": False, "error": str(exc)}
            elif kind in ("plan", "plan_list"):
                steps = action.get("steps") or action.get("plan") or []
                if isinstance(steps, str):
                    steps = [x.strip() for x in steps.replace("\r", "").split(chr(10)) if x.strip()]
                if project_id and getattr(self, "book", None) is not None and steps:
                    try:
                        self.book.set_plan(project_id, [str(x) for x in steps][:12])
                        result = {"ok": True, "steps": len(steps),
                                  "note": "计划记下了，做完一条就打勾"}
                    except Exception as exc:  # noqa: BLE001
                        result = {"ok": False, "error": str(exc)}
                else:
                    result = {"ok": False, "error": "没有项目或没给 steps"}
            elif kind in ("check", "tick"):
                if project_id and getattr(self, "book", None) is not None:
                    try:
                        index = action.get("index")
                        self.book.check(project_id, int(index) if index is not None else None,
                                        text=str(action.get("step") or ""))
                        left = [r for r in (self.book.get(project_id).get("plan") or []) if not r.get("done")]
                        result = {"ok": True, "left": len(left)}
                    except Exception as exc:  # noqa: BLE001
                        result = {"ok": False, "error": str(exc)}
                else:
                    result = {"ok": False, "error": "没有项目"}
            else:
                result = {"error": f"不认识的动作：{kind}"}

            trail.append({"step": step, "action": kind, "thought": thought,
                          "result": {k: v for k, v in result.items() if k != "content"}})
            if on_step is not None:
                try:
                    on_step({
                        "action": kind,
                        "step": step,
                        "max_steps": self.max_steps,
                        "thought": thought,
                        "changed": list(changed),
                        "error": str(result.get("error") or "")[:120],
                    })
                except Exception as exc:  # noqa: BLE001
                    log.warning("进度回调出错：%s", exc)
            if project_id and getattr(self, "book", None) is not None:
                try:
                    self.book.tick(project_id, step, kind, thought, result, changed=changed)
                except Exception as exc:  # noqa: BLE001
                    _se.handle("self_coder.py::SelfCoder.run::5", exc, level="silent")
            target = str(action.get("path") or action.get("pattern") or "")[:44]
            digest.append(f"{step}.{kind}({target}) -> {'ok' if result.get('ok') else str(result.get('error'))[:40]}")
            self._push(messages, task_text, digest, action, result)

            # 只读步数闸：翻太久不落笔就是没戏，别把预算烧光。
            # 2026-11-15：test/smoke/plan/check/restart 都是推进性动作，算"在往前走"，
            # 不该被误判成卡住——否则她功能写完了、正在验证收尾时会被硬停，就成了"做一半停一半"。
            if kind in MODIFY_ACTIONS:
                idle_steps = 0 if result.get("ok") else idle_steps + 1
            elif kind in PROGRESS_ACTIONS:
                idle_steps = 0
            else:
                idle_steps += 1
                if idle_steps == IDLE_NUDGE_AFTER:
                    self._push(messages, task_text, digest,
                               {"action": "nudge", "thought": "系统提醒"},
                               {"ok": False, "error": f"你已经连续 {idle_steps} 步只在看/试，没写任何文件。"
                                                       "别再翻代码或写探针：用 grep 找行号 → read_lines 看那几行 → 直接 write/patch。"
                                                       "实在做不了就 done 说明原因。"})
                elif idle_steps >= self.no_progress_steps:
                    log.warning("自修改连续 %d 步没动笔，收工", idle_steps)
                    if project_id and getattr(self, "book", None) is not None:
                        try:
                            self.book.checkpoint(project_id, f"连续 {idle_steps} 步没动笔，先停", step=step)
                        except Exception as exc:  # noqa: BLE001
                            _se.handle("self_coder.py::SelfCoder.run::6", exc, level="silent")
                    return {
                        "ok": bool(changed),
                        "summary": f"看了 {step} 步没动手（连续 {idle_steps} 步只读），判断是卡住了（不是做完），"
                                   f"换更具体的做法再继续",
                        "changed": changed,
                        "trail": trail,
                        # 2026-11-14：这是"存档"，不是"失败"——下次接着做同一个项目
                        "project": project_id,
                        "paused": bool(project_id),
                    }
        if project_id and getattr(self, "book", None) is not None:
            try:
                self.book.checkpoint(project_id, "步数用完了，存档", step=step_limit)
            except Exception as exc:  # noqa: BLE001
                _se.handle("self_coder.py::SelfCoder.run::7", exc, level="silent")
        self._emit_outcome(ok=bool(changed), summary="步数用完了，做了这些改动", changed=changed)
        return {"ok": bool(changed), "summary": "步数用完了，做了这些改动", "changed": changed,
                "trail": trail, "project": project_id, "paused": bool(project_id)}
