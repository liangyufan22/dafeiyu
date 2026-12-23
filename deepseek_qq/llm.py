"""DeepSeek 客户端（OpenAI 兼容 /chat/completions），只用标准库。"""

from __future__ import annotations

import base64
import json
import logging
import os
import random
import re
import threading
import time
import urllib.error
import urllib.request
from datetime import datetime
from pathlib import Path
from typing import Any

log = logging.getLogger(__name__)

# 中转站偶尔不报 HTTP 错，而是把错误话术当正文返回来（2026-11-06 实测：
# 表情包描述、B 站学习摘要里混进「模型请求失败，请稍后重试或更换模型」，
# 后来还被当成她说的话发进群里）。这种"内容"既不能入库，也不能拿去说话。
ERROR_TEXT_MARKERS = (
    "模型请求失败", "请稍后重试", "稍后再试", "insufficient_user_quota",
    "upstream service", "rate limit", "余额不足", "invalid_api_key",
    "请求过于频繁", "服务暂时不可用", "系统繁忙", "服务异常",
)


def looks_like_error_text(text: str) -> bool:
    """这句"回复"其实是上游的错误提示吗？（长文里顺带提一句不算）"""
    body = (text or "").strip()
    low = body.lower()
    if not body or len(body) > 120:
        return False
    if any(marker in low for marker in ERROR_TEXT_MARKERS):
        return True
    # 「更换模型」日常聊天也会说，只有跟"失败/重试"挤在一起、而且很短，才算错误提示
    if len(body) <= 40 and "更换模型" in body and ("失败" in body or "重试" in body):
        return True
    return False

_USAGE_LOCK = threading.Lock()


class LLMError(RuntimeError):
    pass


def _json_mode_rejected(message: str) -> bool:
    """上游是不是在抱怨 response_format/json 这个词？（这类 400 换个写法就能过）"""
    low = str(message or "").lower()
    if "response_format" in low:
        return True
    if "must contain the word" in low and "json" in low:
        return True
    if "json_object" in low and "400" in low:
        return True
    return False


def parse_json(text: str) -> dict[str, Any]:
    """从模型输出里尽量抠出一个 JSON 对象。"""
    text = (text or "").strip()
    if text.startswith("```"):
        text = re.sub(r"^```[a-zA-Z]*\s*", "", text)
        text = re.sub(r"\s*```$", "", text).strip()
    try:
        data = json.loads(text)
        return data if isinstance(data, dict) else {}
    except json.JSONDecodeError:
        log.debug("可选步骤失败，跳过（%s）", __name__)  # silent-ok: llm:L73 副路径，失败不影响本轮结果
    start, end = text.find("{"), text.rfind("}")
    if start != -1 and end > start:
        try:
            data = json.loads(text[start : end + 1])
            return data if isinstance(data, dict) else {}
        except json.JSONDecodeError:
            return {}
    return {}


# 短任务：输出就几个字或一段 JSON，开思考等于把 max_tokens 全喂给推理
DEFAULT_NO_THINK = (
    "people_memory",
    "people_learn",
    "reflect",
    "group_memory",
    "memory_router",
    "learn_digest",
    "sticker_judge",
    "vision",
    "scene_judge",
    # 对话规划只输出一个小 JSON（意图/话题/该答什么），思考纯属白等 3~5 秒。
    # 实测私聊每轮都跑它，加上思考就把 5 秒的回复拖到 10 秒以上。
    "logic_plan",
    "logic_plan_retry",
    "pc_goal_route",
    "intent",
    # 2026-11-17 晚实测：同一个模型、同一句提示词，只改推理档位，结果天差地别——
    #   medium: finish_reason=length，正文 0~1 字（200 token 里 198 给了推理）
    #   off   : finish_reason=stop  ，正文完整，2.4 秒返回
    # 聊天路径开着思考，等于让她把话全想在心里、一个字说不出来。
    # 晚上 22:07 那条"鱼卡在网路那头了"就是这么来的。
    #
    # ⚠️ 这里**不能**放 "chat"：`chat()` 的 purpose 默认值就是 "chat"，
    # 全库有 45 处调用不传 purpose（记忆提炼、画画、群判断…），有些真需要推理。
    # 对话主路径改在 brain_reply.py / reply/context.py 里显式传 off（见那两处注释）。
    "comfort",
    "proactive",
    "proactive_owner",
    "moment",
    "friend_initiative",
    "voice",
    # 自更新每一步只吐一个 JSON 动作，不需要长推理；思考会和正文抢 max_tokens，
    # 关掉思考才能把 16000 的预算尽量留给真正要写的代码/补丁。
    "self_dev",
)


# ---------------------------------------------------------------- 上游健康
# 中转站会整片 502/403（"Upstream service temporarily unavailable"/"用户已被封禁"）。
# 以前每条路径都各自重试：意识循环每分钟一次、记忆整理、人物学习……一晚上能撞几百次，
# 既白刷日志又可能把账号撞进更严的限制，所以做全局熔断：连续 N 次失败就静默一段时间。
#
# 2026-11-11 大检查（docs/plan-speaking-audit-1111.md）发现光"停 180 秒"不够：
# 余额不足、key 失效、参数错这类**再试一万次也一样**，却被当成"临时抖动"，
# 于是整夜每 2.5 分钟撞一次 —— 日志里 97% 的 HTTP 都是这么来的。
# 现在按"再试有没有用"分类：
#   billing    403 insufficient balance / 余额不足   —— 停 1 小时（并通知主人）
#   auth       401 / 403 被封禁、key 错              —— 停 1 小时
#   request    400 / 422 参数错                       —— 停 1 小时（多半是我们自己的 bug）
#   rate       429                                    —— 停 5 分钟
#   transient  5xx / 连不上 / 超时                    —— 停 180 秒（老行为）
BREAKER_AFTER = 3
BREAKER_SECONDS = 180.0
PERMANENT_SECONDS = 3600.0
RATE_SECONDS = 300.0
COOLDOWN_OF = {
    "billing": PERMANENT_SECONDS,
    "auth": PERMANENT_SECONDS,
    "request": PERMANENT_SECONDS,
    "rate": RATE_SECONDS,
    "transient": BREAKER_SECONDS,
}
KIND_LABEL = {
    "billing": "余额不足",
    "auth": "key 失效或被封",
    "request": "请求参数不对",
    "rate": "被上游限流",
    "transient": "上游抖动",
}
PERMANENT_KINDS = ("billing", "auth", "request")
_BILLING_HINTS = ("insufficient", "balance", "quota", "余额", "欠费", "billing", "payment")
_AUTH_HINTS = (
    "invalid_api_key", "unauthorized", "forbidden", "api key",
    "token verify", "封禁", "banned", "deactivated",
)
_HTTP_CODE_RE = re.compile(r"HTTP\s*(\d{3})")

_HEALTH: dict[str, Any] = {
    "fails": 0,
    "kind": "",
    "last_error": "",
    "last_error_at": 0.0,
    "last_ok_at": 0.0,
    "ok_count": 0,
    "skip_count": 0,
    "by_purpose": {},
    "fail_logged": {},
    "open_until": 0.0,
    "recovered": 0,
}


def classify_failure(message: str, status: int | None = None) -> str:
    """这次失败再试有没有用？（billing / auth / request / rate / transient）"""
    text = str(message or "")
    low = text.lower()
    code = status
    if code is None:
        hit = _HTTP_CODE_RE.search(text)
        if hit:
            code = int(hit.group(1))
    if code in (401, 402):
        return "auth"
    if code == 403:
        return "billing" if any(h in low for h in _BILLING_HINTS) else "auth"
    if code in (400, 422):
        return "request"
    if code == 429:
        return "rate"
    if any(h in low for h in _BILLING_HINTS):
        return "billing"
    if any(h in low for h in _AUTH_HINTS):
        return "auth"
    return "transient"


def _open_left(now: float | None = None) -> float:
    """熔断还要持续多少秒（0 表示现在可以试）。"""
    now = time.time() if now is None else now
    if int(_HEALTH["fails"]) < BREAKER_AFTER:
        return 0.0
    kind = str(_HEALTH.get("kind") or "transient")
    nxt = float(_HEALTH.get("open_until") or 0.0)
    if nxt:
        return max(0.0, nxt - now)
    return max(0.0, COOLDOWN_OF.get(kind, BREAKER_SECONDS) - (now - float(_HEALTH["last_error_at"] or 0.0)))


def health() -> dict[str, Any]:
    """给 /api/status、/api/health 看的上游健康快照。"""
    left = _open_left()
    kind = str(_HEALTH.get("kind") or "")
    return {
        "fails": int(_HEALTH["fails"]),
        "skip_count": int(_HEALTH["skip_count"]),
        "ok_count": int(_HEALTH["ok_count"]),
        "kind": kind,
        "kind_label": KIND_LABEL.get(kind, ""),
        "permanent": kind in PERMANENT_KINDS,
        "recovered": int(_HEALTH.get("recovered") or 0),
        "last_error": str(_HEALTH["last_error"])[:200],
        "last_error_at": (
            datetime.fromtimestamp(_HEALTH["last_error_at"]).isoformat(timespec="seconds")
            if _HEALTH["last_error_at"]
            else ""
        ),
        "last_ok_at": (
            datetime.fromtimestamp(_HEALTH["last_ok_at"]).isoformat(timespec="seconds")
            if _HEALTH["last_ok_at"]
            else ""
        ),
        "breaker_open": left > 0,
        "breaker_seconds_left": int(left),
        "by_purpose": {k: dict(v) for k, v in (_HEALTH.get("by_purpose") or {}).items()},
    }


def note_ok(purpose: str | None = None) -> None:
    fails = int(_HEALTH["fails"])
    if fails >= BREAKER_AFTER:
        log.warning(
            "上游恢复（之前连续失败 %d 次：%s）",
            fails, KIND_LABEL.get(str(_HEALTH.get("kind") or ""), "未知"),
        )
        _HEALTH["recovered"] = int(_HEALTH.get("recovered") or 0) + 1
    _HEALTH["fails"] = 0
    _HEALTH["kind"] = ""
    _HEALTH["open_until"] = 0.0
    _HEALTH["fail_logged"] = {}
    _HEALTH["ok_count"] = int(_HEALTH["ok_count"]) + 1
    _HEALTH["last_ok_at"] = time.time()
    if purpose:
        row = dict(_HEALTH["by_purpose"].get(purpose) or {})
        row["fails"] = 0
        row["last_ok_at"] = _HEALTH["last_ok_at"]
        _HEALTH["by_purpose"][purpose] = row


def note_fail(message: str, *, purpose: str | None = None, kind: str | None = None) -> None:
    """记一次失败。同类只报一条（1 / 10 / 100 次），其余降到 DEBUG。"""
    now = time.time()
    kind = kind or classify_failure(str(message))
    _HEALTH["fails"] = int(_HEALTH["fails"]) + 1
    _HEALTH["last_error"] = str(message)[:400]
    _HEALTH["last_error_at"] = now
    _HEALTH["kind"] = kind
    _HEALTH["open_until"] = now + COOLDOWN_OF.get(kind, BREAKER_SECONDS)
    if purpose:
        row = dict(_HEALTH["by_purpose"].get(purpose) or {})
        row["fails"] = int(row.get("fails") or 0) + 1
        row["last_fail_at"] = now
        _HEALTH["by_purpose"][purpose] = row
    seen = int(_HEALTH["fail_logged"].get(kind) or 0) + 1
    _HEALTH["fail_logged"][kind] = seen
    label = KIND_LABEL.get(kind, "上游出错")
    if seen == 1:
        log.error("上游出错（%s）：%s", label, str(message)[:160])
    elif seen in (10, 100, 1000, 10000):
        log.warning("上游还是不行（%s），已经连撞 %d 次，明细看控制台「上游」卡", label, seen)
    else:
        log.debug("上游出错（%s）：%s", label, str(message)[:160])


def breaker_open() -> bool:
    return _open_left() > 0


def reset_health() -> None:
    _HEALTH.update({
        "fails": 0,
        "kind": "",
        "last_error": "",
        "last_error_at": 0.0,
        "skip_count": 0,
        "open_until": 0.0,
        "fail_logged": {},
    })


class DeepSeekLLM:
    name = "deepseek"

    def __init__(
        self,
        api_key: str,
        base_url: str = "https://api.deepseek.com",
        model: str = "deepseek-chat",
        temperature: float = 1.05,
        max_tokens: int = 700,
        timeout: int = 90,
        usage_path: Path | str | None = None,
        daily_token_budget: int = 0,
        max_prompt_chars: int = 24000,
        thinking: str = "auto",
        system_mode: str = "system",
        reasoning_effort: str = "",
        fallback_models: list[str] | None = None,
    ):
        self.api_key = api_key
        self.base_url = base_url.rstrip("/")
        self.model = model
        # 同一供应商分组里换模型重试：503/超时的时候，主模型可能被限流，
        # 换一个同组模型往往能立刻出字。400 内容审核不换（换模型也过不了审）。
        self.fallback_models = [
            str(item).strip() for item in (fallback_models or [])
            if str(item).strip() and str(item).strip() != model
        ]
        self.temperature = temperature
        self.max_tokens = max_tokens
        self.timeout = timeout
        self.usage_path = Path(usage_path) if usage_path else None
        self.daily_token_budget = max(0, int(daily_token_budget or 0))
        self.max_prompt_chars = max(4000, int(max_prompt_chars or 24000))
        # 有的接入是推理模型（deepseek-v4.1-flash 之类）：思考 token 会吃掉 max_tokens，
        # 聊天场景必须能关掉，否则回复会被“想”完，内容变空。
        self.thinking = str(thinking or "auto").strip().lower()
        # 撞过"思考吃满 max_tokens → 空内容"的用途，下次直接不开思考，省一次白跑。
        # 这些是短 JSON / 打分类任务，本来就不需要推理，先禁掉省一次白跑。
        self._no_think_purposes: set[str] = set(DEFAULT_NO_THINK)
        # 有些中转网关会静默丢掉 role=system 的消息（人设直接没了），
        # 这种接入要把设定并进第一条 user 消息，用 merge。
        self.system_mode = str(system_mode or "system").strip().lower()
        # 推理档位：off / low / medium / high（中转站按 reasoning_effort 认）
        self.reasoning_effort = str(reasoning_effort or "").strip().lower()
        self.last_elapsed = 0.0
        self._budget_cache: tuple[str, int] | None = None
        self.budget_bypass = False
        self.monitor = None

    def set_budget_bypass(self, enabled: bool) -> None:
        self.budget_bypass = bool(enabled)

    def _used_today(self) -> int:
        if not self.usage_path or not self.usage_path.exists():
            return 0
        today = datetime.now().date().isoformat()
        if self._budget_cache and self._budget_cache[0] == today:
            return self._budget_cache[1]
        total = 0
        try:
            with self.usage_path.open("r", encoding="utf-8") as handle:
                for line in handle:
                    try:
                        item = json.loads(line)
                    except json.JSONDecodeError:
                        continue
                    if str(item.get("at") or "").startswith(today):
                        total += int(item.get("total") or 0)
        except OSError:
            return 0
        self._budget_cache = (today, total)
        return total

    def _merge_system(self, messages: list[dict[str, Any]]) -> list[dict[str, Any]]:
        """把 system 正文并进第一条 user 消息，绕开“网关丢 system”的坑。"""
        heads = [
            str(item.get("content") or "")
            for item in messages
            if item.get("role") in ("system", "developer")
        ]
        heads = [h.strip() for h in heads if h.strip()]
        if not heads:
            return messages
        rest = [dict(item) for item in messages if item.get("role") not in ("system", "developer")]
        prefix = "【你的设定与规则，必须严格遵守】\n" + "\n\n".join(heads) + "\n\n【下面是对话内容】"
        # 设定必须钉在请求的**第一条**：上游是按相同前缀算上下文缓存的，而历史消息会
        # 随窗口滑动、每条 text[:240] 截断而变化。以前并进"第一条 user 消息"，一旦历史
        # 以她的回复开头，人设就被挤到第二条，请求头部每次都不一样 → 缓存整年 miss。
        head = rest[0] if rest else None
        if head is None or head.get("role") != "user":
            # 头一条不是用户消息（典型：历史以她的回复开头）→ 单独插一条打头
            rest.insert(0, {"role": "user", "content": prefix})
            return rest
        content = head.get("content")
        if isinstance(content, list):
            head["content"] = [{"type": "text", "text": prefix}] + content
        else:
            head["content"] = prefix + "\n" + str(content or "")
        rest[0] = head
        return rest

    MERGE_HEADER = "【你的设定与规则，必须严格遵守】"

    @staticmethod
    def _shrink(text: str, limit: int) -> str:
        """太长就砍中间（保住开头的人设和结尾的规则）。"""
        text = str(text or "")
        if len(text) <= limit:
            return text
        keep_head = int(limit * 0.62)
        keep_tail = max(0, limit - keep_head - 40)
        cut = len(text) - keep_head - keep_tail
        return (text[:keep_head] + f"\n……（中间省略 {cut} 字符）……\n"
                + (text[-keep_tail:] if keep_tail else ""))

    @staticmethod
    def _content_chars(content: Any) -> int:
        """一段 content 有多长。图片按固定量估，绝不能把 base64 当文字算。"""
        if isinstance(content, str):
            return len(content)
        if isinstance(content, list):
            total = 0
            for part in content:
                if isinstance(part, dict):
                    kind = str(part.get("type") or "")
                    if kind == "text":
                        total += len(str(part.get("text") or ""))
                    elif kind in ("image_url", "input_image", "image"):
                        total += 1200        # 一张图当 1200 字符的预算，别让 base64 撑爆
                    else:
                        total += 80
                else:
                    total += len(str(part))
            return total
        return len(str(content or ""))

    def _fit_messages(self, messages: list[dict[str, str]]) -> list[dict[str, str]]:
        total = sum(self._content_chars(item.get("content")) for item in messages)
        if total <= self.max_prompt_chars:
            return messages
        system = [item for item in messages if item.get("role") == "system"]
        rest = [item for item in messages if item.get("role") != "system"]
        # merge 模式下设定挂在第一条消息里，裁剪时必须保住它（也顺手保住图片）
        head: list[dict[str, str]] = []
        if not system and rest and self.MERGE_HEADER in str(rest[0].get("content") or ""):
            head = [rest[0]]
            rest = rest[1:]
        kept: list[dict[str, str]] = []
        used = sum(self._content_chars(item.get("content")) for item in system + head)
        for item in reversed(rest):
            length = self._content_chars(item.get("content"))
            if kept and used + length > self.max_prompt_chars:
                break
            kept.append(item)
            used += length
        kept.reverse()
        if not kept and rest:
            kept = [rest[-1]]
        # 设定段自己超预算也要裁：否则单条 system 就能把 prompt 撑到十几万字符
        ceiling = max(4000, int(self.max_prompt_chars * 0.75))
        for item in system[-1:] + head:
            content = item.get("content")
            # 多模态（图片/文件）一律不碰：它不是文字，砍了就废了
            if not isinstance(content, str):
                continue
            if len(content) > ceiling:
                item["content"] = self._shrink(content, ceiling)
                log.debug("设定段过长（%s 字符），砍到 %s 字符再发", len(content), ceiling)
        fitted = system[-1:] + head + kept
        final = sum(self._content_chars(item.get("content")) for item in fitted)
        # 兜底：不管超长的是哪一段（历史、聊天记录、额外提示），最后总长度必须压在上限内
        if final > self.max_prompt_chars:
            log.debug("prompt 超预算：%s 字符（上限 %s），继续压", final, self.max_prompt_chars)
            strings_only = [x for x in fitted if isinstance(x.get("content"), str)]
            for item in sorted(strings_only, key=lambda x: len(x["content"]), reverse=True):
                content = item["content"]
                over = sum(self._content_chars(x.get("content")) for x in fitted) - self.max_prompt_chars
                if over <= 0:
                    break
                target = max(2000, len(content) - over)
                if target >= len(content):
                    continue
                item["content"] = self._shrink(content, target)
            final = sum(self._content_chars(item.get("content")) for item in fitted)
            if final > self.max_prompt_chars:
                log.debug("压到底还有 %s 字符（上限 %s），先发出去", final, self.max_prompt_chars)
        return fitted

    def _request_with_fallback(self, messages: list[dict[str, Any]], **kwargs: Any) -> str:
        """先走主模型；5xx/超时/空内容时，在同一供应商分组里换模型再试。

        400 是内容审核或请求格式问题，换模型通常也一样被拒，所以不在这里空烧；
        401 是 key 失效，换模型救不了。真正该换的是“分组整体抖动”时的 503/502。
        """
        primary = self.model
        try:
            try:
                return self._request(messages, **kwargs)
            except LLMError as exc:
                msg = str(exc)
                # `__new__` 出来的轻量实例（测试/诊断）可能没走 __init__；没有备用模型就按单模型处理。
                fallbacks = list(getattr(self, "fallback_models", None) or [])
                if not fallbacks or "HTTP 400" in msg or "HTTP 401" in msg:
                    raise
                last_exc: Exception = exc
                tried: list[str] = []
                for model in fallbacks:
                    if model == primary:
                        continue
                    tried.append(model)
                    log.warning("LLM[%s] 主模型 %s 失败，换 %s 再试：%s",
                                kwargs.get("purpose") or "chat", primary, model, msg[:120])
                    self.model = model
                    self._fallback_timeout(kwargs)
                    try:
                        return self._request(messages, **kwargs)
                    except Exception as exc2:  # noqa: BLE001
                        last_exc = exc2
                        log.warning("LLM[%s] 备用模型 %s 也失败：%s",
                                    kwargs.get("purpose") or "chat", model, str(exc2)[:120])
                raise LLMError(f"{last_exc}（备用模型也失败：{', '.join(tried)}）")
        finally:
            self.model = primary

    @staticmethod
    def _fallback_timeout(kwargs: dict[str, Any]) -> None:
        """备用模型不能每个都等满 90 秒，否则用户等到天荒地老。"""
        try:
            timeout = kwargs.get("timeout")
            if timeout is None or float(timeout) > 20:
                kwargs["timeout"] = 20
        except (TypeError, ValueError):
            kwargs["timeout"] = 20

    def chat(
        self,
        messages: list[dict[str, str]],
        *,
        purpose: str = "chat",
        json_mode: bool = False,
        temperature: float | None = None,
        max_tokens: int | None = None,
        reasoning_effort: str | None = None,
        timeout: float | None = None,
        force: bool = False,
    ) -> str:
        if self.monitor is not None:
            allowed, reason = self.monitor.allow(purpose)
            if not allowed:
                raise LLMError(reason)
        if self.daily_token_budget and not self.budget_bypass and purpose not in {
            "chat", "proxy_open", "web", "chat_web", "task", "intent", "casual_reply", "voice", "vision", "sticker_judge", "comfort",
            # 她去 B 站学习/分享：跟聊天一样属于她自己要说话/要想事，预算耗尽也不能掐
            "bili_learn_topic", "bili_learn_digest", "bili_learn_share",
        }:
            used = self._used_today()
            if used >= self.daily_token_budget:
                raise LLMError(
                    f"今日 token 预算已用完（{used}/{self.daily_token_budget}），"
                    f"跳过非核心调用：{purpose}"
                )
        if self.system_mode in ("merge", "user", "inline"):
            messages = self._merge_system(messages)
        messages = self._fit_messages(messages)
        # 注意：这里不能用 len(str(content)) —— 图片是 list + base64，
        # 那样一张图会被算成两万多个字符，监控每天报几十次"提示词超上限"。
        prompt_chars = sum(self._content_chars(item.get("content")) for item in messages)
        effort = self._effort(reasoning_effort)
        # 短任务（识图描述、人物记忆、表情判断这类）给的 max_tokens 很小，
        # 一旦走推理档位就会被思考吃光，返回空内容再重试一遍——白等两轮。
        cap = self.max_tokens if max_tokens is None else max_tokens
        if effort != "off" and int(cap or 0) <= 400:
            effort = "off"
        # 这个用途以前被思考吃空过 → 直接不思考
        if effort != "off" and purpose in self._no_think_purposes:
            effort = "off"
        # 熔断中：直接不连网，免得每条后台路径都去撞一次（/api/model/test 会传 force）
        if not force and breaker_open():
            _HEALTH["skip_count"] = int(_HEALTH["skip_count"]) + 1
            # 只报"现在还停着、要停多久"，**不粘旧错误原文**——
            # 以前每条跳过都把 last_error 复制一遍，2,486 条"熔断中"就是这么刷出来的。
            _left = _open_left()
            _label = KIND_LABEL.get(str(_HEALTH.get("kind") or ""), "上游不可用")
            raise LLMError(
                "上游熔断中（%s），还有 %d 分钟才重试" % (_label, max(1, int(_left // 60)))
            )
        started = time.perf_counter()
        try:
            content = self._request_with_fallback(
                messages, purpose=purpose, json_mode=json_mode, temperature=temperature,
                max_tokens=max_tokens, effort=effort, timeout=timeout, prompt_chars=prompt_chars,
            )
        except LLMError as exc:
            msg = str(exc)
            if json_mode and _json_mode_rejected(msg):
                # 上游说"messages 里必须有 json"：去掉 response_format，改成纯提示词再要一次。
                # 中转站换实现时会反复出现这条，不兜底就是整夜 400（2026-11-11 大检查）。
                log.warning("LLM[%s] 上游不认 response_format，改用纯提示词再试一次", purpose)
                try:
                    content = self._request_with_fallback(
                        messages, purpose=purpose, json_mode=False, temperature=temperature,
                        max_tokens=max_tokens, effort=effort, timeout=timeout,
                        prompt_chars=prompt_chars, json_hint=True,
                    )
                except Exception as exc2:  # noqa: BLE001
                    note_fail(str(exc2), purpose=purpose)
                    raise
            # 思考把 max_tokens 吃光会导致 content 为空：关掉思考再要一次，别让用户等到超时
            elif "空内容" in msg and effort != "off":
                log.warning("LLM[%s] 返回空内容（思考吃满），改用不思考再试一次", purpose)
                if len(self._no_think_purposes) < 30:
                    self._no_think_purposes.add(purpose)
                try:
                    content = self._request_with_fallback(
                        messages, purpose=purpose, json_mode=json_mode, temperature=temperature,
                        max_tokens=max_tokens, effort="off", timeout=timeout, prompt_chars=prompt_chars,
                    )
                except Exception as exc2:  # noqa: BLE001
                    note_fail(str(exc2), purpose=purpose)
                    raise
            else:
                note_fail(msg, purpose=purpose)
                raise
        note_ok(purpose)
        self.last_elapsed = time.perf_counter() - started
        return content

    def _effort(self, override: str | None = None) -> str:
        """off / low / medium / high / auto。

        - 显式传 reasoning_effort（配置或单次调用）优先；
        - 否则看 thinking 开关：disabled/off → off；auto/空 → auto（不干预，交给接入方默认）。
        """
        if override is not None and str(override).strip():
            value = str(override).strip().lower()
            if value in ("low", "medium", "high", "minimal"):
                return value
            if value in ("off", "disabled", "none", "false", "0"):
                return "off"
            return "auto"
        effort = str(self.reasoning_effort or "").strip().lower()
        if effort in ("low", "medium", "high", "minimal"):
            return effort
        thinking = str(self.thinking or "").strip().lower()
        if thinking in ("off", "disabled", "none", "false", "0"):
            return "off"
        return "auto"

    def _request(
        self,
        messages: list[dict[str, Any]],
        *,
        purpose: str,
        json_mode: bool,
        temperature: float | None,
        max_tokens: int | None,
        effort: str,
        timeout: float | None,
        prompt_chars: int,
        json_hint: bool = False,
    ) -> str:
        payload: dict[str, Any] = {
            "model": self.model,
            "messages": messages,
            "temperature": self.temperature if temperature is None else temperature,
            "max_tokens": self.max_tokens if max_tokens is None else max_tokens,
            "stream": False,
        }
        if json_mode or json_hint:
            if json_mode:
                payload["response_format"] = {"type": "json_object"}
            # 有的上游（含中转站）要求 messages 里出现小写 "json"，
            # 而人设里写的是「只输出 JSON」——大写不算。缺就补一句，别整轮 400。
            # 注意：这里要按**原样**找小写 json。上游是按小写字面量判的，
            # 「只输出 JSON」（大写）不算——所以不能用 .lower() 判断。
            if not any("json" in str(m.get("content") or "") for m in payload["messages"]):
                msgs = list(payload["messages"])
                for item in reversed(msgs):
                    if item.get("role") == "user":
                        item["content"] = str(item.get("content") or "") + "\n\n（只回 json）"
                        break
                else:
                    msgs.append({"role": "user", "content": "（只回 json）"})
                payload["messages"] = msgs
        if effort == "off":
            # OpenAI 兼容的“关思考”写法，deepseek 系接入认这个
            payload["thinking"] = {"type": "disabled"}
        elif effort in ("low", "medium", "high", "minimal"):
            payload["reasoning_effort"] = effort

        body = json.dumps(payload, ensure_ascii=False).encode("utf-8")
        # 排查上下文缓存用：设了 DFY_DUMP_REQ=1 就把最近几次请求原文落到 data/tmp/req/
        if os.environ.get("DFY_DUMP_REQ"):
            try:
                dump_dir = Path("data") / "tmp" / "req"
                dump_dir.mkdir(parents=True, exist_ok=True)
                stamp = datetime.now().strftime("%H%M%S-%f")
                (dump_dir / f"{stamp}-{purpose}.json").write_text(
                    json.dumps(payload, ensure_ascii=False, indent=1), encoding="utf-8"
                )
                for old in sorted(dump_dir.glob("*.json"))[:-12]:
                    old.unlink(missing_ok=True)
            except OSError:
                log.debug("可选步骤失败，跳过（%s）", __name__)  # silent-ok: llm:L635 副路径，失败不影响本轮结果
        request = urllib.request.Request(
            f"{self.base_url}/chat/completions",
            data=body,
            headers={
                "Content-Type": "application/json",
                "Authorization": f"Bearer {self.api_key}",
                "Accept": "application/json",
            },
            method="POST",
        )
        wait = float(timeout or self.timeout)
        last_error: Exception | None = None
        for attempt in range(2):
            try:
                with urllib.request.urlopen(request, timeout=wait) as response:
                    data = json.loads(response.read().decode("utf-8", "replace"))
                choices = data.get("choices") or []
                if not choices:
                    raise LLMError(f"DeepSeek 返回空 choices：{str(data)[:300]}")
                message = choices[0].get("message") or {}
                content = (message.get("content") or "").strip()
                finish_reason = str(choices[0].get("finish_reason") or "")
                if finish_reason == "length":
                    # 半截 JSON 也是非空内容，不能靠下面的“空内容”兜底；
                    # 先把截断信号留下，调用方（尤其 self_dev）才有机会改走 patch。
                    log.warning(
                        "LLM[%s] 输出被截断 finish_reason=length（content=%d 字符），"
                        "下一步改用 patch 或缩小一次写入",
                        purpose, len(content),
                    )
                if not content:
                    raise LLMError("DeepSeek 返回空内容")
                if looks_like_error_text(content):
                    last_error = LLMError(f"上游把错误话术当正文返回了：{content[:80]}")
                    if attempt < 1:
                        time.sleep(0.8)
                        continue
                    break
                usage = data.get("usage") or {}
                log.debug(
                    "LLM[%s] ok tokens=%s/%s effort=%s", purpose,
                    usage.get("prompt_tokens"), usage.get("completion_tokens"), effort,
                )
                self._record_usage(purpose, usage, prompt_chars)
                return content
            except urllib.error.HTTPError as exc:
                detail = exc.read().decode("utf-8", "replace")[:400]
                last_error = LLMError(f"HTTP {exc.code}: {detail}")
                if exc.code in (429, 500, 502, 503, 504) and attempt < 1:
                    time.sleep(1.0 + attempt)
                    continue
                break
            except urllib.error.URLError as exc:
                # 连不上/被重置：值得再试一次
                last_error = exc
                if attempt < 1:
                    time.sleep(0.8)
                    continue
                break
            except (TimeoutError, json.JSONDecodeError) as exc:
                # 读超时：中转站慢的时候重试只会让用户等更久，交给调用方降级
                last_error = exc
                break
        raise LLMError(f"DeepSeek 调用失败（{purpose}）：{last_error}")

    def _record_usage(self, purpose: str, usage: dict[str, Any], prompt_chars: int) -> None:
        if not (self.usage_path and usage):
            return
        record = {
            "at": datetime.now().isoformat(timespec="seconds"),
            "purpose": purpose,
            "model": self.model,
            "prompt": int(usage.get("prompt_tokens") or 0),
            "completion": int(usage.get("completion_tokens") or 0),
            "total": int(usage.get("total_tokens") or 0),
        }
        # DeepSeek 上下文缓存：命中部分单价便宜很多，记下来才能算真实省了多少
        cache_hit = usage.get("prompt_cache_hit_tokens")
        cache_miss = usage.get("prompt_cache_miss_tokens")
        if cache_hit is not None:
            record["cache_hit"] = int(cache_hit or 0)
        if cache_miss is not None:
            record["cache_miss"] = int(cache_miss or 0)
        # 把这轮的用量挂到回合追踪上：面板"回合回放"要能看出这句花了多少 token、命中多少缓存
        try:
            from . import turn_trace

            trace = turn_trace.current()
            if trace is not None:
                info = trace.data.get("llm") or {}
                if not info.get("prompt"):
                    trace.llm(
                        prompt=record["prompt"],
                        cache_hit=record.get("cache_hit"),
                        completion=record["completion"],
                        model=self.model,
                        purpose=purpose,
                    )
        except Exception:  # noqa: BLE001
            log.debug("可选步骤失败，跳过（%s）", __name__)  # silent-ok: llm:L726 副路径，失败不影响本轮结果
        try:
            self.usage_path.parent.mkdir(parents=True, exist_ok=True)
            with _USAGE_LOCK:
                with self.usage_path.open("a", encoding="utf-8") as handle:
                    handle.write(json.dumps(record, ensure_ascii=False) + "\n")
        except OSError:
            return
        today = datetime.now().date().isoformat()
        if self._budget_cache and self._budget_cache[0] == today:
            self._budget_cache = (today, self._budget_cache[1] + record["total"])
        if self.monitor is not None:
            self.monitor.record(record, prompt_chars)
            self.monitor.apply_runtime_fixes(self)

    def describe_image(
        self,
        image_bytes: bytes,
        prompt: str,
        mime: str = "image/jpeg",
        max_tokens: int = 220,
    ) -> str:
        """用 DeepSeek 的视觉输入描述图片。"""
        encoded = base64.b64encode(image_bytes).decode("ascii")
        messages = [
            {
                "role": "system",
                "content": "你负责客观描述图片，供另一个人格回复用户时参考。不要编造看不清的细节。",
            },
            {
                "role": "user",
                "content": [
                    {"type": "text", "text": prompt},
                    {
                        "type": "image_url",
                        "image_url": {"url": f"data:{mime};base64,{encoded}"},
                    },
                ],
            },
        ]
        return self.chat(
            messages,
            purpose="vision",
            temperature=0.3,
            max_tokens=max_tokens,
        )


class MockLLM:
    """离线自测用：不联网，按用途返回固定格式。"""

    name = "mock"

    def __init__(self) -> None:
        self.calls = 0

    def describe_image(self, image_bytes: bytes, prompt: str, **kwargs: Any) -> str:
        return "一张测试图片，上面有一个笑脸和两个字。"

    def chat(
        self,
        messages: list[dict[str, str]],
        *,
        purpose: str = "chat",
        json_mode: bool = False,
        temperature: float | None = None,
        max_tokens: int | None = None,
        timeout: float | None = None,
        reasoning_effort: str | None = None,
        **kwargs: Any,
    ) -> str:
        self.calls += 1
        if purpose == "proactive":
            return json.dumps(
                {
                    "action": "message",
                    "message": "刚看到窗外有只猫蹲在空调外机上，一动不动半小时了。你说它在等什么？",
                    "thought": "那只猫到底在等什么",
                    "reason": "确实有件想说的",
                },
                ensure_ascii=False,
            )
        if purpose == "moment":
            return json.dumps(
                {
                    "content": "凌晨的电脑风扇声比白天响。好像它也在假装自己很忙。",
                    "reason": "夜里安静，想到白天的事",
                },
                ensure_ascii=False,
            )
        if purpose == "reflect":
            return json.dumps(
                {
                    "episode": "他加班到十点，还在抱怨组长临时改需求，眼睛都花了。",
                    "topics": ["加班", "工作"],
                    "facts": [
                        {
                            "text": "他最近经常加班到十点",
                            "category": "事件",
                            "importance": 0.8,
                        },
                        {
                            "text": "他做的是写代码的工作",
                            "category": "工作",
                            "importance": 0.9,
                        },
                    ],
                    "profile": {"工作": "写代码", "作息": "经常加班到很晚"},
                    "core": ["他答应过要早点睡"],
                    "journal": "今天他加班到十点，我陪他把风扇声听成了雨。",
                    "mood": {"valence": 0.1, "energy": 0.5, "label": "有点心疼"},
                    "self_narrative": "他总说没事，但说话的声音会变轻。",
                    "thoughts": ["他是不是又没吃晚饭"],
                    "relationship": "比之前近了一点",
                },
                ensure_ascii=False,
            )
        if purpose == "consolidate":
            return json.dumps(
                {"summary": "那段时间他总是在赶项目，我们聊了很多关于加班和睡觉的事。", "topics": ["工作"]},
                ensure_ascii=False,
            )
        replies = [
            "……行吧，我记下了。",
            "你这句说得有点突然。（看了你一眼）",
            "嗯，然后呢？别告诉我这就是重点。",
        ]
        return random.choice(replies)
