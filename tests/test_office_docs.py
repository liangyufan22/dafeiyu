# -*- coding: utf-8 -*-
"""文件能力 / 查文档的离线单测：标记解析、范围门禁、命令解析、真实生成。

    python tests/test_office_docs.py
"""

from __future__ import annotations

import json
import shutil
import sys
import tempfile
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

if hasattr(sys.stdout, "reconfigure"):
    sys.stdout.reconfigure(encoding="utf-8", errors="replace")

from deepseek_qq import office  # noqa: E402
from deepseek_qq.brain import Brain  # noqa: E402

PASS = 0
FAIL = 0
SPEC = {
    "type": "xlsx",
    "title": "复习计划",
    "sheets": [{"name": "本周", "header": ["科目", "时间"], "rows": [["高数", "周一"], ["英语", "周二"]]}],
}


def check(name: str, ok: bool, detail: str = "") -> None:
    global PASS, FAIL
    if ok:
        PASS += 1
        print(f"  PASS  {name}")
    else:
        FAIL += 1
        print(f"  FAIL  {name} {detail}")


class Fake:
    pass


def main() -> None:
    # 1. 标记解析：能剥出 spec，普通文本不受影响
    raw = "做好了发你\n[[DOC: " + json.dumps(SPEC, ensure_ascii=False) + "]]"
    clean, spec = Brain._extract_doc(raw)
    check("剥掉标记后剩正文", clean.strip() == "做好了发你", clean)
    check("能解析出文件规格", isinstance(spec, dict) and spec.get("type") == "xlsx", str(spec)[:40])
    clean, spec = Brain._extract_doc("今天好累啊，不想动")
    check("没有标记时原样返回", clean == "今天好累啊，不想动" and spec is None)
    clean, spec = Brain._extract_doc("[[DOC: {坏掉的json}]]")
    check("坏 JSON 不崩、标记被清掉", "[[DOC" not in clean and spec is None, clean)

    # 2. 生成文件（真实写盘 + 读回）
    tmp = Path(tempfile.mkdtemp(prefix="office-"))
    try:
        path = office.make(SPEC, tmp)
        check("生成了 xlsx", path.exists() and path.suffix == ".xlsx", str(path))
        from openpyxl import load_workbook
        book = load_workbook(path)
        check("表头与数据正确",
              book.active["A1"].value == "科目" and book.active["A2"].value == "高数",
              str([book.active["A1"].value, book.active["A2"].value]))
        doc = office.make({"type": "docx", "title": "记录",
                           "sections": [{"heading": "结论", "bullets": ["周一交"]}]}, tmp)
        check("生成了 docx", doc.exists() and doc.suffix == ".docx")
        deck = office.make({"type": "pptx", "title": "周报",
                            "slides": [{"title": "进展", "bullets": ["A", "B"]}]}, tmp)
        check("生成了 pptx", deck.exists() and deck.suffix == ".pptx")
        try:
            office.make({"type": "exe", "title": "x"}, tmp)
            check("不支持的类型要报错", False)
        except office.OfficeError:
            check("不支持的类型要报错", True)
    finally:
        shutil.rmtree(tmp, ignore_errors=True)

    # 3. 发文件范围：私聊随便发；群里只在主人说话或主人在群里时
    obj = Fake()
    obj.cfg = type("C", (), {"get": lambda self, dotted, default=None: (
        {"enabled": True, "group_scope": "owner"} if dotted == "bot.office" else default)})()
    obj.owner_qq = 100010001
    obj._owner_group_cache = {}
    obj._office_cfg = lambda: {"enabled": True, "group_scope": "owner"}
    obj._office_enabled = lambda: True
    obj.onebot = type("O", (), {"group_member": staticmethod(lambda gid, qq: {"user_id": qq} if gid == 111 else None)})()
    # 直接用真实实现，只把 NapCat 换成假的
    obj.time = __import__("time")
    allowed = Brain._file_allowed.__get__(obj, Fake)
    obj._owner_in_group = Brain._owner_in_group.__get__(obj, Fake)

    class Event:
        def __init__(self, group_id=None):
            self.group_id = group_id

        @property
        def is_group(self):
            return self.group_id is not None

    check("私聊允许", allowed(Event(), False) is True)
    check("群里主人说话允许", allowed(Event(222), True) is True)
    check("群里主人在的群允许", allowed(Event(111), False) is True)
    check("群里主人不在的群拒绝", allowed(Event(222), False) is False)

    # 4. 命令解析
    title, header, rows = Brain._parse_table_arg("复习计划|科目,时间|高数,周一|英语,周二")
    check("表格命令解析", title == "复习计划" and header == ["科目", "时间"] and len(rows) == 2,
          f"{title} {header} {rows}")

    # 5. 提示词：私聊要带“能发文件”的说明，群里不该带
    obj.store = type("S", (), {"state": {}})()
    obj.persona = {}
    obj._office_cfg = lambda: {"enabled": True, "group_scope": "owner"}
    obj._mcp_cfg = lambda: {"enabled": True}
    obj._file_allowed = Brain._file_allowed.__get__(obj, Fake)
    obj._owner_in_group = Brain._owner_in_group.__get__(obj, Fake)
    obj._allow_docs = True
    hint = Brain._office_hint.__get__(obj, Fake)(Event(222), False)
    check("群里主人不在时不给文件提示", hint == "", hint[:40])
    hint = Brain._office_hint.__get__(obj, Fake)(Event(), False)
    check("私聊给文件提示", "[[DOC:" in hint, hint[:40])
    obj._allow_docs = False
    check("不允许查文档时不给提示", Brain._docs_hint.__get__(obj, Fake)() == "")

    print()
    if FAIL:
        print(f"失败 {FAIL} 项，通过 {PASS} 项")
        sys.exit(1)
    print(f"文件 / 查文档能力测试全部通过 [OK] （{PASS} 项）")


if __name__ == "__main__":
    main()
