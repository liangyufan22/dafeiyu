# -*- coding: utf-8 -*-
"""L4 桌面/整机控制守护测试（2026-11-19）。

不碰真实鼠标键盘：Computer 全部用 fake；shell 只跑无副作用的 echo。
"""
from __future__ import annotations

import sys
import tempfile
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from deepseek_qq.pc_journal import PcJournal  # noqa: E402
from deepseek_qq.pc_policy import PcPolicy  # noqa: E402
from deepseek_qq.pc_desktop import PcDesktop  # noqa: E402
from deepseek_qq.brain_pc import BrainPcMixin  # noqa: E402
from deepseek_qq.computer import frame_is_black  # noqa: E402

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


class FakeComputer:
    def __init__(self):
        self.calls = []

    def active_window(self):
        return {"ok": True, "title": "Fake Window"}

    def list_windows(self, limit=30):
        return {"ok": True, "count": 1, "windows": [{"title": "Fake Window"}], "text": "Fake Window"}

    def focus_window(self, title):
        self.calls.append(("focus", title))
        return {"ok": True, "message": "切到了：" + title}

    def click(self, x, y, button="left", clicks=1):
        if button == "left" and clicks == 1:
            self.calls.append(("click", x, y))
            return {"ok": True, "message": f"点了 {x},{y}"}
        self.calls.append(("click", x, y, button, clicks))
        if clicks == 2:
            return {"ok": True, "message": f"双击了 {x},{y}"}
        if button == "right":
            return {"ok": True, "message": f"右键点了 {x},{y}"}
        return {"ok": True, "message": f"点了 {x},{y}"}

    def move(self, x, y, duration=0.15):
        self.calls.append(("move", x, y))
        return {"ok": True, "message": f"鼠标移到了 {x},{y}"}

    def drag(self, x1, y1, x2, y2, duration=0.35, button="left"):
        self.calls.append(("drag", x1, y1, x2, y2, button))
        return {"ok": True, "message": f"从 {x1},{y1} 拖到 {x2},{y2}"}

    def type_text(self, text):
        self.calls.append(("type", text))
        return {"ok": True, "message": f"输入了 {len(text)} 个字"}

    def hotkey(self, keys):
        self.calls.append(("hotkey", tuple(keys)))
        return {"ok": True, "message": "按了 " + "+".join(keys)}

    def scroll(self, amount):
        self.calls.append(("scroll", amount))
        return {"ok": True, "message": "滚了一下"}

    def screenshot(self):
        return {"ok": True, "message": "截好了", "path": "data/computer/fake.png"}

    def window_layout(self, action, title=""):
        self.calls.append(("window", action, title))
        return {"ok": True, "message": f"{action}:{title or '当前窗口'}"}

    def clipboard_read(self, max_chars=4000):
        return {"ok": True, "text": "剪贴板里的字", "chars": 6, "truncated": False}

    def clipboard_write(self, text, max_chars=4000):
        self.calls.append(("clipboard_write", text))
        return {"ok": True, "message": f"写进剪贴板了（{len(text)} 字）", "chars": len(text)}


def make_cfg(allow_l4: bool = True, desktop: bool = True) -> FakeCfg:
    return FakeCfg({
        "bot": {"pc": {
            "enabled": True,
            "allow_l1": True,
            "allow_l2": True,
            "allow_l3": True,
            "allow_l4": allow_l4,
            "desktop": {"enabled": desktop, "screenshot": True, "max_type_chars": 2000},
            "shell": {"enabled": True, "timeout_seconds": 10, "max_output_chars": 1000,
                      "blocked": ["format", "diskpart"]},
        }}
    })


class FakeBrainPc(BrainPcMixin):
    def __init__(self, desktop, policy):
        self.pc_desktop = desktop
        self.pc_policy = policy
        self.owner_qq = 123
        self.store = type("Store", (), {"state": {}})()
        self.saved = 0

    def _save_state(self):
        self.saved += 1


class FakeEvent:
    is_group = False
    user_id = 123


def main() -> int:
    with tempfile.TemporaryDirectory(prefix="pc-desktop-test-") as td:
        base = Path(td)
        journal = PcJournal(base / "data")

        cfg_off = make_cfg(allow_l4=False)
        pol_off = PcPolicy(cfg_off, project_root=base)
        check("未开 allow_l4 时 sys.shell 被拒", not pol_off.can("sys.shell")[0], str(pol_off.can("sys.shell")))

        cfg = make_cfg(allow_l4=True)
        pol = PcPolicy(cfg, project_root=base)
        check("开 allow_l4 后 sys.shell 允许", pol.can("sys.shell")[0], str(pol.can("sys.shell")))
        check("开 allow_l4 后 sys.power 允许", pol.can("sys.power")[0], str(pol.can("sys.power")))
        check("L4 能力已登记", pol.summary().get("caps", {}).get("levels", {}).get("L4", 0) >= 1)

        comp = FakeComputer()
        desk = PcDesktop(pol, journal, comp, base / "data")

        check("桌面总开关开", desk.enabled())
        check("inspect 返回前台", desk.inspect().get("active") == "Fake Window")
        check("inspect 记审计", any(r.get("cap") == "ui.inspect" for r in journal.recent(20)))
        check("focus 调到 Computer", desk.focus("Fake")["ok"] and ("focus", "Fake") in comp.calls)
        check("click 调到 Computer", desk.click(10, 20)["ok"] and ("click", 10, 20) in comp.calls)
        check("右键双击走 Computer", desk.click(10, 20, button="right", clicks=2)["ok"]
              and ("click", 10, 20, "right", 2) in comp.calls)
        check("鼠标移动走 Computer", desk.move(30, 40)["ok"] and ("move", 30, 40) in comp.calls)
        check("鼠标拖拽走 Computer", desk.drag(10, 10, 90, 90)["ok"]
              and ("drag", 10, 10, 90, 90, "left") in comp.calls)
        check("鼠标动作记审计", any(r.get("cap") == "ui.move" for r in journal.recent(40))
              and any(r.get("cap") == "ui.drag" for r in journal.recent(40))
              and any(r.get("cap") == "ui.click" for r in journal.recent(40)))
        check("type 调到 Computer", desk.type_text("hi")["ok"] and ("type", "hi") in comp.calls)
        check("hotkey 调到 Computer", desk.hotkey(["ctrl", "s"])["ok"])
        check("scroll 调到 Computer", desk.scroll(3)["ok"])
        check("窗口布局调到 Computer", desk.window("左半", "Fake")["ok"]
              and ("window", "左半", "Fake") in comp.calls)
        check("窗口布局记审计", any(r.get("cap") == "ui.window" for r in journal.recent(30)))
        clip = desk.clipboard("读")
        check("剪贴板读", clip.get("ok") and clip.get("text") == "剪贴板里的字", str(clip))
        check("剪贴板写", desk.clipboard("写", "hello")["ok"]
              and ("clipboard_write", "hello") in comp.calls)
        check("剪贴板记审计", any(r.get("cap") == "ui.clipboard" for r in journal.recent(30)))
        check("截图走 Computer", desk.screenshot().get("ok") is True)

        long_text = "x" * 2001
        check("超长输入被拒", not desk.type_text(long_text)["ok"])

        check("灾难命令命中黑名单", not desk.shell("format c:")["ok"])
        gate = desk.shell("echo l4-ok")
        check("不可逆命令先要确认", gate.get("need_confirm") is True, str(gate))
        safe = desk.shell("echo l4-ok", confirmed=True)
        check("确认后安全命令可执行", safe.get("ok") is True, str(safe))
        check("命令输出可见", "l4-ok" in str(safe.get("message") or ""))
        check("命令记审计", any(r.get("cap") == "sys.shell" for r in journal.recent(30)))
        check("HKLM 注册表被拒", not desk.registry("read", "HKLM\\Software\\X")["ok"])
        check("服务名注入被拒", not desk.service("status", "x'; calc")["ok"])
        check("电源动作先要确认", desk.power("重启").get("need_confirm") is True)
        check("关应用先要确认", desk.close_app("notepad").get("need_confirm") is True)

        from datetime import datetime, timedelta
        from deepseek_qq.pc_desktop import payload_hash
        pending = {
            "kind": "desktop",
            "cap": "sys.shell",
            "args": {"command": "echo pending-ok"},
            "hash": payload_hash("sys.shell", {"command": "echo pending-ok"}),
            "expires_at": (datetime.now() + timedelta(minutes=5)).isoformat(timespec="seconds"),
        }
        check("待确认可执行", desk.execute_pending(pending).get("ok") is True)
        bad = dict(pending)
        bad["args"] = {"command": "echo hacked"}
        check("载荷变了旧确认失效", not desk.execute_pending(bad).get("ok"))

        cfg_desktop_off = make_cfg(allow_l4=True, desktop=False)
        pol2 = PcPolicy(cfg_desktop_off, project_root=base)
        desk2 = PcDesktop(pol2, journal, comp, base / "data")
        check("桌面开关关时 inspect 被拒", not desk2.inspect()["ok"])
        check("桌面开关关时点击被拒", not desk2.click(1, 1)["ok"])

        brain = FakeBrainPc(desk, pol)
        check("命令层点击解析", "点了 5,6" in brain._cmd_pc_desktop("点击 5 6"))
        check("命令层双击解析", "双击了 5,6" in brain._cmd_pc_desktop("双击 5 6"))
        check("命令层右键解析", "右键点了 5,6" in brain._cmd_pc_desktop("右键 5 6"))
        check("命令层移动解析", "移到了 30,40" in brain._cmd_pc_desktop("移动 30 40"))
        check("命令层拖动解析", "拖到 90,90" in brain._cmd_pc_desktop("拖动 10 10 90 90"))
        check("命令层输入解析", "输入了" in brain._cmd_pc_desktop("输入 hello"))
        check("命令层按键解析", "按了" in brain._cmd_pc_desktop("按键 ctrl+s"))
        check("命令层回车别名", "按了 enter" in brain._cmd_pc_desktop("按键 回车"))
        check("命令层窗口解析", "左半:Fake" in brain._cmd_pc_desktop("窗口 左半 Fake"))
        check("命令层剪贴板解析", "剪贴板里的字" in brain._cmd_pc_desktop("剪贴板 读"))
        check("命令层权限卡", "允许层级" in brain._cmd_pc_desktop("权限"))
        check("命令层不可逆先排队", "确认" in brain._cmd_pc_desktop("执行 echo brain-ok"))
        check("命令层留下 pending", brain.store.state.get("pending_pc", {}).get("kind") == "desktop")
        check("回整才执行命令", "brain-ok" in str(brain.cmd_pc_confirm() or ""))
        check("执行完清 pending", "pending_pc" not in brain.store.state)

        ev = FakeEvent()
        check("自然语言鼠标移动", "移到了 30,40" in str(brain.pc_control_intent("鼠标移到 30 40", ev)))
        check("自然语言双击", "双击了 5,6" in str(brain.pc_control_intent("双击 5 6", ev)))
        check("自然语言拖拽", "拖到 90,90" in str(brain.pc_control_intent("从 10 10 拖到 90 90", ev)))
        check("自然语言输入", "输入了" in str(brain.pc_control_intent("输入 hello", ev)))
        check("自然语言快捷键", "按了" in str(brain.pc_control_intent("按 ctrl+s", ev)))
        check("自然语言滚动", "滚了一下" in str(brain.pc_control_intent("滚一下", ev)))
        check("不误抢普通聊天-点一下", brain.pc_control_intent("点一下这个想法", ev) is None)
        check("不误抢普通聊天-输入法", brain.pc_control_intent("输入法怎么切换", ev) is None)

        try:
            from PIL import Image
            black = Image.new("RGB", (16, 16), (0, 0, 0))
            white = Image.new("RGB", (16, 16), (255, 255, 255))
            check("黑帧能识别", frame_is_black(black) is True)
            check("正常画面不误判", frame_is_black(white) is False)
        except ImportError:
            print("  [skip] Pillow 未安装，跳过黑帧识别")

    print(f"\nPASS {PASS} / FAIL {FAIL}")
    return 0 if FAIL == 0 else 1


if __name__ == "__main__":
    raise SystemExit(main())
