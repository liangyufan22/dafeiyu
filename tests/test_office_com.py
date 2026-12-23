# -*- coding: utf-8 -*-
"""Office COM 真机修复的离线回归（不打开真实 Office）。

覆盖三个已实际踩过的坑：
1. worker 线程调用前必须 CoInitialize；
2. Excel 默认工作表必须用整数 1，不能变成字符串 "1"；
3. Word replace 必须用 Execute 的位置参数，并在保存后复查正文。

    python tests/test_office_com.py
"""

from __future__ import annotations

import sys
import tempfile
import types
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

if hasattr(sys.stdout, "reconfigure"):
    sys.stdout.reconfigure(encoding="utf-8", errors="replace")

PASS = 0
FAIL = 0


def check(name: str, ok: bool, detail: str = "") -> None:
    global PASS, FAIL
    if ok:
        PASS += 1
        print(f"  PASS  {name}")
    else:
        FAIL += 1
        print(f"  FAIL  {name} {detail}")


class FakeRange:
    def __init__(self, value=None):
        self._value = value

    @property
    def Value(self):
        return self._value

    @Value.setter
    def Value(self, value):
        self._value = value


class FakeSheet:
    def __init__(self, value=None):
        self._value = value
        self.cells = {}

    def Range(self, cell):
        if cell not in self.cells:
            self.cells[cell] = FakeRange(self._value)
        return self.cells[cell]


class FakeWorkbook:
    def __init__(self, path):
        self.path = path
        self.sheet_keys = []
        self.saved = 0
        self.closed = 0

    def Worksheets(self, key):
        self.sheet_keys.append(key)
        return FakeSheet("原值")

    def Save(self):
        self.saved += 1

    def Close(self, SaveChanges=False):
        self.closed += 1


class FakeFind:
    def __init__(self, doc):
        self.doc = doc
        self.calls = []

    def Execute(self, *args):
        self.calls.append(args)
        old, new = args[0], args[9]
        self.doc.text = self.doc.text.replace(old, new)
        return True


class FakeWordDoc:
    def __init__(self, path):
        self.path = path
        self.text = "原始内容"
        self.saved = 0
        self.closed = 0

    @property
    def Content(self):
        doc = self

        class Content:
            Text = doc.text

            class FindProxy:
                def __init__(self):
                    self.finder = FakeFind(doc)

                def Execute(self, *args):
                    return self.finder.Execute(*args)

            Find = FindProxy()

        return Content

    def Save(self):
        self.saved += 1

    def Close(self, SaveChanges=False):
        self.closed += 1


class FakeApp:
    def __init__(self, kind):
        self.kind = kind
        self.Visible = False
        self.quit = 0
        if kind == "excel":
            self.Workbooks = self

            def open_book(path):
                self.book = FakeWorkbook(path)
                return self.book

            self.Open = open_book
        else:
            self.Documents = self

            def open_doc(path):
                self.doc = FakeWordDoc(path)
                return self.doc

            self.Open = open_doc

    def Quit(self):
        self.quit += 1


def install_fakes():
    co = types.ModuleType("pythoncom")
    co.calls = []

    def init():
        co.calls.append("init")

    def uninit():
        co.calls.append("uninit")

    co.CoInitialize = init
    co.CoUninitialize = uninit
    sys.modules["pythoncom"] = co

    client = types.ModuleType("win32com.client")
    client.apps = []

    def dispatch(name):
        app = FakeApp("excel" if name == "Excel.Application" else "word")
        client.apps.append(app)
        return app

    client.DispatchEx = dispatch
    win32com = types.ModuleType("win32com")
    win32com.client = client
    sys.modules["win32com"] = win32com
    sys.modules["win32com.client"] = client
    return co, client


def main() -> None:
    co, client = install_fakes()
    from deepseek_qq.office_com import OfficeCom

    with tempfile.TemporaryDirectory(prefix="office-com-") as tmp:
        xlsx = Path(tmp) / "a.xlsx"
        xlsx.write_bytes(b"placeholder")
        word = Path(tmp) / "a.docx"
        word.write_bytes(b"placeholder")

        office = OfficeCom(None, None, tmp)

        result = office.call("office.excel", {"path": str(xlsx), "action": "read"})
        check("Excel read 成功", result.get("ok") and result.get("value") == "原值", str(result))
        book = client.apps[-1].book
        check("Excel 默认 sheet 用整数 1", book.sheet_keys == [1], str(book.sheet_keys))
        check("Excel 每次调用新建 COM 实例", len(client.apps) == 1, str(len(client.apps)))

        result = office.call("office.excel", {"path": str(xlsx), "action": "write",
                                              "cell": "A1", "value": "新值"})
        check("Excel write 成功并落盘", result.get("ok") and client.apps[-1].book.saved == 1, str(result))

        result = office.call("office.word", {"path": str(word), "action": "replace",
                                             "old": "原始内容", "new": "替换后"})
        check("Word replace 成功", result.get("ok"), str(result))
        doc = client.apps[-1].doc
        check("Word Execute 用位置参数", doc.saved == 1, str(doc.saved))
        check("Word 正文真的替换", doc.text == "替换后", doc.text)
        check("每次 call CoInitialize/CoUninitialize 配对",
              co.calls.count("init") == co.calls.count("uninit") == 3, str(co.calls))

    print(f"\nPASS {PASS} / FAIL {FAIL}")
    if FAIL:
        raise SystemExit(1)


if __name__ == "__main__":
    main()
