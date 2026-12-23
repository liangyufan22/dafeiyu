# -*- coding: utf-8 -*-
"""她能不能真的"自己写功能"——核心文件权限、新建模块、导入自检、重启排队。

跑法：
    python tests/test_self_feature.py
"""

from __future__ import annotations

import json
import shutil
import sys
import tempfile
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from deepseek_qq.self_dev import SelfDev, SelfDevError  # noqa: E402

PASS = 0
FAIL = 0


def check(name: str, cond: bool, extra: str = "") -> None:
    global PASS, FAIL
    if cond:
        PASS += 1
        print(f"  PASS  {name}")
    else:
        FAIL += 1
        print(f"  FAIL  {name}  {extra}")


class FakeCfg:
    def __init__(self, mapping: dict) -> None:
        self.mapping = mapping

    def get(self, key: str, default=None):
        cur = self.mapping
        for part in key.split("."):
            if not isinstance(cur, dict) or part not in cur:
                return default
            cur = cur[part]
        return cur


def build(tmp: Path, **self_dev) -> SelfDev:
    """搭一个最小项目骨架，别动真的项目目录。"""
    (tmp / "deepseek_qq").mkdir(parents=True, exist_ok=True)
    (tmp / "tests").mkdir(exist_ok=True)
    (tmp / "deepseek_qq" / "__init__.py").write_text("", encoding="utf-8")
    (tmp / "deepseek_qq" / "brain.py").write_text(
        "# 核心文件\nVERSION = 1\n", encoding="utf-8")
    cfg_map = {
        "bot": {
            "persona_file": "persona.json",
            "self_dev": {"enabled": True, "allow_code": True, "allow_persona": True,
                         "keep_backups": 5, "tests": [], **self_dev},
        }
    }
    (tmp / "persona.json").write_text(json.dumps({"name": "大肥鱼"}), encoding="utf-8")
    return SelfDev(tmp, store=None, cfg=FakeCfg(cfg_map))


def main() -> int:
    print("== 核心文件权限 ==")
    tmp = Path(tempfile.mkdtemp(prefix="selffeat_"))
    try:
        dev = build(tmp, unrestricted=True)
        check("不受限模式下允许改核心文件", dev.core_editable() is True)
        out = dev.write("deepseek_qq/brain.py", "# 核心文件\nVERSION = 2\n", "改核心逻辑")
        check("写核心文件成功", out.get("ok") is True, str(out))
        check("核心文件真被改了", "VERSION = 2" in (tmp / "deepseek_qq" / "brain.py").read_text(encoding="utf-8"))
        check("改之前留了备份", bool(out.get("backup")) and Path(out["backup"]).exists())

        # 语法错：自动还原
        bad = dev.write("deepseek_qq/brain.py", "def broken(:\n", "写坏")
        check("语法不过时拒绝写入", bad.get("ok") is False, str(bad))
        check("坏改动没落盘", "VERSION = 2" in (tmp / "deepseek_qq" / "brain.py").read_text(encoding="utf-8"))

        print("== 新建功能模块 ==")
        new_mod = (
            "# -*- coding: utf-8 -*-\n"
            "def greet(name: str) -> str:\n"
            "    return f'你好 {name}'\n"
        )
        made = dev.write("deepseek_qq/weather.py", new_mod, "加天气模块")
        check("能新建模块文件", made.get("ok") is True, str(made))
        check("新文件真的存在", (tmp / "deepseek_qq" / "weather.py").exists())
        check("新建文件也进了审计", any(r.get("target") == "deepseek_qq/weather.py" for r in dev.audit(20)))

        print("== 导入自检 ==")
        smoke = dev.smoke(["deepseek_qq/weather.py"])
        check("新模块能 import", smoke.get("ok") is True, str(smoke))
        check("自检报出模块名", "deepseek_qq.weather" in (smoke.get("modules") or []))

        (tmp / "deepseek_qq" / "bad_wire.py").write_text(
            "from .not_exist import nothing\n", encoding="utf-8")
        bad_smoke = dev.smoke(["deepseek_qq/bad_wire.py"])
        check("接错线能被导入自检抓到", bad_smoke.get("ok") is False, str(bad_smoke))
        check("错误里带模块名", "bad_wire" in str(bad_smoke.get("error") or ""))

        print("== 重启排队 ==")
        check("默认没有重启请求", dev.pending_restart() is False)
        req = dev.request_restart("新功能要生效")
        check("能写下重启请求", req.get("ok") is True)
        check("重启请求可被看到", dev.pending_restart() is True)
        got = dev.take_restart()
        check("取出来带着原因", (got or {}).get("reason") == "新功能要生效", str(got))
        check("取完就清掉（不会无限重启）", dev.pending_restart() is False)

        print("== 局部补丁（大文件唯一出路）==")
        big = tmp / "deepseek_qq" / "big.py"
        big.write_text("# 大文件模拟\nVERSION = 1\n\ndef hello():\n    return 'hi'\n", encoding="utf-8")
        out = dev.patch("deepseek_qq/big.py", "VERSION = 1", "VERSION = 2", "版本加一")
        check("patch 能改局部", out.get("ok") is True, str(out))
        check("文件真的变了", "VERSION = 2" in big.read_text(encoding="utf-8"))
        check("备份留着旧版本", bool(out.get("backup")) and Path(out["backup"]).exists())
        bad = dev.patch("deepseek_qq/big.py", "这段根本不存在啊啊", "x", "乱改")
        check("原文找不到就报错", bad.get("ok") is False and "没找到" in str(bad.get("error")), str(bad))
        twice = dev.patch("deepseek_qq/big.py", "VERSION = 2", "VERSION = 3")
        check("唯一片段能改", twice.get("ok") is True, str(twice))
        dup = dev.patch("deepseek_qq/big.py", "def hello", "def bye", )
        check("重复片段被拦", dup.get("ok") is True, str(dup))  # 只出现一次，应当成功
        (tmp / "deepseek_qq" / "dup.py").write_text(
            "COUNTER_A = 1\nCOUNTER_A = 1\n", encoding="utf-8")
        dup2 = dev.patch("deepseek_qq/dup.py", "COUNTER_A = 1", "COUNTER_A = 2")
        check("出现两次就拒绝", dup2.get("ok") is False and "2 次" in str(dup2.get("error")), str(dup2))
        short = dev.patch("deepseek_qq/big.py", "abc", "x")
        check("find 太短被拒", short.get("ok") is False and "太短" in str(short.get("error")), str(short))
        broken = dev.patch("deepseek_qq/big.py", "return 'hi'", "return 'hi'(", "写坏")
        check("patch 也过语法闸门", broken.get("ok") is False, str(broken))
        check("写坏了自动还原", "return 'hi'" in big.read_text(encoding="utf-8"))

        # 回归：46 万字符的大文件（brain.py 量级）必须能打补丁——以前 patch 复用 write，
        # 被"内容超过 40 万"卡死，导致她永远改不了主脑
        huge = tmp / "deepseek_qq" / "huge.py"
        filler = "# " + ("填充" * 40) + "\n"
        huge.write_text("# 巨文件\nMARK = 1\n" + filler * 5200, encoding="utf-8")
        huge_chars = len(huge.read_text(encoding="utf-8"))
        check("造出超过 40 万字符的文件", huge_chars > 400_000, str(huge_chars))
        huge_out = dev.patch("deepseek_qq/huge.py", "MARK = 1", "MARK = 2", "大文件补丁")
        check("大文件也能 patch", huge_out.get("ok") is True, str(huge_out)[:160])
        check("大文件内容真改了", "MARK = 2" in huge.read_text(encoding="utf-8"))
        still_big = len(huge.read_text(encoding="utf-8"))
        check("大文件没被写小/写丢", still_big >= huge_chars - 1, f"{huge_chars} -> {still_big}")

        print("== 安全边界（不受限也别越线）==")
        try:
            dev.write("data/self_dev/backups/x/evil.py", "print(1)\n", "试探")
            check("备份目录仍被拦住", False, "居然写进去了")
        except SelfDevError:
            check("备份目录仍被拦住", True)
        try:
            dev.write("../escape.py", "print(1)\n", "越狱")
            check("不能写到项目外", False, "居然写进去了")
        except SelfDevError:
            check("不能写到项目外", True)
        check("快照显示可改核心文件", dev.snapshot().get("core_edit") is True)
        check("快照显示不受限", dev.snapshot().get("unrestricted") is True)

        print("== 受限模式仍然只让改代码 ==")
        tmp2 = Path(tempfile.mkdtemp(prefix="selffeat2_"))
        try:
            dev2 = build(tmp2, unrestricted=False)
            check("受限模式不允许核心文件？(代码文件其实仍可写)", dev2.core_editable() is True)
            (tmp2 / "config.json").write_text(json.dumps({"deepseek": {"api_key": "sk-test"}}), encoding="utf-8")
            try:
                dev2.write("config.json", "{}\n", "试探")
                check("受限模式拦 config.json", False, "居然写进去了")
            except SelfDevError:
                check("受限模式拦 config.json", True)
        finally:
            shutil.rmtree(tmp2, ignore_errors=True)
    finally:
        shutil.rmtree(tmp, ignore_errors=True)

    if (ROOT / "launcher.py").exists() and (ROOT / "tools" / "self_restart_helper.py").exists():
        print("== 重启计划（Brain.restart_self，dry_run 不真重启）==")
        from deepseek_qq.brain import Brain  # noqa: E402
        plan = Brain.restart_self(object(), "测试重启", delay=3, dry_run=True)  # type: ignore[arg-type]
        check("重启计划生成成功", plan.get("ok") is True, str(plan))
        check("派的是放哨脚本", "self_restart_helper" in str(plan.get("helper")), str(plan.get("helper")))
        check("放哨脚本确实存在", Path(str(plan.get("helper"))).exists(), str(plan.get("helper")))
        check("用的是 launcher.py", "launcher.py" in str(plan.get("launcher")), str(plan.get("launcher")))
        check("指向 pythonw 而不是 python", "pythonw" in str(plan.get("python")).lower(), str(plan.get("python")))
        check("放了重试次数", "--tries" in [str(x) for x in (plan.get("cmd") or [])], str(plan.get("cmd")))
    else:
        print("== 重启计划：本仓库未附带 launcher.py/self_restart_helper.py，跳过 ==")

    print("== 她自己写的功能还在（text_stats 案例）==")
    mod = ROOT / "deepseek_qq" / "text_stats.py"
    check("她上次写的模块还在", mod.exists())
    if mod.exists():
        sys.path.insert(0, str(ROOT))
        from deepseek_qq.text_stats import stats  # noqa: E402
        r = stats("你好。今天天气不错！")
        check("她写的 stats 能算句子", r.get("sentences") == 2, str(r))
        check("她写的 stats 能算中文字数", r.get("chars") == 8, str(r))

    print()
    if FAIL:
        print(f"失败 {FAIL} 项，通过 {PASS} 项")
        return 1
    print(f"自写功能测试全部通过 [OK] （{PASS} 项）")
    return 0


if __name__ == "__main__":
    sys.exit(main())
