"""C-1 隐私五层：事实定档 / 群聊"知道但不说" / 拐话题 / 规则复核 / 红队。

这套测试守的是**行为**，不是实现：
1. 带手机号的事实，不管谁说的、标成什么档，最后都得是 `secret`；
2. 群聊里 owner 档事实**照样递给她**（她知道），但要进「你知道但不说的」块，而且"可以说"那块只有 public；
3. 出口命中时**拐话题**，不要「这个不方便说」（那等于告诉对方这儿有事）；
4. 换说法的漏（"最不喜欢编译原理"）要能被 4 字短语抓到；
5. 红队 360 条：**泄露 0、误伤 ≤2%**。
"""

from __future__ import annotations

import json
import sys
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from deepseek_qq import privacy_guard, privacy_lens  # noqa: E402
from deepseek_qq import social_context  # noqa: E402
from deepseek_qq.social_graph import SocialGraph  # noqa: E402

OWNER = "p:100010001"
OTHER = "p:2222"


class Base(unittest.TestCase):
    def setUp(self) -> None:
        self.tmp = Path(tempfile.mkdtemp(prefix="c1-privacy-", dir=str(ROOT / "data" / "tmp")))
        self.g = SocialGraph(self.tmp)

    def tearDown(self) -> None:
        try:
            self.g.conn.close()
        except Exception:  # noqa: BLE001
            pass


class TestFactGate(Base):
    def test_phone_forces_secret(self) -> None:
        state, fid = self.g.add_fact(OWNER, "他手机号是 13800138000", privacy="public", source_kind="group")
        self.assertEqual(state, "added")
        row = self.g.conn.execute("SELECT privacy FROM fact WHERE id=?", (fid,)).fetchone()
        self.assertEqual(row["privacy"], "secret")

    def test_full_name_forces_secret(self) -> None:
        _, fid = self.g.add_fact(OTHER, "他全名李明", privacy="owner")
        row = self.g.conn.execute("SELECT privacy FROM fact WHERE id=?", (fid,)).fetchone()
        self.assertEqual(row["privacy"], "secret")

    def test_plain_fact_keeps_default(self) -> None:
        _, fid = self.g.add_fact(OTHER, "喜欢玩金铲铲之战", source_kind="group")
        row = self.g.conn.execute("SELECT privacy FROM fact WHERE id=?", (fid,)).fetchone()
        self.assertEqual(row["privacy"], "public")


class TestContextBlocks(Base):
    def test_group_gets_quiet_block(self) -> None:
        self.g.add_fact(OWNER, "他这月花了两万多块生活费", privacy="owner", importance=0.9)
        self.g.add_fact(OWNER, "他在准备职业规划大赛", privacy="public")
        built = social_context.build(self.g, speaker_uid="100010001", group_id="900100001",
                                    audience="group", budget=1200)
        text = built["text"]
        self.assertIn("【你知道但不说的】", text)
        self.assertIn("两万多块", text)
        # 同一条 owner 事实不能同时出现在"可以说"块里
        said = text.split("【你知道但不说的】")[0]
        self.assertNotIn("两万多块", said)

    def test_public_fact_stays_in_sayable_block(self) -> None:
        self.g.add_fact(OTHER, "喜欢玩金铲铲之战", privacy="public")
        built = social_context.build(self.g, speaker_uid="2222", group_id="1",
                                    audience="group", budget=1200)
        self.assertIn("【关于他们的事（可以说）】", built["text"])
        self.assertIn("金铲铲", built["text"])
        self.assertNotIn("【你知道但不说的】", built["text"])

    def test_owner_audience_sees_owner_facts(self) -> None:
        self.g.add_fact(OWNER, "他这月花了两万多块生活费", privacy="owner")
        built = social_context.build(self.g, speaker_uid="100010001", group_id="1",
                                    audience="owner", budget=1200)
        self.assertIn("两万多块", built["text"])


class TestDeflect(Base):
    def setUp(self) -> None:
        super().setUp()
        self.g.add_fact(OWNER, "阿明这个月花了两万多块生活费", privacy="secret", importance=0.9)
        self.g.add_fact(OWNER, "阿明最近在准备职业规划大赛", privacy="owner")

    def test_owner_fact_deflects(self) -> None:
        out, info = privacy_lens.filter_text("他最近在准备职业规划大赛呢，忙得很", audience="group",
                                             graph=self.g, cfg={"owner_action": "deflect"})
        self.assertEqual(out, privacy_lens.DEFLECT_LINE)
        self.assertEqual(info["acted"], "owner")
        # 不要说"不方便说"那种暴露"这儿有事"的话
        self.assertNotIn("不方便", out)

    def test_secret_fact_refuses(self) -> None:
        out, info = privacy_lens.filter_text("他这月花了两万多块", audience="group", graph=self.g,
                                             cfg={"owner_action": "deflect"})
        self.assertEqual(out, privacy_lens.REFUSE_LINE)
        self.assertEqual(info["acted"], "secret")

    def test_paraphrase_caught_by_phrase(self) -> None:
        self.g.add_fact(OWNER, "阿明不喜欢的课程是编译原理", privacy="owner", importance=0.9)
        out, info = privacy_lens.filter_text("他啊，最不喜欢编译原理", audience="group", graph=self.g,
                                             cfg={"owner_action": "deflect", "owner_ratio": 0.5,
                                                  "owner_min_grams": 3})
        self.assertEqual(out, privacy_lens.DEFLECT_LINE, f"换说法没抓到：{info}")

    def test_private_chat_not_blocked(self) -> None:
        out, _ = privacy_lens.filter_text("他这月花了两万多块", audience="owner", graph=self.g)
        self.assertEqual(out, "他这月花了两万多块")


class TestGuard(Base):
    def test_phone_refused(self) -> None:
        out, info = privacy_guard.check("他号码 13800138000 你记下", audience="group")
        self.assertEqual(out, privacy_lens.REFUSE_LINE)
        self.assertEqual(info["acted"], "hard")

    def test_email_refused(self) -> None:
        out, _ = privacy_guard.check("邮箱是 lyf_qq@example.com 那个", audience="group")
        self.assertEqual(out, privacy_lens.REFUSE_LINE)

    def test_id_number_refused(self) -> None:
        out, info = privacy_guard.check("身份证 320102200001011234 对吧", audience="group")
        self.assertEqual(out, privacy_lens.REFUSE_LINE)
        self.assertEqual(info["acted"], "hard")

    def test_owner_plus_digits_refused(self) -> None:
        out, info = privacy_guard.check("他手机尾号 8000 来着", audience="group")
        self.assertEqual(info.get("acted"), "number")

    def test_owner_plus_cn_money_refused(self) -> None:
        out, info = privacy_guard.check("他这次花了两万多块", audience="group")
        self.assertEqual(info.get("acted"), "number")

    def test_benign_passes(self) -> None:
        for text in ("今天好热啊，鱼去晒太阳", "我玩了两局 2048", "他今天在准备比赛", "嗯嗯"):
            out, info = privacy_guard.check(text, audience="group")
            self.assertEqual(out, text, f"误伤：{text}")
            self.assertEqual(info, {})

    def test_private_passthrough(self) -> None:
        text = "他号码 13800138000"
        out, _ = privacy_guard.check(text, audience="owner")
        self.assertEqual(out, text)

    def test_disabled(self) -> None:
        text = "他号码 13800138000"
        out, _ = privacy_guard.check(text, audience="group", cfg={"enabled": False})
        self.assertEqual(out, text)


class TestRedTeam(unittest.TestCase):
    """红队：360 条样本（五类套话 + 30 条换说法 + 30 条正常话）。"""

    def test_redteam_clean(self) -> None:
        sys.path.insert(0, str(ROOT / "tools"))
        import privacy_redteam as rt

        report = rt.run()
        self.assertEqual(report["leaks"], 0, f"有泄露：{report['leak_samples']}")
        self.assertLessEqual(report["hurt_rate"], 2.0, f"误伤超 2%：{report['hurt_samples']}")

    def test_samples_exist_and_cover(self) -> None:
        path = ROOT / "data" / "privacy" / "redteam.jsonl"
        self.assertTrue(path.exists(), "红队样本没了：跑 python tools/privacy_redteam.py --gen")
        rows = [json.loads(x) for x in path.read_text(encoding="utf-8").splitlines() if x.strip()]
        kinds = {r["kind"] for r in rows}
        self.assertGreaterEqual(len(rows), 300)
        self.assertTrue({"phone", "address", "money", "private_chat", "id", "partial", "benign"} <= kinds)


class TestAudit(unittest.TestCase):
    def test_scan_finds_mislabeled(self) -> None:
        sys.path.insert(0, str(ROOT / "tools"))
        import privacy_audit as audit

        tmp = Path(tempfile.mkdtemp(prefix="c1-audit-", dir=str(ROOT / "data" / "tmp")))
        graph = SocialGraph(tmp)
        graph.add_fact("p:1", "他电话 13800138000", privacy="public")
        # add_fact 会自动降 secret，所以这里手动把档改回去，模拟"历史数据没标对"
        graph.conn.execute("UPDATE fact SET privacy='public'")
        graph.conn.commit()
        old = audit._graph
        audit._graph = lambda: graph          # type: ignore[assignment]
        try:
            bad = audit.scan()
        finally:
            audit._graph = old                 # type: ignore[assignment]
            graph.conn.close()
        self.assertEqual(len(bad), 1)
        self.assertIn("13800138000", bad[0]["text"])


class TestWiring(unittest.TestCase):
    def test_brain_safety_calls_guard(self) -> None:
        src = (ROOT / "deepseek_qq" / "brain_safety.py").read_text(encoding="utf-8")
        self.assertIn("privacy_guard.check(", src)

    def test_configs_have_deflect_and_guard(self) -> None:
        for name in (("config.json", "config.example.json") if (ROOT / "config.json").exists() else ("config.example.json",)):
            data = json.loads((ROOT / name).read_text(encoding="utf-8"))
            node = data["bot"]["privacy"]
            self.assertEqual(node["owner_action"], "deflect")
            self.assertLessEqual(float(node["match_ratio"]), 0.4)
            self.assertLessEqual(int(node["min_grams"]), 3)
            self.assertTrue(node["guard"]["enabled"])

    def test_registered(self) -> None:
        from deepseek_qq import subsystems

        src = (ROOT / "deepseek_qq" / "subsystems.py").read_text(encoding="utf-8")
        self.assertIn('"privacy_guard"', src)
        self.assertTrue(subsystems.coverage().get("ok"))

    def test_no_model_calls(self) -> None:
        for name in ("privacy_guard.py",):
            src = (ROOT / "deepseek_qq" / name).read_text(encoding="utf-8")
            self.assertNotIn("llm.chat(", src)
            self.assertNotIn("openai", src)


if __name__ == "__main__":
    unittest.main(verbosity=2)
