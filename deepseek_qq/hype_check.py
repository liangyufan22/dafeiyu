"""演示视频真落地 / 概念噱头 快速判断（纯启发式）。"""
import re

LANDING = [
    (r"开源|github|代码已?公开", 2, "有可查开源"),
    (r"已上架|已上线|已发售|已发布|正式版|公测|内测|开放下载", 2, "有实际发布"),
    (r"售价|定价|买断|订阅|付费", 1.5, "有商业模式"),
    (r"版号|过审|备案|上线时间", 1.5, "有合规时间表"),
    (r"论文|arxiv|benchmark|数据集|跑分", 1.5, "有技术产出"),
    (r"现场演示|实机|无剪辑|一镜到底", 2, "现场实机"),
    (r"玩家实测|用户评测|实机评测|第三方测试", 1.5, "第三方验证"),
    (r"延迟|帧率|fps|联机", 1, "有可测指标"),
]
HYPE = [
    (r"概念视频|概念演示|概念片|CG|先导片|渲染动画", 2, "概念非实机"),
    (r"AI生成|合成画面", 1.5, "画面AI生成"),
    (r"愿景|蓝图|未来已来|颠覆|划时代|重新定义|世界首个|全球首个", 2, "营销愿景词"),
    (r"或将于|有望|计划推出|不远的将来|敬请期待", 2, "无确定时间表"),
    (r"理论上|相当于|堪比|媲美", 1, "靠类比非事实"),
]
VAGUE = ["赋能", "生态", "闭环", "抓手", "护城河", "元宇宙"]


def judge(text):
    text = text or ""
    score, ev = 0.0, []
    for pat, w, why in LANDING:
        n = len(re.findall(pat, text, flags=re.I))
        if n:
            score += w * min(n, 3)
            ev.append(("landing", why, n))
    for pat, w, why in HYPE:
        n = len(re.findall(pat, text, flags=re.I))
        if n:
            score -= w * min(n, 3)
            ev.append(("hype", why, n))
    for w in VAGUE:
        if w in text:
            score -= 0.5
    if score >= 3:
        verdict = "真落地"
    elif score >= 0:
        verdict = "存疑待观察"
    else:
        verdict = "概念噱头"
    return {"score": round(score, 2), "verdict": verdict, "evidence": ev}


def practice(items, path="data/hype_cases.json"):
    import json
    from pathlib import Path
    p = Path(path)
    p.parent.mkdir(parents=True, exist_ok=True)
    cases = json.loads(p.read_text("utf-8")) if p.exists() else []
    hit = 0
    for text, truth in items:
        r = judge(text)
        ok = r["verdict"] == truth
        hit += ok
        cases.append({"text": text, "truth": truth, "got": r["verdict"], "ok": ok})
    p.write_text(json.dumps(cases, ensure_ascii=False, indent=1), "utf-8")
    return {"total": len(items), "hit": hit, "acc": round(hit / len(items), 3) if items else 0}


if __name__ == "__main__":
    import sys
    t = " ".join(sys.argv[1:])
    print(judge(t) if t else practice([]))
