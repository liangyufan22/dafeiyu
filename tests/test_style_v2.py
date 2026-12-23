# -*- coding: utf-8 -*-
"""说话形态 v2 回归（2026-11-18）：灰度分桶 + 参数接线 + 碎片合并。"""
from __future__ import annotations

import json
import os
import sys
import tempfile
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from deepseek_qq import style_flags as sf  # noqa: E402
from deepseek_qq.brain_util import split_bubbles  # noqa: E402

PASS = FAIL = 0


def check(label: str, cond: bool, extra: str = "") -> None:
    global PASS, FAIL
    if cond:
        PASS += 1
        print(f"  [ok] {label}")
    else:
        FAIL += 1
        print(f"  [FAIL] {label} {extra}")


def main() -> int:
    print("== [1] 分桶确定性（与 eval_gate.bucket 同算法）")
    a, b = sf._hit("123:0", 50), sf._hit("123:0", 50)
    check("同 session 同结果", a == b)
    check("0% 永不命中", not sf._hit("123:0", 0))
    check("100% 永远命中", sf._hit("123:0", 100))
    sample = [sf._hit(f"{i}:0", 50) for i in range(200)]
    check("50% 大致一半", 70 < sum(sample) < 130, str(sum(sample)))

    print("== [2] flags.json 接线")
    real_path = sf.FLAGS
    with tempfile.TemporaryDirectory() as td:
        tmp = Path(td) / "flags.json"
        sf.FLAGS = tmp
        sf._CACHE["mtime"] = -1.0
        flags = {
            "emergency_disable_all_experiments": False,
            "flags": {"style_v2": {
                "enabled": True, "rollout_percent": 0,
                "params": {"min_chars": 8, "max_bubble_chars": 12},
            }},
        }
        tmp.write_text(json.dumps(flags, ensure_ascii=False), encoding="utf-8")
        check("0% 时回退 config 原值",
              sf.bubble_profile(1, 0, legacy_min=18, legacy_target=26)
              == {"min_chars": 18, "target_chars": 26, "v2": False})
        flags["flags"]["style_v2"]["rollout_percent"] = 100
        tmp.write_text(json.dumps(flags, ensure_ascii=False), encoding="utf-8")
        sf._CACHE["mtime"] = -1.0
        check("100% 时用 flags 里的新参数",
              sf.bubble_profile(1, 0, legacy_min=18, legacy_target=26)
              == {"min_chars": 8, "target_chars": 12, "v2": True})
        flags["emergency_disable_all_experiments"] = True
        tmp.write_text(json.dumps(flags, ensure_ascii=False), encoding="utf-8")
        sf._CACHE["mtime"] = -1.0
        check("总闸一票否决", not sf.enabled(1, 0))
        flags["emergency_disable_all_experiments"] = False
        tmp.write_text(json.dumps(flags, ensure_ascii=False), encoding="utf-8")
        sf._CACHE["mtime"] = -1.0
        os.environ["QQBOT_STYLE_V2_FORCE"] = "1"
        check("FORCE=1 强制命中", sf.enabled(99999, 0))
        os.environ["QQBOT_STYLE_V2_FORCE"] = "0"
        check("FORCE=0 强制回退", not sf.enabled(1, 0))
        os.environ.pop("QQBOT_STYLE_V2_FORCE", None)
    sf.FLAGS = real_path
    sf._CACHE["mtime"] = -1.0

    print("== [3] 碎片合并（门禁抓到的真 bug）")
    t = "靠，这种人真的看着就来气，骂一顿都算轻的"
    parts = split_bubbles(t, max_parts=4, target_chars=12)
    check("句首「靠，」不再单独成条", all(len(p.strip("，,。！？… ")) >= 2 for p in parts), str(parts))
    t2 = "嗯……就一个“嗯”啊"
    parts2 = split_bubbles(t2, max_parts=4, target_chars=12)
    check("省略号不再单独成条", all(len(p.strip("，,。！？… ")) >= 2 for p in parts2), str(parts2))
    check("普通短句不误伤", split_bubbles("好的", max_parts=4, target_chars=12) == ["好的"])
    check("空文本保持空", split_bubbles("", max_parts=4, target_chars=12) == [])
    check("代码块不拆", split_bubbles("```py\nx=1\n```", max_parts=4, target_chars=12) == ["```py\nx=1\n```"])

    print("== [4] guard 文件结构")
    flags_file = json.loads((ROOT / "flags.json").read_text(encoding="utf-8"))
    sv = flags_file["flags"]["style_v2"]
    check("已接线 1% 灰度", sv["rollout_percent"] == 1)
    check("params 是 8/12", sv["params"] == {"min_chars": 8, "max_bubble_chars": 12})
    src = (ROOT / "deepseek_qq" / "reply_bubbles.py").read_text(encoding="utf-8")
    check("两处分气泡路径都接了 style_flags", src.count("style_flags.bubble_profile") == 2)
    subs = (ROOT / "deepseek_qq" / "subsystems.py").read_text(encoding="utf-8")
    check("新模块已登记 subsystems", '"state_lines", "outlet_polish", "style_flags"' in subs)

    print(f"\n说话形态 v2 回归：" + ("全部通过 [OK]" if not FAIL else f"{FAIL} 项失败"))
    raise SystemExit(0 if FAIL == 0 else 1)


if __name__ == "__main__":
    raise SystemExit(main())
