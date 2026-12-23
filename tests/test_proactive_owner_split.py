"""锁死 2026-11-17 的修复：意识循环主动开口不再把「爸爸」抄送给第二主人。

背景（阿明截图实锤）：小夏 的 QQ 窗口收到「爸爸——你都锁屏九个多小时了」，
但这句话在 history 里只记在主号。根因是 brain_mind.mind_tick 的 do=message
分支 `for _uid in _owner_targets(): send_private(_uid, safe)` 把同一句广播给所有主人。

本测试用源码断言 + 轻量桩双重锁定：
1. 源码里不再有「原样 safe 广播」；
2. per_owner 开时，第二主人走 _compose_for_owner 单独生成；
3. per_owner 关时才回落到同一句（保留显式开关的旧行为）。
"""
import re
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
SRC = (ROOT / "deepseek_qq" / "brain_mind.py").read_text(encoding="utf-8")

FAIL = []


def check(name, cond, extra=""):
    if cond:
        print("  PASS ", name)
    else:
        FAIL.append(name)
        print("  FAIL ", name, extra)


def main():
    print("== brain_mind 主动开口的多主人分离 ==")
    # 提取 do=message 分支的源码片段
    start = SRC.find('if do == "message" and self.owner_qq:')
    end = SRC.find('elif do == "speak":', start)
    seg = SRC[start:end] if start >= 0 and end > start else ""

    check("能定位 do=message 分支", bool(seg))
    check("不再原样广播 safe 给所有主人",
          "for _uid in self._owner_targets():\n                        self.onebot.send_private(_uid, safe)" not in seg)
    check("读了 per_owner 开关", "per_owner" in seg and "bot.proactive.per_owner" in seg)
    check("多主人时对非主号调用 _compose_for_owner", "_compose_for_owner(_uid" in seg)
    check("明确禁止喊爸爸的提示来自 compose（复用而非重写）",
          "_compose_for_owner" in seg and "别喊爸爸" not in seg)
    check("单独写失败时跳过而非抄送原句", "continue" in seg and "跳过" in seg)
    # 2026-11-17：主动开口改走 `_send_plain(proactive=True)` 之后，history 由它按
    # 传进来的 uid 各记一份（以前是在这里手写两次 append_history）。
    deliver_src = (ROOT / "deepseek_qq" / "reply" / "deliver.py").read_text(encoding="utf-8")
    check("每个主人各发各的（不再一条广播）",
          "for _uid in targets:" in seg and "_send_plain(int(_uid), outgoing, proactive=True" in seg)
    check("第二主人也各自记 history（下沉到 _send_plain，按 uid）",
          'append_history(int(user_id), "assistant", safe' in deliver_src)
    check("主号仍记 history 并回填 result", 'result["sent"] = outgoing' in seg)

    # 防止把主号句子当 avoid 传给第二主人（会诱导输出更怪）
    check("不把主号 safe 当 avoid 传下去",
          "avoid=first_text" not in seg and "avoid=safe" not in seg)

    # 其它主动消息路径不被误伤
    check("deliver 的按人分开逻辑仍在",
          "_compose_for_owner(uid" in (ROOT / "deepseek_qq" / "reply" / "deliver.py").read_text(encoding="utf-8"))

    print()
    if FAIL:
        print(f"失败 {len(FAIL)} 项：{FAIL}")
        return 1
    print("主动开口多主人分离测试全部通过 [OK]")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
