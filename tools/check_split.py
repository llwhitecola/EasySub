"""Offline boundary checks for automatic splitting and the editor's split action."""
import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
from core import subtitles as sub


def cue(zh="", en="", duration=4200, **extra):
    return dict(id=1, start_ms=1000, end_ms=1000 + duration, zh=zh, en=en, **extra)


class SplitTests(unittest.TestCase):
    def split(self, row, **opts):
        rows, stats = sub.smart_split_long_subtitles([row], **opts)
        self.assertEqual(len(rows), 2, (rows, stats))
        a, b = rows
        self.assertEqual(a["start_ms"], row["start_ms"])
        self.assertEqual(b["end_ms"], row["end_ms"])
        self.assertLessEqual(a["end_ms"], b["start_ms"])
        for field in ("zh", "en"):
            self.assertEqual("".join(row[field].split()), "".join((a[field] + b[field]).split()))
        return a, b

    def test_initials(self):
        a, _ = self.split(cue(en="We spoke to Professor James A. Wilson about the results, and he agreed to review our work."))
        self.assertTrue(a["en"].endswith("results,"))

    def test_acronym_bilingual(self):
        a, b = self.split(cue("我们在美国大使馆外等了两个多小时，但是一直没人过来接我们。",
                              "We waited outside the U.S. embassy for over two hours, but nobody ever came to pick us up."))
        self.assertTrue(a["en"].endswith("hours,"))
        self.assertTrue(b["zh"].startswith("但是"))

    def test_proper_name_after_acronym(self):
        a, _ = self.split(cue(en="I was standing outside the U.S. Embassy all morning, but nobody ever came out to see me."))
        self.assertTrue(a["en"].endswith("morning,"))

    def test_chinese_pronoun_inside_word(self):
        for text in ("我们在仓库里已经准备好了各种其他日常用品以及足够全家人使用的医疗设备",
                     "这篇文章的核心思想是通过不断的自我反省来提高日常工作中的沟通效率"):
            self.assertEqual(sub.smart_split_long_subtitles([cue(text)])[0], [cue(text)])

    def test_time_abbreviation(self):
        a, _ = self.split(cue(en="I will meet you at 9:30 a.m. tomorrow morning, and we can talk about the rest of the details then."))
        self.assertTrue(a["en"].endswith("morning,"))

    def test_actual_sentence_end(self):
        a, _ = self.split(cue(en="We finally made it back to the U.S. The first thing we did was call our friends in Seattle."))
        self.assertTrue(a["en"].endswith("U.S."))

    def test_chinese_time(self):
        a, b = self.split(cue("他们要求我们明天早上在08:30之前到达机场然后一起乘坐大巴去酒店办理入住"))
        self.assertIn("08:30", a["zh"])
        self.assertTrue(b["zh"].startswith("然后"))

    def test_numbers(self):
        for number in ["1,500", "08:30", "3.1415", "12：30", "2026-12-14"]:
            for rank in (sub._rank_zh_split_points, sub._rank_jp_split_points):
                text = "所有文件里写的数字是" + number + "但是我不确定这个数字是否准确"
                for _, _, left, right, _ in rank(text, top_k=len(text)):
                    self.assertTrue(number in left or number in right, (left, right))

    def test_pause_inside_amount(self):
        row = cue("这份文件上写的总金额是1,500美元我们必须在明天上午付款才能拿到货物")
        peaks = [75] * 61 + [1] * 5 + [75] * 80
        a, b = self.split(row, waveform={"peaks_per_sec": 25, "peaks": peaks})
        self.assertTrue(a["zh"].endswith("1,500美元"))
        self.assertTrue(b["zh"].startswith("我们"))
        self.assertFalse(sub._has_multiple_zh_clauses("请在08:30上车"))

    def test_distinct_number_anchors(self):
        self.assertEqual(sub._bilingual_clause_affinity("第12号", "No. 2")[0], 0)
        self.assertGreater(sub._bilingual_clause_affinity("第12号", "No. 12")[0], 0)

    def test_colon(self):
        a, _ = self.split(cue("请记住今天会议的主要结论：我们需要尽快整理所有客户的反馈并交给经理。"))
        self.assertTrue(a["zh"].endswith("："))

    def test_no_blind_midword_cut(self):
        row = cue("我们已经准备了足够的食物饮用水医疗用品应急防护装备和必要的急救药品")
        rows, _ = sub.smart_split_long_subtitles([row])
        self.assertEqual(rows, [row])

    def test_short_opener(self):
        a, b = self.split(cue(en="Stop. We need to move all these boxes into the warehouse before the storm reaches the coast."))
        self.assertTrue(a["en"].startswith("Stop. We"))
        self.assertTrue(b["en"].startswith("before"))

    def test_timing_near_limit(self):
        row = cue(en="I have to tell you something important, but promise me you will listen to the whole story.", duration=1800)
        a, b = self.split(row)
        self.assertTrue(a["en"].endswith("important,"))
        self.assertGreaterEqual(min(r["end_ms"] - r["start_ms"] for r in (a, b)), 800)
        row["end_ms"] -= 1
        self.assertEqual(sub.smart_split_long_subtitles([row])[0], [row])

    def test_brief_speaker(self):
        for text in ["- Go! - Get our friends right now!", "- Get our friends right now! - Go!"]:
            rows, _ = sub.smart_split_long_subtitles([cue(en=text, duration=1400)])
            self.assertEqual(len(rows), 2)
            self.assertTrue(all(r["end_ms"] - r["start_ms"] >= 500 for r in rows), rows)
            self.assertLessEqual(rows[0]["end_ms"], rows[1]["start_ms"])

    def test_unclear_speaker(self):
        row = cue("我真的不知道", "- Are you coming tonight? - Maybe tomorrow.")
        self.assertEqual(sub.smart_split_long_subtitles([row])[0], [row])

    def test_dual_disabled(self):
        row = cue("- 好的没问题 - 我们最好现在就赶紧去车站等着他们一起出发",
                  "- All right. - We should go to the station right away and wait for them so we can leave together.")
        self.assertEqual(sub.smart_split_long_subtitles([row], split_dual=False)[0], [row])

    def test_conflicting_turns(self):
        row = cue("- 我明天早上一定会去找你们所有人一起解决问题 - 好啊 - 再见",
                  "- I will go. - That sounds great. - We will see you at the railway station at seven tomorrow evening.")
        self.assertEqual(sub.smart_split_long_subtitles([row])[0], [row])

    def test_matching_turns(self):
        row = cue("- 我明天早上会去北京出差 - 你什么时候回来 - 估计周五晚上就能回来了",
                  "- I will be in Beijing on business tomorrow. - When will you be back? - Probably Friday evening.")
        rows, _ = sub.smart_split_long_subtitles([row])
        self.assertEqual(len(rows), 2)
        self.assertEqual(rows[0]["zh"], "我明天早上会去北京出差")
        self.assertEqual(rows[0]["en"], "I will be in Beijing on business tomorrow.")

    def test_manual_atomic_text(self):
        for row in (cue("好的", "OK"), cue(en="Hello"), cue(en="08:30"), cue(en="well-known"), cue("好"), cue("我不知道")):
            parts, meta = sub.split_subtitle_cue_in_two(row, return_meta=True)
            self.assertEqual(parts, [row])
            self.assertTrue(meta.get("no_boundary"))

    def test_short_dialogue_untouched(self):
        row = cue("走吧，快迟到了。", "Let's go, we're late.")
        self.assertEqual(sub.smart_split_long_subtitles([row])[0], [row])


if __name__ == "__main__":
    unittest.main()
