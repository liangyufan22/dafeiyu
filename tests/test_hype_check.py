"""hype_check 能力测试：演示视频真落地 vs 概念噱头。"""
import sys
import json
import tempfile
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from deepseek_qq import hype_check


def test_landing():
    text = "项目已开源，代码已公开，Steam 已上架售价 98 元，现场实机演示无剪辑，第三方测试帧率稳定。"
    r = hype_check.judge(text)
    assert r["verdict"] == "真落地", r
    assert r["score"] >= 3, r
    assert any(e[0] == "landing" for e in r["evidence"]), r


def test_hype():
    text = "这是概念视频，CG 先导片，愿景蓝图，未来已来，颠覆性的划时代产品，或将有望计划推出，敬请期待。"
    r = hype_check.judge(text)
    assert r["verdict"] == "概念噱头", r
    assert r["score"] < 0, r
    assert any(e[0] == "hype" for e in r["evidence"]), r


def test_ambiguous():
    text = "我们做了一个联机 demo，延迟表现不错。"
    r = hype_check.judge(text)
    assert r["verdict"] == "存疑待观察", r


def test_empty():
    r = hype_check.judge("")
    assert r["verdict"] == "存疑待观察", r
    assert r["score"] == 0, r


def test_practice():
    tmp = Path(tempfile.mkdtemp()) / "hype_cases.json"
    # practice() 要的是 (文本, 真值标签) 元组，不是 {"title","text"} 字典
    items = [
        ("已开源 已上架 现场实机演示", "真落地"),
        ("概念视频 CG 愿景 敬请期待", "概念噱头"),
    ]
    out = hype_check.practice(items, path=str(tmp))
    assert tmp.exists(), "practice 没落盘"
    data = json.loads(tmp.read_text("utf-8"))
    assert len(data) >= 2, data
    assert "got" in data[0], data[0]


if __name__ == "__main__":
    fails = 0
    for name, fn in sorted(globals().items()):
        if name.startswith("test_") and callable(fn):
            try:
                fn()
                print("OK", name)
            except Exception as e:
                fails += 1
                print("FAIL", name, e)
    print("PASS" if fails == 0 else "FAILED %d" % fails)
    sys.exit(0 if fails == 0 else 1)
