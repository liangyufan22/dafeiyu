"""端到端自测：假 NapCat + 真机器人进程（Mock 模型）。

覆盖：签名校验、私聊回复、控制台 API、主动发送、发说说。

    python tests/e2e.py
"""

from __future__ import annotations

import hashlib
import hmac
import json
import shutil
import socket
import subprocess
import sys
import time
import urllib.error
import urllib.parse
import urllib.request
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "tests"))
from mock_napcat import MockNapCat  # noqa: E402

if hasattr(sys.stdout, "reconfigure"):
    sys.stdout.reconfigure(encoding="utf-8", errors="replace")
    sys.stderr.reconfigure(encoding="utf-8", errors="replace")

TMP = ROOT / "tests" / ".tmp"
SECRET = "test-secret-123"
OWNER = 10001


def free_port() -> int:
    with socket.socket() as sock:
        sock.bind(("127.0.0.1", 0))
        return sock.getsockname()[1]


def post_json(url: str, payload: dict, headers: dict | None = None) -> tuple[int, dict]:
    body = json.dumps(payload, ensure_ascii=False).encode("utf-8")
    req = urllib.request.Request(
        url,
        data=body,
        headers={"Content-Type": "application/json", **(headers or {})},
        method="POST",
    )
    try:
        with urllib.request.urlopen(req, timeout=15) as res:
            return res.status, _loads(res.read())
    except urllib.error.HTTPError as exc:
        return exc.code, _loads(exc.read())
    except (urllib.error.URLError, TimeoutError, ConnectionError):
        return 0, {}


def _loads(raw: bytes) -> dict:
    try:
        data = json.loads(raw.decode("utf-8") or "{}")
        return data if isinstance(data, dict) else {}
    except (json.JSONDecodeError, UnicodeDecodeError):
        return {}


def get_json(url: str) -> tuple[int, dict]:
    try:
        with urllib.request.urlopen(url, timeout=15) as res:
            return res.status, _loads(res.read())
    except urllib.error.HTTPError as exc:
        return exc.code, _loads(exc.read())
    except (urllib.error.URLError, TimeoutError, ConnectionError):
        return 0, {}


def wait_for(predicate, timeout: float = 15.0, interval: float = 0.2):
    deadline = time.time() + timeout
    while time.time() < deadline:
        value = predicate()
        if value:
            return value
        time.sleep(interval)
    return None


def main() -> int:
    failures: list[str] = []

    def check(name: str, ok: bool, detail: str = "") -> None:
        print(("  PASS  " if ok else "  FAIL  ") + name + (f"  [{detail}]" if detail and not ok else ""))
        if not ok:
            failures.append(name)

    if TMP.exists():
        shutil.rmtree(TMP)
    TMP.mkdir(parents=True)
    persona_copy = TMP / "persona.json"
    shutil.copyfile((ROOT / "persona.json" if (ROOT / "persona.json").exists() else ROOT / "persona.example.json"), persona_copy)

    napcat = MockNapCat().start()
    port = free_port()
    config = {
        "deepseek": {"api_key": ""},
        "onebot": {
            "api_base": napcat.base_url,
            "access_token": "",
            "webhook_secret": SECRET,
            "self_id": 10000,
        },
        "bot": {
            "host": "127.0.0.1",
            "port": port,
            "owner_qq": OWNER,
            "owner_name": "阿明",
            "data_dir": str(TMP / "data"),
            "persona_file": str(persona_copy),
            "proactive": {"enabled": False},
            "moments": {"enabled": True, "notify_owner": True},
            "humanize": {"enabled": False},
            "learning": {"enabled": False},
        },
    }
    config_path = TMP / "config.json"
    config_path.write_text(json.dumps(config, ensure_ascii=False, indent=2), encoding="utf-8")

    log_path = TMP / "bot.log"
    log_file = log_path.open("w", encoding="utf-8")
    env = dict(__import__("os").environ)
    env["PYTHONIOENCODING"] = "utf-8"
    proc = subprocess.Popen(
        [sys.executable, str(ROOT / "run.py"), "--config", str(config_path), "--mock-llm", "--no-scheduler"],
        cwd=str(ROOT),
        stdout=log_file,
        stderr=subprocess.STDOUT,
        env=env,
    )
    base = f"http://127.0.0.1:{port}"

    try:
        ready = wait_for(lambda: get_json(base + "/healthz")[0] == 200, timeout=20)
        check("机器人进程启动", bool(ready))
        if not ready:
            raise RuntimeError("机器人没起来")

        # 1. 正常私聊
        payload = {
            "post_type": "message",
            "message_type": "private",
            "sub_type": "friend",
            "self_id": 10000,
            "user_id": OWNER,
            "message_id": 9001,
            "message": [{"type": "text", "data": {"text": "在吗？今天加班到十点，眼睛都花了。"}}],
            "raw_message": "在吗？今天加班到十点，眼睛都花了。",
            "sender": {"nickname": "阿明"},
        }
        raw = json.dumps(payload, ensure_ascii=False).encode("utf-8")
        signature = "sha1=" + hmac.new(SECRET.encode(), raw, hashlib.sha1).hexdigest()
        status, _ = post_json(
            base + "/onebot",
            payload,
            {"X-Signature": signature},
        )
        check("上报接口接受合法签名", status == 200, str(status))
        reply = wait_for(lambda: napcat.state.private_messages[:1])
        check("私聊收到回复", bool(reply), json.dumps(napcat.state.private_messages, ensure_ascii=False))
        if reply:
            print(f"        她回复：{reply[0]['text']}")

        # 2. 错误签名
        bad_status, _ = post_json(
            base + "/onebot",
            {**payload, "message_id": 9002},
            {"X-Signature": "sha1=deadbeef"},
        )
        check("错误签名被拒绝", bad_status == 401, str(bad_status))

        # 3. 控制台手动发送
        before = len(napcat.state.private_messages)
        status, data = post_json(base + "/api/send", {"text": "这条是控制台发的"})
        check("控制台手动发送", status == 200 and data.get("ok") and len(napcat.state.private_messages) > before)

        # 4. 发说说
        status, data = post_json(base + "/api/moment", {})
        check("手动触发说说", status == 200 and data.get("ok"), json.dumps(data, ensure_ascii=False))
        posts = napcat.state.qzone_posts
        check("NapCat 收到说说", bool(posts), str(posts))
        if posts:
            check("说说内容非空", bool(posts[0]["content"]))
            print(f"        说说：{posts[0]['content']}")
        check("说说通知了主人", any("空间" in m["text"] for m in napcat.state.private_messages))

        # 5. 状态 & 历史
        status, status_data = get_json(base + "/api/status")
        check("状态接口", status == 200 and status_data.get("persona") == "大肥鱼")
        check("NapCat 连通状态", status_data.get("onebot", {}).get("reachable") is True)
        status, hist = get_json(base + "/api/history?limit=20")
        texts = [item.get("text") for item in hist.get("items", [])]
        roles = [item.get("role") for item in hist.get("items", [])]
        check("历史记录包含对话", "在吗？今天加班到十点，眼睛都花了。" in texts and "assistant" in roles)

        # 6. 试聊（不发送）
        before = len(napcat.state.private_messages)
        status, preview = post_json(base + "/api/test", {"text": "你到底是什么？"})
        check("试聊接口", status == 200 and preview.get("ok") and bool(preview.get("reply")))
        check("试聊不会发到 QQ", len(napcat.state.private_messages) == before)

        # 7. 人格保存
        status, persona = get_json(base + "/api/persona")
        p = persona.get("persona", {})
        p["relationship"] = "测试关系"
        req = urllib.request.Request(
            base + "/api/persona",
            data=json.dumps(p, ensure_ascii=False).encode(),
            headers={"Content-Type": "application/json"},
            method="PUT",
        )
        with urllib.request.urlopen(req, timeout=10) as res:
            saved = json.loads(res.read().decode())
        check("人格可保存", saved.get("ok") and saved["persona"]["relationship"] == "测试关系")

        # 8. 独立记忆库
        status, refl = post_json(base + "/api/memory/reflect", {})
        check("记忆整理接口", status == 200 and refl.get("changed"), json.dumps(refl, ensure_ascii=False))
        status, mem = get_json(base + "/api/memory")
        facts = mem.get("facts", [])
        check("事实入库", any("加班" in f.get("text", "") for f in facts), str(facts))
        check("档案生成", any(p.get("key") == "工作" for p in mem.get("profile", [])))
        check("经历生成", bool(mem.get("episodes")))
        check("日记生成", bool(mem.get("journal")))
        check("核心记忆", any("早点睡" in c.get("text", "") for c in mem.get("core", [])))
        check("记忆库独立存放", (TMP / "data" / "memory" / "facts.jsonl").exists())
        status, search = get_json(base + "/api/memory/search?q=" + urllib.parse.quote("加班"))
        check("记忆检索", any("加班" in r.get("text", "") for r in search.get("results", [])))
        status, again = post_json(base + "/api/memory/reflect", {})
        check("增量游标不重复总结", status == 200 and again.get("changed") is False, json.dumps(again))
        status, forget = post_json(base + "/api/memory/forget", {"keyword": "香菜"})
        check("删除记忆接口", status == 200)
    finally:
        proc.terminate()
        try:
            proc.wait(timeout=8)
        except subprocess.TimeoutExpired:
            proc.kill()
        log_file.close()
        napcat.stop()

    if failures:
        print("\n失败项：" + "、".join(failures))
        print(f"\n机器人日志：{log_path}")
        print(log_path.read_text(encoding="utf-8", errors="replace")[-4000:])
        return 1
    print("\n全部通过 [OK]")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
