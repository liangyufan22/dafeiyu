# -*- coding: utf-8 -*-
import re
HIGH = ("必须", "务必", "关键", "优先", "立刻", "否则", "赚钱", "收益", "利润")
LOW = ("可选", "随意", "顺便", "之后", "次要")
VERBS = ("种", "浇水", "施肥", "收", "卖", "买", "建", "升级", "解锁", "砍", "挖", "钓", "养", "喂", "准备", "整理")
GROUPS = (("种植", ("种", "浇水", "施肥", "收")), ("经济", ("卖", "金", "赚", "收益", "利润")), ("建设", ("建", "升级", "解锁")), ("资源", ("砍", "挖", "矿", "钓")))
SP = re.compile(r"[。！？!?；;\n\r]+")
CL = re.compile(r"^[\s\-\*·•、.0-9)）（(\]]+")


def _sc(s):
    return 2 if any(k in s for k in LOW) else (0 if any(k in s for k in HIGH) else 1)


def _ok(s):
    return len(s) >= 4 and (any(v in s for v in VERBS) or bool(re.search(r"\d", s)))


def _gp(s):
    for g, kws in GROUPS:
        if any(k in s for k in kws):
            return g
    return "其他"


def split_tasks(text):
    out = []
    for r in SP.split(text or ""):
        s = CL.sub("", r.strip()).strip()
        if _ok(s):
            out.append({"text": s, "priority": _sc(s), "group": _gp(s)})
    return out


def build_plan(text, goal=""):
    ts = sorted(split_tasks(text), key=lambda t: (t["priority"], t["group"]))
    if not ts:
        return "（没拆出可执行步骤）"
    lines = ["目标：%s" % (goal or "这份攻略"), "共%d项：" % len(ts)]
    cur = None
    for t in ts:
        if t["group"] != cur:
            cur = t["group"]
            lines.append("[%s]" % cur)
        lines.append("%s %s" % ("P%d" % t["priority"], t["text"]))
    return "\n".join(lines)


# ---- 按季节优先的可执行计划 ----
SEASONS = ("春", "夏", "秋", "冬")
SEASON_ALIAS = {"春": "春", "夏": "夏", "秋": "秋", "冬": "冬",
                "spring": "春", "summer": "夏", "fall": "秋", "autumn": "秋", "winter": "冬"}
SEASON_IDX = {"春": 1, "夏": 2, "秋": 3, "冬": 4}
ALLSEASON = "全年"


def _detect_season(s):
    for k, v in SEASON_ALIAS.items():
        if k in s:
            return v
    return None




def build_seasonal_plan(text, goal="", current_season=""):
    """把攻略步骤整理成按季节优先的可执行计划。

    返回结构化字典：
      {goal, current, order, plans: [{season, idx, is_current, items:[{text,priority,group}]}], unseasoned:[...] }
    季节按春-夏-秋-冬顺序排；当前季节标记并放到最前；无季节的步骤归到『全年/通用』。
    """
    ts = split_tasks(text)
    buckets = {}
    unseasoned = []
    for t in ts:
        s = _detect_season(t["text"])
        if s:
            buckets.setdefault(s, []).append(t)
        else:
            unseasoned.append(t)
    plans = []
    for s in SEASONS:
        if s in buckets:
            items = sorted(buckets[s], key=lambda t: (t["priority"], t["group"]))
            plans.append({"season": s, "idx": SEASON_IDX[s],
                          "is_current": s == current_season, "items": items})
    plans.sort(key=lambda p: (0 if p["is_current"] else 1, p["idx"]))
    header = []
    if current_season in SEASON_IDX:
        header.append("当前季节：%s" % current_season)
    order = " → ".join("%s%s" % (p["season"], "(当前)" if p["is_current"] else "") for p in plans)
    if unseasoned:
        order = (order + " ｜ 全年通用" if order else "全年通用")
    return {"goal": goal or "这份攻略", "current": current_season,
            "order": order, "plans": plans, "unseasoned": unseasoned}


def format_seasonal_plan(plan):
    """把 build_seasonal_plan 的结果排成人能看的执行清单。"""
    if not plan:
        return "（没有可整理的内容）"
    lines = ["目标：%s" % plan["goal"]]
    if plan.get("order"):
        lines.append("季节顺序：%s" % plan["order"])
    cur = plan.get("current")
    for p in plan["plans"]:
        flag = " ⭐当前" if p["is_current"] else ""
        lines.append("[%s季%s]（共%d项）" % (p["season"], flag, len(p["items"])))
        # 当前季节的 P0 优先标出来
        for t in p["items"]:
            tag = "P%d" % t["priority"]
            if p["is_current"] and t["priority"] == 0:
                tag += "⭐"
            lines.append("  %s %s" % (tag, t["text"]))
    if plan.get("unseasoned"):
        lines.append("[全年通用]（共%d项）" % len(plan["unseasoned"]))
        for t in plan["unseasoned"]:
            lines.append("  P%d %s" % (t["priority"], t["text"]))
    return "\n".join(lines)


def next_actions(text, current_season="", limit=5):
    """给当前季节挑出最该先做的可执行动作（按优先级+分组）。"""
    plan = build_seasonal_plan(text, current_season=current_season)
    pool = []
    for p in plan["plans"]:
        if p["is_current"]:
            pool = p["items"]
            break
    if not pool:
        pool = [t for p in plan["plans"] for t in p["items"]] + plan["unseasoned"]
    pool = sorted(pool, key=lambda t: (t["priority"], t["group"]))
    return pool[:limit]


# ---- 多条件检查清单 ----
COND_KW = ("如果", "前提", "需要", "至少", "达到", "要求", "前置", "条件", "解锁", "之前", "以后",
           "除非", "不少于", "不超过", "以内", "以上", "以下", "先有", "有足够")
COND_UNIT = re.compile(r"\d+\s*(?:天|季|级|金|个|次|小时|分钟|块|%|格|层|只|颗|株|亩|年|周|元|金币)")
TAG = {0: "必做", 1: "常规", 2: "可选"}


def _is_cond(s):
    return any(k in s for k in COND_KW) or bool(COND_UNIT.search(s))


def split_conds(text):
    out = []
    seen = set()
    for r in SP.split(text or ""):
        s = CL.sub("", r.strip()).strip()
        if len(s) >= 4 and s not in seen and _is_cond(s):
            seen.add(s)
            out.append(s)
    return out


def build_checklist(text, goal=""):
    conds = split_conds(text)
    ts = sorted(split_tasks(text), key=lambda t: (t["priority"], t["group"]))
    if not ts and not conds:
        return "（没拆出可执行步骤或条件）"
    lines = ["目标：%s" % (goal or "这份攻略"),
             "共 %d 条前置条件 / %d 个步骤：" % (len(conds), len(ts))]
    if conds:
        lines.append("【前置条件】")
        for c in conds:
            lines.append("- [ ] %s" % c)
    lines.append("【执行步骤】")
    cur = None
    for i, t in enumerate(ts, 1):
        if t["group"] != cur:
            cur = t["group"]
            lines.append("[%s]" % cur)
        lines.append("- [ ] %d. (%s) %s" % (i, TAG.get(t["priority"], "常规"), t["text"]))
    lines.append("做完一项勾一项，条件没满足的先补条件。")
    return "\n".join(lines)
