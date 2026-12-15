"""Offline checks for translation requests, cue alignment and season terminology."""

import json
import sys
import unittest
from pathlib import Path
from tempfile import TemporaryDirectory
from threading import Event
from unittest.mock import patch

import httpx

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from core import media_ai as ai
from core.season_translate import prepare_season_batch, translate_season


CFG = {"provider": "llm", "llm_base": "http://localhost/v1", "foreign_lang": "en"}


class AgentTests(unittest.TestCase):
    def setUp(self):
        self.requests = []
        self.replies = []

        def post(client, *, messages, **kwargs):
            data = json.loads(messages[1]["content"])
            self.requests.append((messages[0]["content"], data))
            if self.replies:
                reply = self.replies.pop(0)
                if isinstance(reply, Exception):
                    raise reply
            else:
                reply = {k: "已翻译" for k in data["target_lines"]}
            return json.dumps(reply, ensure_ascii=False)

        mock = patch.object(ai, "_post_chat_completion", side_effect=post)
        mock.start()
        self.addCleanup(mock.stop)

    def test_sampling_and_glossary_priority(self):
        rows = [{"en": f"Meet Jo at gate {i}."} for i in range(71)]
        rows[-1]["en"] = "Wait for Lennox and Jo!"
        glossary = ",".join([f"OtherName{i}=闲置{i}" for i in range(40)] + ["Jo=乔"])
        self.replies = [{
            "brief": ["invalid"],
            "glossary": {"JO": "错误", "Lennox": "伦诺克斯", "Invented": "虚构", "gate": ["门"]},
        }]
        learned = []
        ai.translate_subtitles(rows, config={**CFG, "glossary": glossary}, discovered_glossary_out=learned)
        self.assertEqual(len(self.requests), 5)
        scan = self.requests[0][1]
        self.assertEqual(len(set(scan["抽样台词"])), 36)
        self.assertEqual(scan["抽样台词"][0], rows[0]["en"])
        self.assertEqual(scan["抽样台词"][-1], rows[-1]["en"])
        self.assertEqual(scan["锁定译名"], {"Jo": "乔"})
        self.assertEqual(learned, [("Lennox", "伦诺克斯")])
        self.assertEqual(self.requests[1][1]["锁定译名"], {"Jo": "乔"})
        self.assertEqual(self.requests[-1][1]["锁定译名"], {"Jo": "乔", "Lennox": "伦诺克斯"})
        self.assertEqual(self.requests[-1][1]["剧情摘要"], "")

    def test_disjoint_retry_sees_accepted_translation_on_both_sides(self):
        rows = [{"en": s} for s in ("Who?", "My sister.", "Where?")]
        self.replies = [{"1": "我姐姐"}, {"0": "谁？", "2": "在哪？"}]
        result = ai.translate_subtitles(rows, config=CFG)
        self.assertEqual([row["zh"] for row in result], ["谁？", "我姐姐", "在哪？"])
        retry = self.requests[1][1]
        self.assertEqual(list(retry["target_lines"]), ["0", "2"])
        local = retry["local_context_readonly"]
        self.assertIn("我姐姐", local["0"]["next"][0])
        self.assertIn("我姐姐", local["2"]["prev"][-1])

    def test_scene_breaks_and_bilingual_gap(self):
        rows = [
            {"en": "Last scene.", "zh": "上一场", "end_ms": 1000},
            {"en": "Where?", "start_ms": 7000},
            {"en": "On the bus.", "zh": "在车上"},
            {"en": "Really?", "end_ms": 12000},
            {"en": "New scene.", "zh": "下一场", "start_ms": 19000},
        ]
        ai.translate_subtitles(rows, config=CFG)
        local = self.requests[0][1]["local_context_readonly"]
        self.assertEqual(local["0"]["prev"], [])
        self.assertEqual(local["1"]["next"], [])
        self.assertIn("在车上", local["0"]["next"][0])
        self.assertIn("在车上", local["1"]["prev"][-1])
        self.replies = [{"translation": "真的？"}]
        self.assertEqual(ai.translate_single_cue_with_context(rows, 3, config=CFG), "真的？")
        single = self.requests[-1][1]
        self.assertEqual(single["next_context_readonly"], [])
        self.assertEqual(len(single["prev_context_readonly"]), 2)

    def test_renumbered_response_does_not_shift_lines(self):
        self.replies = [{"1": "第一句", "2": "第二句"}, {"1": "再见", "0": "你好"}]
        result = ai.translate_subtitles([{"en": "Hello."}, {"en": "Bye."}], config=CFG)
        self.assertEqual([row["zh"] for row in result], ["你好", "再见"])
        self.assertIn("重新编号", self.requests[1][0])
        self.assertEqual(list(self.requests[1][1]["target_lines"]), ["0", "1"])

    def test_renumbered_sparse_retry_preserves_good_lines(self):
        rows = [{"en": s} for s in ("Yes.", "No.", "Go.", "Wait.")]
        self.replies = [
            {"0": "好", "2": "走"},
            {"0": "不行", "1": "等等"},
            {"1": "不行"},
            {"3": "等等"},
        ]
        result = ai.translate_subtitles(rows, config=CFG)
        self.assertEqual([row["zh"] for row in result], ["好", "不行", "走", "等等"])
        self.assertEqual([list(p["target_lines"]) for _, p in self.requests[1:]], [["1", "3"], ["1"], ["3"]])

    def test_single_retry_keeps_context_and_stops_after_second_failure(self):
        rows = [{"en": "First!"}, {"en": "- Yes! - No!"}]
        self.replies = [{"translation": "好"}, {"translation": "不好"}]
        result = ai.translate_single_cue_with_context(rows, 1, config=CFG)
        self.assertEqual(result, "")
        self.assertEqual(len(self.requests), 2)
        self.assertEqual(self.requests[0][1], self.requests[1][1])
        self.assertIn("同轴对话", self.requests[1][0])

    def test_target_language_fields_and_term_boundaries(self):
        self.replies = [{"0": {"zh": "回家吧", "en": "Let's go home."}}]
        self.assertEqual(ai.translate_texts_list(["回家吧"], "zh_to_en", CFG), ["Let's go home."])
        terms = ai.parse_glossary_pairs("Ann=安, François=弗朗索瓦, リン=凛, 도현=道贤")
        matched = ai._glossary_for_text(terms, "Anna, FRANÇOIS! リンさん 도현아")
        self.assertEqual(matched, {"François": "弗朗索瓦", "リン": "凛", "도현": "道贤"})
        self.assertEqual(ai._glossary_for_text(terms, "Anna, Annが来た"), {"Ann": "安"})

    def test_review_only_new_drafts_and_preserve_timing(self):
        rows = [
            {"en": "Hello.", "zh": "手工译文"},
            {"en": "Don't wait for Jo!", "start_ms": 1200, "end_ms": 3500},
            {"en": "Title", "motion": True},
            {"en": "Why?"},
        ]
        self.replies = [
            {"0": "等乔！", "1": "为什么？"},
            {"r4": None, "r2": {"revision": "别等乔！"}},
        ]
        stats, progress = {}, []
        cfg = {**CFG, "agent_mode": False, "review_mode": True, "glossary": "Jo=乔", "story_context": "末班车"}
        result = ai.translate_subtitles(rows, config=cfg, stats=stats, progress=lambda m, p: progress.append((m, p)))
        self.assertEqual(result, [rows[0], {**rows[1], "zh": "别等乔！"}, rows[2], {**rows[3], "zh": "为什么？"}])
        self.assertNotIn("zh", rows[1])
        self.assertEqual(stats, dict(translated=2, missing=0, reviewed=2, revised=1, review_skipped=0))
        prompt, payload = self.requests[1]
        self.assertIn("二次审校", prompt)
        self.assertEqual(list(payload["review_lines"]), ["r2", "r4"])
        self.assertEqual(payload["review_lines"]["r2"], dict(source=rows[1]["en"], draft="等乔！", duration_ms=2300))
        self.assertIn("手工译文", payload["local_context_readonly"]["r2"]["prev"][0])
        self.assertEqual(payload["锁定译名"], {"Jo": "乔"})
        self.assertEqual(payload["影片背景"], "末班车")
        self.assertTrue(any("审校" in m for m, _ in progress))
        self.assertEqual([p for _, p in progress], sorted(p for _, p in progress))
        # No extra call or stale review counters when disabled.
        ai.translate_subtitles(rows, config=CFG, stats=stats)
        self.assertEqual(len(self.requests), 3)
        self.assertEqual(stats, dict(translated=2, missing=0))

    def test_review_rejects_damaged_edits_and_keeps_missing_draft(self):
        rows = [{"en": line} for line in ("- Yes! - No!", "Wait 20 minutes.", "Hi Jo!", "Hello.", "Go!", "Why?")]
        drafts = ["- 好！ - 不！", "等20分钟", "你好乔！", "你好", "走！", "为什么？"]
        self.replies = [
            {str(i): line for i, line in enumerate(drafts)},
            {"r1": {"revision": "好！"}, "r2": {"revision": "等2分钟"}, "r3": {"revision": "你好小周！"},
             "r4": "OK", "r5": {"revision": "Go!"}},
        ]
        stats = {}
        result = ai.translate_subtitles(rows, config={**CFG, "review_mode": True, "glossary": "Jo=乔"}, stats=stats)
        self.assertEqual([row["zh"] for row in result], drafts)
        self.assertEqual(stats, dict(translated=6, missing=0, reviewed=0, revised=0, review_skipped=6))

    def test_review_failure_preserves_previous_batches_and_skips_more_calls(self):
        rows = [{"en": f"This is line {i}."} for i in range(40)]
        self.replies = [{str(i): "原译" for i in range(n)} for n in (18, 18, 4)]
        self.replies += [
            {"r1": {"revision": "修订稿"}, **{f"r{i}": None for i in range(2, 19)}},
            httpx.ReadTimeout("offline"),
        ]
        stats = {}
        result = ai.translate_subtitles(rows, config={**CFG, "agent_mode": False, "review_mode": True}, stats=stats)
        self.assertEqual(len(self.requests), 5)
        self.assertIn("原译", self.requests[3][1]["next_context_readonly"][0])
        self.assertEqual([r["zh"] for r in result], ["修订稿"] + ["原译"] * 39)
        self.assertEqual(stats, dict(translated=40, missing=0, reviewed=18, revised=1, review_skipped=22))

    def test_single_review_and_protocol_failure(self):
        cfg = {**CFG, "review_mode": True}
        stats = {}
        for reply, expected in [
            ({"r1": {"revision": "Don't go!"}}, "Don't go!"),
            ({"r2": {"revision": "Wrong row!"}}, "Go!"),
            ([], "Go!"),
            (ai.TranslationServiceError("offline"), "Go!"),
        ]:
            self.replies = [{"translation": "Go!"}, reply]
            out = ai.translate_single_cue_with_context([{"zh": "别走！"}], 0, "zh_to_en", cfg, stats=stats)
            self.assertEqual(out, expected)
            self.assertEqual(stats["revised"], int(expected != "Go!"))
            self.assertEqual(stats["review_skipped"], int(expected == "Go!"))

    def test_review_does_not_retranslate_missing_or_call_after_service_failure(self):
        cfg = {**CFG, "review_mode": True}
        rows = [{"en": "Hello."}, {"en": "Bye."}]
        stats = {}
        self.replies = [{"0": "你好"}, {}, {"r1": None}]
        ai.translate_subtitles(rows, config=cfg, stats=stats)
        self.assertEqual(list(self.requests[-1][1]["review_lines"]), ["r1"])
        self.assertEqual(stats, dict(translated=1, missing=1, reviewed=1, revised=0, review_skipped=0))
        self.replies = [{"0": "你好"}, ai.TranslationServiceError("offline")]
        ai.translate_subtitles(rows, config=cfg, stats=stats)
        self.assertEqual(len(self.requests), 5)
        self.assertEqual(stats["service_error"], "offline")
        self.assertEqual(stats["review_skipped"], 1)

    def test_season_saves_revisions_and_keeps_drafts_when_review_fails(self):
        with TemporaryDirectory() as tmp:
            root = Path(tmp)
            files = []
            for episode in (1, 2):
                path = root / f"Review.S01E{episode:02}.srt"
                path.write_text("1\n00:00:00,000 --> 00:00:02,000\nDon't go!\n", encoding="utf-8")
                files.append(str(path))
            self.replies = [
                {"0": "别走啊"}, httpx.ReadTimeout("offline"),
                {"0": "走吧"}, {"r1": {"revision": "别走"}},
            ]
            result = translate_season(
                prepare_season_batch(files)["files"], root, direction="en_to_zh", overwrite=False,
                metadata={}, config_for=lambda _: {**CFG, "review_mode": True},
                progress=lambda *_: None, stop=Event(),
            )
            first, second = result["files"]
            self.assertEqual([first["status"], second["status"]], ["done", "done"])
            self.assertEqual((first["review_skipped"], second["revised"]), (1, 1))
            self.assertIn("别走啊", Path(first["output"]).read_text("utf-8-sig"))
            self.assertIn("别走", Path(second["output"]).read_text("utf-8-sig"))

    def test_season_keeps_late_names_and_punctuation(self):
        with TemporaryDirectory() as tmp:
            root = Path(tmp)
            files = []
            for episode in (1, 2, 3):
                path = root / f"Series.S01E{episode:02}.srt"
                names = [f"Actor{i}" for i in range((episode - 1) * 25, episode * 25)]
                lines = [f"Meet {name}." for name in names] if episode < 3 else ["Find Actor49."]
                path.write_text("".join(
                    f"{i+1}\n00:00:{i:02},000 --> 00:00:{i+1:02},000\n{line}\n\n"
                    for i, line in enumerate(lines)
                ), encoding="utf-8")
                files.append(str(path))
            for offset in (0, 25):
                self.replies.append({"glossary": {f"Actor{i}": f"演员，{i}" for i in range(offset, offset + 25)}})
                for n in (18, 7):
                    self.replies.append({str(i): "见面吧" for i in range(n)})
            result = translate_season(
                prepare_season_batch(files)["files"], root, direction="en_to_zh", overwrite=False,
                metadata={}, config_for=lambda _: CFG, progress=lambda *_: None, stop=Event(),
            )
            self.assertEqual([f["status"] for f in result["files"]], ["done"] * 3)
            self.assertEqual(self.requests[-1][1]["锁定译名"], {"Actor49": "演员，49"})


if __name__ == "__main__":
    unittest.main()
