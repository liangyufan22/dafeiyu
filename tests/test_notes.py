"""笔记页测试：顺带把《昇腾CANN Add算子环境清单》真正写进 data/notes。"""

import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from deepseek_qq.notes import NotesStore, safe_name

ROWS = [
    "CANN 8.0.RC1 —— 社区版 Ascend-cann-toolkit 8.0.RC1（配 Ascend-cann-kernels 8.0.RC1）；核对：cat /usr/local/Ascend/ascend-toolkit/latest/aarch64-linux/ascend_toolkit_install.info",
    "Python 3.9.11 —— 系统 python3.9，pyACL / torch_npu 配套版本；核对：python3 --version",
    "gcc 11.3.0 —— Ubuntu 22.04 自带，落在 CANN 8.0 支持的 7.3.0~11.3.0 区间内；核对：gcc --version",
    "驱动固件 Ascend HDK 24.1.RC2 —— 驱动 24.1.rc2 + 固件 7.5.0.1.129（CANN 8.0.RC1 要求 HDK ≥ 23.0.RC3）；核对：npu-smi info 看 Version / Firmware 两栏",
]


ok = 0

def check(cond, msg):
    global ok
    if not cond:
        print("FAIL:", msg)
        sys.exit(1)
    ok += 1


# 1) 文件名清洗
check(safe_name("昇腾CANN Add算子环境清单") == "昇腾CANN Add算子环境清单", "safe_name 中文标题")
check("/" not in safe_name("a/b:c"), "safe_name 去非法字符")

# 2) 临时目录里读写
import tempfile
with tempfile.TemporaryDirectory() as td:
    s = NotesStore(td)
    s.write_page("t", ["A", "B"])
    fp = s.path_of("t")
    check(fp.exists(), "write_page 落盘")
    txt = fp.read_text(encoding="utf-8")
    check("# t" in txt and "- A" in txt and "- B" in txt, "内容格式")
    check(len(list(s.list_pages())) >= 1, "list_pages 有页")
    s.write_page("t", ["C"])
    txt = fp.read_text(encoding="utf-8")
    check("- C" in txt and "- A" not in txt, "同标题覆盖不重复")

# 3) 真的写正式那一页
store = NotesStore()
path = store.write_page(
    "昇腾CANN Add算子环境清单",
    ROWS,
    intro="在昇腾上写 Add 算子的环境基线（Ubuntu 22.04 / aarch64），逐条核对。",
)
check(path.exists(), "正式页面存在")
body = store.read_page("昇腾CANN Add算子环境清单")
for kw in ["CANN 8.0.RC1", "Python 3.9.11", "gcc 11.3.0", "驱动固件 Ascend HDK 24.1.RC2", "Ubuntu 22.04"]:
    check(kw in body, "页面含 " + kw)
check("待核" not in body, "没有待核占位")
for must in ["8.0.RC1", "3.9.11", "11.3.0", "24.1.RC2", "7.5.0.1.129"]:
    check(must in body, "版本号 " + must)

print("OK", ok, "checks ->", path)
