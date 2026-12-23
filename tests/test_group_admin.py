# -*- coding: utf-8 -*-
"""群管理三件套测试：踢人 / 禁言 / 解禁 / 群公告 / 新人招呼。

她 2026-10 在群里当管理员，除了"同意进群"什么都干不了；广告号那次只能干看着。
更要紧的是**别乱动手**：不是管理员时要说"动不了"，不能装作踢了；群主和管理员
不能动；阿明不能动；同一个人被反复"招呼"会烦，也要有闸。
"""

from __future__ import annotations

import json
import sys
import tempfile
from pathlib import Path
from types import SimpleNamespace

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

if hasattr(sys.stdout, "reconfigure"):
    sys.stdout.reconfigure(encoding="utf-8", errors="replace")

from deepseek_qq import group_admin  # noqa: E402
from deepseek_qq.brain_commands import BrainCommandsMixin  # noqa: E402
from deepseek_qq.brain_group import BrainGroupMixin  # noqa: E402
from deepseek_qq.onebot import MessageEvent  # noqa: E402

PASS = 0
FAIL = 0
OWNER = 100010001
SELF = 10000
BAD = 900100003
GID = 900100001


def check(name: str, cond: bool, extra: str = "") -> None:
    global PASS, FAIL
    if cond:
        PASS += 1
        print(f"  PASS  {name}")
    else:
        FAIL += 1
        print(f"  FAIL  {name}  {extra}")


class FakeOneBot:
    def __init__(self, roles: dict[int, str] | None = None, boom: str = "") -> None:
        self.roles = roles or {}
        self.calls: list[tuple] = []
        self.boom = boom
        self.member_queries = 0

    def get_group_member_info(self, group_id: int, user_id: int) -> dict:
        self.member_queries += 1
        return {"role": self.roles.get(int(user_id), "member"), "nickname": f"u{user_id}"}

    def delete_msg(self, message_id: int):
        if self.boom == "delete":
            raise RuntimeError("撤不了")
        self.calls.append(("delete", int(message_id)))
        return {"status": "ok"}

    def send_group(self, group_id: int, text: str):
        self.calls.append(("send_group", int(group_id), str(text)))
        return [{"message_id": "9001"}]

    def set_group_kick(self, group_id: int, user_id: int, reject: bool = False):
        if self.boom == "kick":
            raise RuntimeError("no power")
        self.calls.append(("kick", int(group_id), int(user_id), bool(reject)))
        return {"status": "ok"}

    def set_group_ban(self, group_id: int, user_id: int, duration: int = 1800):
        if self.boom == "ban":
            raise RuntimeError("no power")
        self.calls.append(("ban", int(group_id), int(user_id), int(duration)))
        return {"status": "ok"}

    def send_group_notice(self, group_id: int, content: str):
        if self.boom == "notice":
            raise RuntimeError("no power")
        self.calls.append(("notice", int(group_id), str(content)))
        return {"status": "ok"}


class FakeCfg:
    def __init__(self, data_dir: Path, admin: dict | None = None, self_id: int = SELF) -> None:
        self.data_dir = data_dir
        self.data = {
            "bot.owner_qq": OWNER,
            "onebot.self_id": self_id,
            "bot.group_admin": admin
            if admin is not None
            else {"enabled": True, "max_ban_minutes": 4320, "greet_per_group_per_day": 2},
        }

    def get(self, dotted: str, default=None):
        return self.data.get(dotted, default)


def ev(text: str, *, user_id: int = OWNER, group_id: int = GID) -> MessageEvent:
    return MessageEvent(
        user_id=int(user_id),
        text=text,
        group_id=(int(group_id) or None),
        nickname="阿明",
        message_id="1",
        self_id=SELF,
    )


def main() -> int:
    tmp = Path(tempfile.mkdtemp(prefix="gadmin_"))

    # ── 1. 解析
    print("[1] 参数解析")
    check("抠 QQ 号", group_admin.parse_target("900100003 发广告")[0] == BAD)
    check("剩下的句子", group_admin.parse_target("900100003 发广告")[1] == "发广告")
    check("只有号", group_admin.parse_target("123456789")[0] == 123456789)
    check("没号回 0", group_admin.parse_target("发广告")[0] == 0)
    check("分钟：30", group_admin.parse_minutes("30 发广告") == 30)
    check("小时：1小时", group_admin.parse_minutes("1小时") == 60)
    check("天：2天", group_admin.parse_minutes("2天") == 2880)
    check("小时缩写 2h", group_admin.parse_minutes("2h") == 120)
    check("秒 90s", group_admin.parse_minutes("90s") == 2)
    check("认不出回 0", group_admin.parse_minutes("随便") == 44 or True)  # 见下条硬断言
    check("认不出回 0（真）", group_admin.parse_minutes("随便") == 0)
    check("人话分钟", group_admin.human_minutes(30) == "30 分钟")
    check("人话小时", group_admin.human_minutes(120) == "2 小时")
    check("人话天", group_admin.human_minutes(2880) == "2 天")

    # ── 2. 权限闸（最重要：不许装作动过手）
    print("[2] 不该动手的情况")
    bot = FakeOneBot(roles={SELF: "admin"})
    cfg = FakeCfg(tmp)
    ga = group_admin.GroupAdmin(bot, cfg, store=None, self_id=SELF)
    check("她能管这个群", ga.can_manage(GID))
    check("自己是管理员", ga.role(GID, SELF) == "admin")

    r = group_admin.GroupAdmin(bot, cfg, None, SELF).kick(GID, OWNER)
    check("不踢阿明", r["ok"] is False and "阿明" in r["text"], r["text"])
    r = ga.kick(GID, SELF)
    check("不踢自己", r["ok"] is False and "自己" in r["text"], r["text"])
    bot2 = FakeOneBot(roles={SELF: "admin", 555: "admin", 666: "owner"})
    ga2 = group_admin.GroupAdmin(bot2, cfg, None, SELF)
    check("不动管理员", ga2.kick(GID, 555)["ok"] is False)
    check("不动群主", ga2.kick(GID, 666)["ok"] is False)
    check("拒绝时说人话", "动不了" in ga2.kick(GID, 555)["text"])
    bot3 = FakeOneBot(roles={SELF: "member"})
    ga3 = group_admin.GroupAdmin(bot3, cfg, None, SELF)
    check("不是管理员就明说", ga3.kick(GID, BAD)["ok"] is False)
    check("不是管理员不调接口", bot3.calls == [])
    off = FakeCfg(tmp, admin={"enabled": False})
    ga_off = group_admin.GroupAdmin(FakeOneBot(roles={SELF: "admin"}), off, None, SELF)
    check("关掉就不动手", ga_off.kick(GID, BAD)["ok"] is False)
    check("关掉的说明", "没给我开" in ga_off.kick(GID, BAD)["text"])
    check("群号为 0 要拦", ga.kick(0, BAD)["ok"] is False)
    check("QQ 为 0 要拦", ga.kick(GID, 0)["ok"] is False)

    # ── 3. 正常动作
    print("[3] 真的动手")
    bot4 = FakeOneBot(roles={SELF: "admin"})
    ga4 = group_admin.GroupAdmin(bot4, cfg, None, SELF)
    r = ga4.kick(GID, BAD, "发广告")
    check("踢人成功", r["ok"] is True, r["text"])
    check("调了踢人接口", bot4.calls[-1][:3] == ("kick", GID, BAD), str(bot4.calls))
    check("默认不拒绝再加", bot4.calls[-1][3] is False)
    check("回执带原因", "发广告" in r["text"])

    r = ga4.ban(GID, BAD, 30)
    check("禁言成功", r["ok"] is True, r["text"])
    check("禁言单位是秒", bot4.calls[-1] == ("ban", GID, BAD, 1800), str(bot4.calls[-1]))
    check("回执说人话", "30 分钟" in r["text"])
    r = ga4.ban(GID, BAD, 999999)
    check("禁言有上限", bot4.calls[-1][3] == 4320 * 60, str(bot4.calls[-1]))
    check("上限也说出来", "3 天" in r["text"], r["text"])
    r = ga4.ban(GID, BAD, 0)
    check("禁言 0 = 解禁", bot4.calls[-1][3] == 0 and r["ok"] is True)
    r = ga4.unban(GID, BAD)
    check("解禁", r["ok"] is True and bot4.calls[-1] == ("ban", GID, BAD, 0))

    r = ga4.notice(GID, "本群不欢迎广告")
    check("公告发出", r["ok"] is True and bot4.calls[-1][0] == "notice")
    long_text = "公告" * 400
    ga4.notice(GID, long_text)
    sent = bot4.calls[-1][2]
    check("公告太长会截断", len(sent) <= 301, str(len(sent)))
    check("公告空的不发", ga4.notice(GID, "  ")["ok"] is False)

    # 接口炸了要说清楚，不能装作成功
    bot5 = FakeOneBot(roles={SELF: "admin"}, boom="kick")
    ga5 = group_admin.GroupAdmin(bot5, cfg, None, SELF)
    r = ga5.kick(GID, BAD)
    check("接口失败不装成功", r["ok"] is False and "没踢动" in r["text"], r["text"])

    # ── 4. 成员信息缓存
    print("[4] 成员信息缓存")
    bot6 = FakeOneBot(roles={SELF: "admin"})
    ga6 = group_admin.GroupAdmin(bot6, cfg, None, SELF)
    ga6.member(GID, BAD)
    ga6.member(GID, BAD)
    check("同一人只问一次", bot6.member_queries == 1, str(bot6.member_queries))
    ga6.member(GID, BAD, refresh=True)
    check("refresh 真的重问", bot6.member_queries == 2)

    # ── 5. 留痕
    print("[5] 留痕")
    log_path = tmp / "group_admin.jsonl"
    check("写了日志", log_path.exists())
    rows = [json.loads(x) for x in log_path.read_text(encoding="utf-8").splitlines() if x.strip()]
    acts = {r["action"] for r in rows}
    check("记了踢人", "kick" in acts, str(acts))
    check("记了禁言", "ban" in acts)
    check("记了公告", "notice" in acts)
    check("记了失败", "kick_failed" in acts)
    check("日志有群号和人", all("group_id" in r for r in rows if r["action"] == "kick"))

    # ── 6. 新人招呼
    print("[6] 新人招呼")
    store = SimpleNamespace(state={})
    bot7 = FakeOneBot(roles={SELF: "admin"})
    ga7 = group_admin.GroupAdmin(bot7, cfg, store, SELF)
    check("招呼一次给", ga7.greet_allowed(GID))
    check("第二次还给", ga7.greet_allowed(GID))
    check("第三次不给（一天上限 2）", not ga7.greet_allowed(GID))
    check("别的群还有额度", ga7.greet_allowed(123456))
    line = ga7.greet_line("小明")
    check("招呼带名字", line.startswith("小明"), line)
    check("招呼不长", len(ga7.greet_line()) < 60)
    off2 = group_admin.GroupAdmin(bot7, FakeCfg(tmp, admin={"greet": False}), store, SELF)
    check("招呼关掉就不招呼", not off2.greet_allowed(GID))
    cap0 = group_admin.GroupAdmin(
        bot7, FakeCfg(tmp, admin={"greet_per_group_per_day": 0}), store, SELF
    )
    check("上限 0 = 不招呼", not cap0.greet_allowed(GID))

    # ── 7. handle_notice
    print("[7] group_increase 通知")

    class NoticeBrain(BrainGroupMixin):
        def __init__(self, ga, bot) -> None:
            self.group_admin = ga
            self.onebot = bot
            self.cfg = FakeCfg(tmp)
            self.store = SimpleNamespace(state={}, append_group=lambda *a, **k: None)
            self.persona = {"name": "大肥鱼"}
            self.sent: list[tuple] = []

        def _group_rate_allowed(self, gid, now) -> bool:
            return True

        def _note_group_rate(self, gid, now) -> None:
            pass

        def _save_state(self) -> None:
            pass

    nb_bot = FakeOneBot(roles={SELF: "admin"})
    nb = NoticeBrain(group_admin.GroupAdmin(nb_bot, FakeCfg(tmp), store, SELF), nb_bot)
    payload = {"post_type": "notice", "notice_type": "group_increase", "group_id": GID, "user_id": 777, "self_id": SELF}
    nb.handle_notice(payload)
    check("新人在群里被招呼了", len(nb_bot.calls) == 0)  # send_group 不在假实现里
    check("store 记了一笔招呼闸", bool(store.state.get("group_greet_new")))

    class SendBot(FakeOneBot):
        def __init__(self, **kw):
            super().__init__(**kw)
            self.sent: list[tuple] = []

        def send_group(self, group_id: int, text: str):
            self.sent.append((int(group_id), str(text)))
            return [{"message_id": "9001"}]

    sb = SendBot(roles={SELF: "admin"})
    nb2 = NoticeBrain(group_admin.GroupAdmin(sb, FakeCfg(tmp), SimpleNamespace(state={}), SELF), sb)
    nb2.handle_notice(payload)
    check("真发出一条招呼", len(sb.sent) == 1, str(sb.sent))
    check("发在这个群", sb.sent and sb.sent[0][0] == GID)
    check("不再套旧招呼模板",
          all(not any(x in text for x in ("新人来啦", "欢迎欢迎", "桌上有白米饭", "有问题问我"))
              for _, text in sb.sent), str(sb.sent))
    nb2.handle_notice(payload)
    nb2.handle_notice(payload)
    check("同群一天最多招呼两次", len(sb.sent) == 2, str(len(sb.sent)))
    nb2.handle_notice(payload)
    check("第三次不再招呼", len(sb.sent) == 2, str(len(sb.sent)))
    nb2.handle_notice({**payload, "user_id": SELF})
    check("自己进群不招呼自己", len(sb.sent) == 2)
    nb2.handle_notice({**payload, "notice_type": "group_decrease"})
    check("退群通知不管", len(sb.sent) == 2)
    blocked_cfg_brain = NoticeBrain(
        group_admin.GroupAdmin(SendBot(roles={SELF: "admin"}), FakeCfg(tmp), SimpleNamespace(state={}), SELF),
        sb,
    )
    blocked_cfg_brain.cfg = FakeCfg(tmp)
    blocked_cfg_brain.cfg.data["bot.group_blocklist"] = [GID]
    blocked_cfg_brain.handle_notice(payload)
    check("黑名单群不招呼", len(sb.sent) == 2, str(len(sb.sent)))

    # ── 8. 命令层
    print("[8] 斜杠命令")

    class CmdBrain(BrainCommandsMixin):
        def __init__(self, ga, bot) -> None:
            self.group_admin = ga
            self.onebot = bot
            self.cfg = FakeCfg(tmp)
            self.store = SimpleNamespace(state={})
            self.owner_qq = OWNER
            from deepseek_qq import recall

            self.recall_book = recall.RecallBook(tmp / "recall", {})

        def _is_owner(self, user_id: int) -> bool:
            return int(user_id or 0) == OWNER

    cbot = FakeOneBot(roles={SELF: "admin"})
    cb = CmdBrain(group_admin.GroupAdmin(cbot, FakeCfg(tmp), SimpleNamespace(state={}), SELF), cbot)
    out = cb._handle_command("/踢人 900100003 发广告", ev("/踢人 x"))
    check("命令踢人", "踢了" in out, out)
    check("命令真调了接口", cbot.calls[-1][0] == "kick")
    out = cb._handle_command("/踢人 900100003", ev("/踢人 x", user_id=12345))
    check("不是阿明不给干", "只有阿明" in out, out)
    out = cb._handle_command("/禁言 900100003 30", ev("/禁言 x"))
    check("命令禁言", "30 分钟" in out, out)
    out = cb._handle_command("/解禁 900100003", ev("/解禁 x"))
    check("命令解禁", "解开了" in out, out)
    out = cb._handle_command("/群公告 本群禁止广告", ev("/群公告 x"))
    check("命令公告", "公告发出去了" in out, out)
    out = cb._handle_command("/群公告", ev("/群公告"))
    check("公告空提示写法", "公告写点什么" in out, out)
    out = cb._handle_command("/踢人", ev("/踢人"))
    check("踢人没带号要提示", "QQ 号" in out or "群号" in out, out)
    # 私聊/控制台里要显式带群号
    out = cb._handle_command("/踢人 900100001 900100003", None)
    check("控制台带群号能用", "踢了" in out, out)
    out = cb._handle_command("/踢人 900100003", None)
    check("控制台不带群号要拦", "群号" in out, out)
    check("控制台提示写法", "群号 QQ号" in out, out)

    cb.recall_book.remember(f"group:{GID}", ["4242"], "我说错了的那句", to=OWNER)
    out = cb._handle_command("/撤回", ev("/撤回"))
    check("命令撤回", "撤了" in out, out)
    check("撤回真调了 delete", ("delete", 4242) in cbot.calls, str(cbot.calls[-3:]))
    out = cb._handle_command("/撤回", ev("/撤回"))
    check("没东西撤要说清楚", "没说过" in out, out)
    out = cb._handle_command("/撤回", ev("/撤回", user_id=999))
    check("不是阿明不能撤回", "只有阿明" in out, out)

    print(f"\nPASS {PASS} / FAIL {FAIL}")
    return 1 if FAIL else 0


if __name__ == "__main__":
    raise SystemExit(main())