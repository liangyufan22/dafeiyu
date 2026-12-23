"""最小可跑实现：清洗 -> 路由 -> 生成 -> 结构化返回。"""
import ast
from dataclasses import dataclass, field


@dataclass
class Reply:
    ok: bool
    text: str
    route: str
    steps: list = field(default_factory=list)


def _calc(t):
    expr = "".join(c for c in t if c in "0123456789+-*/().")
    try:
        node = ast.parse(expr, mode="eval")
    except SyntaxError:
        return None
    for n in ast.walk(node):
        if not isinstance(n, (ast.Expression, ast.Constant, ast.BinOp, ast.UnaryOp,
                              ast.Add, ast.Sub, ast.Mult, ast.Div, ast.USub, ast.UAdd,
                              ast.Load)):
            return None
    try:
        return eval(compile(node, "<x>", "eval"), {"__builtins__": {}}, {})
    except Exception:
        return None


def handle(message):
    text = " ".join(str(message or "").split())
    steps = ["clean"]
    if not text:
        return Reply(False, "空消息", "empty", steps)
    low = text.lower()
    route = "echo"
    if low.startswith(("你好", "hi", "hello")):
        route = "greet"
    elif _calc(text) is not None and any(o in low for o in "+-*/"):
        route = "calc"
    elif low.endswith(("?", "？")) or "吗" in low:
        route = "ask"
    steps.append("route:" + route)
    if route == "greet":
        out = "你好呀，我是最小版大肥鱼。"
    elif route == "calc":
        out = "算出来是 %s" % _calc(text)
    elif route == "ask":
        out = "这是个问题：" + text
    else:
        out = text
    steps.append("generate")
    return Reply(True, out, route, steps)


if __name__ == "__main__":
    for m in ("你好", "1+2*3", "今天吃啥吗", "随便说说", ""):
        r = handle(m)
        print(r.route, "|", r.text, "|", r.steps)
