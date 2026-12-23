# -*- coding: utf-8 -*-
"""P0 owner 授权测试（2026-11-19）。

验证：L3/L4 只靠 config allow_* 不够，require_owner_auth 后还要授权文件；
文件缺失/过期/owner 不匹配/指纹被改/层级不含，都不能放行。
"""

from __future__ import annotations

import json
import sys
import tempfile
from datetime import datetime, timedelta
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from deepseek_qq.pc_auth import _fingerprint, load, masked_owner, write  # noqa: E402
from deepseek_qq.pc_policy import PcPolicy  # noqa: E402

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
        self.data_dir = Path(data["bot"]["data_dir"])

    def get(self, path: str, default=None):
        node = self.data
        for part in path.split("."):
            if not isinstance(node, dict) or part not in node:
                return default
            node = node[part]
        return node


def cfg_for(data_dir: Path, owner: str = "123456", require: bool = True,
            allow_l3: bool = True, allow_l4: bool = True) -> FakeCfg:
    return FakeCfg({"bot": {
        "owner_qq": owner,
        "data_dir": str(data_dir),
        "pc": {
            "enabled": True, "allow_l1": True, "allow_l2": True,
            "allow_l3": allow_l3, "allow_l4": allow_l4,
            "require_owner_auth": require,
        },
    }})


def main() -> int:
    with tempfile.TemporaryDirectory(prefix="pc-auth-") as td:
        base = Path(td)
        data = base / "data"

        cfg = cfg_for(data)
        pol = PcPolicy(cfg, project_root=base, data_dir=data)
        check("缺授权时 L3 被锁", "L3" not in pol.allowed_levels())
        check("缺授权时 L4 被锁", "L4" not in pol.allowed_levels())
        check("缺授权时 L2 仍开", "L2" in pol.allowed_levels())
        check("缺授权状态可读", "缺失" in pol.owner_auth_status())

        write(data, "123456", days=30)
        pol2 = PcPolicy(cfg, project_root=base, data_dir=data)
        check("有效授权 L3 放行", pol2.can("sys.service")[0], str(pol2.can("sys.service")))
        check("有效授权 L4 放行", pol2.can("sys.shell")[0], str(pol2.can("sys.shell")))
        check("summary 记授权有效", pol2.summary()["owner_auth"]["valid"] is True)

        cfg_wrong = cfg_for(data, owner="999999")
        pol3 = PcPolicy(cfg_wrong, project_root=base, data_dir=data)
        check("owner 不匹配 L4 被锁", "L4" not in pol3.allowed_levels())

        write(data, "123456", days=30, levels=["L3"])
        pol4 = PcPolicy(cfg, project_root=base, data_dir=data)
        check("只授权 L3 时 L4 被锁", "L4" not in pol4.allowed_levels())
        check("只授权 L3 时 L3 放行", "L3" in pol4.allowed_levels())

        # 过期：写 30 天后把 expires 改到过去，并重算指纹，模拟“文件还在但过期”
        body = write(data, "123456", days=30, levels=["L3", "L4"])
        past = (datetime.now() - timedelta(minutes=1)).isoformat(timespec="seconds")
        body["expires_at"] = past
        body["fingerprint"] = _fingerprint(body["owner_qq"], body["levels"],
                                           body["issued_at"], past, body["reason"])
        Path(body["path"]).write_text(json.dumps(body, ensure_ascii=False), encoding="utf-8")
        pol5 = PcPolicy(cfg, project_root=base, data_dir=data)
        check("过期授权 L3 被锁", "L3" not in pol5.allowed_levels())
        check("过期原因可读", "过期" in pol5.owner_auth_status())

        # 指纹被改：内容与 fingerprint 不一致
        body2 = write(data, "123456", days=30, levels=["L3", "L4"])
        body2["reason"] = "被篡改"
        Path(body2["path"]).write_text(json.dumps(body2, ensure_ascii=False), encoding="utf-8")
        pol6 = PcPolicy(cfg, project_root=base, data_dir=data)
        check("指纹不匹配被锁", "L4" not in pol6.allowed_levels())
        check("篡改原因可读", "指纹" in pol6.owner_auth_status())

        # require false：旧行为，只认 config
        cfg_old = cfg_for(data, require=False)
        pol7 = PcPolicy(cfg_old, project_root=base, data_dir=data)
        check("未启用 require 时保持旧行为", "L4" in pol7.allowed_levels())

        # config allow_l4 false：即使授权有效也不放行
        cfg_off = cfg_for(data, allow_l4=False)
        write(data, "123456", days=30, levels=["L3", "L4"])
        pol8 = PcPolicy(cfg_off, project_root=base, data_dir=data)
        check("config 关 L4 仍优先", "L4" not in pol8.allowed_levels())

        check("masked_owner 不露完整 QQ", masked_owner("123456789") == "******789")
        auth = load(data)
        check("load 返回有效", auth.get("valid") is True, str(auth))

    print(f"\nPASS {PASS} / FAIL {FAIL}")
    return 0 if FAIL == 0 else 1


if __name__ == "__main__":
    raise SystemExit(main())
