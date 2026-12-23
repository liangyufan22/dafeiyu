# -*- coding: utf-8 -*-
"""文档生成：把聊天里的一句话变成可以发过去的文件。

对应 DSH 的 office 技能（docx / xlsx / pptx / csv），但这里没有 sandbox、没有
LibreOffice 可执行文件，所以只保留纯 Python 能做的部分：
    xlsx（openpyxl）、docx（python-docx）、pptx（python-pptx）、csv、md、txt
PDF 只读（pypdf），不生成。

约定的 spec（模型输出 JSON）：

    {"type":"xlsx","title":"复习计划",
     "sheets":[{"name":"本周","header":["科目","时间"],"rows":[["高数","周一"]]}]}

    {"type":"docx","title":"会议记录",
     "sections":[{"heading":"结论","paragraphs":["..."],"bullets":["..."]}]}

    {"type":"pptx","title":"周报",
     "slides":[{"title":"进展","bullets":["A","B"]}]}
"""

from __future__ import annotations

import csv
import io
from itertools import islice
import logging
import re
from datetime import datetime
from pathlib import Path
from typing import Any
from . import safe_errors as _se  # 会说话（2026-11-15 第 15 批）

log = logging.getLogger(__name__)

SUPPORTED = ("xlsx", "docx", "pptx", "csv", "md", "txt")
MAX_ROWS = 5000
MAX_CELL = 2000


class OfficeError(RuntimeError):
    pass


def _safe_name(title: str, kind: str) -> str:
    base = re.sub(r"[\\/:*?\"<>|\r\n\t]+", "", str(title or "")).strip()[:40] or "大肥鱼的文件"
    stamp = datetime.now().strftime("%m%d-%H%M")
    return f"{base}-{stamp}.{kind}"


def _norm_rows(rows: Any) -> list[list[str]]:
    out: list[list[str]] = []
    for row in rows or []:
        if isinstance(row, dict):
            out.append([str(v)[:MAX_CELL] for v in row.values()])
        elif isinstance(row, (list, tuple)):
            out.append([str(v)[:MAX_CELL] for v in row])
        else:
            out.append([str(row)[:MAX_CELL]])
        if len(out) >= MAX_ROWS:
            break
    return out


def _make_xlsx(spec: dict[str, Any], path: Path) -> None:
    from openpyxl import Workbook
    from openpyxl.styles import Font

    book = Workbook()
    sheets = spec.get("sheets") or [{}]
    if not isinstance(sheets, list):
        sheets = [{"header": spec.get("header"), "rows": spec.get("rows")}]
    first = True
    for index, sheet in enumerate(sheets[:10]):
        if not isinstance(sheet, dict):
            continue
        ws = book.active if first else book.create_sheet()
        first = False
        name = re.sub(r"[\\/*?:\[\]]+", "", str(sheet.get("name") or f"Sheet{index + 1}"))[:28]
        ws.title = name or f"Sheet{index + 1}"
        row_cursor = 1
        header = sheet.get("header") or []
        if header:
            for col, value in enumerate(header, start=1):
                cell = ws.cell(row=1, column=col, value=str(value)[:MAX_CELL])
                cell.font = Font(bold=True)
            row_cursor = 2
        for row in _norm_rows(sheet.get("rows")):
            for col, value in enumerate(row, start=1):
                ws.cell(row=row_cursor, column=col, value=value)
            row_cursor += 1
        # 按内容粗调列宽，别让它发出去是 ####
        for col_cells in ws.columns:
            width = max((len(str(c.value or "")) for c in col_cells), default=8)
            ws.column_dimensions[col_cells[0].column_letter].width = min(40, max(8, width + 2))
    book.save(path)


def _make_docx(spec: dict[str, Any], path: Path) -> None:
    from docx import Document

    doc = Document()
    title = str(spec.get("title") or "").strip()
    if title:
        doc.add_heading(title[:80], level=0)
    intro = str(spec.get("intro") or "").strip()
    if intro:
        doc.add_paragraph(intro[:2000])
    for section in (spec.get("sections") or [])[:30]:
        if not isinstance(section, dict):
            continue
        heading = str(section.get("heading") or "").strip()
        if heading:
            doc.add_heading(heading[:80], level=1)
        for para in (section.get("paragraphs") or [])[:20]:
            text = str(para).strip()
            if text:
                doc.add_paragraph(text[:3000])
        for bullet in (section.get("bullets") or [])[:30]:
            text = str(bullet).strip()
            if text:
                doc.add_paragraph(text[:1000], style="List Bullet")
    doc.save(path)


def _make_pptx(spec: dict[str, Any], path: Path) -> None:
    from pptx import Presentation

    deck = Presentation()
    slides = spec.get("slides") or []
    if not isinstance(slides, list) or not slides:
        slides = [{"title": spec.get("title") or "新的一页", "bullets": []}]
    # 第一页封面
    cover = deck.slides.add_slide(deck.slide_layouts[0])
    cover.shapes.title.text = str(spec.get("title") or slides[0].get("title") or "大肥鱼")[:60]
    if len(cover.placeholders) > 1:
        cover.placeholders[1].text = str(spec.get("subtitle") or "")[:100]
    for item in slides[:20]:
        if not isinstance(item, dict):
            continue
        slide = deck.slides.add_slide(deck.slide_layouts[1])
        slide.shapes.title.text = str(item.get("title") or "")[:60]
        body = slide.placeholders[1].text_frame
        bullets = [str(b)[:200] for b in (item.get("bullets") or []) if str(b).strip()][:8]
        body.text = bullets[0] if bullets else ""
        for bullet in bullets[1:]:
            para = body.add_paragraph()
            para.text = bullet
            para.level = 0
    deck.save(path)


def _make_csv(spec: dict[str, Any], path: Path) -> None:
    buffer = io.StringIO()
    writer = csv.writer(buffer)
    header = spec.get("header") or []
    if header:
        writer.writerow([str(v) for v in header])
    for row in _norm_rows(spec.get("rows")):
        writer.writerow(row)
    path.write_text(buffer.getvalue(), encoding="utf-8-sig")


def _make_text(spec: dict[str, Any], path: Path) -> None:
    lines: list[str] = []
    title = str(spec.get("title") or "").strip()
    if title:
        lines.append(f"# {title}" if path.suffix == ".md" else title)
        lines.append("")
    intro = str(spec.get("intro") or "").strip()
    if intro:
        lines.extend([intro, ""])
    for section in spec.get("sections") or []:
        if not isinstance(section, dict):
            continue
        heading = str(section.get("heading") or "").strip()
        if heading:
            lines.extend([f"## {heading}" if path.suffix == ".md" else f"【{heading}】", ""])
        for para in section.get("paragraphs") or []:
            if str(para).strip():
                lines.extend([str(para).strip(), ""])
        for bullet in section.get("bullets") or []:
            if str(bullet).strip():
                lines.append(f"- {str(bullet).strip()}")
        if section.get("bullets"):
            lines.append("")
    if not lines and spec.get("content"):
        lines.append(str(spec["content"]))
    path.write_text("\n".join(lines).strip() + "\n", encoding="utf-8")


_BUILDERS = {
    "xlsx": _make_xlsx,
    "docx": _make_docx,
    "pptx": _make_pptx,
    "csv": _make_csv,
    "md": _make_text,
    "txt": _make_text,
}


def make(spec: dict[str, Any], out_dir: Path) -> Path:
    """按 spec 生成文件，返回路径。"""
    if not isinstance(spec, dict):
        raise OfficeError("spec 不是对象")
    kind = str(spec.get("type") or "").strip().lower().lstrip(".")
    if kind not in _BUILDERS:
        raise OfficeError(f"不支持的格式：{kind}（支持 {', '.join(SUPPORTED)}）")
    out_dir = Path(out_dir)
    out_dir.mkdir(parents=True, exist_ok=True)
    path = out_dir / _safe_name(str(spec.get("title") or ""), kind)
    try:
        _BUILDERS[kind](spec, path)
    except ImportError as exc:  # 缺依赖时给出人话
        raise OfficeError(f"缺少生成 {kind} 的库：{exc}") from exc
    except Exception as exc:  # noqa: BLE001
        raise OfficeError(f"生成 {kind} 失败：{exc}") from exc
    if not path.exists() or path.stat().st_size == 0:
        raise OfficeError("生成出来的文件是空的")
    log.info("生成文件 %s（%.1f KB）", path.name, path.stat().st_size / 1024)
    return path


def describe(path: Path) -> str:
    size = path.stat().st_size / 1024
    return f"{path.name}（{size:.0f} KB）"


# ---------------------------------------------------------------- 读文件
# 群友发来的 docx / xlsx / pdf / txt，她得能"看"见里面的字。
# 写文件是 make()，读文件是 read()，别混。

READ_SUPPORTED = ("docx", "xlsx", "pptx", "pdf", "csv", "md", "txt", "json", "log", "py")
READ_MAX_BYTES = 8 * 1024 * 1024   # 超过 8MB 不予理会（怕撑坏肚子，也怕把上下文塞爆）
READ_MAX_CHARS = 6000              # 念出来的上限，超了截断并告诉她还有多少没念


def _read_plain(path: Path, limit: int) -> str:
    raw = path.read_bytes()
    for enc in ("utf-8", "utf-8-sig", "gb18030", "latin-1"):
        try:
            text = raw.decode(enc)
            break
        except UnicodeDecodeError:
            continue
    else:  # pragma: no cover - latin-1 不会失败
        text = raw.decode("utf-8", "replace")
    return text[: limit * 2]


def _read_docx(path: Path, limit: int) -> str:
    from docx import Document  # 延迟导入，缺库时能被 read() 转成人话

    doc = Document(str(path))
    lines: list[str] = []
    for para in doc.paragraphs:
        line = str(para.text or "").strip()
        if line:
            lines.append(line)
        if sum(len(x) for x in lines) > limit * 2:
            break
    for index, table in enumerate(doc.tables[:6], 1):
        rows: list[str] = []
        for row in table.rows[:40]:
            cells = [str(c.text or "").strip().replace("\n", " ") for c in row.cells]
            if any(cells):
                rows.append(" | ".join(cells))
        if rows:
            lines.append(f"（表 {index}）")
            lines.extend(rows)
    return "\n".join(lines)


def _read_xlsx(path: Path, limit: int) -> str:
    from openpyxl import load_workbook

    wb = load_workbook(filename=str(path), read_only=True, data_only=True)
    lines: list[str] = []
    try:
        for sheet in wb.worksheets[:5]:
            lines.append(f"（工作表：{sheet.title}）")
            for index, row in enumerate(sheet.iter_rows(values_only=True)):
                if index >= 60:
                    lines.append("……（这张表太长，只念了前 60 行）")
                    break
                cells = ["" if v is None else str(v) for v in row]
                while cells and not cells[-1].strip():
                    cells.pop()
                if any(c.strip() for c in cells):
                    lines.append(" | ".join(cells))
                if sum(len(x) for x in lines) > limit * 2:
                    return "\n".join(lines)
    finally:
        try:
            wb.close()
        except Exception as exc:  # noqa: BLE001
            _se.handle("office.py::_read_xlsx::1", exc, level="silent")
    return "\n".join(lines)


def _read_pptx(path: Path, limit: int) -> str:
    from pptx import Presentation

    prs = Presentation(str(path))
    lines: list[str] = []
    for index, slide in enumerate(islice(prs.slides, 20), 1):
        lines.append(f"（第 {index} 页）")
        for shape in slide.shapes:
            text = str(getattr(shape, "text", "") or "").strip()
            if text:
                lines.append(text)
        if sum(len(x) for x in lines) > limit * 2:
            break
    return "\n".join(lines)


def _read_pdf(path: Path, limit: int) -> str:
    from pypdf import PdfReader

    reader = PdfReader(str(path))
    lines: list[str] = []
    for index, page in enumerate(reader.pages[:30]):
        try:
            text = str(page.extract_text() or "").strip()
        except Exception:  # noqa: BLE001 - 单页坏了别连累整本
            text = ""
        if text:
            lines.append(text)
        if sum(len(x) for x in lines) > limit * 2:
            lines.append("……（后面还有，先念这些）")
            break
    return "\n".join(lines)


_READERS = {
    "docx": _read_docx,
    "xlsx": _read_xlsx,
    "pptx": _read_pptx,
    "pdf": _read_pdf,
}


def read_kind(name: str) -> str:
    """按扩展名认类型；认不出回空串。"""
    suffix = Path(str(name or "")).suffix.lower().lstrip(".")
    if not suffix:
        return ""
    if suffix in ("markdown",):
        suffix = "md"
    return suffix if suffix in READ_SUPPORTED else ""


def read(path: str | Path, *, max_chars: int = READ_MAX_CHARS) -> dict[str, Any]:
    """读一个文件里的话。返回 {ok, kind, name, text, chars, truncated} 或 {ok: False, error}。"""
    path = Path(path)
    if not path.is_file():
        return {"ok": False, "error": "文件没找到"}
    kind = read_kind(path.name)
    if not kind:
        return {
            "ok": False,
            "error": f"这种格式我读不了：{path.suffix or '没有扩展名'}（我会读 docx / xlsx / pptx / pdf / txt / csv / md）",
        }
    size = path.stat().st_size
    if size <= 0:
        return {"ok": False, "error": "这个文件是空的"}
    if size > READ_MAX_BYTES:
        return {"ok": False, "error": f"文件太大了（{size / 1048576:.1f} MB），我怕撑坏肚子"}
    limit = max(200, int(max_chars or READ_MAX_CHARS))
    try:
        reader = _READERS.get(kind)
        text = reader(path, limit) if reader else _read_plain(path, limit)
    except ImportError as exc:
        return {"ok": False, "error": f"缺个能读 {kind} 的库：{exc}"}
    except Exception as exc:  # noqa: BLE001
        return {"ok": False, "error": f"这个 {kind} 打不开：{type(exc).__name__}: {exc}"}
    text = str(text or "").replace("\r\n", "\n").strip()
    if not text:
        return {"ok": False, "error": f"这个 {kind} 里我没找到字（可能是扫描件或者纯图片）", "kind": kind}
    truncated = len(text) > limit
    if truncated:
        text = text[:limit].rstrip() + f"\n……（后面还有 {len(text) - limit} 字，先念到这儿）"
    return {
        "ok": True,
        "kind": kind,
        "name": path.name,
        "text": text,
        "chars": len(text),
        "truncated": truncated,
    }


def read_hint(path: str | Path) -> str:
    """给模型的一句人话提示（塞进用户那一句里）。"""
    result = read(path)
    if not result.get("ok"):
        return f"（他发来一个文件，我没打开：{result.get('error') or '原因不明'}）"
    name = result.get("name") or Path(str(path)).name
    return f"（他发来的文件《{name}》里写着：\n{result.get('text')}\n）"
