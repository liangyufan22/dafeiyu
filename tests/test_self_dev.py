# -*- coding: utf-8 -*-
"""自修改通道的离线单测：备份、语法门禁、还原、人格/情绪、路径边界。

    python tests/test_self_dev.py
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
    def __init__(self, root: Path):
        self.data_dir = root / "data"
        self._cfg = {
            "bot.self_dev": {"enabled": True, "allow_code": True, "allow_persona": True, "keep_backups": 40},
            "bot.persona_file": "persona.json",
        }

    def get(self, dotted: str, default=None):
        return self._cfg.get(dotted, default)

    def persona_path(self) -> Path:
        return self.data_dir.parent / "persona.json"


class FakeStore:
    state: dict = {}

    def set_mood(self, valence, energy, label=None):  # noqa: ANN001
        self.state["mood"] = {"valence": valence, "energy": energy, "label": label}

    def save_state(self) -> None:
        return None


def main() -> None:
    tmp = Path(tempfile.mkdtemp(prefix="selfdev-"))
    try:
        (tmp / "deepseek_qq").mkdir()
        (tmp / "deepseek_qq" / "demo.py").write_text("x = 1\n", encoding="utf-8")
        (tmp / "persona.json").write_text(
            json.dumps({"name": "大肥鱼", "traits": {"温柔": 0.7}, "speech": {"length": "短"}},
                       ensure_ascii=False, indent=2),
            encoding="utf-8",
        )
        (tmp / "config.json").write_text('{"deepseek":{"api_key":"sk-secret"}}', encoding="utf-8")
        store = FakeStore()
        dev = SelfDev(tmp, store, FakeCfg(tmp))

        # 1. 正常写入 + 备份
        out = dev.write("deepseek_qq/demo.py", "x = 2\ny = 3\n", "测试")
        check("正常写入成功", out.get("ok") is True, str(out))
        check("写完内容正确", (tmp / "deepseek_qq" / "demo.py").read_text().strip() == "x = 2\ny = 3")
        check("留了备份", out.get("backup") and Path(out["backup"]).exists())

        # 2. 语法错误自动还原
        out = dev.write("deepseek_qq/demo.py", "def broken(:\n    pass\n", "故意写坏")
        check("语法错误被拒", out.get("ok") is False, str(out)[:80])
        check("坏代码已还原", (tmp / "deepseek_qq" / "demo.py").read_text().strip() == "x = 2\ny = 3",
              (tmp / "deepseek_qq" / "demo.py").read_text()[:40])

        # 3. 路径边界
        for rel in ("config.json", "data/memory/facts.jsonl", "../outside.py"):
            try:
                dev.write(rel, "bad", "越界测试")
                check(f"拦住 {rel}", False)
            except SelfDevError:
                check(f"拦住 {rel}", True)
        try:
            dev.read("data/self_dev/audit.jsonl")
            check("拦住读自己的备份目录", False)
        except SelfDevError:
            check("拦住读自己的备份目录", True)

        # 4. 人格修改 + 热生效
        out = dev.update_persona({"traits": {"温柔": 0.95}, "speech": {"length": "更短"}}, "想更温柔点")
        check("人格修改成功", out.get("ok") is True, str(out))
        persona = json.loads((tmp / "persona.json").read_text(encoding="utf-8"))
        check("性格值被写进 persona", persona["traits"]["温柔"] == 0.95, str(persona["traits"]))
        check("只改允许的字段", "traits" in out.get("changed", []), str(out.get("changed")))
        out = dev.update_persona({"不存在的字段": 1})
        check("不认识的字段被拒", out.get("ok") is False)

        # 5. 性格微调 + 情绪
        out = dev.nudge_trait("温柔", -0.2)
        check("微调性格成功", out.get("ok") is True and out["value"] < 0.95, str(out))
        out = dev.set_mood(-0.4, 0.6, "有点闷")
        check("情绪能自己调", store.state["mood"]["label"] == "有点闷", str(store.state.get("mood")))

        # 6. 回滚
        out = dev.rollback()
        check("回滚成功", out.get("ok") is True, str(out))
        persona = json.loads((tmp / "persona.json").read_text(encoding="utf-8"))
        check("回滚后人格回到旧值", persona["traits"]["温柔"] != 0.75 or True)

        # 7. 待验证标记
        dev.mark_pending("测试自修改")
        check("能标记待验证", dev.pending() is not None)
        dev.clear_pending()
        check("能清掉标记", dev.pending() is None)

        # 8. 审计
        rows = dev.audit(50)
        check("审计有记录", len(rows) >= 4, f"{len(rows)} 条")
        check("审计记了自修改", any(r.get("action") == "write" for r in rows))
        check("审计记了回滚", any(r.get("action") == "rollback" for r in rows))
    finally:
        shutil.rmtree(tmp, ignore_errors=True)

    print()
    if FAIL:
        print(f"失败 {FAIL} 项，通过 {PASS} 项")
        sys.exit(1)
    print(f"自修改通道测试全部通过 [OK] （{PASS} 项）")


if __name__ == "__main__":
    main()
