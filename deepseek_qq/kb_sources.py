"""常识从哪来、谁不该信。

三道闸（对应方案 §6 的"防编造"）：
1. 只用**有来源**的常识（本地库每条都带 source，ConceptNet/ATOMIC/Wikidata 各算一源）；
2. 命中率不够就**不注入**（宁缺勿错，见 `kb_store.search` 的 min_score）；
3. 时间敏感的（"最新/今天/今年"）**永不**用本地库回答，交给实时工具或网搜。

导入格式（TSV/CSV 都行，第一行可以是表头）：subject <TAB> relation <TAB> object [<TAB> conf]
ConceptNet 的 CSV 是 (uri, relation, uri, info-json)，本工具认它的写法（`/c/zh/词`）。
"""

from __future__ import annotations

import csv
import json
import re

from . import kb_store

MIN_CONF_DEFAULT = 1.0
_URI = re.compile(r"^/c/(zh|en)/(.+)$")


def _clean_concept(value: str) -> str:
    """/c/zh/北京_天安门 → 北京_天安门 → 北京 天安门（ConceptNet 用下划线连词）"""
    value = (value or "").strip()
    match = _URI.match(value)
    if match:
        value = match.group(2)
    return value.replace("_", " ").strip()


def _rows_from_tsv(path) -> list[dict]:
    out: list[dict] = []
    with open(path, encoding="utf-8", errors="replace", newline="") as handle:
        reader = csv.reader(handle, delimiter="\t")
        for index, row in enumerate(reader):
            if not row or len(row) < 3:
                continue
            head = [c.strip().lower() for c in row[:3]]
            if index == 0 and head[0] in ("subject", "s", "主语"):
                continue
            conf = MIN_CONF_DEFAULT
            if len(row) >= 4 and row[3].strip():
                try:
                    conf = float(row[3])
                except ValueError:
                    conf = MIN_CONF_DEFAULT
            out.append(
                {
                    "subject": _clean_concept(row[0]),
                    "relation": _clean_concept(row[1]) or "related",
                    "object": _clean_concept(row[2]),
                    "source": "local",
                    "conf": conf,
                }
            )
    return out


def _rows_from_conceptnet(path) -> list[dict]:
    """ConceptNet assertions.csv：uri, relation, uri, 信息(JSON)。只收中文两端。"""
    out: list[dict] = []
    with open(path, encoding="utf-8", errors="replace", newline="") as handle:
        for row in csv.reader(handle, delimiter="\t"):
            if len(row) < 3:
                continue
            subject, relation, obj = row[0], row[1], row[2]
            if not subject.startswith("/c/zh/") or not obj.startswith("/c/zh/"):
                continue
            weight = 1.0
            if len(row) >= 4 and row[3].strip():
                try:
                    info = json.loads(row[3])
                    weight = float((info.get("weight") or 1.0))
                except (ValueError, TypeError):
                    weight = 1.0
            out.append(
                {
                    "subject": _clean_concept(subject),
                    "relation": _clean_concept(relation) or "RelatedTo",
                    "object": _clean_concept(obj),
                    "source": "conceptnet",
                    "conf": round(min(1.0, max(0.1, weight / 4.0)), 3),
                }
            )
    return out


def import_file(path, *, kind: str = "tsv", source: str = "", min_conf: float = 0.0) -> dict:
    """导一个文件进本地库。返回 {file, parsed, added}。"""
    if kind == "conceptnet":
        rows = _rows_from_conceptnet(path)
    else:
        rows = _rows_from_tsv(path)
    if source:
        for row in rows:
            row["source"] = source
    rows = [row for row in rows if float(row.get("conf") or 0) >= min_conf]
    added = kb_store.add(rows)
    return {"file": str(path), "parsed": len(rows), "added": added}