# -*- coding: utf-8 -*-
"""读文件 + 读图上的字。

底线：
- 群友发来的 docx/xlsx/pdf/txt，她得真读到里面的字，读不到就老实说没读到，
  不许"嗯嗯我看了"糊过去；
- 只发文件、没发文字的消息不能被整条丢掉（以前就是这样，她连"有个文件"都不知道）；
- 读图上的字走专门的"照抄"通道，不许把题目/报错念成"看起来像一个界面"。
"""

from __future__ import annotations

import base64
import io
import sys
import tempfile
from pathlib import Path
from types import SimpleNamespace

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

if hasattr(sys.stdout, "reconfigure"):
    sys.stdout.reconfigure(encoding="utf-8", errors="replace")

from deepseek_qq import office, onebot, vision  # noqa: E402
from deepseek_qq.brain_commands import BrainCommandsMixin  # noqa: E402
from deepseek_qq.brain_media import BrainMediaMixin  # noqa: E402
from deepseek_qq.onebot import MessageEvent  # noqa: E402

PASS = 0
FAIL = 0
OWNER = 100010001


def check(name: str, cond: bool, extra: str = "") -> None:
    global PASS, FAIL
    if cond:
        PASS += 1
        print(f"  PASS  {name}")
    else:
        FAIL += 1
        print(f"  FAIL  {name}  {extra}")


def png_bytes(size: tuple[int, int] = (60, 40), color=(20, 30, 40)) -> bytes:
    from PIL import Image

    buf = io.BytesIO()
    Image.new("RGB", size, color).save(buf, "PNG")
    return buf.getvalue()


class Cfg:
    def __init__(self, data_dir: Path, over: dict | None = None) -> None:
        self.data_dir = data_dir
        self.over = {k: v for k, v in (over or {}).items()}

    def get(self, dotted: str, default=None):
        if dotted in self.over:
            return self.over[dotted]
        return default


class FakeOneBot:
    def __init__(self) -> None:
        self.file_payload: dict = {}
        self.image_payload: dict = {}
        self.msg_payload: dict = {}
        self.image_segments: list[dict] = []
        self.files: list[dict] = []
        self.images: list[dict] = []
        self.msg_ids: list[str] = []

    def get_file(self, file=None, file_id=None, base64=False):
        self.files.append({"file": file, "file_id": file_id, "base64": base64})
        return dict(self.file_payload)

    def get_image(self, file=None, file_id=None):
        self.images.append({"file": file, "file_id": file_id})
        return dict(self.image_payload)

    def get_msg(self, message_id):
        self.msg_ids.append(str(message_id))
        return {"message": self.image_segments}


class FakeLLM:
    def __init__(self, reply: str = "") -> None:
        self.reply = reply
        self.prompts: list[str] = []

    def describe_image(self, data, prompt, mime="image/jpeg"):
        self.prompts.append(prompt)
        return self.reply


class FakeBrain(BrainMediaMixin, BrainCommandsMixin):
    def __init__(self, data_dir: Path, over: dict | None = None, llm: FakeLLM | None = None) -> None:
        self.cfg = Cfg(data_dir, over)
        self.onebot = FakeOneBot()
        self.llm = llm or FakeLLM("抄下来的字")
        self.store = SimpleNamespace(state={}, people=SimpleNamespace(observe=lambda *a, **k: None))

    def _is_owner(self, user_id: int) -> bool:
        return int(user_id or 0) == OWNER


def event(text: str = "", *, files: list | None = None, images: list | None = None,
          reply_id: str = "", group_id: int = 123) -> MessageEvent:
    return MessageEvent(
        user_id=OWNER,
        text=text,
        group_id=group_id or None,
        nickname="阿明",
        message_id="777",
        self_id=10000,
        files=list(files or []),
        images=list(images or []),
        reply_id=reply_id,
    )


def main() -> int:  # noqa: PLR0915
    tmp = Path(tempfile.mkdtemp(prefix="fileread_"))
    work = tmp / "docs"
    work.mkdir(parents=True, exist_ok=True)

    # ── 1. office.read 真能读出字
    print("[1] office.read")
    docx = office.make(
        {"type": "docx", "title": "周报", "sections": [
            {"heading": "本周", "paragraphs": ["第一段话"], "bullets": ["要点一", "要点二"]}]},
        work,
    )
    r = office.read(docx)
    check("docx 读得开", r.get("ok") is True, repr(r)[:80])
    check("docx 有段落", "第一段话" in r.get("text", ""))
    check("docx 有列表", "要点一" in r.get("text", "") and "要点二" in r.get("text", ""))
    check("docx 记了类型", r.get("kind") == "docx")

    xlsx = office.make(
        {"type": "xlsx", "title": "成绩", "sheets": [
            {"name": "本周", "header": ["科目", "时间"], "rows": [["高数", "周一"]]}]},
        work,
    )
    r = office.read(xlsx)
    check("xlsx 读得开", r.get("ok") is True)
    check("xlsx 有工作表名", "本周" in r.get("text", ""))
    check("xlsx 有单元格", "高数" in r.get("text", "") and "周一" in r.get("text", ""))

    pptx = office.make(
        {"type": "pptx", "title": "汇报", "slides": [{"title": "进展", "bullets": ["做完了 A", "还差 B"]}]},
        work,
    )
    r = office.read(pptx)
    check("pptx 读得开", r.get("ok") is True)
    check("pptx 有页文字", "做完了 A" in r.get("text", ""))

    txt = work / "note.txt"
    txt.write_text("今天心情不错\n想你", encoding="utf-8")
    r = office.read(txt)
    check("txt 原样读出", "今天心情不错" in r.get("text", ""))
    check("txt 换行还在", "\n" in r.get("text", ""))

    csv_path = work / "table.csv"
    csv_path.write_text("科目,时间\n高数,周一\n", encoding="utf-8-sig")  # Excel 那种带 BOM 的
    r = office.read(csv_path)
    check("csv 读得开", r.get("ok") is True and "高数" in r.get("text", ""))

    md = work / "a.md"
    md.write_text("# 标题\n正文", encoding="utf-8")
    check("md 认成文本", office.read(md).get("ok") is True)

    # 扩展名判定
    check("认得 docx", office.read_kind("报告.DOCX") == "docx")
    check("认得 pdf", office.read_kind("a.pdf") == "pdf")
    check("markdown 归到 md", office.read_kind("x.markdown") == "md")
    check("zip 不认", office.read_kind("a.zip") == "")
    check("没扩展名不认", office.read_kind("a") == "")

    # 错误路径
    r = office.read(work / "没有这个.docx")
    check("文件不存在说人话", r.get("ok") is False and "没找到" in r.get("error", ""))
    zip_path = work / "a.zip"
    zip_path.write_bytes(b"PK\x03\x04")
    r = office.read(zip_path)
    check("读不了说读不了", r.get("ok") is False and "读不了" in r.get("error", ""))
    empty = work / "空.txt"
    empty.write_text("", encoding="utf-8")
    r = office.read(empty)
    check("空文件明说", r.get("ok") is False and "空" in r.get("error", ""))
    bad_pdf = work / "坏.pdf"
    bad_pdf.write_bytes(b"%PDF-1.4 not really a pdf")
    r = office.read(bad_pdf)
    check("坏 pdf 不崩", r.get("ok") is False and bool(r.get("error")))
    blank = work / "白页.pdf"
    blank.write_bytes(b"%PDF-1.4\n%%EOF\n")
    r = office.read(blank)
    check("没字的 pdf 说没找到字", r.get("ok") is False)

    # 太大 / 截断
    big = work / "big.txt"
    big.write_text("字" * 5000, encoding="utf-8")
    old_max = office.READ_MAX_BYTES
    office.READ_MAX_BYTES = 1000
    r = office.read(big)
    office.READ_MAX_BYTES = old_max
    check("太大就不读", r.get("ok") is False and "太大" in r.get("error", ""))
    r = office.read(big, max_chars=50)
    check("超长会截断", r.get("ok") is True and r.get("truncated") is True)
    check("截断说还有多少", "后面还有" in r.get("text", ""))

    # read_hint 的人话
    hint = office.read_hint(docx)
    check("read_hint 带文件名", "周报" in hint)
    check("read_hint 带正文", "第一段话" in hint)
    hint = office.read_hint(work / "没有这个.docx")
    check("read_hint 读不到也说话", "没打开" in hint)

    # ── 2. onebot：文件段不再被丢掉
    print("[2] onebot 入站文件")
    payload = {
        "post_type": "message", "message_type": "group", "group_id": 1, "user_id": 2,
        "message_id": "9", "self_id": 1, "sender": {"nickname": "张三"},
        "message": [{"type": "file", "data": {"file": "报告.docx", "file_id": "abc", "file_size": 12}}],
    }
    ev = onebot.parse_event(payload)
    check("只发文件也有事件", ev is not None)
    check("有个[文件]占位", ev.text == "[文件]", repr(ev and ev.text))
    check("文件段收下来了", len(ev.files) == 1 and ev.files[0]["file"] == "报告.docx")
    check("文件 id 收下来了", ev.files[0].get("file_id") == "abc")

    payload["message"] = [{"type": "text", "data": {"text": "看看这个"}},
                          {"type": "file", "data": {"file": "a.pdf", "file_id": "f2"}}]
    ev = onebot.parse_event(payload)
    check("文字和文件都有", "看看这个" in ev.text and "[文件]" in ev.text)
    check("extract_text 认文件", "[文件]" in onebot.extract_text(payload["message"]))

    client = onebot.OneBotClient.__new__(onebot.OneBotClient)
    calls: list[tuple] = []
    client.call = lambda endpoint, params=None, timeout=0: (calls.append((endpoint, params)) or {"file": "/x/a.docx"})
    out = client.get_file(file_id="abc", base64=True)
    check("get_file 走接口", calls and calls[-1][0] == "get_file")
    check("get_file 带 file_id", calls[-1][1].get("file_id") == "abc")
    check("get_file 带 base64", calls[-1][1].get("base64") is True)
    check("get_file 回字典", out.get("file") == "/x/a.docx")
    client.call = lambda endpoint, params=None, timeout=0: (calls.append((endpoint, params)) or {"message": []})
    client.get_msg("12345")
    check("get_msg 走接口", calls[-1][0] == "get_msg")
    check("get_msg 的 id 转成数字", calls[-1][1].get("message_id") == 12345)
    check("_as_int 兜底非数字", onebot._as_int("abc") == "abc")

    # ── 3. brain_media：读文件接进事件
    print("[3] 她能读群友的文件")
    brain = FakeBrain(tmp / "media")
    brain.onebot.file_payload = {"base64": base64.b64encode(docx.read_bytes()).decode()}
    ev = event("[文件]", files=[{"file": "周报.docx", "file_id": "x1"}])
    brain._describe_event_file(ev)
    check("文件正文进了事件", "第一段话" in ev.text, ev.text[:60])
    check("说了是谁发的哪个文件", "周报.docx" in ev.text)
    check("去掉[文件]占位", "[文件]" not in ev.text)
    check("真去取了文件", brain.onebot.files and brain.onebot.files[-1]["file_id"] == "x1")

    ev = event("顺便说一句我在忙", files=[{"file": "周报.docx", "file_id": "x2"}])
    brain._describe_event_file(ev)
    check("他原话留着", "我在忙" in ev.text)
    check("文件也读到了", "第一段话" in ev.text)

    brain2 = FakeBrain(tmp / "media2", over={"bot.files.read": False})
    ev = event("[文件]", files=[{"file": "周报.docx"}])
    brain2._describe_event_file(ev)
    check("关掉就不读", ev.text == "[文件]")

    brain3 = FakeBrain(tmp / "media3")
    brain3.onebot.file_payload = {}
    ev = event("[文件]", files=[{"file": "拿到了吗.docx"}])
    brain3._describe_event_file(ev)
    check("取不到就说取不到", "没取到" in ev.text)

    brain4 = FakeBrain(tmp / "media4")
    zip_data = base64.b64encode(work.joinpath("a.zip").read_bytes()).decode()
    brain4.onebot.file_payload = {"base64": zip_data}
    ev = event("[文件]", files=[{"file": "压缩包.zip"}])
    brain4._describe_event_file(ev)
    check("读不了就说没打开", "没打开" in ev.text)

    brain5 = FakeBrain(tmp / "media5", over={"bot.files.max_chars": 30})
    brain5.onebot.file_payload = {"base64": base64.b64encode(big.read_bytes()).decode()}
    ev = event("[文件]", files=[{"file": "长文.txt"}])
    brain5._describe_event_file(ev)
    check("按配置截断", "后面还有" in ev.text)

    # ── 4. 读图上的字
    print("[4] 读图上的字")
    shot = work / "shot.png"
    shot.write_bytes(png_bytes())
    brain = FakeBrain(tmp / "ocr", llm=FakeLLM("第 1 行：报错\n第 2 行：重试"))
    ev = event("", images=[{"file": str(shot)}])
    text = brain._ocr_event(ev)
    check("抄出图上的字", "报错" in text and "重试" in text)
    check("用了照抄提示词", vision.OCR_PROMPT in brain.llm.prompts)
    reply = brain._cmd_read_text(event("", images=[{"file": str(shot)}]))
    check("/读字 回人话", "图上写的是" in reply and "报错" in reply)

    brain.llm = FakeLLM("没字")
    check("没字就当没字", brain._ocr_event(event("", images=[{"file": str(shot)}])) == "")
    out = brain._cmd_read_text(event("", images=[{"file": str(shot)}]))
    check("没字给她一句台阶", "没看出字" in out)

    out = brain._cmd_read_text(event("读字"))
    check("没图要图", "图呢" in out)
    out = brain._cmd_read_text(None)
    check("控制台里要图", "带图" in out)

    brain = FakeBrain(tmp / "ocr2", llm=FakeLLM("引用里的字"))
    brain.onebot.image_payload = {"base64": base64.b64encode(png_bytes()).decode()}
    brain.onebot.image_segments = [{"type": "image", "data": {"file": "abc.image", "file_id": "i9"}}]
    out = brain._cmd_read_text(event("读字", reply_id="555"))
    check("引用回复也能读", "引用里的字" in out, out[:60])
    check("真去取被引用的消息", brain.onebot.msg_ids == ["555"])
    check("真去取那张图", brain.onebot.images and brain.onebot.images[-1]["file_id"] == "i9")

    brain = FakeBrain(tmp / "ocr3", over={"bot.vision.enabled": False}, llm=FakeLLM("不该被调用"))
    check("视觉关掉就不读", brain._ocr_event(event("", images=[{"file": str(shot)}])) == "")

    # vision.read_text 自己
    llm = FakeLLM("第一行\n第二行")
    check("vision.read_text 抄字", "第一行" in vision.read_text(shot, llm))
    check("vision.read_text 认没字", vision.read_text(shot, FakeLLM("没字")) == "")
    long_text = "字" * 2000
    out = vision.read_text(shot, FakeLLM(long_text), max_chars=100)
    check("vision.read_text 会截断", len(out) <= 120 and out.endswith("……"))

    print()
    print(f"PASS {PASS} / FAIL {FAIL}")
    return 1 if FAIL else 0


if __name__ == "__main__":
    raise SystemExit(main())