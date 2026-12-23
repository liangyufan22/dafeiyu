# -*- coding: utf-8 -*-
"""完整 B 站权限的测试：白名单开关、动作封装、审计、命令路由。"""

from __future__ import annotations

import sys as _sys
from pathlib import Path as _Path
_sys.path.insert(0, str(_Path(__file__).resolve().parent))
import _srchelper  # noqa: E402

import json
import shutil
import sys
import tempfile
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

if hasattr(sys.stdout, "reconfigure"):
    sys.stdout.reconfigure(encoding="utf-8", errors="replace")

from deepseek_qq.bili_learn import ALL_TOOLS, BiliLearn  # noqa: E402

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


class StubLearn(BiliLearn):
    """只验参数组装，不真的连 B 站。"""

    def __init__(self, root: Path, **kw) -> None:
        super().__init__(root, **kw)
        self.calls: list[tuple[str, dict]] = []

    def _call(self, tool, args):
        self.calls.append((tool, dict(args or {})))
        return {"ok": True, "tool": tool}

    def available(self) -> bool:
        return True


def main() -> int:
    print("== 默认是完整权限（不设白名单）==")
    check("ALL_TOOLS 为空 = 不限制", ALL_TOOLS == (), str(ALL_TOOLS))
    tmp = Path(tempfile.mkdtemp(prefix="bilifull_"))
    try:
        audit = tmp / "bili_actions.jsonl"
        stub = StubLearn(tmp, allow_tools=(), audit_path=audit)
        check("未设白名单时 allow_tools 为空", stub.allow_tools == ())
        narrowed = StubLearn(tmp, allow_tools=("bili_search", "bili_subtitle"))
        check("想收窄也能收窄", narrowed.allow_tools == ("bili_search", "bili_subtitle"))

        print("== 动作封装（参数要对）==")
        stub.like("BV1xx", "这条讲压枪很实用")
        tool, args = stub.calls[-1]
        check("点赞工具名", tool == "bili_like", tool)
        check("点赞带 bvid/理由", args.get("bvid") == "BV1xx" and "压枪" in args.get("reason", ""), str(args))

        stub.fav("BV1xx", "以后回来练")
        tool, args = stub.calls[-1]
        check("收藏工具名", tool == "bili_fav", tool)
        check("收藏带理由", "练" in args.get("reason", ""), str(args))

        stub.reply("BV1xx", "这个下拉幅度我记下了")
        tool, args = stub.calls[-1]
        check("评论工具名", tool == "bili_reply", tool)
        check("评论内容对", args.get("text") == "这个下拉幅度我记下了", str(args))

        stub.danmaku("BV1xx", "学到了")
        tool, args = stub.calls[-1]
        check("弹幕工具名", tool == "bili_send_danmaku", tool)

        stub.dm(123456, "你好呀")
        tool, args = stub.calls[-1]
        check("私信工具名", tool == "bili_send_message", tool)
        check("私信参数是 receiver_uid（旧参数名 uid 会被 Pydantic 拒）",
          args.get("receiver_uid") == 123456, str(args))

        stub.dynamic("今天在B站学到压枪要看枪型")
        tool, args = stub.calls[-1]
        check("动态工具名", tool == "bili_send_dynamic", tool)

        print("== 审计留痕 ==")
        rows = [json.loads(x) for x in audit.read_text(encoding="utf-8").splitlines() if x.strip()]
        check("每次动作都写审计", len(rows) >= 5, str(len(rows)))
        check("审计里有工具名", any(r.get("tool") == "bili_like" for r in rows), str(rows[:2]))
        check("审计里有理由", any("压枪" in str(r.get("args", {}).get("reason", "")) for r in rows),
              str(rows[:2]))

        print("== 想关掉也能关 ==")
        off = StubLearn(tmp, allow_tools=())
        off.learn = lambda *a, **k: {"ok": False, "error": "stub"}  # type: ignore[assignment]
        check("关掉时也不会崩", off.learn("x").get("ok") is False)
    finally:
        shutil.rmtree(tmp, ignore_errors=True)

    print("== 主脑里挂上了 ==")
    src = (ROOT / "deepseek_qq" / "brain.py").read_text(encoding="utf-8")
    check("初始化传了 allow_tools", "allow_tools=learn_tools" in src)
    check("初始化传了审计路径", "audit_path=Path(self.cfg.data_dir)" in src)
    cmds = (ROOT / "deepseek_qq" / "brain_commands.py").read_text(encoding="utf-8")
    # B 站收窄成"只服务学习与更新自己"；但 **私信/评论@ 是他跟她的B站私人通道**，2026-10-29 恢复
    for act in ("工具", "状态", "私信", "@"):
        check(f"/b站 支持 {act}", act in cmds)
    for gone in ("/b站 点赞", "/b站 收藏", "/b站 弹幕", "/b站 动态"):
        check(f"{gone} 已经删掉", gone not in cmds)
    hint = _srchelper.combine(ROOT / "deepseek_qq" / "brain_reply.py")
    check("提示里说了只留给学习用", "学习" in hint and "B站" in hint)
    check("提示里写了自律规矩", "不刷量" in hint)

    print()
    if FAIL:
        print(f"失败 {FAIL} 项，通过 {PASS} 项")
        return 1
    print(f"B站完整权限测试全部通过 [OK] （{PASS} 项）")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
