"""联网模块的离线解析测试。"""

from __future__ import annotations

import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from deepseek_qq import web  # noqa: E402

if hasattr(sys.stdout, "reconfigure"):
    sys.stdout.reconfigure(encoding="utf-8", errors="replace")

RSS = """<?xml version="1.0" encoding="utf-8"?>
<rss version="2.0"><channel><title>测试</title>
<item><title>深海鱼是什么</title><link>https://example.com/a</link>
<description>深海鱼生活在 &lt;b&gt;一千米&lt;/b&gt; 以下的海域。</description></item>
<item><title>第二条</title><link>https://example.com/b</link>
<description>没有用的描述</description></item>
<item><title>缺少链接</title><description>应该被跳过</description></item>
</channel></rss>"""


def main() -> int:
    failures: list[str] = []

    def check(name: str, ok: bool, detail: str = "") -> None:
        print(("  PASS  " if ok else "  FAIL  ") + name + (f"  [{detail}]" if detail and not ok else ""))
        if not ok:
            failures.append(name)

    results = web.parse_rss(RSS)
    check("解析 RSS 条目", len(results) == 2, str(results))
    check("标题正确", results[0]["title"] == "深海鱼是什么")
    check("链接正确", results[0]["url"] == "https://example.com/a")
    check("描述去掉 HTML", "<b>" not in results[0]["description"] and "一千米" in results[0]["description"])

    html = "<html><head><title>标题</title><style>body{}</style></head><body><h1>你好</h1><script>alert(1)</script><p>正文内容</p></body></html>"
    text = web.html_to_text(html)
    check("正文提取", "正文内容" in text and "你好" in text)
    check("脚本被剔除", "alert" not in text and "body{}" not in text)

    bing_html = """
    <ol id="b_results">
      <li class="b_algo"><h2><a href="https://example.com/fish">深海鱼是什么</a></h2>
        <p>深海鱼生活在一千米以下，长得比较随便。</p></li>
      <li class="b_algo"><h2><a href="https://v.qq.com/x">电影深海</a></h2>
        <p>一部动画电影。</p></li>
    </ol>"""
    parsed = web.parse_html_results(bing_html)
    check("解析 Bing 网页结果", len(parsed) == 2 and parsed[0]["url"] == "https://example.com/fish")
    check("网页结果摘要", "一千米" in parsed[0]["description"])
    check("识别低价值域名", web.is_low_value_url("https://v.qq.com/x") and not web.is_low_value_url("https://example.com/fish"))
    check("长问句保留主词和问题", web.simplify_query("深海鱼为什么长得那么随便").startswith("深海鱼") and "为什么" in web.simplify_query("深海鱼为什么长得那么随便"))
    check("保留天气查询", "天气" in web.simplify_query("今天 上海 天气"))
    check("英文查询不拆", web.simplify_query("Python list comprehension") == "Python list comprehension")

    for bad in ("file:///etc/passwd", "http://127.0.0.1:8765", "http://localhost/"):
        try:
            web._assert_public_url(bad)
            check(f"拦截内网/非法地址 {bad}", False)
        except web.WebError:
            check(f"拦截内网/非法地址 {bad}", True)

    if failures:
        print("\n失败项：" + "、".join(failures))
        return 1
    print("\n联网解析测试全部通过 [OK]")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
