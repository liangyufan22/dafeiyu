# -*- coding: utf-8 -*-
"""驱动力系统：她为什么想说话，而不是"代码让她说话"。

依据：
- **Autotelic agents / 内在动机**（Colas 等，2022）：智能体靠内部驱力（curiosity、competence…）
  自发产生目标，不需要外部奖励表。
- **Voyager**（Wang 2023, arXiv:2305.16291）：目标来自"当下最想要的东西"，不是随机数。
- **Butlin 等（2023, arXiv:2308.08708）** 的指标属性里，"预测加工"要求系统有持续的内部状态
  驱动行为；固定阈值 + 随机概率不满足这一点。

设计：五个驱力各自有 0~1 的"未满足度"，随时间自然上升，被相应行为满足后下降。
**没有 `if random()<0.22` 这种东西**——想不想说话，取决于哪根弦绷得最紧。
"""

from __future__ import annotations

import logging
import math
from datetime import datetime
from typing import Any
from . import safe_errors as _se  # 会说话（2026-11-15 第 15 批）
from . import adaptive

log = logging.getLogger(__name__)

# 驱力名 → (中文, 一句话说明, 每小时上升速度)
DRIVES: dict[str, tuple[str, str, float]] = {
    "affiliation": ("想靠近他", "想跟他说话、想知道他在干嘛", 0.9),
    "curiosity": ("好奇", "想知道某件事、想弄明白", 0.5),
    "expression": ("想表达", "有话憋着、想让人知道自己在想什么", 0.6),
    "competence": ("想做成点事", "想学会/完成点什么，不想一整天什么都没干", 0.35),
    "rest": ("想歇会儿", "累了，想安静，不想应付人", 0.5),
}

# 中文名/别名 → 英文键。
# ⚠️ 踩过的坑：linker 里曾经直接 `satisfy("好奇")`，而 `satisfy` 只认英文键，
# 于是"学完好奇心被满足""闷了想歇会儿"这些联动**全部静默 return**，
# 表面上写着联动、实际什么都没发生（2026-10-29 审计查出来）。现在两种写法都认。
ALIAS: dict[str, str] = {}
for _key, (_cn, _desc, _rate) in DRIVES.items():
    ALIAS[_key] = _key
    ALIAS[_cn] = _key
ALIAS.update({
    "想他": "affiliation", "想靠近": "affiliation", "靠近他": "affiliation",
    "黏人": "affiliation", "想黏他": "affiliation",
    "好奇心": "curiosity", "想学": "curiosity", "想知道": "curiosity",
    "表达": "expression", "想说话": "expression", "想分享": "expression",
    "做成事": "competence", "成就感": "competence", "想干活": "competence",
    "想歇": "rest", "累了": "rest", "想休息": "rest", "想安静": "rest",
})


def key_of(name: Any) -> str:
    """把中文别名/英文键都换算成内部键；认不出来返回空串。"""
    text = str(name or "").strip()
    if not text:
        return ""
    return ALIAS.get(text) or (text if text in DRIVES else "")



class Drives:
    """她的内部驱动。只维护数值，不决定行为——行为由模型看着这些数做决定。"""

    def __init__(self, store: Any, cfg: Any):
        self.store = store
        self.cfg = cfg

    # ---------------- 存取 ----------------
    def _cfg(self) -> dict[str, Any]:
        return self.cfg.get("bot.drives", {}) or {}

    def enabled(self) -> bool:
        return bool(self._cfg().get("enabled", True))

    def state(self) -> dict[str, Any]:
        return self.store.state.setdefault(
            "drives",
            {
                "levels": {k: adaptive.drive_initial(k) for k in DRIVES},
                "updated_at": "",
                "satisfied": {},
            },
        )

    def levels(self) -> dict[str, float]:
        st = self.state()
        raw = st.get("levels") or {}
        out: dict[str, float] = {}
        for key in DRIVES:
            try:
                fallback = adaptive.drive_initial(key)
                out[key] = max(0.0, min(1.0, float(raw.get(key, fallback))))
            except (TypeError, ValueError):
                out[key] = adaptive.drive_initial(key)
        return out

    # ---------------- 演化 ----------------
    def tick(self, now: datetime | None = None) -> dict[str, float]:
        """随时间让未满足的驱力上升；睡觉时 rest 下降、affiliation 上升慢一点。

        2026-11-23：不再用固定 0.9/0.5/0.6/0.35/0.5 的上涨率，也不再用
        `rise_scale * rise_per_hour` 这种两层固定系数；速率由 adaptive 从
        当前缺口、关系、主人活跃度、压力投影。
        """
        if not self.enabled():
            return self.levels()
        now = now or datetime.now()
        st = self.state()
        levels = self.levels()
        last = self._parse(st.get("updated_at")) or now
        hours = max(0.0, min(24.0, (now - last).total_seconds() / 3600.0))
        sleeping = bool((self.store.state.get("sleep") or {}).get("active"))
        speed = adaptive.drive_scale()
        for key in DRIVES:
            factor = speed
            if sleeping:
                factor *= 0.25 if key != "rest" else -1.0  # 睡觉时"想歇会儿"被满足
            if key == "affiliation" and not sleeping:
                # 他刚聊过，就没那么想他；久不说话，越来越想
                idle_min = self._idle_minutes(now)
                # 0.35/1.6 不再是硬台阶，改成连续的指数衰减/增长
                factor *= 0.35 + 1.25 * (1.0 - math.exp(-idle_min / 90.0))
            delta = adaptive.drive_rate(key) * factor * hours * (1.0 - levels[key])
            levels[key] = max(0.0, min(0.95, levels[key] + delta))
        st["levels"] = {k: round(v, 3) for k, v in levels.items()}
        st["updated_at"] = now.isoformat(timespec="seconds")
        return levels

    def normalize_once(self) -> bool:
        """把"历史遗留的水位"压回来一次。

        上线前那段 `satisfy("好奇")` 静默失效的时期，四根弦一路涨到 1.0 并卡在那儿，
        "哪根弦最紧"就看不出来了。这里只在第一次跑的时候整体压一次（记 `normalized_at`）。
        """
        st = self.state()
        if st.get("normalized_at"):
            return False
        levels = self.levels()
        st["normalized_at"] = datetime.now().isoformat(timespec="seconds")
        hot = sum(1 for v in levels.values() if v >= adaptive.drive_normalize_trigger())
        if hot >= adaptive.drive_normalize_min_count():
            cap = adaptive.drive_normalize_cap()
            factor = adaptive.drive_normalize_factor()
            st["levels"] = {k: round(min(cap, v * factor), 3) for k, v in levels.items()}
            log.info("驱力水位整体压回一次：%s", st["levels"])
            return True
        return False

    def satisfy(self, name: str, amount: float | None = None) -> None:
        """做了对应的事，驱力就降下来（会被写进 state）。中文名/英文键都认。

        `amount` 只是相对权重，不再是一个固定的“降 0.45”；真正降多少由
        adaptive 按当前缺口和关系缩放。
        """
        key = key_of(name)
        if not key:
            log.debug("未知驱力名：%s（认：%s）", name, "/".join(DRIVES))
            return
        st = self.state()
        levels = self.levels()
        requested = adaptive.satisfaction_request() if amount is None else float(amount)
        drop = adaptive.satisfaction_amount(requested)
        levels[key] = max(0.0, min(1.0, levels[key] - drop))
        st["levels"] = {k: round(v, 3) for k, v in levels.items()}
        counts = st.setdefault("satisfied", {})
        counts[key] = int(counts.get(key, 0)) + 1
        try:
            self.store.save_state()
        except Exception as exc:  # noqa: BLE001
            _se.handle("drives.py::Drives.satisfy::1", exc, level="silent")

    def level(self, name: str) -> float:
        """按中文名/英文键取一根弦的当前值；没有数据就用 adaptive 的初始水位。"""
        key = key_of(name)
        if not key:
            return adaptive.drive_initial()
        return float(self.levels().get(key, adaptive.drive_initial(key)))

    # ---------------- 给模型看 ----------------
    def top(self, count: int = 2) -> list[tuple[str, float]]:
        levels = self.levels()
        return sorted(levels.items(), key=lambda kv: -kv[1])[:count]

    def prompt_block(self) -> str:
        """不告诉她"该做什么"，只告诉她"现在哪根弦绷得紧"。"""
        if not self.enabled():
            return ""
        levels = self.levels()
        parts = []
        threshold = adaptive.drive_visibility_threshold()
        for key, value in sorted(levels.items(), key=lambda kv: -kv[1]):
            cn, desc, _rate = DRIVES[key]
            if value >= threshold:
                parts.append(f"{cn}（{desc}，{value:.2f}）")
        if not parts:
            return "\n【你现在的状态】还算平静，没什么特别想做或想说的事。"
        return "\n【你现在的驱力】" + "；".join(parts[:3]) + "。（按这个决定要不要说话、说什么）"

    def snapshot(self) -> dict[str, Any]:
        levels = self.levels()
        return {
            "enabled": self.enabled(),
            "levels": {DRIVES[k][0]: round(v, 3) for k, v in levels.items()},
            "top": [DRIVES[k][0] for k, _ in self.top(2)],
            "updated_at": self.state().get("updated_at") or "",
            "satisfied": self.state().get("satisfied") or {},
        }

    # ---------------- 工具 ----------------
    def _idle_minutes(self, now: datetime) -> float:
        last = self._parse(str(self.store.state.get("last_user_at") or ""))
        if not last:
            return 999.0
        return max(0.0, (now - last).total_seconds() / 60.0)

    @staticmethod
    def _parse(value: str) -> datetime | None:
        if not value:
            return None
        try:
            return datetime.fromisoformat(value)
        except ValueError:
            return None
