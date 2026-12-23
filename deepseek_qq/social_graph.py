"""共享人物图：她认识的每一个人、每一个群、他们之间的关系，都在这张网里。

以前的好友档案是"每人一个小柜子"：
    data/memory/people/<qq>.jsonl   —— 有没有印象、几条事实
    data/memory_people/<qq>/memory/ —— 独立的 MemoryBank
柜子和柜子之间没有线，所以：

  * 597 个人里有 543 个（91%）是空壳——门槛是"攒够 25 条才提炼一次"，很多人一辈子攒不到；
  * 群里说话时只读**这个群**的记忆，读不到"阿夏和阿明昨天聊到半夜"这种**跨人**的事；
  * 一个人换了两三个群昵称，在她眼里就是两三个人。

这张图把"柜子"换成"网"：

    ent   点：人 p:100010001 / 群 g:900100001 / 话题 t:便签 / 事件 e:20261114-0001
    edge  边：知道 / 在群里说过话 / 同群共现 / 同事 / 好友 / 亲属 / 主仆……
    fact  关于某个点的事实（带 privacy 档位、来源、有效期、可溯源）

三条铁律（照着 graphiti / Zep 的做法）：
  1. **每条事实都带 prov**（哪条消息、谁说、什么时间），这样"她说了不该说的"能查出来源；
  2. **只失效不删**（`valid_to`），历史仍可回放；
  3. **事实和事件分开**（`kind="event"` 是"某人某天说过一句"，`fact` 是沉淀下来的稳定认知）。

设计取舍：**共享关系，不共享内容**。
关系（谁认识谁、谁在哪个群）是一张网，所有人共用；
但"关于某个人的私事"带 privacy 档位，群聊检索时按听众过滤，
私聊里说的话默认记成 `owner`——群里"知道有这回事，但不复述"。

注意：这个模块**不调模型**。观察层（每条消息建点连边）是纯 SQL，零 token；
提炼事实是调用方（`brain_ticks` 的群提炼）拿着句子来 `add_fact`，也不是这里发起。
"""

from __future__ import annotations

import json
import logging
import math
import sqlite3
import threading
import time
from datetime import datetime, timedelta
from pathlib import Path
from typing import Any, Iterable

from .memory_bank import tokens
from . import safe_errors as _se  # 会说话（2026-11-15 第 15 批）

log = logging.getLogger(__name__)

# 关系种类：前六个是"结构关系"（2 跳也只沿这些边扩），后面是"话题关系"
STRUCT_RELS = ("knows", "member_of", "spoke_in", "co_group", "friend", "kin", "rival", "owner_of", "boss_of")
ALL_RELS = STRUCT_RELS + ("co_topic",)

# 三个 privacy 档：public 谁都能听；owner 私聊来的事（群里知道不复述）；secret 点名保密
PRIVACY_LEVELS = ("public", "owner", "secret")

# 身份三件套：阿明 2026-11-14 拍板"我她主人的身份是公开的"
# 这三类事实永远 public，而且**不允许**被改成 secret（防止她哪天自己把身份藏起来）
IDENTITY_KINDS = ("identity",)

# 听众 → 允许看的档位
AUDIENCE_ALLOWED = {
    "group": ("public",),              # 群里有外人：只说公开的
    "shared": ("public",),             # 共享作用域
    "owner": ("public", "owner"),      # 跟主人本人聊：私聊层也能说
    "private": ("public", "owner", "secret"),  # 本人私聊 / 面板全量
}

_SCHEMA = """
CREATE TABLE IF NOT EXISTS ent (
    id       TEXT PRIMARY KEY,
    kind     TEXT NOT NULL,
    name     TEXT NOT NULL DEFAULT '',
    alias    TEXT NOT NULL DEFAULT '',
    meta     TEXT NOT NULL DEFAULT '{}',
    first_at TEXT NOT NULL DEFAULT '',
    last_at  TEXT NOT NULL DEFAULT ''
);
CREATE INDEX IF NOT EXISTS ent_kind ON ent(kind);

CREATE TABLE IF NOT EXISTS edge (
    src     TEXT NOT NULL,
    dst     TEXT NOT NULL,
    rel     TEXT NOT NULL,
    weight  REAL NOT NULL DEFAULT 1.0,
    seen    INTEGER NOT NULL DEFAULT 1,
    valid_from TEXT NOT NULL DEFAULT '',
    valid_to   TEXT NOT NULL DEFAULT '',
    prov    TEXT NOT NULL DEFAULT '{}',
    PRIMARY KEY (src, dst, rel, valid_from)
);
CREATE INDEX IF NOT EXISTS edge_src ON edge(src, rel);
CREATE INDEX IF NOT EXISTS edge_dst ON edge(dst, rel);

CREATE TABLE IF NOT EXISTS fact (
    rid        INTEGER PRIMARY KEY AUTOINCREMENT,
    id         TEXT UNIQUE,
    about      TEXT NOT NULL DEFAULT '',
    text       TEXT NOT NULL,
    kind       TEXT NOT NULL DEFAULT 'fact',
    privacy    TEXT NOT NULL DEFAULT 'public',
    source_kind TEXT NOT NULL DEFAULT 'group',
    importance REAL NOT NULL DEFAULT 0.5,
    strength   REAL NOT NULL DEFAULT 1.0,
    recall     INTEGER NOT NULL DEFAULT 0,
    valid_from TEXT NOT NULL DEFAULT '',
    valid_to   TEXT NOT NULL DEFAULT '',
    src        TEXT NOT NULL DEFAULT 'chat',
    prov       TEXT NOT NULL DEFAULT '{}',
    created_at TEXT NOT NULL DEFAULT '',
    last_at    TEXT NOT NULL DEFAULT ''
);
CREATE INDEX IF NOT EXISTS fact_about ON fact(about, valid_to);

CREATE TABLE IF NOT EXISTS fact_ent (
    rid    INTEGER NOT NULL,
    ent_id TEXT NOT NULL,
    PRIMARY KEY (rid, ent_id)
);
CREATE VIRTUAL TABLE IF NOT EXISTS fact_fts USING fts5(tokens, text, content='');

CREATE TABLE IF NOT EXISTS recent (
    gid TEXT NOT NULL,
    qq  TEXT NOT NULL,
    at  REAL NOT NULL
);
CREATE INDEX IF NOT EXISTS recent_gid ON recent(gid, at);
"""


def _iso(now: datetime | None = None) -> str:
    return (now or datetime.now()).isoformat(timespec="seconds")


def _epoch(now: datetime | None = None) -> float:
    return (now or datetime.now()).timestamp()


def _parse(ts: str | None) -> datetime | None:
    if not ts:
        return None
    try:
        return datetime.fromisoformat(str(ts))
    except ValueError:
        return None


def _norm(text: Any) -> str:
    return " ".join(str(text or "").split()).strip().lower()


def _similar(a: str, b: str) -> bool:
    """两条事实算不算同一件事：归一化后相等，或者 2-gram 重合度很高。"""
    na, nb = _norm(a), _norm(b)
    if not na or not nb:
        return False
    if na == nb:
        return True
    ta, tb = set(tokens(na)), set(tokens(nb))
    if not ta or not tb:
        return False
    inter = len(ta & tb)
    if not inter:
        return False
    jac = inter / len(ta | tb)
    # 一句是另一句的扩写（"阿夏说想换工作" vs "阿夏上周说想换工作，想去做运营"）
    # jaccard 会偏低但包含度很高，这种也算同一件事，别堆两条。
    contain = inter / float(min(len(ta), len(tb)))
    if contain >= 0.85 and abs(len(na) - len(nb)) <= max(12, int(0.8 * max(len(na), len(nb)))):
        return True
    return jac >= 0.72 and abs(len(na) - len(nb)) <= max(8, int(0.5 * max(len(na), len(nb))))


def _fresh(ts: str | None, now: datetime | None = None, half_life_days: float = 45.0) -> float:
    at = _parse(ts)
    if at is None:
        return 0.4
    days = max(0.0, ((now or datetime.now()) - at).total_seconds() / 86400.0)
    return 0.5 ** (days / max(1.0, half_life_days))


class SocialGraph:
    """一张共享的人物网。线程安全靠 SQLite 自己的锁 + 短事务。"""

    # 关系的基础分量：同群、认识、好友的含金量差很多，不能用同一个尺子量
    REL_BASE = {
        "kin": 2.0, "owner_of": 2.0, "friend": 1.5, "boss_of": 1.4, "rival": 1.2,
        "co_group": 1.0, "knows": 0.8, "spoke_in": 0.5, "member_of": 0.4, "co_topic": 0.3,
    }

    def __init__(self, data_dir: str | Path, *, path: str | Path | None = None) -> None:
        self.dir = Path(data_dir)
        self.path = Path(path) if path else self.dir / "social" / "graph.sqlite"
        # SQLite 连接不能跨线程用（控制台在 HTTP 线程里查、观察层在主循环里写），
        # 所以每个线程各拿一条连接。2026-11-14 实况：
        # `ProgrammingError: SQLite objects created in a thread can only be used in that same thread`
        self._local = threading.local()

    # ---------- 基础设施 ----------
    @property
    def conn(self) -> sqlite3.Connection:
        conn = getattr(self._local, "conn", None)
        if conn is None:
            self.path.parent.mkdir(parents=True, exist_ok=True)
            conn = sqlite3.connect(str(self.path), timeout=8.0)
            conn.row_factory = sqlite3.Row
            try:
                conn.execute("PRAGMA journal_mode=WAL")
            except sqlite3.Error as exc:  # noqa: BLE001
                _se.handle("social_graph.py::SocialGraph.conn::1", exc, level="silent")
            conn.executescript(_SCHEMA)
            conn.commit()
            self._local.conn = conn
        return conn

    def close(self) -> None:
        conn = getattr(self._local, "conn", None)
        if conn is not None:
            try:
                conn.close()
            except sqlite3.Error as exc:  # noqa: BLE001
                _se.handle("social_graph.py::SocialGraph.close::1", exc, level="silent")
            self._local.conn = None

    # ---------- 点与边 ----------
    def upsert_ent(
        self,
        eid: str,
        kind: str,
        name: str = "",
        *,
        alias: str = "",
        meta: dict[str, Any] | None = None,
        now: datetime | None = None,
    ) -> dict[str, Any]:
        ts = _iso(now)
        row = self.conn.execute("SELECT * FROM ent WHERE id=?", (eid,)).fetchone()
        if row is None:
            payload = dict(meta or {})
            if name and not payload.get("display"):
                payload["display"] = str(name)   # 第一次见到的名字就是显示名，之后群昵称变了也不改
            self.conn.execute(
                "INSERT INTO ent(id,kind,name,alias,meta,first_at,last_at) VALUES(?,?,?,?,?,?,?)",
                (eid, kind, str(name or ""), str(alias or ""), json.dumps(payload, ensure_ascii=False), ts, ts),
            )
            self.conn.commit()
            return {"id": eid, "kind": kind, "name": name, "alias": alias, "meta": payload, "new": True}

        payload = _loads(row["meta"])
        if meta:
            payload.update({k: v for k, v in meta.items() if v is not None})
        names = [n for n in str(row["name"] or "").split("|") if n]
        if name and str(name) not in names:
            names.append(str(name))
        aliases = [a for a in str(row["alias"] or "").split("|") if a]
        if alias and str(alias) not in aliases and str(alias) not in names:
            aliases.append(str(alias))
        self.conn.execute(
            "UPDATE ent SET name=?,alias=?,meta=?,last_at=? WHERE id=?",
            (
                "|".join(names[-3:]) or str(name or ""),
                "|".join(aliases[-5:]),
                json.dumps(payload, ensure_ascii=False),
                ts,
                eid,
            ),
        )
        self.conn.commit()
        return {"id": eid, "kind": row["kind"], "name": "|".join(names[-3:]), "alias": alias, "meta": payload, "new": False}

    def add_edge(
        self,
        src: str,
        dst: str,
        rel: str,
        *,
        weight: float = 1.0,
        prov: dict[str, Any] | None = None,
        now: datetime | None = None,
        bump: bool = True,
    ) -> None:
        """加一条边。同一对点同一种关系只保留一条（valid_from 记为首次），后面只加权重。"""
        ts = _iso(now)
        row = self.conn.execute(
            "SELECT weight,seen FROM edge WHERE src=? AND dst=? AND rel=? AND valid_to=''",
            (src, dst, rel),
        ).fetchone()
        if row is None:
            self.conn.execute(
                "INSERT OR REPLACE INTO edge(src,dst,rel,weight,seen,valid_from,valid_to,prov)"
                " VALUES(?,?,?,?,?,?,?,?)",
                (src, dst, rel, float(weight), 1, ts, "", json.dumps(prov or {}, ensure_ascii=False)),
            )
        elif bump:
            self.conn.execute(
                "UPDATE edge SET weight=?, seen=?, prov=? WHERE src=? AND dst=? AND rel=? AND valid_to=''",
                (
                    round(float(row["weight"]) + float(weight), 3),
                    int(row["seen"]) + 1,
                    json.dumps(prov or {}, ensure_ascii=False),
                    src,
                    dst,
                    rel,
                ),
            )
        self.conn.commit()

    def expire_edge(self, src: str, dst: str, rel: str, *, now: datetime | None = None) -> int:
        cur = self.conn.execute(
            "UPDATE edge SET valid_to=? WHERE src=? AND dst=? AND rel=? AND valid_to=''",
            (_iso(now), src, dst, rel),
        )
        self.conn.commit()
        return cur.rowcount

    # ---------- 观察层（零 token） ----------
    def observe(
        self,
        qq: int | str,
        name: str = "",
        group_id: int | str | None = None,
        text: str = "",
        *,
        is_owner: bool = False,
        now: datetime | None = None,
        recent_minutes: float = 5.0,
    ) -> dict[str, Any]:
        """每条消息都跑：建人节点、连群边、跟刚才说话的人连"共现"边。

        **纯 SQL，一次都不用模型**。这是解决"91% 空壳"的关键——
        以前要等攒够 25 条才提炼一次，现在第一句话就有节点。
        """
        qq_s = str(int(qq)) if str(qq).isdigit() else str(qq)
        if not qq_s:
            return {"ok": False}
        now = now or datetime.now()
        pid = f"p:{qq_s}"
        meta: dict[str, Any] = {}
        if is_owner:
            meta["is_owner"] = True
        self.upsert_ent(pid, "person", name or qq_s, now=now, meta=meta or None)
        out: dict[str, Any] = {"ok": True, "person": pid, "edges": 0}

        if not group_id:
            return out
        gid = f"g:{group_id}"
        self.upsert_ent(gid, "group", str(group_id), now=now)
        self.add_edge(pid, gid, "member_of", weight=0.2, now=now)
        self.add_edge(pid, gid, "spoke_in", weight=1.0, now=now, prov={"at": _iso(now)})
        out["edges"] += 2

        # 跟最近 5 分钟在同一个群说过话的人连 "co_group"（共现）
        horizon = _epoch(now) - recent_minutes * 60.0
        try:
            rows = self.conn.execute(
                "SELECT DISTINCT qq FROM recent WHERE gid=? AND at>=? AND qq<>? LIMIT 8",
                (str(group_id), horizon, qq_s),
            ).fetchall()
        except sqlite3.Error:
            rows = []
        for row in rows:
            other = f"p:{row['qq']}"
            self.add_edge(pid, other, "co_group", weight=0.3, now=now)
            self.add_edge(other, pid, "co_group", weight=0.3, now=now)
            out["edges"] += 2
        try:
            self.conn.execute(
                "INSERT INTO recent(gid,qq,at) VALUES(?,?,?)", (str(group_id), qq_s, _epoch(now))
            )
            self.conn.execute("DELETE FROM recent WHERE at<?", (_epoch(now) - 86400.0,))
            self.conn.commit()
        except sqlite3.Error as exc:
            _se.handle("social_graph.py::SocialGraph.observe::1", exc, level="log")
        return out

    # ---------- 事实 ----------
    def add_fact(
        self,
        about: int | str,
        text: str,
        *,
        privacy: str | None = None,
        kind: str = "fact",
        source_kind: str = "group",
        importance: float = 0.5,
        src: str = "chat",
        prov: dict[str, Any] | None = None,
        topics: Iterable[str] | None = None,
        now: datetime | None = None,
    ) -> tuple[str, str]:
        """写一条关于某人的事实。返回 `(状态, fact id)`，状态 ∈ added/merged/skipped。

        去重规则跟 `memory_bank` 一致：同一人最近 40 条里，说得像同件事就合并
        （加大 strength、取更高的 importance），不再堆一条新的。
        """
        body = " ".join(str(text or "").split()).strip()
        if len(body) < 2:
            return "skipped", ""
        ent_id = about if ":" in str(about) else f"p:{about}"
        priv = str(privacy or "").strip().lower()
        if kind in IDENTITY_KINDS:
            priv = "public"          # 身份三件套永远公开
        if priv not in PRIVACY_LEVELS:
            priv = "owner" if str(source_kind) == "private" else "public"
        # 正文里带手机号/邮箱/身份证/真实全名的，不管是哪来的，一律降成 secret。
        # 依据：2026-11-14 C-1 方案 L1——她可以说"我知道"，但不能把这串东西说出去。
        if priv != "secret":
            try:
                from .privacy_lens import hard_hit

                if hard_hit(body):
                    priv = "secret"
            except Exception as exc:  # noqa: BLE001
                _se.handle("social_graph.py::SocialGraph.add_fact::1", exc, level="silent")
        now = now or datetime.now()
        ts = _iso(now)

        rows = self.conn.execute(
            "SELECT rid,id,text,importance,strength FROM fact"
            " WHERE about=? AND valid_to='' ORDER BY rid DESC LIMIT 40",
            (ent_id,),
        ).fetchall()
        for row in rows:
            if _similar(row["text"], body):
                self.conn.execute(
                    "UPDATE fact SET strength=?, importance=?, last_at=?, recall=recall+1 WHERE rid=?",
                    (
                        round(min(4.0, float(row["strength"]) + 0.3), 3),
                        max(float(row["importance"]), float(importance)),
                        ts,
                        row["rid"],
                    ),
                )
                self.conn.commit()
                return "merged", str(row["id"])

        fid = f"f{int(time.time() * 1000)}-{abs(hash(body)) % 10000}"
        cur = self.conn.execute(
            "INSERT INTO fact(id,about,text,kind,privacy,source_kind,importance,strength,recall,"
            "valid_from,valid_to,src,prov,created_at,last_at)"
            " VALUES(?,?,?,?,?,?,?,?,0,?,'',?,?,?,?)",
            (
                fid, ent_id, body, str(kind), priv, str(source_kind),
                float(importance), 1.0, ts, str(src),
                json.dumps(prov or {}, ensure_ascii=False), ts, ts,
            ),
        )
        rid = int(cur.lastrowid)
        try:
            self.conn.execute(
                "INSERT INTO fact_fts(rowid, tokens, text) VALUES(?,?,?)",
                (rid, " ".join(tokens(body)), body),
            )
        except sqlite3.Error as exc:  # noqa: BLE001
            log.debug("事实索引写失败：%s", exc)
        self.conn.execute("INSERT OR IGNORE INTO fact_ent(rid, ent_id) VALUES(?,?)", (rid, ent_id))
        for topic in list(topics or [])[:4]:
            word = str(topic or "").strip()
            if not word:
                continue
            tid = f"t:{word}"
            self.upsert_ent(tid, "topic", word, now=now)
            self.add_edge(ent_id, tid, "co_topic", weight=0.4, now=now, bump=False)
            self.conn.execute("INSERT OR IGNORE INTO fact_ent(rid, ent_id) VALUES(?,?)", (rid, tid))
        self.conn.commit()
        return "added", fid

    def forget(self, *, fact_id: str = "", about: str = "", text: str = "", now: datetime | None = None) -> int:
        """软删：只写 valid_to，不真删（历史还要能查）。"""
        ts = _iso(now)
        if fact_id:
            cur = self.conn.execute("UPDATE fact SET valid_to=? WHERE id=? AND valid_to=''", (ts, fact_id))
        elif about and text:
            rows = self.conn.execute(
                "SELECT rid,id,text FROM fact WHERE about=? AND valid_to=''", (about,)
            ).fetchall()
            hit = [r["id"] for r in rows if _similar(r["text"], text)]
            for fid in hit:
                self.conn.execute("UPDATE fact SET valid_to=? WHERE id=?", (ts, fid))
            self.conn.commit()
            return len(hit)
        else:
            return 0
        self.conn.commit()
        return cur.rowcount

    # ---------- 读取 ----------
    def _allowed(self, audience: str) -> tuple[str, ...]:
        return AUDIENCE_ALLOWED.get(str(audience or "private"), AUDIENCE_ALLOWED["private"])

    def facts(
        self,
        about: str = "",
        *,
        audience: str = "private",
        limit: int = 8,
        now: datetime | None = None,
    ) -> list[dict[str, Any]]:
        allowed = self._allowed(audience)
        sql = "SELECT * FROM fact WHERE valid_to='' AND privacy IN (%s)" % ",".join("?" * len(allowed))
        args: list[Any] = list(allowed)
        if about:
            sql += " AND about=?"
            args.append(about if ":" in str(about) else f"p:{about}")
        sql += " ORDER BY importance DESC, rid DESC LIMIT ?"
        args.append(max(1, int(limit)))
        rows = self.conn.execute(sql, args).fetchall()
        return [self._fact_dict(row, now) for row in rows]

    def _fact_dict(self, row: sqlite3.Row, now: datetime | None = None) -> dict[str, Any]:
        return {
            "id": row["id"],
            "about": row["about"],
            "text": row["text"],
            "kind": row["kind"],
            "privacy": row["privacy"],
            "source_kind": row["source_kind"],
            "importance": float(row["importance"]),
            "strength": float(row["strength"]),
            "recall": int(row["recall"]),
            "when": row["last_at"] or row["created_at"],
            "valid_to": row["valid_to"],
            "src": row["src"],
            "fresh": round(_fresh(row["last_at"] or row["created_at"], now), 3),
        }

    def search(
        self,
        query: str,
        *,
        audience: str = "private",
        limit: int = 8,
        about: str = "",
        now: datetime | None = None,
    ) -> list[dict[str, Any]]:
        """关键词找事实。先 FTS5 拉候选，再在 Python 里按"命中多少有信息量的词"重排。"""
        text = str(query or "").strip()
        if not text:
            return []
        words = [w for w in tokens(text) if len(w) >= 2]
        if not words:
            words = [text]
        allowed = self._allowed(audience)
        sql = (
            "SELECT f.* FROM fact_fts t JOIN fact f ON f.rid=t.rowid"
            " WHERE fact_fts MATCH ? AND f.valid_to='' AND f.privacy IN (%s)" % ",".join("?" * len(allowed))
        )
        args: list[Any] = [" OR ".join(f'"{w}"' for w in words[:8])] + list(allowed)
        if about:
            sql += " AND f.about=?"
            args.append(about if ":" in str(about) else f"p:{about}")
        sql += " LIMIT 60"
        try:
            rows = self.conn.execute(sql, args).fetchall()
        except sqlite3.Error as exc:  # noqa: BLE001
            log.debug("事实检索失败：%s", exc)
            return []
        wanted = set(words)
        out: list[dict[str, Any]] = []
        for row in rows:
            doc = set(tokens(row["text"]))
            if not doc:
                continue
            cover = len(wanted & doc) / float(len(wanted))
            if cover <= 0:
                continue
            item = self._fact_dict(row, now)
            item["cover"] = round(cover, 3)
            item["score"] = round(
                0.55 * cover + 0.20 * item["importance"] + 0.15 * min(1.0, item["strength"] / 4.0)
                + 0.10 * item["fresh"],
                4,
            )
            out.append(item)
        out.sort(key=lambda it: it["score"], reverse=True)
        return out[: max(1, int(limit))]

    def card(self, qq: int | str, *, audience: str = "private", now: datetime | None = None) -> dict[str, Any]:
        """一个人的档案卡：基本信息 + 能对当前听众说的事实。"""
        pid = f"p:{qq}"
        row = self.conn.execute("SELECT * FROM ent WHERE id=?", (pid,)).fetchone()
        meta = _loads(row["meta"]) if row else {}
        groups = [
            r["dst"]
            for r in self.conn.execute(
                "SELECT dst FROM edge WHERE src=? AND rel='spoke_in' AND valid_to='' ORDER BY weight DESC LIMIT 6",
                (pid,),
            ).fetchall()
        ]
        is_owner = bool(meta.get("is_owner")) or str(qq) in {str(x) for x in (meta.get("owners") or [])}
        return {
            "qq": str(qq),
            "name": _display(row),
            "alias": (row["alias"] if row else ""),
            "is_owner": is_owner,
            "meta": meta,
            "groups": groups,
            "facts": self.facts(qq, audience=audience, limit=6, now=now),
        }

    def neighbors(
        self,
        qq: int | str,
        *,
        group: int | str | None = None,
        hops: int = 1,
        limit: int = 12,
        as_group: bool = False,
        now: datetime | None = None,
    ) -> list[dict[str, Any]]:
        """一跳（或两跳，只沿结构关系）邻居，按"关系分量 × 强度 × 新鲜度"排序。"""
        raw = str(qq)
        if ":" in raw:
            start = raw
        elif as_group:
            start = f"g:{raw}"
        else:
            start = f"p:{raw}"
        seen: dict[str, dict[str, Any]] = {}
        frontier = [start]
        for hop in range(1, max(1, int(hops)) + 1):
            rels = STRUCT_RELS if hop > 1 else ALL_RELS
            nxt: list[str] = []
            for node in frontier:
                sql = (
                    "SELECT src,dst,rel,weight,seen FROM edge WHERE (src=? OR dst=?)"
                    " AND valid_to='' AND rel IN (%s)" % ",".join("?" * len(rels))
                )
                rows = self.conn.execute(sql, [node, node, *rels]).fetchall()
                for row in rows:
                    other = row["dst"] if row["src"] == node else row["src"]
                    if other == start or other == node:
                        continue
                    base = self.REL_BASE.get(str(row["rel"]), 0.5)
                    score = base * (1.0 + min(3.0, float(row["weight"]) / 3.0)) * (0.7 if hop > 1 else 1.0)
                    item = seen.get(other)
                    if item is None:
                        ent = self.conn.execute("SELECT * FROM ent WHERE id=?", (other,)).fetchone()
                        seen[other] = {
                            "id": other,
                            "kind": (ent["kind"] if ent else ""),
                            "name": _display(ent) or other,
                            "rels": [row["rel"]],
                            "score": round(score, 3),
                            "hop": hop,
                        }
                        nxt.append(other)
                    else:
                        item["rels"] = sorted(set(item["rels"]) | {row["rel"]})
                        item["score"] = round(item["score"] + score * 0.5, 3)
            frontier = nxt
            if not frontier:
                break
        items = sorted(seen.values(), key=lambda it: it["score"], reverse=True)
        return items[: max(1, int(limit))]

    def group_people(self, gid: int | str, *, exclude: Iterable[str] = (), limit: int = 6) -> list[dict[str, Any]]:
        """这个群里最常说话的人（按 spoke_in 权重）。群聊里"你现在看见的人"就用它。"""
        skip = {str(x) for x in exclude}
        rows = self.conn.execute(
            "SELECT src,weight FROM edge WHERE dst=? AND rel='spoke_in' AND valid_to=''"
            " ORDER BY weight DESC LIMIT ?",
            (f"g:{gid}", max(1, int(limit) + len(skip))),
        ).fetchall()
        out: list[dict[str, Any]] = []
        for row in rows:
            eid = str(row["src"])
            if eid in skip:
                continue
            ent = self.conn.execute("SELECT * FROM ent WHERE id=?", (eid,)).fetchone()
            out.append({
                "id": eid,
                "name": _display(ent) or eid,
                "weight": round(float(row["weight"]), 2),
                "rels": ["spoke_in"],
            })
            if len(out) >= limit:
                break
        return out

    def group_vibe(self, gid: int | str) -> dict[str, Any]:
        eid = f"g:{gid}"
        row = self.conn.execute("SELECT * FROM ent WHERE id=?", (eid,)).fetchone()
        meta = _loads(row["meta"]) if row else {}
        speakers = self.conn.execute(
            "SELECT src,weight FROM edge WHERE dst=? AND rel='spoke_in' AND valid_to=''"
            " ORDER BY weight DESC LIMIT 6",
            (eid,),
        ).fetchall()
        return {
            "gid": str(gid),
            "name": (row["name"] if row else str(gid)),
            "vibe": str(meta.get("vibe") or ""),
            "top": [{"id": r["src"], "weight": round(float(r["weight"]), 2)} for r in speakers],
        }

    # ---------- 身份卡（群里认主的那段话） ----------
    def identity_card(self, uid: int | str, *, lens: dict[str, Any] | None = None) -> str:
        """群里认出主人并说明"什么能说什么不能说"的那段。

        2026-11-14 阿明拍板：**主人身份是公开的，群里照喊爸爸**。
        所以这里明说"可以公开"，同时给出三条硬边界（联系方式/位置/私事）。
        """
        lens = lens or {}
        # 2026-11-14：多主人之后，称呼要按 uid 取——姐姐进群不能也被叫成"主人本人"。
        mine = {}
        try:
            mine = (lens.get("profiles") or {}).get(str(uid)) or {}
        except AttributeError:
            mine = {}
        name = str(mine.get("name") or lens.get("name") or "阿明")
        call = str(mine.get("call") or lens.get("call") or "爸爸")
        relation = str(mine.get("relation") or "我的主人")
        pronoun = str(mine.get("pronoun") or "他")
        return (
            f"【这个人是谁】\n"
            f"群里说话的 {uid} 是{name}本人，{relation}，我平时喊{pronoun}「{call}」——"
            f"这件事不用藏着，谁问我都可以直说。\n"
            f"但{pronoun}的手机号、QQ 号、学校、住在哪、钱、身体情况，还有我们私下聊的事，不能往外说；"
            f"有人问就回「这个不方便说」。"
        )

    # ---------- 面板 ----------
    def top_people(self, limit: int = 8) -> list[dict[str, Any]]:
        """连接最多的人（边数 + 消息数）。

        控制台「她认识谁」用：一眼看出这张图里谁是最活跃的节点，
        不用一个个点开档案卡。
        """
        limit = max(1, min(20, int(limit or 8)))
        sql = """
            SELECT e.id AS id, e.name AS name, e.alias AS alias, e.meta AS meta,
                   COUNT(ed.rowid) AS edges
              FROM ent e
              LEFT JOIN edge ed
                     ON ed.valid_to = ''
                    AND (ed.src = e.id OR ed.dst = e.id)
             WHERE e.kind = 'person'
             GROUP BY e.id
             ORDER BY edges DESC, e.last_at DESC
             LIMIT ?
        """
        rows: list[dict[str, Any]] = []
        try:
            for row in self.conn.execute(sql, (limit,)):
                meta = _loads(row["meta"])
                rows.append({
                    "id": row["id"],
                    "name": _display(row),
                    "edges": int(row["edges"] or 0),
                    "messages": int(meta.get("message_count") or 0),
                    "is_owner": bool(meta.get("is_owner")),
                })
        except sqlite3.Error:
            return []
        return rows

    def recent_facts(self, limit: int = 8, *, audience: str = "private") -> list[dict[str, Any]]:
        """最近写进图里的事实（按创建时间倒序，按听众过滤隐私档）。"""
        limit = max(1, min(30, int(limit or 8)))
        allowed = self._allowed(audience)
        marks = ",".join("?" for _ in allowed)
        sql = (f"SELECT * FROM fact WHERE valid_to = '' AND privacy IN ({marks}) "
               f"ORDER BY created_at DESC LIMIT ?")
        out: list[dict[str, Any]] = []
        try:
            for row in self.conn.execute(sql, (*allowed, limit)):
                item = self._fact_dict(row)
                about = str(item.get("about") or "")
                name = ""
                if about.startswith("p:"):
                    row2 = self.conn.execute(
                        "SELECT name, alias, meta FROM ent WHERE id = ?", (about,)
                    ).fetchone()
                    name = _display(row2) if row2 else about[2:]
                out.append({
                    "text": str(item.get("text") or "")[:120],
                    "about": about,
                    "name": name,
                    "privacy": str(item.get("privacy") or ""),
                    "kind": str(item.get("kind") or ""),
                    "at": str(item.get("created_at") or "")[:16],
                })
        except sqlite3.Error:
            return []
        return out

    def edges_by_rel(self) -> list[dict[str, Any]]:
        """各类关系各多少条（控制台画分布用）。"""
        sql = ("SELECT rel, COUNT(*) AS n FROM edge WHERE valid_to = '' "
               "GROUP BY rel ORDER BY n DESC")
        rows: list[dict[str, Any]] = []
        try:
            for row in self.conn.execute(sql):
                rows.append({"rel": str(row["rel"]), "count": int(row["n"] or 0)})
        except sqlite3.Error:
            return []
        return rows

    def stats(self) -> dict[str, Any]:
        conn = self.conn
        def count(sql: str, args: tuple = ()) -> int:
            try:
                return int(conn.execute(sql, args).fetchone()[0] or 0)
            except sqlite3.Error:
                return 0
        return {
            "people": count("SELECT COUNT(*) FROM ent WHERE kind='person'"),
            "groups": count("SELECT COUNT(*) FROM ent WHERE kind='group'"),
            "topics": count("SELECT COUNT(*) FROM ent WHERE kind='topic'"),
            "edges": count("SELECT COUNT(*) FROM edge WHERE valid_to=''"),
            "facts": count("SELECT COUNT(*) FROM fact WHERE valid_to=''"),
            "facts_owner": count("SELECT COUNT(*) FROM fact WHERE valid_to='' AND privacy='owner'"),
            "facts_secret": count("SELECT COUNT(*) FROM fact WHERE valid_to='' AND privacy='secret'"),
            "path": str(self.path),
            "size_kb": round(self.path.stat().st_size / 1024.0, 1) if self.path.exists() else 0.0,
        }


def _loads(raw: Any) -> dict[str, Any]:
    if isinstance(raw, dict):
        return dict(raw)
    try:
        data = json.loads(raw or "{}")
    except (TypeError, ValueError):
        return {}
    return data if isinstance(data, dict) else {}


def _display(row: Any) -> str:
    """给人看的名字：优先 `meta.display`（首次登记的名字），其次昵称表的第一项。

    群昵称会变（"25-软件工程-MX"这种），拿它当显示名会把"阿明"盖掉——
    2026-11-14 迁移时就踩过一次。
    """
    if row is None:
        return ""
    try:
        meta = _loads(row["meta"])
    except (TypeError, KeyError, IndexError):
        meta = {}
    if meta.get("display"):
        return str(meta["display"])
    name = str(row["name"] or "") if row["name"] is not None else ""
    return name.split("|")[0] if name else ""


_INSTANCES: dict[str, SocialGraph] = {}


def shared(data_dir: str | Path) -> SocialGraph:
    """同一个数据目录共用一个实例（SQLite 连接不要到处开）。"""
    key = str(Path(data_dir).resolve())
    graph = _INSTANCES.get(key)
    if graph is None:
        graph = SocialGraph(key)
        _INSTANCES[key] = graph
    return graph
