# -*- coding: utf-8 -*-
"""P13 Office COM 适配（2026-11-19）。

不引第三方 Python 包，走 Windows 自带 COM（pywin32 若已安装）。
支持最小闭环：
- Excel：打开工作簿、写单元格、读单元格、保存、关闭；
- Word：打开文档、查找替换、保存、关闭。
所有路径先过 PcPolicy.check_path；所有动作写 PcJournal；不做宏、不执行文档里的代码。
"""

from __future__ import annotations

import logging
from pathlib import Path
from typing import Any

log = logging.getLogger(__name__)


class OfficeError(RuntimeError):
    pass


class OfficeCom:
    def __init__(self, policy: Any, journal: Any, data_dir: str | Path):
        self.policy = policy
        self.journal = journal
        self.data_dir = Path(data_dir)

    def available(self) -> bool:
        try:
            import win32com.client  # noqa: F401
            return True
        except Exception:  # noqa: BLE001
            return False

    def _gate(self, cap: str, path: Path) -> tuple[bool, str]:
        if self.policy is not None:
            try:
                if not self.policy.enabled():
                    return False, "电脑能力总开关关着"
                ok, why = self.policy.check_path(path)
                if not ok:
                    return False, why
                ok, why = self.policy.can(cap)
                if not ok:
                    return False, why
            except Exception as exc:  # noqa: BLE001
                return False, f"权限检查失败：{exc}"
        return True, "允许"

    def _record(self, cap: str, result: str, summary: str, args: dict[str, Any]) -> None:
        try:
            self.journal.record(cap=cap, level="L2", result=result, summary=summary,
                                args=args, caller="agent", evidence="office_com")
        except Exception:  # noqa: BLE001
            log.debug("Office 审计写入失败", exc_info=True)

    def _dispatch(self, app: str):
        """每次新建 COM 实例。

        工具调用可能落在不同的 worker 线程里；把 COM 对象缓存到 self 上，
        再换线程用就会撞 apartment 错误，所以不缓存。
        """
        import win32com.client
        if app == "excel":
            obj = win32com.client.DispatchEx("Excel.Application")
            obj.Visible = False
            obj.DisplayAlerts = False
        elif app == "word":
            obj = win32com.client.DispatchEx("Word.Application")
            obj.Visible = False
        else:
            raise OfficeError("只支持 excel/word")
        return obj

    def call(self, cap: str, args: dict[str, Any] | None = None) -> dict[str, Any]:
        args = dict(args or {})
        app = "excel" if cap == "office.excel" else "word"
        if not self.available():
            return {"ok": False, "error": "没装 pywin32，Office COM 没接上"}
        path_text = str(args.get("path") or "").strip()
        if not path_text:
            return {"ok": False, "error": "要打开哪个 Office 文件"}
        path = Path(path_text).expanduser()
        ok, why = self._gate(cap, path)
        if not ok:
            self._record(cap, "denied", why, {"path": str(path)})
            return {"ok": False, "error": why}
        if not path.is_file():
            return {"ok": False, "error": "文件不存在"}
        # QQ 的工具循环是在别的线程里跑的；COM 必须在该线程初始化。
        co_ready = False
        try:
            import pythoncom
            pythoncom.CoInitialize()
            co_ready = True
            if app == "excel":
                result = self._excel(args, path)
            else:
                result = self._word(args, path)
        except Exception as exc:  # noqa: BLE001
            self._record(cap, "error", f"{type(exc).__name__}: {exc}", {"path": str(path)})
            return {"ok": False, "error": f"Office 操作失败：{exc}"}
        finally:
            if co_ready:
                try:
                    import pythoncom
                    pythoncom.CoUninitialize()
                except Exception as exc:  # noqa: BLE001
                    log.debug("Office COM 反初始化失败：%s", exc)
        self._record(cap, "ok" if result.get("ok") else "error",
                     str(result.get("message") or ""), {"path": str(path)})
        return result

    def _excel(self, args: dict[str, Any], path: Path) -> dict[str, Any]:
        app = None
        workbook = None
        try:
            app = self._dispatch("excel")
            workbook = app.Workbooks.Open(str(path))
            sheet_arg = str(args.get("sheet") or "").strip()
            if not sheet_arg:
                sheet = workbook.Worksheets(1)
            elif sheet_arg.isdigit():
                sheet = workbook.Worksheets(int(sheet_arg))
            else:
                sheet = workbook.Worksheets(sheet_arg)
            cell = str(args.get("cell") or "A1").upper()
            action = str(args.get("action") or "read").lower()
            if action in ("write", "set", "写"):
                value = args.get("value")
                sheet.Range(cell).Value = value
                # 每次调用都会新建 COM 实例并关闭，写入后立即落盘，避免读完就丢。
                workbook.Save()
                return {"ok": True, "message": f"写入并保存 {cell}", "value": value}
            elif action in ("read", "get", "读"):
                value = sheet.Range(cell).Value
                return {"ok": True, "message": f"读取 {cell}", "value": value}
            elif action in ("save", "保存"):
                workbook.Save()
                return {"ok": True, "message": "已保存"}
            elif action in ("close", "关闭"):
                workbook.Close(SaveChanges=False)
                workbook = None
                return {"ok": True, "message": "已关闭"}
            else:
                return {"ok": False, "error": "Excel 只支持 read/write/save/close"}
        finally:
            if workbook is not None:
                try:
                    workbook.Close(SaveChanges=False)
                except Exception as exc:  # noqa: BLE001
                    log.debug("Excel 关闭工作簿失败：%s", exc)
            if app is not None:
                try:
                    app.Quit()
                except Exception as exc:  # noqa: BLE001
                    log.debug("Excel 退出失败：%s", exc)

    def _word(self, args: dict[str, Any], path: Path) -> dict[str, Any]:
        app = None
        doc = None
        try:
            app = self._dispatch("word")
            doc = app.Documents.Open(str(path))
            action = str(args.get("action") or "read").lower()
            if action in ("replace", "替换"):
                old = str(args.get("old") or "")
                new = str(args.get("new") or "")
                if not old:
                    return {"ok": False, "error": "要替换什么"}
                find = doc.Content.Find
                # Word 的 late binding 下，先设 Find.Text / Replacement.Text 有时返回 True 却没替换；
                # 直接把参数传给 Execute 才稳定（Replace=2 是全部替换）。
                replaced = bool(find.Execute(old, False, False, False, False, False,
                                             True, 1, False, new, 2))
                text_after = str(doc.Content.Text or "")
                if not replaced and old in text_after:
                    return {"ok": False, "error": "Word 没找到要替换的内容"}
                if old in text_after and old not in new:
                    return {"ok": False, "error": "Word 返回成功但正文里还是旧内容"}
                doc.Save()
                return {"ok": True, "message": f"替换并保存 {old[:40]} → {new[:40]}"}
            elif action in ("read", "get", "读"):
                return {"ok": True, "message": "读取 Word 正文",
                        "text": str(doc.Content.Text or "")[:4000]}
            elif action in ("save", "保存"):
                doc.Save()
                return {"ok": True, "message": "已保存"}
            elif action in ("close", "关闭"):
                doc.Close(SaveChanges=False)
                doc = None
                return {"ok": True, "message": "已关闭"}
            else:
                return {"ok": False, "error": "Word 只支持 read/replace/save/close"}
        finally:
            if doc is not None:
                try:
                    doc.Close(SaveChanges=False)
                except Exception as exc:  # noqa: BLE001
                    log.debug("Word 关闭文档失败：%s", exc)
            if app is not None:
                try:
                    app.Quit()
                except Exception as exc:  # noqa: BLE001
                    log.debug("Word 退出失败：%s", exc)
