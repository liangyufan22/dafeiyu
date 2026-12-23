# -*- coding: utf-8 -*-
"""她自己的小游戏：全本地逻辑，**一个 token 都不花**。

为什么要有这个：她不只是个会回话的东西，闲着的时候也该有点自己的事干。
这些游戏的下法和"脑子"全在代码里（贪心/二分/宽搜），调模型是零次。
成绩记在 data/play.jsonl，她翻旧账的时候能说"我上次那条蛇吃了 23 颗"。
"""

from __future__ import annotations

import json
import logging
import random
from datetime import datetime
from pathlib import Path
from typing import Any, Callable
from . import safe_errors as _se  # 会说话（2026-11-15 第 15 批）

log = logging.getLogger(__name__)

DEFAULTS = {
    "enabled": True,
    "per_day": 4,          # 一天最多自己玩几局
    "keep": 400,           # 账本最多留多少行
    "max_turns": 1200,     # 单局步数上限（防止卡死）
    "mention_hours": 6.0,  # 多久之内可以拿它当话题
    "real": {
        "enabled": False,
        "games": ["2048"],
        "only": False,
        "headless": False,
        "human": True,
        "vision": True,
        "max_turns": 360,
        "reaction_min_ms": 120,
        "reaction_max_ms": 320,
        "settle_min_ms": 70,
        "settle_max_ms": 160,
        "hold_min_ms": 45,
        "hold_max_ms": 100,
        "think_every_min": 30,
        "think_every_max": 55,
        "think_min_ms": 500,
        "think_max_ms": 1100,
        "mistake_rate": 0.12,
        "keep_open_ms": 1500,
        "fallback_local": True,
        "window_width": 900,
        "window_height": 1000,
    },
}

# ── 2048 ──────────────────────────────────────────────────────────────
POSW = (
    (15, 14, 13, 12),
    (8, 9, 10, 11),
    (7, 6, 5, 4),
    (0, 1, 2, 3),
)


def _empty4() -> list[list[int]]:
    return [[0, 0, 0, 0] for _ in range(4)]


def _slide_row(row: list[int]) -> tuple[list[int], int]:
    """往左滑一行，返回（新行，得分）。"""
    tiles = [v for v in row if v]
    out: list[int] = []
    gained = 0
    index = 0
    while index < len(tiles):
        if index + 1 < len(tiles) and tiles[index] == tiles[index + 1]:
            merged = tiles[index] * 2
            out.append(merged)
            gained += merged
            index += 2
        else:
            out.append(tiles[index])
            index += 1
    out += [0] * (4 - len(out))
    return out, gained


def _rotate(board: list[list[int]], times: int) -> list[list[int]]:
    """把棋盘顺时针转 times 次（用来复用"往左滑"）。"""
    result = [row[:] for row in board]
    for _ in range(times % 4):
        result = [[result[3 - col][row] for col in range(4)] for row in range(4)]
    return result


def _slide(board: list[list[int]], direction: int) -> tuple[list[list[int]], int]:
    """direction: 0 左 1 上 2 右 3 下。"""
    rotated = _rotate(board, direction)
    out: list[list[int]] = []
    gained = 0
    for row in rotated:
        new_row, score = _slide_row(row)
        out.append(new_row)
        gained += score
    return _rotate(out, (4 - direction) % 4), gained


def _spawn(board: list[list[int]], rng: random.Random) -> bool:
    empties = [(r, c) for r in range(4) for c in range(4) if not board[r][c]]
    if not empties:
        return False
    row, col = rng.choice(empties)
    board[row][col] = 2 if rng.random() < 0.9 else 4
    return True


def _eval_2048(board: list[list[int]]) -> float:
    score = 0.0
    for row in range(4):
        for col in range(4):
            value = board[row][col]
            if value:
                score += POSW[row][col] * (value.bit_length() - 1) ** 2
    return score


def play_2048(rng: random.Random, max_turns: int = 1200) -> dict[str, Any]:
    board = _empty4()
    _spawn(board, rng)
    _spawn(board, rng)
    score = 0
    turns = 0
    while turns < max_turns:
        best: tuple[float, int, list[list[int]], int] | None = None
        for direction in (0, 1, 2, 3):
            moved, gained = _slide(board, direction)
            if moved == board:
                continue
            value = _eval_2048(moved) + gained
            if best is None or value > best[0]:
                best = (value, direction, moved, gained)
        if best is None:
            break
        _, _, board, gained = best
        score += gained
        turns += 1
        _spawn(board, rng)
    biggest = max(max(row) for row in board)
    return {
        "game": "2048",
        "score": score,
        "turns": turns,
        "detail": f"最大块 {biggest}",
        "board": board,
    }


# ── 猜数字 ────────────────────────────────────────────────────────────
def play_guess(rng: random.Random, low: int = 1, high: int = 100) -> dict[str, Any]:
    secret = rng.randint(low, high)
    lo, hi = low, high
    tries = 0
    while lo <= hi:
        guess = (lo + hi) // 2
        tries += 1
        if guess == secret:
            break
        if guess < secret:
            lo = guess + 1
        else:
            hi = guess - 1
    score = max(10, 70 - tries * 6)
    return {
        "game": "猜数字",
        "score": score,
        "turns": tries,
        "detail": f"答案是 {secret}，猜了 {tries} 次",
    }


# ── 贪吃蛇 ────────────────────────────────────────────────────────────
def _bfs_step(grid: int, head: tuple[int, int], food: tuple[int, int], body: set[tuple[int, int]]) -> tuple[int, int] | None:
    """从蛇头到食物找一条最短的路，回第一步。"""
    from collections import deque

    start = head
    queue: deque[tuple[tuple[int, int], tuple[int, int] | None]] = deque([(start, None)])
    seen = {start}
    blocked = set(body)
    blocked.discard(head)
    while queue:
        (row, col), first = queue.popleft()
        for dr, dc in ((0, 1), (1, 0), (0, -1), (-1, 0)):
            nxt = (row + dr, col + dc)
            if not (0 <= nxt[0] < grid and 0 <= nxt[1] < grid):
                continue
            if nxt in seen:
                continue
            if nxt in blocked and nxt != food:
                continue
            seen.add(nxt)
            step = first or nxt
            if nxt == food:
                return step
            queue.append((nxt, step))
    return None


def play_snake(rng: random.Random, grid: int = 12, max_turns: int = 400) -> dict[str, Any]:
    head = (grid // 2, grid // 2)
    body: list[tuple[int, int]] = [head, (head[0], head[1] - 1), (head[0], head[1] - 2)]
    cells = {(r, c) for r in range(grid) for c in range(grid)}
    free = sorted(cells - set(body))
    food = rng.choice(free) if free else head
    eaten = 0
    turns = 0
    while turns < max_turns:
        turns += 1
        step = _bfs_step(grid, head, food, set(body))
        if step is None:
            # 没路了就随便找个不撞自己的方向
            options = []
            for dr, dc in ((0, 1), (1, 0), (0, -1), (-1, 0)):
                nxt = (head[0] + dr, head[1] + dc)
                if 0 <= nxt[0] < grid and 0 <= nxt[1] < grid and nxt not in body[:-1]:
                    options.append(nxt)
            if not options:
                break
            step = rng.choice(options)
        head = step
        if head == food:
            eaten += 1
            free = sorted(cells - set(body) - {head})
            if not free:
                break
            food = rng.choice(free)
        else:
            body.pop()
        body.insert(0, head)
        if head in body[1:]:
            break
    return {
        "game": "贪吃蛇",
        "score": eaten,
        "turns": turns,
        "detail": f"吃了 {eaten} 颗",
    }


# ── 翻牌 ──────────────────────────────────────────────────────────────
MEMORY_SYMBOLS = ("🐟", "🍚", "🌙", "⭐", "🫧", "🍡")


def play_memory(
    rng: random.Random,
    symbols: tuple[str, ...] = MEMORY_SYMBOLS,
    max_turns: int = 80,
) -> dict[str, Any]:
    deck = [sym for sym in symbols for _ in range(2)]
    rng.shuffle(deck)
    known: dict[int, str] = {}      # 位置 -> 已知的图案
    matched: set[int] = set()
    moves = 0
    while len(matched) < len(deck) and moves < max_turns:
        moves += 1
        left = [i for i in range(len(deck)) if i not in matched]
        # 先看有没有已知的一对
        pair = None
        for i in left:
            if i in known:
                for j in left:
                    if j > i and known.get(j) == known[i]:
                        pair = (i, j)
                        break
            if pair:
                break
        if pair is None:
            unknown = [i for i in left if i not in known]
            if len(unknown) >= 2:
                a, b = unknown[0], unknown[1]
            elif len(unknown) == 1:
                a, b = unknown[0], next(i for i in left if i != unknown[0])
            else:
                a, b = left[0], left[1]
            known[a] = deck[a]
            known[b] = deck[b]
        else:
            a, b = pair
        if deck[a] == deck[b]:
            matched.update((a, b))
        # 错的那两张，记忆里留下，方便下次凑对
        for i in (a, b):
            known[i] = deck[i]
    score = max(10, 140 - 4 * max(0, moves - len(symbols)))
    return {
        "game": "翻牌",
        "score": score,
        "turns": moves,
        "detail": f"{len(matched) // 2}/{len(symbols)} 对，翻了 {moves} 次",
    }


GAMES: dict[str, Callable[..., dict[str, Any]]] = {
    "2048": play_2048,
    "猜数字": play_guess,
    "贪吃蛇": play_snake,
    "翻牌": play_memory,
}
SLOGANS = {
    "2048": ("把方块都挤到一边去了", "又叠出一层"),
    "猜数字": ("用二分法慢慢夹", "一次就夹中中间"),
    "贪吃蛇": ("尾巴越拖越长", "差点把自己绕死"),
    "翻牌": ("一张张记图案", "记性还派上用场了"),
}


# ── 账本 ──────────────────────────────────────────────────────────────
def _conf(cfg: Any) -> dict[str, Any]:
    data = DEFAULTS.copy()
    raw: Any = {}
    if cfg is not None:
        try:
            if callable(cfg):
                raw = cfg()
            elif isinstance(cfg, dict):
                raw = cfg
            else:
                raw = cfg.get("bot.play", {}) or {}
        except Exception:  # noqa: BLE001
            raw = {}
    if isinstance(raw, dict):
        for key, value in raw.items():
            if key not in data:
                continue
            if isinstance(value, dict):
                merged = dict(data.get(key) or {})
                merged.update(value)
                data[key] = merged
                continue
            try:
                data[key] = int(value) if key != "mention_hours" else float(value)
            except (TypeError, ValueError):
                continue
    return data


class PlayBook:
    """她玩游戏的账本：多少局、最高多少、上次玩的是哪个。"""

    def __init__(self, data_dir: str | Path, cfg: Any = None) -> None:
        self.dir = Path(data_dir)
        self.dir.mkdir(parents=True, exist_ok=True)
        self.path = self.dir / "play.jsonl"
        self._cfg = cfg
        self.rows: list[dict[str, Any]] = []
        self._load()

    # ── 存取 ──
    def _load(self) -> None:
        self.rows = []
        if not self.path.exists():
            return
        try:
            with open(self.path, encoding="utf-8", errors="replace") as handle:
                for line in handle:
                    line = line.strip()
                    if not line:
                        continue
                    try:
                        self.rows.append(json.loads(line))
                    except json.JSONDecodeError:
                        continue
        except OSError as exc:
            log.warning("读游戏账本失败：%s", exc)

    def conf(self) -> dict[str, Any]:
        return _conf(self._cfg)

    def enabled(self) -> bool:
        return bool(self.conf().get("enabled", True))

    def _append(self, entry: dict[str, Any]) -> None:
        self.rows.append(entry)
        keep = max(20, int(self.conf().get("keep", 400)))
        if len(self.rows) > keep:
            self.rows = self.rows[-keep:]
            try:
                with open(self.path, "w", encoding="utf-8") as handle:
                    for row in self.rows:
                        handle.write(json.dumps(row, ensure_ascii=False) + "\n")
                return
            except OSError as exc:
                log.warning("整理游戏账本失败：%s", exc)
        try:
            with open(self.path, "a", encoding="utf-8") as handle:
                handle.write(json.dumps(entry, ensure_ascii=False) + "\n")
        except OSError as exc:
            log.warning("写游戏账本失败：%s", exc)

    # ── 查询 ──
    def today_count(self, now: datetime | None = None) -> int:
        day = (now or datetime.now()).date().isoformat()
        return sum(1 for row in self.rows if str(row.get("at") or "")[:10] == day)

    def best(self, game: str) -> int:
        scores = [int(row.get("score") or 0) for row in self.rows if row.get("game") == game]
        return max(scores) if scores else 0

    def last(self, game: str = "") -> dict[str, Any] | None:
        for row in reversed(self.rows):
            if not game or row.get("game") == game:
                return row
        return None

    def stats(self) -> dict[str, Any]:
        by_game: dict[str, dict[str, Any]] = {}
        for row in self.rows:
            name = str(row.get("game") or "")
            if not name:
                continue
            item = by_game.setdefault(name, {"game": name, "plays": 0, "best": 0, "total": 0, "last_at": ""})
            item["plays"] += 1
            item["best"] = max(item["best"], int(row.get("score") or 0))
            item["total"] += int(row.get("score") or 0)
            item["last_at"] = str(row.get("at") or "")
        for item in by_game.values():
            item["avg"] = round(item["total"] / item["plays"], 1) if item["plays"] else 0
        return {
            "enabled": self.enabled(),
            "total": len(self.rows),
            "today": self.today_count(),
            "games": sorted(by_game.values(), key=lambda r: -r["plays"]),
            "recent": self.rows[-8:][::-1],
        }

    def recent_text(self, limit: int = 3) -> str:
        rows = self.rows[-limit:][::-1]
        if not rows:
            return ""
        parts = []
        for row in rows:
            parts.append(f"{row.get('game')} {row.get('score')} 分（{row.get('detail')}）")
        return "；".join(parts)

    # ── 玩 ──
    def pick_game(self, rng: random.Random | None = None) -> str:
        rng = rng or random.Random()
        names = [name for name in GAMES]
        last = self.last()
        if last and last.get("game") in names and len(names) > 1:
            names = [name for name in names if name != last["game"]]
        return rng.choice(names)

    def play_one(
        self,
        now: datetime | None = None,
        rng: random.Random | None = None,
        game: str = "",
    ) -> dict[str, Any]:
        """自己玩一局，记进账本。返回这一局的成绩（含新纪录标记）。"""
        conf = self.conf()
        if not conf.get("enabled", True):
            return {"ok": False, "error": "现在我关着，不玩"}
        rng = rng or random.Random()
        if game in GAMES:
            name = game
        else:
            real_conf = conf.get("real") or {}
            real_games = [str(x) for x in (real_conf.get("games") or [])]
            if bool(real_conf.get("enabled")) and bool(real_conf.get("only")) and real_games:
                name = real_games[0]
            else:
                name = self.pick_game(rng)
        previous = self.best(name)
        real_conf = conf.get("real") or {}
        real_games = [str(x) for x in (real_conf.get("games") or [])]
        use_real = bool(real_conf.get("enabled")) and name in real_games
        # 桌面实体：这一局开始时让 dsh-pet 进入“玩游戏”状态；真实窗口每一步再回报。
        pet = None
        try:
            from . import desktop_pet

            pet = desktop_pet.for_config(self._cfg)
            pet.game_start(name)
        except Exception as exc:  # noqa: BLE001
            log.debug("桌宠游戏开场失败（不影响玩）：%s", exc)
            pet = None
        try:
            if use_real:
                from .real_play import play_2048_visible

                real_conf = dict(real_conf)
                real_conf["best_before"] = previous
                result = play_2048_visible(real_conf, on_event=pet.game_event if pet else None)
                if not result.get("ok"):
                    if pet:
                        pet.game_event("error", {"error": str(result.get("error") or "")})
                    if not bool(real_conf.get("fallback_local", True)):
                        if pet:
                            try:
                                pet.game_end(name, {"ok": False, "error": str(result.get("error") or "")})
                            except Exception as exc:  # noqa: BLE001
                                _se.handle("play.py::PlayBook.play_one::1", exc, level="silent")
                        return {
                            "ok": False,
                            "error": str(result.get("error") or "真实浏览器这局没开成"),
                            "mode": "real-browser",
                        }
                    log.warning("真实浏览器没开成，改用本地引擎重玩一局：%s", result.get("error"))
                    import inspect

                    fn = GAMES[name]
                    accepted = inspect.signature(fn).parameters
                    kwargs = {}
                    if "max_turns" in accepted:
                        kwargs["max_turns"] = int(conf.get("max_turns", 1200))
                    result = fn(rng, **kwargs)
                    result["mode"] = "local-fallback"
            else:
                fn = GAMES[name]
                import inspect

                accepted = inspect.signature(fn).parameters
                kwargs = {}
                if "max_turns" in accepted:
                    kwargs["max_turns"] = int(conf.get("max_turns", 1200))
                result = fn(rng, **kwargs)
        except Exception as exc:  # noqa: BLE001 - 玩崩了不能连累她
            log.warning("玩 %s 时出错：%s", name, exc)
            if pet:
                try:
                    pet.game_end(name, {"ok": False, "error": str(exc)})
                except Exception as exc:  # noqa: BLE001
                    _se.handle("play.py::PlayBook.play_one::2", exc, level="silent")
            return {"ok": False, "error": f"{name} 这局玩崩了：{exc}"}
        now = now or datetime.now()
        entry = {
            "at": now.strftime("%Y-%m-%dT%H:%M:%S"),
            "day": now.date().isoformat(),
            "game": name,
            "score": int(result.get("score") or 0),
            "turns": int(result.get("turns") or 0),
            "detail": str(result.get("detail") or ""),
            "best_before": previous,
            "record": int(result.get("score") or 0) > previous,
            "mode": str(result.get("mode") or ("real-browser" if use_real else "local")),
        }
        if result.get("screenshot"):
            entry["screenshot"] = str(result.get("screenshot"))
        self._append(entry)
        out = dict(entry)
        out["ok"] = True
        if pet:
            try:
                pet.game_end(name, out)
            except Exception as exc:  # noqa: BLE001
                log.debug("桌宠游戏收尾失败（不影响账本）：%s", exc)
        return out

    def auto_play(
        self,
        now: datetime | None = None,
        rng: random.Random | None = None,
        rounds: int = 1,
    ) -> list[dict[str, Any]]:
        """闲置时自己玩几局，受一天几次的额度管着。"""
        conf = self.conf()
        if not conf.get("enabled", True):
            return []
        now = now or datetime.now()
        budget = int(conf.get("per_day", 4)) - self.today_count(now)
        if budget <= 0:
            return []
        real_conf = conf.get("real") or {}
        fixed_game = ""
        if bool(real_conf.get("enabled")) and bool(real_conf.get("only")):
            games = [str(x) for x in (real_conf.get("games") or [])]
            fixed_game = games[0] if games else ""
        played: list[dict[str, Any]] = []
        for _ in range(max(0, min(int(rounds), budget))):
            got = self.play_one(now, rng, game=fixed_game)
            if not got.get("ok"):
                break
            played.append(got)
        return played

    def line(self, entry: dict[str, Any]) -> str:
        """把一局成绩说成人话（给她聊天时顺手提一句用）。"""
        game = str(entry.get("game") or "")
        score = int(entry.get("score") or 0)
        detail = str(entry.get("detail") or "")
        slogan = SLOGANS.get(game, ("", ""))[0]
        head = f"刚玩了一局{game}" if game else "刚玩了一局"
        tail = "，破了自己的纪录" if entry.get("record") else ""
        pieces = [head]
        if slogan:
            pieces.append(f"，{slogan}")
        pieces.append(f"，{score} 分")
        if detail:
            pieces.append(f"（{detail}）")
        pieces.append(tail)
        return "".join(pieces).strip()