"""最小版本 minimal_press 的行为测试：清洗 -> 路由 -> 生成 -> 结构化返回。"""
import os
import sys

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from deepseek_qq.minimal_press import Reply, handle


def check(name, cond):
    if not cond:
        raise AssertionError(name)
    print("  ok -", name)


def main():
    # 1) 空消息走 empty 分支，ok=False
    r = handle("")
    check("empty.ok is False", r.ok is False)
    check("empty.route == 'empty'", r.route == "empty")
    check("empty.text non-empty", bool(r.text))

    # 2) 问候路由
    r = handle("  你好  呀 ")
    check("greet.route", r.route == "greet")
    check("greet.ok", r.ok is True)
    check("greet.clean 去多余空白", "  " not in r.text)

    # 3) 算术路由（含运算符才进 calc）
    r = handle("1+2*3")
    check("calc.route", r.route == "calc")
    check("calc 结果 7", r.text.endswith("7"))

    # 4) 非法表达式不能被算出来，退回 echo
    r = handle("1+__import__('os').system('echo hi')")
    check("恶意表达式不进 calc", r.route != "calc")

    # 5) 提问路由
    r = handle("今天吃啥吗")
    check("ask.route", r.route == "ask")

    # 6) 普通消息退回 echo，原文保留
    r = handle("随便说点什么")
    check("echo.route", r.route == "echo")
    check("echo.text 原样", r.text == "随便说点什么")

    # 7) steps 记录整条链路，且结构可读
    check("steps 非空", len(r.steps) >= 2)
    check("steps 首项 clean", r.steps[0] == "clean")
    check("steps 含 route:echo", "route:echo" in r.steps)

    # 8) 返回值就是 Reply 结构体
    check("返回 Reply", isinstance(r, Reply))

    print("PASS test_minimal_press")
    return 0


if __name__ == "__main__":
    sys.exit(main())
