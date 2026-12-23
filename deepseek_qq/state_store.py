"""第 2 批的下半段：让 `state.json` **双读**，这样物理迁移可以一步一步来。

背景：`data/state.json` 有 180 个顶层键，全项目几百处直接 `state["xxx"]`。
`tools/state_migrate.py` 数出来"一次搬完要动 582 行 / 38 个文件"——这种一次到位的
改法最坏的失败形态是"某个键没人搬、读不到了，记忆悄悄丢"。

所以先上双读：

    磁盘上                      读的时候
    {"mood": {...},             DualState.get("mood")
     "daily": {...},     ->     先看顶层，没有再进 _ns
     "_ns": {"body": {"mood": {...}}}}

- 迁一个命名空间，只是把这个 ns 的键从顶层挪进 `_ns[ns]`；
- 读写代码**一行都不用改**，因为 `get/[]/in/setdefault/update/pop` 两边都认；
- 迁错了、或者哪天真出问题，把 `_ns` 里的键搬回顶层就完事（`--revert-ns`）。

写的地方按"这个键现在住哪"决定写回哪：已经搬进 `_ns` 的键继续写 `_ns`，
还在顶层的键继续写顶层——不会出现同一份数据两个位置各存一份。

`json.dumps(state)` 仍然写出 `_ns` 这个顶层键，所以存盘逻辑（`Store.save_state`）
一个字都不用动。
"""

from __future__ import annotations

import json
import logging
from typing import Any, Iterator

log = logging.getLogger(__name__)

NS_KEY = "_ns"


class DualState(dict):
    """顶层键 + `_ns[命名空间]` 两套布局同时可读的 dict。

    底层仍是普通 dict（顶层键 + `NS_KEY` 一项），所以 `json.dumps()` 直接可用；
    只是把 `keys/items/iter/len/contains/get/set/pop/setdefault/update` 都改成看两边。
    """

    def __init__(self, data: dict | None = None):
        base = dict(data or {})
        nested = base.get(NS_KEY)
        if nested is not None and not isinstance(nested, dict):
            log.warning("%s 不是字典（%s），忽略这套布局", NS_KEY, type(nested).__name__)
            base[NS_KEY] = {}
        base.setdefault(NS_KEY, {})
        super().__init__(base)

    # ---------- 布局 ----------
    @property
    def nested(self) -> dict[str, dict]:
        """`_ns` 本体：`{命名空间: {键: 值}}`。"""
        raw = dict.get(self, NS_KEY)
        if not isinstance(raw, dict):
            raw = {}
            dict.__setitem__(self, NS_KEY, raw)
        return raw

    def _find(self, key: str) -> tuple[str, str] | None:
        """这个键住哪：("flat", "") 或 ("ns", 命名空间)。"""
        if dict.__contains__(self, key) and key != NS_KEY:
            return ("flat", "")
        for ns, bucket in self.nested.items():
            if isinstance(bucket, dict) and key in bucket:
                return ("ns", ns)
        return None

    def home_of(self, key: str) -> str:
        """给面板/工具看："flat" 还是某个命名空间名。"""
        found = self._find(key)
        return found[0] if found and found[0] == "flat" else (found[1] if found else "missing")

    def layout(self) -> dict:
        """两套布局各有几个键、各多大——`/api/state` 一眼看出迁移进度。"""
        per_ns = {}
        for ns, bucket in self.nested.items():
            if isinstance(bucket, dict):
                per_ns[ns] = len(bucket)
        try:
            nested_chars = len(json.dumps(self.nested, ensure_ascii=False)) if per_ns else 0
        except (TypeError, ValueError):
            nested_chars = 0
        try:
            flat_chars = len(json.dumps(self.flat_data(), ensure_ascii=False))
        except (TypeError, ValueError):
            flat_chars = 0
        return {
            "flat_keys": len(self.flat_data()),
            "flat_chars": flat_chars,
            "nested_keys": sum(per_ns.values()),
            "nested_chars": nested_chars,
            "namespaces": per_ns,
        }

    def flat_data(self) -> dict:
        """只在顶层的键（不含 `_ns`）。"""
        return {k: dict.__getitem__(self, k) for k in dict.keys(self) if k != NS_KEY}

    def to_plain(self) -> dict:
        """存盘用的纯 dict：顶层键 + `_ns`。

        **必须用它、不能用 `json.dumps(self)`**：`items()` 为了双读被改成了
        "两边合并"，而 json 对 dict 子类有可能走 `items()` —— 那样 `_ns` 就被
        合并进顶层、存下去等于把迁移白做了。
        """
        out = {k: dict.__getitem__(self, k) for k in dict.keys(self) if k != NS_KEY}
        nested = {ns: dict(b) for ns, b in self.nested.items() if isinstance(b, dict)}
        if nested:
            out[NS_KEY] = nested
        return out

    # ---------- 读 ----------
    def __contains__(self, key: object) -> bool:
        if isinstance(key, str):
            return self._find(key) is not None
        return dict.__contains__(self, key)

    def __getitem__(self, key):
        found = self._find(key) if isinstance(key, str) else None
        if found is None:
            raise KeyError(key)
        kind, ns = found
        if kind == "flat":
            return dict.__getitem__(self, key)
        return self.nested[ns][key]

    def get(self, key, default=None):
        try:
            return self[key]
        except (KeyError, TypeError):
            return default

    def keys(self):  # type: ignore[override]
        out = [k for k in dict.keys(self) if k != NS_KEY]
        for bucket in self.nested.values():
            if isinstance(bucket, dict):
                out.extend(k for k in bucket.keys() if k not in out)
        return out

    def values(self):  # type: ignore[override]
        return [self[k] for k in self.keys()]

    def items(self):  # type: ignore[override]
        return [(k, self[k]) for k in self.keys()]

    def __iter__(self) -> Iterator[str]:
        return iter(self.keys())

    def __len__(self) -> int:
        return len(self.keys())

    def copy(self) -> dict:
        return {k: self[k] for k in self.keys()}

    # ---------- 写 ----------
    def __setitem__(self, key, value) -> None:
        found = self._find(key) if isinstance(key, str) else None
        if found and found[0] == "ns":
            self.nested.setdefault(found[1], {})[key] = value
            return
        dict.__setitem__(self, key, value)

    def __delitem__(self, key) -> None:
        found = self._find(key) if isinstance(key, str) else None
        if found is None:
            raise KeyError(key)
        kind, ns = found
        if kind == "flat":
            dict.__delitem__(self, key)
        else:
            del self.nested[ns][key]

    def pop(self, key, default=None):
        try:
            value = self[key]
        except KeyError:
            return default
        del self[key]
        return value

    def setdefault(self, key, default=None):
        try:
            return self[key]
        except KeyError:
            self[key] = default
            return default

    def update(self, *args, **kwargs) -> None:  # type: ignore[override]
        for src in args:
            items = src.items() if hasattr(src, "items") else src
            for k, v in items:
                self[k] = v
        for k, v in kwargs.items():
            self[k] = v

    def clear(self) -> None:
        dict.clear(self)
        dict.__setitem__(self, NS_KEY, {})

    # ---------- 迁移（工具与测试用，运行期不会自己搬） ----------
    def move_to_namespace(self, namespace: str, keys: list[str] | None = None) -> dict:
        """把顶层的键搬进 `_ns[namespace]`。返回搬了哪些。"""
        bucket = self.nested.setdefault(namespace, {})
        if not isinstance(bucket, dict):
            bucket = {}
            self.nested[namespace] = bucket
        moved = []
        for key in list(self.flat_data()):
            if keys is not None and key not in keys:
                continue
            bucket[key] = dict.__getitem__(self, key)
            dict.__delitem__(self, key)
            moved.append(key)
        return {"namespace": namespace, "moved": moved, "count": len(moved)}

    def move_to_top(self, namespace: str) -> dict:
        """反向：把一个命名空间的键搬回顶层（回滚用）。"""
        bucket = self.nested.get(namespace)
        if not isinstance(bucket, dict):
            return {"namespace": namespace, "moved": [], "count": 0}
        moved = []
        for key, value in list(bucket.items()):
            if dict.__contains__(self, key):
                log.warning("顶层已经有 %s，命名空间里的那份保留在 %s", key, namespace)
                continue
            dict.__setitem__(self, key, value)
            del bucket[key]
            moved.append(key)
        if not bucket:
            self.nested.pop(namespace, None)
        return {"namespace": namespace, "moved": moved, "count": len(moved)}


def dual(state: dict | None = None) -> DualState:
    """把普通 dict（或已经是 DualState）包成双读 dict。"""
    if isinstance(state, DualState):
        return state
    return DualState(state)


def plain(state) -> dict:
    """存盘前转成纯 dict；普通 dict 原样返回（老调用点不用改）。"""
    if isinstance(state, DualState):
        return state.to_plain()
    return state


def load(path) -> DualState:
    """从磁盘读（容坏文件：返回空布局而不是抛异常）。"""
    from pathlib import Path

    p = Path(path)
    if not p.exists():
        return DualState()
    try:
        raw = json.loads(p.read_text(encoding="utf-8"))
    except (json.JSONDecodeError, OSError) as exc:
        log.warning("state.json 读不出来（%s），先当空的用", exc)
        return DualState()
    if not isinstance(raw, dict):
        log.warning("state.json 顶层不是字典，先当空的用")
        return DualState()
    return DualState(raw)


def verify(path, schema=None) -> dict:
    """迁移自检：磁盘上每个键都能通过 DualState 原样读出来，且两套布局不打架。"""
    from pathlib import Path

    p = Path(path)
    try:
        raw = json.loads(p.read_text(encoding="utf-8")) if p.exists() else {}
    except (json.JSONDecodeError, OSError) as exc:
        return {"ok": False, "error": f"读不出 state.json：{exc}"}
    state = DualState(raw)
    nested = state.nested
    dupes, missing, ns_of = [], [], {}
    for ns, bucket in nested.items():
        if not isinstance(bucket, dict):
            dupes.append({"namespace": ns, "reason": "不是字典"})
            continue
        for key, value in bucket.items():
            if dict.__contains__(state, key) and key != NS_KEY:
                dupes.append({"key": key, "reason": "顶层与命名空间各有一份"})
            if state.get(key) != value:
                missing.append({"key": key, "namespace": ns})
            ns_of[key] = ns
    for key in state.flat_data():
        ns_of.setdefault(key, "flat")
    expected = sum(len(b) for b in nested.values() if isinstance(b, dict)) + len(state.flat_data())
    result = {
        "ok": not dupes and not missing,
        "duplicates": dupes,
        "unreadable": missing,
        "layout": state.layout(),
        "readable_keys": len(state),
        "expected_keys": expected,
    }
    if schema is not None:
        wrong = [
            {"key": k, "home": state.home_of(k), "namespace": schema.namespace_of(k)}
            for k in ns_of
            if state.home_of(k) not in ("flat", schema.namespace_of(k))
        ]
        result["misfiled"] = wrong
        result["ok"] = result["ok"] and not wrong
    return result
