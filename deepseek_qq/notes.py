"""笔记页——一页一个 markdown，存在 data/notes/ 下。"""

import re
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
ILLEGAL = re.compile(r'[\\/:*?"<>|\r\n\t]+')


def safe_name(title):
    name = ILLEGAL.sub("-", str(title or "")).strip().strip(".")
    name = re.sub(r"\s+", " ", name)
    return (name or "未命名笔记")[:80]


class NotesStore:
    def __init__(self, root=None):
        self.root = Path(root) if root else (ROOT / "data" / "notes")

    def ensure(self):
        self.root.mkdir(parents=True, exist_ok=True)
        return self.root

    def path_of(self, title):
        return self.root / (safe_name(title) + ".md")

    def write_page(self, title, lines, intro=""):
        self.ensure()
        items = [str(x).strip() for x in lines if str(x).strip()]
        buf = ["# " + title, ""]
        if intro:
            buf += [intro.strip(), ""]
        buf += ["> 更新于 " + time.strftime("%Y-%m-%d %H:%M"), ""]
        for it in items:
            buf.append(it if it[:1] in "-*#|" else "- " + it)
        buf.append("")
        p = self.path_of(title)
        p.write_text("\n".join(buf), encoding="utf-8")
        return p

    def read_page(self, title):
        p = self.path_of(title)
        return p.read_text(encoding="utf-8") if p.exists() else ""

    def list_pages(self):
        if not self.root.exists():
            return []
        out = []
        for p in sorted(self.root.glob("*.md")):
            try:
                txt = p.read_text(encoding="utf-8")
            except Exception:
                txt = ""
            out.append({
                "title": p.stem,
                "path": str(p),
                "mtime": p.stat().st_mtime,
                "lines": len(txt.splitlines()),
            })
        out.sort(key=lambda x: -x["mtime"])
        return out

    def delete_page(self, title):
        p = self.path_of(title)
        if p.exists():
            p.unlink()
            return True
        return False
