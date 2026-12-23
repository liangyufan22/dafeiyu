# -*- coding: utf-8 -*-
"""在真实浏览器窗口里玩 2048，并尽量像真人一样。

默认的 human 模式不是直接读网页内存里的棋盘，而是：
1. 先看屏幕截图（PIL 读像素，按官方 2048 的牌面颜色认牌）；
2. 把鼠标移到棋盘上、点一下窗口，像人先坐好；
3. 看一两秒再按键，按键有按住时长，落子后有反应时间；
4. 偶尔走一步不是最优的方向，偶尔停下来“想一下”；
5. 只有看不清牌面时才退回 DOM，并在记录里标明 vision-fallback。

浏览器里跑的是本地 vendor/2048-master（Gabriele Cirulli 原版，MIT），不依赖外网。
"""

from __future__ import annotations

import json
import logging
import random
import re
import time
from datetime import datetime
from io import BytesIO
from pathlib import Path
from typing import Any, Callable

from .play import _eval_2048, _slide
from . import safe_errors as _se  # 会说话（2026-11-15 第 15 批）

log = logging.getLogger(__name__)

PROJECT_ROOT = Path(__file__).resolve().parent.parent
GAME_HTML = PROJECT_ROOT / "vendor" / "2048-master" / "index.html"
SHOT_DIR = PROJECT_ROOT / "data" / "realplay"

_KEYS = {0: "ArrowLeft", 1: "ArrowDown", 2: "ArrowRight", 3: "ArrowUp"}

BOARD_RGB = (187, 173, 160)
EMPTY_RGB = (205, 193, 180)
TILE_COLORS: dict[tuple[int, int, int], int] = {
    (238, 228, 218): 2,
    (237, 224, 200): 4,
    (242, 177, 121): 8,
    (245, 149, 99): 16,
    (246, 124, 95): 32,
    (246, 94, 59): 64,
    (237, 207, 114): 128,
    (237, 204, 97): 256,
    (237, 200, 80): 512,
    (237, 197, 63): 1024,
    (237, 194, 46): 2048,
    (60, 58, 50): 4096,
}


def _as_int(value: Any, default: int) -> int:
    try:
        return int(value)
    except (TypeError, ValueError):
        return default


def _as_float(value: Any, default: float) -> float:
    try:
        return float(value)
    except (TypeError, ValueError):
        return default


def _as_bool(value: Any, default: bool) -> bool:
    if isinstance(value, bool):
        return value
    if isinstance(value, str):
        return value.strip().lower() in {"1", "true", "yes", "on"}
    return default


def _near(rgb: tuple[int, int, int], target: tuple[int, int, int], tol: int = 12) -> bool:
    return abs(rgb[0] - target[0]) + abs(rgb[1] - target[1]) + abs(rgb[2] - target[2]) <= tol * 3


def _classify(rgb: tuple[int, int, int]) -> int | None:
    if _near(rgb, EMPTY_RGB, 10):
        return 0
    best_value: int | None = None
    best_dist = 10 ** 9
    for color, value in TILE_COLORS.items():
        dist = abs(rgb[0] - color[0]) + abs(rgb[1] - color[1]) + abs(rgb[2] - color[2])
        if dist < best_dist:
            best_dist = dist
            best_value = value
    if best_dist <= 60:
        return best_value
    return None


def _find_board_box(png: bytes) -> tuple[int, int, int, int] | None:
    """在截图里找 2048 棋盘那块 #bbada0 的矩形。"""
    from PIL import Image

    image = Image.open(BytesIO(png)).convert("RGB")
    width, height = image.size
    pixels = image.load()
    min_x, min_y, max_x, max_y, hits = width, height, 0, 0, 0
    for y in range(0, height, 2):
        for x in range(0, width, 2):
            try:
                rgb = pixels[x, y]
            except Exception:
                continue
            if _near(rgb, BOARD_RGB, 8):
                hits += 1
                if x < min_x:
                    min_x = x
                if x > max_x:
                    max_x = x
                if y < min_y:
                    min_y = y
                if y > max_y:
                    max_y = y
    if hits < 800 or max_x - min_x < 300 or max_y - min_y < 300:
        return None
    return min_x, min_y, max_x, max_y


def _read_board(png: bytes, box: tuple[int, int, int, int] | None = None) -> list[list[int]] | None:
    """从截图认牌：只看每个格子四角的底色，不读 DOM。"""
    from PIL import Image

    image = Image.open(BytesIO(png)).convert("RGB")
    if box is None:
        box = _find_board_box(png)
    if not box:
        return None
    left, top, right, bottom = box
    board_w, board_h = right - left, bottom - top
    pad = max(10, int(round(board_w * 0.03)))
    gap = max(10, int(round(board_w * 0.03)))
    cell_w = (board_w - 2 * pad - 3 * gap) / 4.0
    cell_h = (board_h - 2 * pad - 3 * gap) / 4.0
    if cell_w < 30 or cell_h < 30:
        return None
    board: list[list[int]] = []
    pixels = image.load()
    for row in range(4):
        values: list[int] = []
        for col in range(4):
            cell_left = left + pad + col * (cell_w + gap)
            cell_top = top + pad + row * (cell_h + gap)
            sample_points = [
                (cell_left + 12, cell_top + 12),
                (cell_left + cell_w - 12, cell_top + 12),
                (cell_left + 12, cell_top + cell_h - 12),
                (cell_left + cell_w - 12, cell_top + cell_h - 12),
                (cell_left + cell_w / 2, cell_top + 12),
            ]
            votes: list[int] = []
            for sx, sy in sample_points:
                try:
                    rgb = pixels[int(sx), int(sy)]
                except Exception:
                    continue
                value = _classify(rgb)
                if value is not None:
                    votes.append(value)
            if not votes:
                return None
            # 票数最多的牌面；平票时取更常见的角，数字文字不会落在四角。
            value = max(set(votes), key=votes.count)
            values.append(value)
        board.append(values)
    return board


def _valid_moves(board: list[list[int]]) -> list[int]:
    moves: list[int] = []
    for direction in (0, 1, 2, 3):
        moved, _ = _slide(board, direction)
        if moved != board:
            moves.append(direction)
    return moves


def _best_move(board: list[list[int]]) -> int | None:
    best: tuple[float, int] | None = None
    for direction in (0, 1, 2, 3):
        moved, gained = _slide(board, direction)
        if moved == board:
            continue
        value = _eval_2048(moved) + gained
        if best is None or value > best[0]:
            best = (value, direction)
    return best[1] if best else None


def _human_move(
    board: list[list[int]],
    mistake_rate: float,
    previous: int | None = None,
    repeated: int = 0,
) -> int | None:
    moves = _valid_moves(board)
    if not moves:
        return None
    best = _best_move(board)
    if best is None:
        return random.choice(moves)
    # 真人不是每步都最优：偶尔随手走一个合法方向。
    if random.random() < max(0.0, min(0.5, mistake_rate)):
        return random.choice(moves)
    # 同一个方向连按三次以上，换一个合法方向，不然看起来像按住不放。
    if previous is not None and repeated >= 3:
        others = [d for d in moves if d != previous]
        if others:
            best_other = max(
                others,
                key=lambda d: (_eval_2048(_slide(board, d)[0]) + _slide(board, d)[1]),
            )
            return best_other
    # 次优也偶尔来一下，避免看起来像固定脚本。
    ranked: list[tuple[float, int]] = []
    for direction in moves:
        moved, gained = _slide(board, direction)
        ranked.append((_eval_2048(moved) + gained, direction))
    ranked.sort(reverse=True)
    if len(ranked) > 1 and random.random() < 0.12:
        return ranked[1][1]
    return best


def _rand_int(low: int, high: int) -> int:
    if high <= low:
        return low
    return random.randint(low, high)


def _read_state(page: Any) -> dict[str, Any]:
    return page.evaluate("() => window.__dshState()")


def _score_from_page(page: Any) -> int:
    try:
        # score-container 里会临时挂一个 score-addition 动画节点，
        # 直接 textContent 会把 "244" 和 "+36" 拼成 "24436"。只取第一个文本节点。
        text = page.evaluate(
            "() => { const el = document.querySelector('.score-container');"
            " return el ? (el.firstChild ? el.firstChild.textContent : el.textContent) : '0'; }"
        ) or "0"
        return int(re.sub(r"[^0-9]", "", str(text)) or 0)
    except Exception:
        return 0


def play_2048_visible(
    conf: dict[str, Any] | None = None,
    on_event: Callable[[str, dict[str, Any]], None] | None = None,
) -> dict[str, Any]:
    """打开真实浏览器窗口，像人一样看屏幕、点窗口、按方向键。

    on_event 只接游戏过程（ready/move），用来让桌宠同步动；它抛异常也不能
    影响这局游戏，所以每个回调都包一层。
    """
    cfg = dict(conf or {})

    def _emit(kind: str, data: dict[str, Any]) -> None:
        if not on_event:
            return
        try:
            on_event(kind, data)
        except Exception as exc:  # noqa: BLE001
            log.debug("真实游戏回调失败（不影响下棋）：%s", exc)
    if not GAME_HTML.exists():
        return {"ok": False, "error": "真实 2048 页面不存在，先检查 vendor/2048-master"}

    human = _as_bool(cfg.get("human"), True)
    vision = _as_bool(cfg.get("vision"), True)
    step_min = max(80, _as_int(cfg.get("reaction_min_ms"), 180))
    step_max = max(step_min, _as_int(cfg.get("reaction_max_ms"), 650))
    settle_min = max(80, _as_int(cfg.get("settle_min_ms"), 160))
    settle_max = max(settle_min, _as_int(cfg.get("settle_max_ms"), 320))
    hold_min = max(20, _as_int(cfg.get("hold_min_ms"), 55))
    hold_max = max(hold_min, _as_int(cfg.get("hold_max_ms"), 140))
    think_every_min = max(5, _as_int(cfg.get("think_every_min"), 25))
    think_every_max = max(think_every_min, _as_int(cfg.get("think_every_max"), 45))
    think_min = max(200, _as_int(cfg.get("think_min_ms"), 700))
    think_max = max(think_min, _as_int(cfg.get("think_max_ms"), 1600))
    mistake_rate = max(0.0, min(0.5, _as_float(cfg.get("mistake_rate"), 0.12)))
    max_turns = max(20, _as_int(cfg.get("max_turns"), 360))
    keep_open_ms = max(0, _as_int(cfg.get("keep_open_ms"), 1500))
    headless = _as_bool(cfg.get("headless"), False)
    best_before = max(0, _as_int(cfg.get("best_before"), 0))

    SHOT_DIR.mkdir(parents=True, exist_ok=True)
    started = datetime.now()
    stamp = started.strftime("%Y%m%d-%H%M%S")
    shot_path = SHOT_DIR / f"2048-{stamp}.png"
    trace_path = SHOT_DIR / f"2048-{stamp}.json"
    browser = None
    playwright = None
    moves: list[int] = []
    final_board: list[list[int]] | None = None
    perception = "screenshot" if vision else "dom"
    fallback = 0
    try:
        from playwright.sync_api import sync_playwright

        playwright = sync_playwright().start()
        browser = playwright.chromium.launch(
            headless=headless,
            args=[
                "--no-first-run",
                "--no-default-browser-check",
                f"--window-size={_as_int(cfg.get('window_width'), 900)},{_as_int(cfg.get('window_height'), 1000)}",
            ],
        )
        viewport = {
            "width": _as_int(cfg.get("window_width"), 900),
            "height": _as_int(cfg.get("window_height"), 1000),
        }
        page = browser.new_page(viewport=viewport)
        page.goto(GAME_HTML.as_uri(), wait_until="load", timeout=15000)
        page.wait_for_function("() => window.__dshReady === true", timeout=10000)
        page.bring_to_front()
        if human:
            try:
                page.evaluate(
                    "() => { const el = document.getElementById('dsh-live');"
                    " if (el) el.textContent = '大肥鱼 · 像真人一样玩'; }"
                )
            except Exception as exc:
                _se.handle("real_play.py::play_2048_visible::1", exc, level="silent")
        page.wait_for_timeout(_rand_int(500, 1100))
        page.evaluate("() => document.body.focus()")

        # 像人一样先把鼠标挪到棋盘上，点一下窗口再开始。
        try:
            box = page.locator(".game-container").bounding_box()
            if box:
                page.mouse.move(box["x"] + box["width"] / 2, box["y"] + box["height"] / 2, steps=_rand_int(8, 18))
                page.mouse.click(box["x"] + box["width"] / 2, box["y"] + box["height"] / 2)
                page.wait_for_timeout(_rand_int(200, 500))
        except Exception as exc:
            _se.handle("real_play.py::play_2048_visible::2", exc, level="silent")

        # 棋盘在屏幕上的位置从可见布局拿；牌面本身仍然只从截图认。
        board_box: tuple[int, int, int, int] | None = None
        try:
            grid_box = page.locator(".grid-container").bounding_box()
            if grid_box:
                board_box = (
                    int(grid_box["x"]),
                    int(grid_box["y"]),
                    int(grid_box["x"] + grid_box["width"]),
                    int(grid_box["y"] + grid_box["height"]),
                )
        except Exception:
            board_box = None
        if board_box is None:
            vision = False
            perception = "dom"
        turns = 0
        unchanged = 0
        prev_board: list[list[int]] | None = None
        prev_biggest = 0
        ready_sent = False
        next_think = _rand_int(think_every_min, think_every_max)
        last_direction: int | None = None
        repeat_direction = 0
        while turns < max_turns:
            state = _read_state(page)
            if state.get("over"):
                break
            if state.get("won") and not state.get("keepPlaying"):
                try:
                    page.click(".keep-playing-button", timeout=3000)
                    page.wait_for_timeout(_rand_int(300, 600))
                    continue
                except Exception:
                    break

            # 看一眼屏幕，像人一样有个“看”的动作。
            if human:
                page.wait_for_timeout(_rand_int(20, 70))
            board: list[list[int]] | None = None
            if vision and board_box is not None:
                w = board_box[2] - board_box[0]
                h = board_box[3] - board_box[1]
                clip = {"x": board_box[0], "y": board_box[1], "width": w, "height": h}
                png = page.screenshot(clip=clip, type="png")
                board = _read_board(png, (0, 0, w, h))
                if board is None:
                    fallback += 1
                    perception = "vision-fallback"
                    if human:
                        page.wait_for_timeout(_rand_int(60, 120))
                        png = page.screenshot(clip=clip, type="png")
                        board = _read_board(png, (0, 0, w, h))
                    if board is None:
                        board = _board_of(state)
            else:
                board = _board_of(state)

            if board is None:
                break
            if not ready_sent:
                ready_sent = True
                _emit("ready", {"board": board, "turns": turns, "score": int(state.get("score") or 0)})
            if prev_board is not None and board == prev_board:
                unchanged += 1
                if unchanged >= 3:
                    break
            else:
                unchanged = 0
            prev_board = board

            if human:
                direction = _human_move(board, mistake_rate, last_direction, repeat_direction)
            else:
                direction = _best_move(board)
            if direction is None:
                break
            if human:
                page.wait_for_timeout(_rand_int(step_min, step_max))
            hold = _rand_int(hold_min, hold_max)
            page.keyboard.press(_KEYS[direction], delay=hold)
            page.wait_for_timeout(_rand_int(settle_min, settle_max))
            if human:
                if turns + 1 >= next_think:
                    page.wait_for_timeout(_rand_int(think_min, think_max))
                    next_think = turns + 1 + _rand_int(think_every_min, think_every_max)
            if direction == last_direction:
                repeat_direction += 1
            else:
                repeat_direction = 1
                last_direction = direction
            moves.append(direction)
            turns += 1
            # 让桌宠同步这一拍：用滑行模拟算合并得分（与真实 2048 规则一致），
            # 不再额外读一次页面分数，避免给已经调过的节奏再加延迟。
            merged_board, gained = _slide(board, direction)
            biggest = max(max(row) for row in merged_board)
            empties = sum(1 for row in merged_board for value in row if not value)
            _emit("move", {
                "turns": turns,
                "score": int(state.get("score") or 0) + gained,
                "gained": gained,
                "biggest": biggest,
                "biggest_before": prev_biggest,
                "empty": empties,
                "direction": direction,
                "best_before": best_before,
            })
            prev_biggest = max(prev_biggest, biggest)

        final_state = _read_state(page)
        try:
            if vision and board_box is not None:
                w = board_box[2] - board_box[0]
                h = board_box[3] - board_box[1]
                clip = {"x": board_box[0], "y": board_box[1], "width": w, "height": h}
                png = page.screenshot(clip=clip, type="png")
                final_board = _read_board(png, (0, 0, w, h))
            if final_board is None:
                final_board = _board_of(final_state)
        except Exception:
            final_board = _board_of(final_state)
        biggest = max(max(row) for row in final_board) if final_board else 0
        score = _score_from_page(page)
        try:
            page.screenshot(path=str(shot_path), full_page=False)
        except Exception as exc:  # noqa: BLE001
            log.debug("真实游戏截图失败：%s", exc)
        if keep_open_ms:
            page.wait_for_timeout(keep_open_ms)
        trace = {
            "at": started.strftime("%Y-%m-%dT%H:%M:%S"),
            "mode": "real-browser-human" if human else "real-browser",
            "game": "2048",
            "score": score,
            "turns": turns,
            "biggest": biggest,
            "board": final_board,
            "moves": moves,
            "perception": perception,
            "vision_fallback": fallback,
            "human": human,
            "mistake_rate": mistake_rate,
            "screenshot": str(shot_path),
        }
        try:
            trace_path.write_text(json.dumps(trace, ensure_ascii=False, indent=2), encoding="utf-8")
        except OSError as exc:
            log.debug("真实游戏轨迹写入失败：%s", exc)
        return {
            "ok": True,
            "game": "2048",
            "score": score,
            "turns": turns,
            "detail": (f"像真人一样看屏幕，最大块 {biggest}" if human else f"真实浏览器，最大块 {biggest}"),
            "mode": "real-browser-human" if human else "real-browser",
            "screenshot": str(shot_path),
            "trace": str(trace_path),
        }
    except Exception as exc:  # noqa: BLE001 - 浏览器打不开不能连累主循环
        log.warning("真实浏览器玩 2048 失败：%s", exc)
        return {"ok": False, "error": f"真实浏览器 2048 失败：{exc}", "mode": "real-browser-human" if human else "real-browser"}
    finally:
        try:
            if browser is not None:
                browser.close()
        except Exception as exc:
            _se.handle("real_play.py::play_2048_visible::3", exc, level="silent")
        try:
            if playwright is not None:
                playwright.stop()
        except Exception as exc:
            _se.handle("real_play.py::play_2048_visible::4", exc, level="silent")
        time.sleep(0.05)


def _board_of(state: dict[str, Any]) -> list[list[int]]:
    raw = state.get("board") or []
    board = [[0, 0, 0, 0] for _ in range(4)]
    for row in range(min(4, len(raw))):
        for col in range(min(4, len(raw[row]))):
            try:
                board[row][col] = int(raw[row][col] or 0)
            except (TypeError, ValueError):
                board[row][col] = 0
    return board
