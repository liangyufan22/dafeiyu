# -*- coding: utf-8 -*-
"""不受限模式的测试：能改原来禁区，但密钥读不到明文、写了也不会被抹掉。

    python tests/test_self_dev_unrestricted.py
"""

from __future__ import annotations

import json
import shutil
import sys
import tempfile
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

if hasattr(sys.stdout, "reconfigure"):
    sys.stdout.reconfigure(encoding="utf-8", errors="replace")

from deepseek_qq.self_dev import SelfDev, SelfDevError  # noqa: E402

PASS = 0
FAIL = 0


def check(name: str, ok: bool, detail: str = "") -> None:
    global PASS, FAIL
    if ok:
        PASS += 1
        print(f"  PASS  {name}")
    else:
        FAIL += 1
        print(f"  FAIL  {name} {detail}")


class FakeCfg:
    def __init__(self, root: Path, unrestricted: bool = True):
        self.data_dir = root / "data"
        self._cfg = {
            "bot.self_dev": {"enabled": True, "allow_code": True, "allow_persona": True,
                             "unrestricted": unrestricted, "keep_backups": 40},
            "bot.persona_file": "persona.json",
        }

    def get(self, dotted: str, default=None):
        return self._cfg.get(dotted, default)


class FakeStore:
    state: dict = {}

    def set_mood(self, *a, **k):
        return None

    def save_state(self):
        return None


def main() -> None:
    tmp = Path(tempfile.mkdtemp(prefix="selfdev-u-"))
    try:
        (tmp / "deepseek_qq").mkdir()
        (tmp / "deepseek_qq" / "demo.py").write_text("x = 1\n", encoding="utf-8")
        (tmp / "config.json").write_text(json.dumps({
            "deepseek": {"api_key": "sk-real-secret", "model": "m"},
            "bot": {"history_limit": 12},
        }, ensure_ascii=False, indent=2), encoding="utf-8")
        (tmp / "data" / "memory").mkdir(parents=True)
        (tmp / "data" / "memory" / "facts.jsonl").write_text('{"text":"旧事实"}\n', encoding="utf-8")

        dev = SelfDev(tmp, FakeStore(), FakeCfg(tmp, unrestricted=True))
        check("不受限模式生效", dev.unrestricted() is True)

        # 1. 原来禁区现在能改（data/memory）
        out = dev.write("data/memory/facts.jsonl", '{"text":"新事实"}\n', "整理记忆")
        check("能改 data/memory", out.get("ok") is True, str(out)[:80])

        # 2. config.json 能读，但密钥被打码
        text = dev.read("config.json")
        check("配置能读", "sk-real-secret" not in text and "REDACTED" in text, text[:120])

        # 3. 写 config.json：她看不到明文，但原 key 不会被抹掉
        new_cfg = json.loads(text)
        new_cfg["bot"]["history_limit"] = 20
        out = dev.write("config.json", json.dumps(new_cfg, ensure_ascii=False, indent=2), "改历史条数")
        check("配置能写", out.get("ok") is True, str(out)[:80])
        saved = json.loads((tmp / "config.json").read_text(encoding="utf-8"))
        check("历史条数已改", saved["bot"]["history_limit"] == 20, str(saved["bot"]))
        check("密钥原值保留", saved["deepseek"]["api_key"] == "sk-real-secret", str(saved["deepseek"]))

        # 4. 备份目录仍受保护（回滚要用）
        try:
            dev.write("data/self_dev/backups/x.py", "print(1)\n", "试探")
            check("备份目录仍被保护", False)
        except SelfDevError:
            check("备份目录仍被保护", True)

        # 5. 任意后缀都能写（原来只允许代码类）
        out = dev.write("data/tmp/note.xyz", "随便什么", "测试任意后缀")
        check("任意后缀可写", out.get("ok") is True, str(out)[:60])

        # 6. 关掉不受限就退回旧规则
        dev2 = SelfDev(tmp, FakeStore(), FakeCfg(tmp, unrestricted=False))
        try:
            dev2.write("data/memory/facts.jsonl", "x", "受限模式")
            check("受限模式仍拦 data/memory", False)
        except SelfDevError:
            check("受限模式仍拦 data/memory", True)
    finally:
        shutil.rmtree(tmp, ignore_errors=True)

    print()
    if FAIL:
        print(f"失败 {FAIL} 项，通过 {PASS} 项")
        sys.exit(1)
    print(f"不受限自更新测试全部通过 [OK] （{PASS} 项）")


if __name__ == "__main__":
    main()
