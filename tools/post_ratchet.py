"""给 POST 老链加"只减不增"的棘轮：把 server.py 里 if/elif 链上的路径冻结成基线，新增必须走路由表。

GET 已经 100% 进表（`web_routes.ROUTES` 86 条）；POST 那 41 条每条都有自己的 body 解析与副作用，
一次性搬完没法逐步验证。这里先把现状量清楚并钉住：
- `web_routes.post_inline_paths()` 扫 `do_POST` 里的 `path == "/api/..."`；
- `tests/test_post_routes.py` 拿它跟 `BASELINE` 比：**多了就红**（逼新接口进表），少了也红（要求一起改基线，防止悄悄删接口）。
"""

from __future__ import annotations

import json
import re
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from deepseek_qq import web_routes  # noqa: E402

# 2026-11-15 第 14 批：56 条全部搬进 deepseek_qq/panels/posts.py::POST_HANDLERS，老链清零。
# 新接口只进 POST_HANDLERS；这个集合保持为空，谁加回来谁红。
BASELINE: set[str] = set()


def main() -> int:
    now = set(web_routes.post_inline_paths())
    added = sorted(now - BASELINE)
    gone = sorted(BASELINE - now)
    print(json.dumps({
        "inline": len(now),
        "table_get": len(web_routes.ROUTES),
        "added": added,
        "gone": gone,
        "ok": not added and not gone,
    }, ensure_ascii=False, indent=2))
    if added:
        print("新增的 POST 请加进 web_routes.ROUTES（GET_PATHS 那套 + POST 分派），别再加 if/elif。")
    return 0 if not added and not gone else 1


if __name__ == "__main__":
    raise SystemExit(main())
