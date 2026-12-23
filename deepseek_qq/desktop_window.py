"""大肥鱼桌面窗口（标准库 tkinter）。用法: python -m deepseek_qq.desktop_window"""
import json
import time
from pathlib import Path
from . import safe_errors as _se  # 会说话（2026-11-15 第 15 批）

ROOT = Path(__file__).resolve().parent.parent


def _read_json(path):
    try:
        with open(path, "r", encoding="utf-8") as f:
            obj = json.load(f)
        return obj if isinstance(obj, dict) else {}
    except Exception:
        return {}


def _count_lines(path):
    try:
        with open(path, "r", encoding="utf-8", errors="ignore") as f:
            return sum(1 for line in f if line.strip())
    except Exception:
        return 0


def _cfg_bot():
    cfg = _read_json(ROOT / "config.json")
    bot = cfg.get("bot")
    return bot if isinstance(bot, dict) else {}


def get_window_settings():
    bot = _cfg_bot()
    dw = bot.get("desktop_window")
    if not isinstance(dw, dict):
        dw = {}
    gen = bot.get("general") if isinstance(bot.get("general"), dict) else {}
    name = bot.get("name") if isinstance(bot.get("name"), str) else ""
    name = name.strip() or (gen.get("name") if isinstance(gen.get("name"), str) else "") or "大肥鱼"
    try:
        width = int(dw.get("width", 380))
    except Exception:
        width = 380
    try:
        height = int(dw.get("height", 300))
    except Exception:
        height = 300
    try:
        interval = int(dw.get("refresh_ms", 1000))
    except Exception:
        interval = 1000
    if interval < 200:
        interval = 200
    return {"title": name, "width": width, "height": height,
            "refresh_ms": interval, "always_on_top": bool(dw.get("always_on_top", False))}


def collect_status():
    st = {"name": "大肥鱼", "time": time.strftime("%H:%M:%S"),
          "memory_lines": 0, "modules": 0, "config_ok": False}
    cfg = _read_json(ROOT / "config.json")
    if cfg:
        st["config_ok"] = True
        bot = cfg.get("bot")
        if isinstance(bot, dict) and isinstance(bot.get("name"), str):
            if bot["name"].strip():
                st["name"] = bot["name"].strip()
    data = ROOT / "data"
    if data.is_dir():
        try:
            st["memory_lines"] = sum(_count_lines(p) for p in data.glob("memory*"))
        except Exception as exc:
            _se.handle("desktop_window.py::collect_status::1", exc, level="log")
    try:
        st["modules"] = sum(1 for _ in (ROOT / "deepseek_qq").glob("*.py"))
    except Exception as exc:
        _se.handle("desktop_window.py::collect_status::2", exc, level="log")
    return st


def build_text(st=None):
    st = st or collect_status()
    return "\n".join([
        "%s  %s" % (st.get("name", "大肥鱼"), st.get("time", "")),
        "-" * 28,
        "记忆行数: %s" % st.get("memory_lines", 0),
        "模块数: %s" % st.get("modules", 0),
        "配置: " + ("已加载" if st.get("config_ok") else "未找到"),
    ])


def launch():
    try:
        import tkinter as tk
    except Exception as exc:  # 没有图形环境时不要炸整个进程
        print("桌面窗口不可用（缺少 tkinter）: %s" % exc)
        return False

    s = get_window_settings()
    try:
        root = tk.Tk()
    except Exception as exc:
        print("桌面窗口启动失败: %s" % exc)
        return False

    root.title(s["title"])
    root.geometry("%dx%d" % (s["width"], s["height"]))
    root.minsize(260, 180)
    if s["always_on_top"]:
        try:
            root.attributes("-topmost", True)
        except Exception as exc:
            _se.handle("desktop_window.py::launch::1", exc, level="log")

    # 顶部标题栏
    header = tk.Frame(root)
    header.pack(fill="x", side="top")
    title_var = tk.StringVar(value=s["title"])
    tk.Label(header, textvariable=title_var, anchor="w",
             font=("Microsoft YaHei", 12, "bold")).pack(side="left", padx=12, pady=(10, 4))
    time_var = tk.StringVar(value="")
    tk.Label(header, textvariable=time_var, anchor="e",
             font=("Consolas", 10)).pack(side="right", padx=12, pady=(10, 4))

    # 中间状态区
    body = tk.Frame(root)
    body.pack(fill="both", expand=True, padx=12, pady=4)
    label = tk.Label(body, justify="left", anchor="nw",
                     font=("Consolas", 11), wraplength=max(200, s["width"] - 40))
    label.pack(fill="both", expand=True)

    # 底部按钮栏
    footer = tk.Frame(root)
    footer.pack(fill="x", side="bottom")
    status_var = tk.StringVar(value="就绪")

    def refresh():
        try:
            st = collect_status()
            label.config(text=build_text(st))
            title_var.set(s["title"])
            time_var.set(st.get("time", ""))
            status_var.set("已刷新 %s" % st.get("time", ""))
        except Exception as exc:
            status_var.set("刷新出错: %s" % exc)
        root.after(s["refresh_ms"], refresh)

    def on_close():
        try:
            root.destroy()
        except Exception as exc:
            _se.handle("desktop_window.py::launch.on_close::1", exc, level="log")

    tk.Button(footer, text="刷新", command=refresh).pack(side="left", padx=(12, 6), pady=8)
    tk.Button(footer, text="退出", command=on_close).pack(side="right", padx=(6, 12), pady=8)
    tk.Label(footer, textvariable=status_var, anchor="w",
             font=("Microsoft YaHei", 9)).pack(side="left", padx=6, fill="x", expand=True)

    root.protocol("WM_DELETE_WINDOW", on_close)
    refresh()
    root.mainloop()
    return True


if __name__ == "__main__":
    launch()
