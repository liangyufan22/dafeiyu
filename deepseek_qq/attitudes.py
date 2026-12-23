"""对每个人的态度与火气：好感、耐心、反击强度、生气值。"""

from __future__ import annotations

import json
from datetime import datetime
from pathlib import Path
from . import safe_errors as _se  # 会说话（2026-11-15 第 15 批）

DEFAULTS = {
    "warmth": 0.55,
    "patience": 0.55,
    "sharpness": 0.5,
    "anger": 0,
}


class Attitudes:
    def __init__(self, data_dir: Path, owner_qq: int = 0):
        self.path = Path(data_dir) / "attitudes.json"
        self.owner_qq = int(owner_qq or 0)
        self.data = self._load()

    def _load(self) -> dict:
        try:
            raw = json.loads(self.path.read_text(encoding="utf-8"))
            if isinstance(raw, dict):
                raw.setdefault("people", {})
                return raw
        except (OSError, json.JSONDecodeError) as exc:
            _se.handle("attitudes.py::Attitudes._load::1", exc, level="log")
        return {"people": {}}

    def save(self) -> None:
        try:
            self.path.write_text(
                json.dumps(self.data, ensure_ascii=False, indent=2) + "\n",
                encoding="utf-8",
            )
        except OSError as exc:
            _se.handle("attitudes.py::Attitudes.save::1", exc, level="log")

    def _defaults(self, qq: int) -> dict:
        if qq == self.owner_qq:
            return {"warmth": 0.95, "patience": 0.8, "sharpness": 0.2, "anger": 0}
        return dict(DEFAULTS)

    def get(self, qq: int, name: str = "") -> dict:
        key = str(qq)
        entry = self.data["people"].setdefault(key, self._defaults(qq))
        for key_name, value in self._defaults(qq).items():
            entry.setdefault(key_name, value)
        if name:
            entry["name"] = name[:40]
        self._decay(entry)
        return entry

    def _decay(self, entry: dict) -> None:
        last = entry.get("last_anger_at")
        if not last:
            return
        try:
            dt = datetime.fromisoformat(last)
        except ValueError:
            return
        minutes = max(0, (datetime.now() - dt).total_seconds() / 60)
        if minutes <= 0:
            return
        drop = minutes * 0.12
        entry["anger"] = max(0, float(entry.get("anger", 0)) - drop)
        entry["last_anger_at"] = datetime.now().isoformat(timespec="seconds")

    def add_anger(self, qq: int, amount: float, name: str = "") -> float:
        entry = self.get(qq, name)
        entry["anger"] = min(100.0, max(0.0, float(entry.get("anger", 0)) + float(amount)))
        entry["last_anger_at"] = datetime.now().isoformat(timespec="seconds")
        entry["last_insult_at"] = datetime.now().isoformat(timespec="seconds")
        self.save()
        return entry["anger"]

    def note_silenced(self, qq: int, name: str = "") -> None:
        """被人赶过（"一边玩去""凑什么热闹"）：记一笔，下次对这人话少一点。

        不是记仇，是**学着看场合**：同一个群里他嫌你吵，就别再往他面前凑。
        """
        entry = self.get(qq, name)
        entry["silenced"] = int(entry.get("silenced", 0) or 0) + 1
        entry["last_silenced_at"] = datetime.now().isoformat(timespec="seconds")
        # 耐心降一点，但别一键拉黑（人也会改口）
        entry["patience"] = max(0.0, float(entry.get("patience", 0.6) or 0.6) - 0.05)
        self.save()

    def calm(self, qq: int, amount: float = 1.0) -> None:
        entry = self.get(qq)
        if float(entry.get("anger", 0) or 0) <= 0:
            return
        entry["anger"] = max(0.0, float(entry.get("anger", 0)) - abs(amount))
        self.save()

    def update(self, qq: int, patch: dict, name: str = "") -> dict:
        entry = self.get(qq, name)
        for key in ("warmth", "patience", "sharpness"):
            if key in patch:
                try:
                    entry[key] = max(0.0, min(1.0, float(patch[key])))
                except (TypeError, ValueError) as exc:
                    _se.handle("attitudes.py::Attitudes.update::1", exc, level="log")
        if "anger" in patch:
            try:
                entry["anger"] = max(0.0, min(100.0, float(patch["anger"])))
                entry["last_anger_at"] = datetime.now().isoformat(timespec="seconds")
            except (TypeError, ValueError) as exc:
                _se.handle("attitudes.py::Attitudes.update::2", exc, level="log")
        if "note" in patch:
            entry["note"] = str(patch["note"] or "")[:200]
        if name:
            entry["name"] = name[:40]
        self.save()
        return entry

    def all(self) -> dict:
        return self.data.get("people") or {}

    # ------------------------------------------------------------------ 变化与历史
    def shift(self, qq: int, patch: dict, name: str = "", reason: str = "") -> dict:
        """按增量改态度并记一笔历史（面板能看到"她为什么变冷了"）。

        `patch` 里是**增量**：warmth +0.03、patience -0.05、anger +4。
        """
        entry = self.get(qq, name)
        before = {k: float(entry.get(k, 0) or 0) for k in ("warmth", "patience", "sharpness", "anger")}
        if "warmth" in patch:
            entry["warmth"] = self._clamp(float(entry.get("warmth", 0.55)) + float(patch["warmth"]))
        if "patience" in patch:
            entry["patience"] = self._clamp(float(entry.get("patience", 0.55)) + float(patch["patience"]))
        if "sharpness" in patch:
            entry["sharpness"] = self._clamp(float(entry.get("sharpness", 0.5)) + float(patch["sharpness"]))
        if "anger" in patch:
            entry["anger"] = max(0.0, min(100.0, float(entry.get("anger", 0) or 0) + float(patch["anger"])))
            entry["last_anger_at"] = datetime.now().isoformat(timespec="seconds")
        if reason:
            entry["note"] = reason[:120]
        if name:
            entry["name"] = name[:40]
        after = {k: float(entry.get(k, 0) or 0) for k in before}
        changed = {k: round(after[k] - before[k], 3) for k in before if abs(after[k] - before[k]) > 1e-6}
        if changed:
            rows = list(self.data.get("history") or [])
            rows.append({"at": datetime.now().isoformat(timespec="seconds"), "qq": int(qq),
                         "name": name or entry.get("name") or "", "reason": reason[:80],
                         "delta": changed})
            self.data["history"] = rows[-60:]
            self.save()
        return entry

    def note_event(self, qq: int, kind: str, name: str = "", amount: float | None = None) -> dict:
        """把"发生了什么"翻译成态度变化。

        kind: reply（他回我了）/ ignore（我说话他没理）/ praise（被夸）/ insult（被骂）/
              rush（被催、被嫌烦）/ thanks（他道谢）/ apologize（他道歉）
        """
        table = {
            "reply": {"warmth": 0.02, "patience": 0.01},
            "ignore": {"warmth": -0.03, "patience": -0.05, "anger": 2.0},
            "praise": {"warmth": 0.05, "sharpness": -0.02, "anger": -3.0},
            "insult": {"warmth": -0.08, "patience": -0.10, "anger": 25.0},
            "rush": {"patience": -0.06, "anger": 6.0},
            "thanks": {"warmth": 0.04, "anger": -2.0},
            "apologize": {"patience": 0.06, "anger": -8.0},
        }
        patch = dict(table.get(str(kind), {}))
        if amount is not None and patch:
            key = "anger" if "anger" in patch else "warmth"
            patch[key] = float(amount) * (1 if key == "warmth" else 20.0)
        labels = {"reply": "他回我了", "ignore": "他没理我", "praise": "他夸我了",
                  "insult": "他骂我了", "rush": "他嫌我烦", "thanks": "他谢谢我",
                  "apologize": "他跟我道歉"}
        return self.shift(qq, patch, name=name, reason=labels.get(str(kind), str(kind)))

    def history(self, qq: int | None = None, limit: int = 20) -> list[dict]:
        rows = list(self.data.get("history") or [])
        if qq is not None:
            rows = [r for r in rows if int(r.get("qq") or 0) == int(qq)]
        return rows[-max(1, int(limit)):]

    def behavior_block(self, qq: int, persona: dict | None = None,
                       state: dict | None = None) -> str:
        """把态度变成**可执行的说法**（只有数字模型不会照着做）。

        以前只把好感 87/100 这种数值写进提示词，模型基本无视；
        现在直接告诉她"该怎么说话、说多长、要不要哄"。
        """
        eff = self.effective(qq, persona, state)
        warmth = float(eff.get("warmth", 0.55))
        patience = float(eff.get("patience", 0.55))
        sharpness = float(eff.get("sharpness", 0.5))
        anger = float(eff.get("anger", 0))
        lines: list[str] = []
        if anger >= 55:
            lines.append("你现在还在气头上：短句、语气冷，别撒娇也别解释太多，可以说「少来这套」这种话。")
        elif anger >= 25:
            lines.append("你有点不爽：别太热情，回得简短，不主动找话题。")
        if patience <= 0.25:
            lines.append("你对他耐心很低：两三句就结束，别追问、别反复解释、别说教。")
        elif patience <= 0.4:
            lines.append("耐心一般：回答到位就行，不用展开。")
        if warmth >= 0.8 and patience > 0.4:
            lines.append("你对他很软：可以主动接话、撒一点娇、多说两句自己的事。")
        elif warmth <= 0.3:
            lines.append("你现在对他有点淡：只回必要的话，别主动示好。")
        if sharpness >= 0.68 and anger < 25:
            lines.append("嘴有点毒但没生气：可以损他两句、开玩笑式地怼，别真伤人。")
        if not lines:
            return ""
        return "【照这个态度说话】" + "；".join(lines)

    @staticmethod
    def _clamp(value: float, low: float = 0.0, high: float = 1.0) -> float:
        return max(low, min(high, value))

    def effective(
        self,
        qq: int,
        persona: dict | None = None,
        state: dict | None = None,
    ) -> dict:
        """把单人的基础态度，叠加性格和此刻心情，得到实际生效值。"""
        base = self.get(qq)
        traits = (persona or {}).get("traits") or {}
        mood = (state or {}).get("mood") or {}
        human = (state or {}).get("human") or {}
        gentle = float(traits.get("温柔", 0.7))
        temper = float(traits.get("小脾气", 0.55))
        stubborn = float(traits.get("嘴硬", 0.6))
        empathy = float(traits.get("共情", 0.8))
        lively = float(traits.get("活泼", 0.95))
        assertive = float(traits.get("有主见", 0.85))
        valence = max(-1.0, min(1.0, float(mood.get("valence", 0.0))))
        energy = max(0.0, min(1.0, float(mood.get("energy", 0.5))))
        h_energy = max(0.0, min(1.0, float(human.get("energy", 0.6))))
        stress = max(0.0, min(1.0, float(human.get("stress", 0.2))))
        battery = max(0.0, min(1.0, float(human.get("social_battery", 0.7))))
        anger_base = max(0.0, min(100.0, float(base.get("anger", 0))))

        warmth = float(base.get("warmth", 0.55))
        base_warmth = warmth
        warmth *= 0.65 + 0.35 * gentle
        warmth += 0.08 * valence + 0.04 * (lively - 0.5)
        warmth *= 0.9 + 0.15 * battery
        # 身份层要稳：心情/体力可以改变表现，但不能把一个人整体换掉
        warmth = max(base_warmth - 0.25, min(base_warmth + 0.25, warmth))
        warmth = self._clamp(warmth)

        patience = float(base.get("patience", 0.55))
        base_patience = patience
        patience *= 0.6 + 0.25 * gentle + 0.15 * empathy
        patience *= 0.75 + 0.35 * energy
        patience *= 1 + 0.12 * valence
        patience *= 0.8 + 0.25 * h_energy - 0.25 * stress
        patience = max(base_patience - 0.3, min(base_patience + 0.3, patience))
        patience = self._clamp(patience)

        sharpness = float(base.get("sharpness", 0.5))
        base_sharpness = sharpness
        sharpness *= 0.6 + 0.4 * assertive
        sharpness += 0.12 * temper + 0.08 * max(0.0, -valence)
        sharpness += 0.08 * anger_base / 100
        sharpness += 0.04 * stubborn
        sharpness += 0.12 * stress + 0.08 * (1 - h_energy)
        sharpness = max(base_sharpness - 0.3, min(base_sharpness + 0.3, sharpness))
        sharpness = self._clamp(sharpness)

        anger = anger_base
        anger += 8.0 * temper * (1 - 0.5 * gentle)
        anger += 5.0 * max(0.0, -valence)
        anger -= 4.0 * max(0.0, valence)
        anger -= 3.0 * energy
        anger += 12.0 * stress + 8.0 * (1 - battery) - 3.0 * h_energy
        anger = max(0.0, min(100.0, anger))

        return {
            "warmth": warmth,
            "patience": patience,
            "sharpness": sharpness,
            "anger": anger,
            "base": {
                "warmth": float(base.get("warmth", 0.55)),
                "patience": float(base.get("patience", 0.55)),
                "sharpness": float(base.get("sharpness", 0.5)),
                "anger": anger_base,
            },
            "mood": {
                "label": str(mood.get("label") or "平静"),
                "valence": valence,
                "energy": energy,
            },
            "human": {
                "energy": h_energy,
                "stress": stress,
                "social_battery": battery,
            },
            "traits": {
                "温柔": gentle,
                "小脾气": temper,
                "嘴硬": stubborn,
                "共情": empathy,
                "活泼": lively,
                "有主见": assertive,
            },
        }

    def prompt_text(
        self,
        qq: int,
        name: str = "",
        persona: dict | None = None,
        state: dict | None = None,
    ) -> str:
        entry = self.get(qq, name)
        eff = self.effective(qq, persona, state)
        base = eff["base"]
        warmth = int(eff["warmth"] * 100)
        patience = int(eff["patience"] * 100)
        sharpness = int(eff["sharpness"] * 100)
        anger = int(eff["anger"])
        recent_insult = False
        try:
            if entry.get("last_insult_at"):
                dt = datetime.fromisoformat(str(entry["last_insult_at"]))
                recent_insult = (datetime.now() - dt).total_seconds() < 15 * 60
        except ValueError as exc:
            _se.handle("attitudes.py::Attitudes.prompt_text::1", exc, level="log")
        label = name or entry.get("name") or str(qq)
        mood = eff["mood"]
        human = eff["human"]
        traits = eff["traits"]
        lines = [
            f"【你现在的态度】对{label}：好感 {warmth}/100，耐心 {patience}/100，"
            f"反击强度 {sharpness}/100，火气 {anger}/100。"
            f"（基础 {int(base['warmth']*100)}/{int(base['patience']*100)}/"
            f"{int(base['sharpness']*100)}/{int(base['anger'])}）",
            f"【此刻心情】{mood['label']}（心情 {mood['valence']:+.2f}，精力 {mood['energy']:.2f}）。"
            f"【身体状态】精力 {human['energy']:.2f}、压力 {human['stress']:.2f}、"
            f"社交电量 {human['social_battery']:.2f}。"
            f"【性格底子】温柔 {int(traits['温柔']*100)}、小脾气 {int(traits['小脾气']*100)}、"
            f"共情 {int(traits['共情']*100)}、嘴硬 {int(traits['嘴硬']*100)}、"
            f"有主见 {int(traits['有主见']*100)}。",
        ]
        if human["energy"] <= 0.3 or human["social_battery"] <= 0.25:
            lines.append("你很累、社交电量也低，回复短一点、慢一点，别硬撑长篇。")
        if human["stress"] >= 0.65:
            lines.append("你现在压力大，容易烦，别装没事，语气可以更直接。")
        if anger >= 55:
            lines.append("你还在气头上，别装没事，语气可以冷、冲，短句为主。")
        elif anger >= 25:
            lines.append("你有点不爽，别太热情，但也别主动挑事。")
        if patience <= 30:
            lines.append("你对他耐心很低，不想听废话，别反复哄。")
        if warmth >= 75:
            lines.append("你对他比对别人软一点，愿意多给一点耐心。")
        if recent_insult or sharpness >= 60 or anger >= 55:
            lines.append(
                "【被冒犯时】你不是任人骂的客服。对方骂你/羞辱你时，别道歉、别顺着，"
                "短句怼回去；火气高可以带“靠/他妈的/少来这套/滚”这类脏话。"
                "只回击对方本人，不骂家人、不歧视、不威胁、不刷屏；对方好好说话就收。"
            )
        else:
            lines.append("【别主动攻击】没人惹你就正常聊，不要为了显得凶而骂人。")
        return "\n".join(lines)
