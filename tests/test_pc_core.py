# -*- coding: utf-8 -*-
"""PC 只读世界卡 / 权限骨架 / 审计骨架的守护测试（2026-11-18）。"""
from __future__ import annotations

import json
import os
import sys
import tempfile
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from deepseek_qq.pc_journal import PcJournal  # noqa: E402
from deepseek_qq.pc_policy import PcPolicy  # noqa: E402
from deepseek_qq.pc_registry import get as cap_get  # noqa: E402
from deepseek_qq.pc_world import PcWorld  # noqa: E402
from deepseek_qq.pc_world import human_count, human_size  # noqa: E402
from deepseek_qq.brain_pc import BrainPcMixin  # noqa: E402

PASS = 0
FAIL = 0


def check(label: str, cond: bool, extra: str = "") -> None:
    global PASS, FAIL
    if cond:
        PASS += 1
        print(f"  [ok] {label}")
    else:
        FAIL += 1
        print(f"  [FAIL] {label} {extra}")


class FakeCfg:
    def __init__(self, data: dict):
        self.data = data

    def get(self, path: str, default=None):
        node = self.data
        for part in path.split("."):
            if not isinstance(node, dict) or part not in node:
                return default
            node = node[part]
        return node


class FakeSense:
    def observe(self, *a, **k):
        return {"title": "main.py - VS Code", "text": "在用 VS Code 写代码", "exe": "Code.exe", "kind": "work"}


class FakeComputer:
    def list_windows(self, limit=30):
        return {"ok": True, "count": 7, "windows": []}


class UnknownSense:
    def observe(self, *a, **k):
        return {}


class FailingComputer:
    def list_windows(self, limit=30):
        return {"ok": False, "count": 0, "windows": []}


def main() -> int:
    with tempfile.TemporaryDirectory(prefix="pc-test-") as td:
        tmp = Path(td)
        home = tmp / "home"
        desk = home / "Desktop"
        down = home / "Downloads"
        desk.mkdir(parents=True)
        down.mkdir(parents=True)
        (desk / "a.png").write_bytes(b"x" * 10)
        (desk / "b.docx").write_bytes(b"y" * 20)
        (desk / "c.exe").write_bytes(b"z" * 30)
        (down / "old.zip").write_bytes(b"o" * 10)
        old = time.time() - 60 * 86400
        os.utime(down / "old.zip", (old, old))
        (down / "new.txt").write_text("hello", encoding="utf-8")

        cfg = FakeCfg({"bot": {"pc": {"enabled": True, "allow_l1": True}}})
        world = PcWorld(cfg, tmp / "data", pc_sense=FakeSense(), computer=FakeComputer(), home=home)
        snap = world.snapshot(force=True)
        check("世界卡 enabled", snap.get("enabled") is True, str(snap))
        check("桌面 3 个文件", (snap.get("desktop") or {}).get("files") == 3, str(snap.get("desktop")))
        check("桌面分类有图片/文档/安装包", {"图片", "文档", "安装包"} <= set(((snap.get("desktop") or {}).get("by_cat") or {}).keys()), str((snap.get("desktop") or {}).get("by_cat")))
        check("下载旧文件 1 个", (snap.get("downloads") or {}).get("old_30d") == 1, str(snap.get("downloads")))
        check("窗口数 7", ((snap.get("windows") or {}).get("count")) == 7, str(snap.get("windows")))
        check("前台是 VS Code", "VS Code" in ((snap.get("active") or {}).get("text") or ""), str(snap.get("active")))
        text = world.render(snap)
        check("render 是第一人称人话",
              any(x in text for x in ("刚瞄了一眼", "我又瞅了一眼", "顺手看了下", "刚绕了一圈"))
              and "你在用" in text, text[:80])
        check("render 含桌面/下载/内存", all(k in text for k in ("桌面", "下载", "内存")), text)
        check("render 不带机器标签/小数百分比",
              not any(x in text for x in ("【", "前台：", "窗口：", "桌面：", "下载：", "%")), text)
        openers = [world.render(snap).split("——")[0].strip() for _ in range(4)]
        check("世界卡开场会轮换", len(set(openers)) >= 2, str(openers))
        check("中文数字不丢零", human_count(105) == "一百零五" and human_count(1002) == "一千零二", human_count(105))
        check("中文数字不把110读成一百十", human_count(110) == "一百一十", human_count(110))
        check("大小数字也不丢零", human_size(105 * 1024**3).startswith("一百零五"), human_size(105 * 1024**3))
        number_cases = {
            0: "零", 2: "两", 10: "十", 15: "十五", 20: "二十", 99: "九十九",
            100: "一百", 101: "一百零一", 102: "一百零二", 105: "一百零五",
            110: "一百一十", 128: "一百二十八", 202: "两百零二", 1002: "一千零二",
            1005: "一千零五", 1010: "一千零一十", 9999: "九千九百九十九", 10000: "一万",
        }
        bad_numbers = {n: human_count(n) for n, want in number_cases.items() if human_count(n) != want}
        check("中文数字对照表 18 条", not bad_numbers, str(bad_numbers))
        check("105GB 读成一百零五个 G", human_size(105 * 1024**3) == "一百零五个 G", human_size(105 * 1024**3))
        check("23.7GB 不读丢小数", human_size(23.7 * 1024**3) == "二十三点七个 G", human_size(23.7 * 1024**3))
        prompt = world.prompt_block(snap)
        check("prompt_block 短", prompt.count("\n") <= 3 and "【电脑】" in prompt, prompt)
        check("prompt_block 不含文件名", "a.png" not in prompt and "old.zip" not in prompt, prompt)

        # 脱敏
        class Sensitive:
            def observe(self, *a, **k):
                return {"title": "某银行 登录 验证码", "text": "在用 Chrome", "exe": "chrome.exe", "kind": "browse"}

        sens = PcWorld(cfg, tmp / "data", pc_sense=Sensitive(), computer=FakeComputer(), home=home)
        s2 = sens.snapshot(force=True)
        check("敏感窗口脱敏", (s2.get("active") or {}).get("text") == "敏感窗口", str(s2.get("active")))
        check("敏感窗口不说在用", "你在用 敏感窗口" not in sens.render(s2), sens.render(s2))

        unknown = PcWorld(cfg, tmp / "data", pc_sense=UnknownSense(), computer=FakeComputer(), home=home)
        unknown_text = unknown.render(unknown.snapshot(force=True))
        check("前台读不到不说在用", "你在用 没抓到" not in unknown_text and "我没看清你在用啥" in unknown_text, unknown_text)
        check("前台读不到不提窗口数", "窗口开了" not in unknown_text, unknown_text)

        failing = PcWorld(cfg, tmp / "data", pc_sense=FakeSense(), computer=FailingComputer(), home=home)
        failing_text = failing.render(failing.snapshot(force=True))
        check("窗口枚举失败不说零个", "窗口开了零个" not in failing_text and "窗口数我没数清" in failing_text, failing_text)

        tight_disk = {
            "enabled": True,
            "active": {"text": "在用 Chrome"},
            "windows": {"count": 3, "ok": True},
            "desktop": {"files": 1, "folders": 1},
            "downloads": {"files": 1, "old_30d": 0},
            "disk": {"ok": True, "root": "C:\\", "free": 23 * 1024**3,
                     "total": 146 * 1024**3, "percent": 84.0},
            "memory": {"ok": True, "percent": 50},
        }
        tight_text = world.render(tight_disk)
        check("16% 余量不说宽裕", "有点紧" in tight_text and "宽裕" not in tight_text, tight_text)

        # 权限（用不存在的假路径，避免临时目录落在 AppData 被敏感规则拦下）
        policy = PcPolicy(cfg, project_root=tmp)
        fake_desk = Path("C:/Users/Test/Desktop")
        fake_out = Path("C:/Users/Test/Other")
        ok, why = policy.check_path(fake_desk / "a.png", roots={"desktop": fake_desk})
        check("白名单内路径允许", ok, why)
        bad, why = policy.check_path(fake_out / "outside.txt", roots={"desktop": fake_desk})
        check("白名单外路径拒绝", not bad, why)
        check("L0 允许", policy.can("pc.world.read")[0], str(policy.can("pc.world.read")))
        check("trash 已放权到 L1 自动", policy.can("file.trash")[0], str(policy.can("file.trash")))
        check("L4 永不接", not policy.can("sys.registry")[0] and cap_get("sys.registry")["level"] == "L3", str(policy.can("sys.registry")))
        check("未知能力拒绝", not policy.can("no.such.cap")[0], str(policy.can("no.such.cap")))
        check("summary 有 caps", "caps" in policy.summary(), str(policy.summary()))

        # 审计
        journal = PcJournal(tmp / "data")
        row = journal.record("pc.world.read", summary="看看", args={"path": "a", "password": "secret"})
        check("审计返回 id", str(row.get("id", "")).startswith("pc_"), str(row))
        check("审计脱敏", row.get("args", {}).get("password") == "***", str(row.get("args")))
        check("审计落盘", (tmp / "data" / "pc" / "journal.jsonl").exists())
        check("审计 recent 1 条", len(journal.recent(10)) == 1, str(journal.recent()))
        check("审计 last 命中", (journal.last("pc.world.read") or {}).get("cap") == "pc.world.read")
        check("审计 count", journal.count() == 1, str(journal.count()))

        # 关掉后不扫
        off = PcWorld(FakeCfg({"bot": {"pc": {"enabled": False}}}), tmp / "data", home=home)
        check("关闭后 enabled False", off.snapshot().get("enabled") is False)
        check("关闭后 render 说关了", "关着" in off.render(), off.render())

        # 管家入口与只读巡检
        class Butler(BrainPcMixin):
            pass

        b = Butler()
        b.pc_world = world
        b.pc_journal = journal
        card = b.cmd_pc_butler("")
        check("管家返回世界卡",
              any(x in card for x in ("刚瞄了一眼", "我又瞅了一眼", "顺手看了下", "刚绕了一圈")),
              card[:80])
        check("管家记了审计", journal.last("pc.world.read") is not None, str(journal.last("pc.world.read")))
        audit = b.cmd_pc_butler("审计")
        check("管家审计可读", "电脑审计" in audit and "pc.world.read" in audit, audit[:120])
        tick = b.pc_watch_tick()
        check("pc_watch 返回 ok", tick.get("ok") is True, str(tick))

    print(f"\nPASS {PASS} / FAIL {FAIL}")
    return 0 if FAIL == 0 else 1


if __name__ == "__main__":
    raise SystemExit(main())
