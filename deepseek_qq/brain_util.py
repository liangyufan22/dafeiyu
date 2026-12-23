# -*- coding: utf-8 -*-
"""她的公共小工具：回复清洗、分气泡、打字延迟、安静时段、时间解析。

从 `brain.py` 提出来的一层，`brain.py` 会再导入一次，所以
`from deepseek_qq.brain import clean_reply` 这种老写法照样能用。
"""

from __future__ import annotations

import logging
import random
import re
from datetime import datetime, time as dtime
from typing import Any
from . import safe_errors as _se  # 会说话（2026-11-15 第 15 批）
from . import adaptive


log = logging.getLogger(__name__)


HELP_TEXT = """我能做的事：
/状态  看看我现在的状态
/话术 [例子/今天/主动]  看看我最近说话有没有鱼八股；今天=只看新规后，主动=只看主动消息
/主动 [开/关]  主动消息静默 6 小时 / 恢复
/挂念  看看我还记着你哪几件没落地的事；/挂念 删 1 或 /挂念 清
/自主  看自主意识内核状态；/自主 能力 看边界；/自主 事件 看最近生活流
/记忆 关键词  翻翻我记着你的事
/档案  我对你的了解 + 绝对不能忘的事
/日记  我最近写的日记
/搜 关键词  我现在上网查一下
/学 [站点] 关键词  我自己去学：bilibili / douyin / zhihu / web
/表格 标题|列1,列2|数据...  我直接做个 Excel 发你
/文档 标题|内容...  我写成 Word 发你
/PPT 标题|要点1,要点2...  我做个 PPT 发你
/查文档 库名 问题  我去翻这个库的官方文档再回答
/表情 [关键词]  发一张表情包
/头像 图片链接或路径  换我的头像
/换头像  从图库里随机换一张
/签名 内容  改我的个性签名
/群列表  看看我在哪些群
/兴趣  我平时喜欢干什么
/知识 [搜索词]  看我的知识库 / 搜一条
/课程 [学段] [科目]  看小学/初中/高中课程范围
/机器人  看被屏蔽的机器人
/封人 QQ [原因]  手动封禁一个人
/解封人 QQ  解除手动封禁
/封人列表  看手动封禁名单
/解封 QQ  解除机器人的屏蔽
/屏蔽 QQ  手动屏蔽一个号
/人物 [QQ号]  看看我记住的群友
/待同意  看看谁加我 / 请我进群 / 申请入群
/同意 序号  同意那一条（好友 / 我进群 / 别人进群）
/拒绝 序号  拒绝那一条
/昵称 名字  改我的昵称
/重要 内容  把一件事钉在我的记忆里，永远不会忘
/取消重要 关键词  取消置顶
/动态 [内容]  发一条 QQ 空间说说（不填内容我自己写）
/任务 描述  帮你写作业 / 做工作
/传话 QQ或昵称 内容  帮你去跟某个人说
/结束聊天 QQ  结束代聊
/优化 目标  让她读自己的代码，生成改法
/优化 应用 ID  备份、编译、测试后应用
/优化 回滚 ID  恢复到改之前
/确认电脑  执行“预览”后排队等确认的电脑整理
/取消电脑  取消排队
/管家  看电脑世界卡（只读；/管家 审计 看动作，/管家 权限 看能力）
/截图  截当前屏幕发给你（等同 /电脑 截图）
/身体  看桌面这只大肥鱼现在是什么状态（陪/睡）；/身体 决策 看她自己选过什么
/桌宠  一张总览：身体、当前活动、情绪、念头、自主决定、位置；/桌宠 过来|回去 也能挪她
/桌宠 开|关  显示/隐藏桌面窗口（进程不杀，随时能开回来）；/桌宠 开关 一键切换
/偷看  让她看一眼当前屏幕并用自己的话说出来（敏感窗口会闭眼）
/醒来  从趴下状态醒过来
/过来  桌面身体挪到你鼠标附近；/回去 回屏幕角落待着
/电脑  桌面与整机控制：/电脑 看｜截图｜打开 应用｜切换 标题｜点击 x y｜输入 文本｜按键 ctrl+s｜滚动 n｜关闭 应用｜服务 状态 名称｜注册表 读/写 HKCU\\...｜电源 锁屏/睡眠/重启/关机/取消｜执行 命令｜权限
/找文件 关键词  搜桌面/下载/文档/图片/视频（只读）
/读文件 路径  读文本/代码/日志（只读，限 2MB，不执行内容）
/复制 源 到 目标  单文件复制（L1，可撤销）
/移动 源 到 目标  单文件移动（同盘，L1，可撤销）
/新建文件夹 路径  建一层空目录（L1，可撤销）
/重命名 源 为 新名  单文件改名（L1，可撤销）
/压缩 源 到 目标.zip  单文件/目录压成 zip（L1，可撤销）
/隔离 路径  移入隔离区，不永久删除（L1 自动；至少 7 天内可 /恢复隔离）
/恢复隔离 [任务ID]  从隔离区恢复最近一次或指定任务
/整理桌面  直接整理桌面（L1 自动，可撤销）；加“预览”只出计划
/整理下载  直接整理下载（L1 自动，可撤销）；加“预览”只出计划
/整理文档  直接整理文档（L1 自动，可撤销）；加“预览”只出计划
/撤销  撤销最近一次文件整理
/惊喜  让她现在给你弄个小惊喜
/语音 内容  让她用语音说这句话
/画画 描述 / 群管理：/踢人 /禁言 /解禁 /群公告 /撤回  让她现场画一张给你（不用填也行）
/周报图 [天数]  把这几天的群聊画成一张图发出来
/找谁聊  看她现在想找哪个朋友、为什么想找；/找谁聊 名字 就让她真去聊
/别找他 名字  以后不主动找这个人
/记住 内容  真记进她的记忆里（不是嘴上说记下了）
/记忆 [关键词]  看她记着哪些事
/改记忆 编号 新说法  改掉一条记岔的；/记忆删 编号 删一条
/隐私              看哪些事不能说；/隐私 隐藏|私聊|公开 关键词 改档位
/他是谁 <QQ号> —— 她对这人的认知（没印象时会现学一次）
/忘记 关键词  忘掉相关的事（进回收站，能撤销）
/出书 [这个月/全部/最近N天]  把日记装订成一本发给你
/技能 [名字]  看我给自己加的小功能
/工具  看真实工具链；/工具 任务 <目标> 自动选工具执行
/答题 [标题]  读当前页面题目，出答案草稿；不自动填、不提交
/加功能 描述  让我给自己做一个新功能
/自学 主题  把主题放进我的自学队列
/权限  看我现在的权限
/记住 [内容]  让我记住一件事
/忘掉 [关键词]  删掉相关的记忆
/静音 2h  这段时间别主动找你（30m / 2h / 1d）
/取消静音
/帮助  再看一遍"""


def _cut_at_boundary(text: str, limit: int) -> str:
    """按字数硬截时退到最近的标点，别切出半句（"我今天去"这种半截最伤）。"""
    head = str(text or "")[: max(1, int(limit))]
    for mark in ("。", "！", "？", "；", "，", "、", "，", " "):
        pos = head.rfind(mark)
        if pos >= max(6, int(limit * 0.5)):
            return head[: pos + 1].rstrip("，,、；; ")
    return head.rstrip("，,、；; ")


def compact_chat(text: str, max_chars: int = 220) -> str:
    """把聊天回复压成短句，避免一段小作文。"""
    text = (text or "").strip()
    if not text:
        return ""
    text = re.sub(r"\n{2,}", "\n", text)
    text = re.sub(r"\s*\n\s*", " ", text)
    parts = [p.strip() for p in re.split(r"(?<=[。！？!?；;])", text) if p.strip()]
    if not parts:
        return text[:max_chars]
    out = ""
    for part in parts:
        if out and len(out) + len(part) > max_chars:
            break
        out += part
    if not out:
        # 2026-11-17 修：以前直接 text[:max_chars] 硬切，第一句就超长时会把话切成半句
        out = _cut_at_boundary(text, max_chars)
    elif len(out) < len(text):
        # 尽量保留最后一句问话，聊天里有钩子比把话说完重要
        last = parts[-1]
        if "?" in last or "？" in last:
            if len(last) <= 40 and last not in out:
                out = out.rstrip("，,；;、 ") + " " + last
    out = out.strip()
    if len(out) > max_chars:
        out = _cut_at_boundary(out, max_chars)
    return out

# 只删「AI 式提供帮助」的**整句收尾**（"如果你需要的话，我可以帮你看看。"）。
# 2026-11-17 修：以前是一条 `(?:如果你需要|需要我|要不要我|我可以帮你).{0,30}[。]?`
# 的贪婪正则，会从句子中间开始吃——实测：
#   '爸爸，要不要我给你唱首歌'   -> '爸爸，'
#   '我可以帮你查一下明天天气啊' -> ''（整句没了）
#   '我在呢，需要我做什么就说'   -> '我在呢，'
# 这就是"说话说一半"的元凶之一（"要不要我陪你"是她最自然的关心话，不能说）。
# 现在只在**最后一句、且整句以条件式套话开头**时删；正常邀请/关心一律保留。
_AI_HELP_TAIL = re.compile(
    r"^(?:如果你需要|如果需要|需要的话|有需要(?:的话)?|随时(?:可以)?(?:告诉|找)我|"
    r"希望(?:这些|以上)?(?:能|可以)?帮到你|希望能帮到你)"
)


def _strip_ai_help_tail(text: str) -> str:
    """把末尾那句"如果你需要的话…"删掉；只有一句时不动（不能删空）。"""
    body = str(text or "")
    parts = [p for p in re.split(r"(?<=[。！？!?\n])", body) if p.strip()]
    if len(parts) <= 1:
        return body
    if _AI_HELP_TAIL.match(parts[-1].strip()):
        return "".join(parts[:-1]).strip()
    return body


def _collapse_repeats(text: str) -> str:
    """压掉生成时粘在一起的重复前缀/重复句。

    2026-11-28 她发过“刚才想跟你说的：刚才想跟你说的：刚才想跟你说的：……”，
    2026-12-05 又出现过“刚在B站看了《A？刚在B站看了《B》……”这种拼接。
    这不是“复读”的性格问题，是文本在出口前被重复拼接了；先在这里压掉。
    """
    body = str(text or "")
    # 1) 开头整段前缀连续重复 2 次以上：只留一份。
    for _ in range(3):
        match = re.match(r"^(.{6,40}?)(?:\1){1,}", body)
        if not match:
            break
        prefix = match.group(1)
        if len(re.sub(r"\W", "", prefix)) < 6:
            break
        body = prefix + body[match.end():]
    # 2) 相邻两整句一模一样：只留一句。
    parts = re.split(r"(?<=[。！？!?])", body)
    kept: list[str] = []
    for part in parts:
        if kept and part.strip() and part.strip() == kept[-1].strip():
            continue
        kept.append(part)
    return "".join(kept)


def clean_reply(text: str, name: str = "", max_chars: int = 180) -> str:
    text = (text or "").strip()
    if not text:
        return ""
    text = _collapse_repeats(text)
    # 2026-11-27：她把内部提示词当成台词发出来过
    # “用户要求我以蓝鲸娘‘我’的第一人称，随口补一句相关的事。”
    # 这类第三人称的指令/提示词泄漏，一律不往聊天里送。
    if re.match(r"^(?:用户|系统|开发者|提示词|指令)\s*(?:要求|让|说|规定|提示)", text):
        return ""
    if "蓝鲸娘" in text and "第一人称" in text:
        return ""
    text = re.sub(r"作为(一个)?(AI|人工智能|语言模型)[，,：:]?", "", text, flags=re.I)
    text = re.sub(
        r"^(?:好的|好呀|当然|当然可以|没问题|可以的)[，,。！!]\s*", "", text
    )
    text = re.sub(r"^以下是.{0,24}[：:]\s*", "", text)
    text = re.sub(r"^这是(?:为你|给你).{0,24}[：:]\s*", "", text)
    text = re.sub(
        r"^(首先|其次|再次|最后|总的来说|总之|值得注意的是|不得不说)[，,：:]\s*",
        "",
        text,
    )
    text = re.sub(
        r"(?:(?<=^)|(?<=[。！？；\n]))\s*(?:首先|其次|再次|最后)[，,：:]\s*",
        "",
        text,
    )
    text = re.sub(
        r"(?:(?<=^)|(?<=[。！？；\n]))\s*(?:\d+[.、]|[-*•])\s*",
        "",
        text,
    )
    text = re.sub(r"(?<=\s)\d+[.、]\s*", "，", text)
    text = re.sub(r"我理解你的感受[，,：:]?", "", text)
    text = re.sub(r"(?:听起来你|我能理解你)[，,：:]?", "", text)
    text = re.sub(r"(?:总的来说|综上所述|总之|简单来说|换句话说|需要注意的是|值得一提的是|不难看出|可以看出)[，,：:]?", "", text)
    text = re.sub(r"^(我理解你的感受|听起来你|如果你愿意|希望能帮到你)[，,：:]\s*", "", text)
    text = re.sub(r"希望(?:这些|以上)?(?:能|可以)?帮到你[。.!！]?", "", text)
    text = _strip_ai_help_tail(text)
    text = re.sub(r"(?m)^\s*(?:[-*•]|\d+[.、])\s*", "", text)
    text = re.sub(r"([，,]){2,}", "，", text)
    text = re.sub(r"\s+([，,。.!！?？；;：:])", r"\1", text)
    if text.startswith("```"):
        text = re.sub(r"^```[a-zA-Z]*\s*", "", text)
        text = re.sub(r"\s*```$", "", text)
    text = re.sub(r"\*\*(.+?)\*\*", r"\1", text)
    text = re.sub(r"__(.+?)__", r"\1", text)
    text = re.sub(r"^#{1,6}\s*", "", text, flags=re.MULTILINE)
    text = text.replace("`", "")
    if name:
        text = re.sub(rf"^\s*{re.escape(name)}\s*[：:]\s*", "", text)
    text = re.sub(r"^\s*['\"](.+)['\"]\s*$", r"\1", text, flags=re.DOTALL)
    text = re.sub(r"\n{3,}", "\n\n", text)
    # 他不喜欢句尾的句号，显得生硬
    stripped = re.sub(r"。+\s*$", "", text.strip())
    if stripped:
        text = stripped
    return compact_chat(text, max_chars=max_chars)

def clean_task_reply(text: str) -> str:
    """任务类回复去 AI 味，但保留必要的步骤和代码。"""
    text = (text or "").strip()
    text = re.sub(r"^```[a-zA-Z]*\s*", "", text)
    text = re.sub(r"\s*```$", "", text)
    text = re.sub(r"作为(一个)?(AI|人工智能|语言模型)[，,：:]?", "", text, flags=re.I)
    text = re.sub(r"^(?:好的|好呀|当然|当然可以|没问题|可以的)[，,。！!]\s*", "", text)
    text = re.sub(r"^(?:以下是|这是为你|这是给你|给你一套).{0,30}[：:]\s*", "", text)
    text = re.sub(r"(?m)^(?:首先|其次|再次|最后|总的来说|总之)[，,：:]\s*", "", text)
    text = re.sub(r"\*\*(.+?)\*\*", r"\1", text)
    text = re.sub(r"^#{1,6}\s*", "", text, flags=re.MULTILINE)
    text = re.sub(r"希望(?:这些|以上)?(?:能|可以)?帮到你[。.!！]?", "", text)
    text = re.sub(r"\n{3,}", "\n\n", text)
    return text.strip()[:5000]

def parse_iso(value: str | None) -> datetime | None:
    if not value:
        return None
    try:
        return datetime.fromisoformat(value)
    except ValueError:
        return None

def _clock_of(value: Any) -> dtime | None:
    """把 "2" "2:00" "02:00" "2点" "凌晨两点" 之类都解析成时间。

    以前只认 `fromisoformat`，于是配置里写 `["2-6"]` 这种常见写法会直接抛错，
    `in_quiet_hours` 恒返回 False —— 所有安静闸静悄悄地全失效（2026-10-29 查出来的）。
    """
    text = str(value or "").strip()
    if not text:
        return None
    text = text.replace("点", ":").replace("时", ":").replace("：", ":")
    text = text.strip(" :")
    try:
        return dtime.fromisoformat(text if ":" in text else f"{int(text):02d}:00")
    except (ValueError, TypeError) as exc:
        _se.handle("brain_util.py::_clock_of::1", exc, level="log")
    # 中文数字（凌晨两点/晚上十一点）
    digits = {"零": 0, "一": 1, "二": 2, "两": 2, "三": 3, "四": 4, "五": 5,
              "六": 6, "七": 7, "八": 8, "九": 9, "十": 10}
    for word, num in digits.items():
        if word in text:
            return dtime(num, 0)
    if "半夜" in text or "午夜" in text:
        return dtime(0, 0)
    return None


def quiet_range(hours: Any) -> tuple[dtime, dtime] | None:
    """把各种写法的安静时段解析成 (起, 止)；解析不出来就是"没设"。"""
    if not hours:
        return None
    if isinstance(hours, str):
        parts: list[Any] = [hours]
    elif isinstance(hours, (list, tuple)):
        parts = list(hours)
    else:
        return None
    if len(parts) >= 2:
        start, end = _clock_of(parts[0]), _clock_of(parts[1])
    elif len(parts) == 1:
        raw = str(parts[0])
        chunks = re.split(r"\s*(?:-|~|到|至|—)\s*", raw)
        if len(chunks) != 2:
            return None
        start, end = _clock_of(chunks[0]), _clock_of(chunks[1])
    else:
        return None
    if start is None or end is None:
        return None
    return start, end


def in_quiet_hours(now: datetime, hours: Any) -> bool:
    span = quiet_range(hours)
    if span is None:
        return False
    start, end = span
    current = now.time()
    if start == end:
        return False
    if start <= end:
        return start <= current < end
    return current >= start or current < end

def human_gap(then: datetime | None, now: datetime) -> str:
    """「刚刚 / 12 分钟前 / 3 小时前 / 2 天前」。

    第 5 批起真实现在 `deepseek_qq/reply_text.human_gap`（那儿有单测），
    这里保留同名门面，老调用点一个都不用改。
    """
    from . import reply_text

    return reply_text.human_gap(then, now)

def split_bubbles(text: str, max_parts: int = 3, target_chars: int = 26) -> list[str]:
    """把一条回复拆成几小条，像真人在手机上一条条打字。

    2026-11-10 阿明说「她讲话老是一大段一大段的」。查日志发现：她习惯用**逗号**
    把两三件事串成一句（72% 的回复有 ≥2 个逗号，只有 2.5% 用句号），而老代码只在
    句末标点处切、实在没有就在正中间那个逗号拦腰切断（拆出「晚安晚安，」+「梦里别跑去查考研」）。
    现在：先按句末切，长片段再按逗号/顿号按 target_chars 攒句，汇报/清单/代码块整条不拆。
    """
    text = (text or "").strip()
    if not text:
        return []
    if "```" in text or "\n- " in text or text.startswith(("【", "[", "#")):
        return [text]  # 汇报、清单、代码、引用块本来就是一整块
    if len(text) < max(10, target_chars - 6):
        return [text]
    raw = [p.strip() for p in re.split(r"(?<=[。！？!?…~～])", text) if p.strip()]
    pieces: list[str] = []
    for part in raw:
        if len(part) <= target_chars:
            pieces.append(part)
        else:
            pieces.extend(_split_by_comma(part, target_chars))
    pieces = [p for p in pieces if p]
    pieces = _merge_fragments(pieces)
    if len(pieces) <= 1:
        return [text]
    if len(pieces) > max_parts:
        pieces = pieces[: max_parts - 1] + ["".join(pieces[max_parts - 1 :])]
    return [p for p in pieces if p]


def _effective_len(text: str) -> int:
    """去掉纯标点/空白后的字数——"喂，"实际只有一个字。"""
    return len(re.sub(r"[，,。！？!?；;、…~～\s]+", "", text))


def _merge_fragments(pieces: list[str]) -> list[str]:
    """把只有 1 个有效字的孤立气泡并回邻居——"喂""…"单独发一条不像人话。

    target_chars 从 26 收到 12 后，按句末标点切分那条路会把「喂，」「…」
    切成单字片（逗号那条路本来就有末尾 <4 字并回的保护，句末这条漏了）。
    2026-11-18 门禁抓到：旧参数 2 个、新参数 9 个碎气泡。
    注意判据要用去标点后的有效字数：出口整形会剥掉尾逗号，"喂，"发出去就是"喂"。
    """
    out: list[str] = []
    pending = ""                          # 句首短片：先悬着，等下一句接上
    for piece in pieces:
        if not piece:
            continue
        if pending:
            piece, pending = pending + piece, ""
        if _effective_len(piece) < 2:
            if out:
                out[-1] += piece
            else:
                pending = piece
        else:
            out.append(piece)
    if pending:
        if out:
            out[-1] += pending
        else:
            out.append(pending)
    if len(out) >= 2 and _effective_len(out[-1]) < 2:
        out[-2] += out[-1]
        out.pop()
    return [p for p in out if p]


def _split_by_comma(part: str, target_chars: int) -> list[str]:
    """按逗号/顿号把长片段攒成几条，每条大致 target_chars，别切出两个字的气泡。"""
    # 她常拿空格当断句（"终于肯睡了 鱼就不吵你"），所以空格后面跟中文也算断点
    chunks = [
        c.strip()
        for c in re.split(r"(?<=[，,、；;])\s*|\s+(?=[\u4e00-\u9fff])", part)
        if c.strip()
    ]
    if len(chunks) <= 1:
        return [part]
    out: list[str] = []
    buf = ""
    for chunk in chunks:
        if buf and len(buf) + len(chunk) > target_chars:
            out.append(buf)
            buf = chunk
        else:
            buf += chunk
    if buf:
        out.append(buf)
    if len(out) >= 2 and len(out[-1]) < 4:  # 吊在末尾的两个字并回去
        out[-2] += out[-1]
        out.pop()
    return out

# 打字速度档位：他嫌慢时一句话就能调，不用改一堆数字
_SPEED_FACTOR = {
    "fastest": 0.30, "超快": 0.30,
    "fast": 0.50, "快": 0.50,
    "normal": 1.0, "正常": 1.0, "": 1.0,
    "slow": 1.6, "慢": 1.6,
}


def compute_typing_delay(
    text: str,
    mood: dict[str, Any] | None,
    now: datetime,
    settings: dict[str, Any],
    rng: Any = random,
) -> float:
    """按字数、心情、时间算一个像人的回复延迟（秒）。

    2026-11-23：4.5 字/秒、1.4 秒读延迟、30 秒上限、0.08 慢回概率都不再固定；
    由 adaptive 按能量/关系/负载现算。`settings` 只保留主人明确选的 speed 档位。
    """
    cps_base = adaptive.typing_chars_per_second()
    read_base = adaptive.typing_read_delay_seconds()
    max_delay = adaptive.typing_max_delay_seconds()
    slow_chance = adaptive.slow_reply_chance()
    slow_low, slow_high = adaptive.slow_reply_seconds()
    if not adaptive.bound():
        # 离线/测试路径：没有 Store 就没有全系统状态可投影，只认调用方显式传入的
        # 节奏参数；一个都没有就返回 0 秒（这轮不拖延），不拿旧数字兜底。
        cps_base = float(settings.get("chars_per_second") or 0.0)
        read_base = float(settings.get("read_delay_seconds") or 0.0)
        max_delay = float(settings.get("max_delay_seconds") or 0.0)
        slow_chance = float(settings.get("slow_reply_chance") or 0.0)
        slow = settings.get("slow_reply_seconds") or []
        if isinstance(slow, (list, tuple)) and len(slow) >= 2:
            slow_low, slow_high = float(slow[0]), float(slow[1])
    if cps_base <= 0 or max_delay <= 0:
        return 0.0
    cps = max(1.5, rng.gauss(cps_base, cps_base * 0.25))  # 相对变异，不是固定 4.5
    delay = read_base + len(text) / cps
    delay *= rng.uniform(0.85, 1.15)  # 思考时间微微随机，别把上限顶满
    energy = float((mood or {}).get("energy", 0.5))
    valence = float((mood or {}).get("valence", 0))
    if energy < adaptive.sleep_auto_energy():
        delay *= rng.uniform(1.1, 1.6)
    if valence < -0.3:
        delay *= rng.uniform(1.1, 1.3)
    elif valence > 0.4:
        delay *= rng.uniform(0.8, 0.95)
    # 深夜/凌晨的加成也由昼夜节律给，不是硬编码 1.4。
    delay *= 1.0 + 0.5 * (1.0 - adaptive.circadian(now.hour + now.minute / 60.0))
    delay = min(delay, max_delay)
    if energy < adaptive.sleep_auto_energy():
        slow_chance *= 1.0 + adaptive.pressure()  # 累的时候更想慢回
    if rng.random() < slow_chance:
        delay = rng.uniform(float(slow_low), float(slow_high))
    # 档位（fastest/fast/normal/slow）：主人明确偏好，保留为乘性档位。
    factor = _SPEED_FACTOR.get(str(settings.get("speed") or "normal").strip().lower(), 1.0)
    delay *= factor
    floor = max(0.2, 0.5 + 0.4 * (1.0 - energy))
    return max(floor, min(delay, max_delay * 2.0))
