"""Offline clock recovery, missing translations and local bilingual repairs."""

import random
import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from core import subtitles as sub


def tracks(n, *, seed=7, scale=1.0, delay=0, cuts=(), jitter=0):
    """Distinct labels with no shared digits or translation hints."""
    rng = random.Random(seed)
    zh, en = [], []
    t = 45_000
    for i in range(n):
        for at, jump in cuts:
            if at == i:
                t += max(0, -jump)
                delay += jump
        end = t + rng.randint(850, 2450)
        zh.append(dict(id=i + 1, start_ms=t, end_ms=end, zh="台词" + chr(0x5200 + i), en=""))
        en.append(dict(
            id=i + 1, zh="", en="Line " + chr(65 + i // 26) + chr(65 + i % 26),
            start_ms=round(t * scale) + delay + rng.randint(-jitter, jitter),
            end_ms=round(end * scale) + delay + rng.randint(-jitter, jitter),
        ))
        t = end + rng.randint(400, 1850)
    return zh, en


def times(rows):
    return [(r["start_ms"], r["end_ms"]) for r in rows]


class ClockTests(unittest.TestCase):
    def test_short_clip_and_regular_dialogue(self):
        for delay in (-31_500, 3500, 42_000):
            zh, en = tracks(15, delay=delay, jitter=70)
            for primary, secondary in ((en, zh), (zh, en)):
                result, stats = sub.merge_two_subtitles(primary, secondary, time_base="primary", return_stats=True)
                self.assertEqual(stats["detected_warp_mode"], "constant")
                self.assertAlmostEqual(stats["detected_offset_ms"], delay, delta=70)
                self.assertEqual(times(result), times(primary))
                self.assertEqual([r["zh"] for r in result], [r["zh"] for r in zh])
                self.assertEqual([r["en"] for r in result], [r["en"] for r in en])

        zh, en = tracks(80)
        for i, (z, e) in enumerate(zip(zh, en)):
            z.update(start_ms=i * 2000, end_ms=i * 2000 + 1700)
            e.update(start_ms=i * 2000 + 4000, end_ms=i * 2000 + 5700)
        result, stats = sub.merge_two_subtitles(zh, en, return_stats=True)
        self.assertEqual(stats["detected_offset_ms"], 4000)
        self.assertEqual(times(result), times(zh))

    def test_drift_with_missing_lines_and_edits(self):
        for rate, cuts in (
            (1.0037, ()),
            (25 / 23.976, ((77, 7600), (172, -4300))),
            (24 / 25, ((94, 12_500),)),
            (1, ((220, 4700),)),
        ):
            with self.subTest(rate=rate):
                zh, en = tracks(240, delay=25_000, scale=rate, cuts=cuts, jitter=80)
                common = {(z["zh"], e["en"]) for i, (z, e) in enumerate(zip(zh, en))
                          if i % 19 != 7 and i % 23 != 9}
                zh = [r for i, r in enumerate(zh) if i % 19 != 7]
                en = [r for i, r in enumerate(en) if i % 23 != 9]
                result, stats = sub.merge_two_subtitles(zh, en, time_base="en", return_stats=True)
                self.assertEqual(stats["detected_warp_mode"], "piecewise" if cuts else "linear")
                self.assertAlmostEqual(stats["detected_fps_ratio"], rate, delta=0.00015)
                self.assertEqual({(r["zh"], r["en"]) for r in result if r["zh"] and r["en"]}, common)
                self.assertEqual(times([r for r in result if r["en"]]), times(en))
                self.assertEqual([r["zh"] for r in result if r["zh"]], [r["zh"] for r in zh])

    def test_boundary_belongs_to_starting_segment(self):
        for jump in (7000, -7000):
            zh, en = tracks(96, cuts=((48, jump),))
            # Left cue ends exactly where the right cue starts on the shorter track.
            zh[47]["end_ms"] = zh[48]["start_ms"] + min(jump, 0)
            en[47]["end_ms"] = en[48]["start_ms"] - max(jump, 0)
            for primary, secondary in ((zh, en), (en, zh)):
                result, stats = sub.merge_two_subtitles(primary, secondary, time_base="union", return_stats=True)
                self.assertEqual(stats["detected_warp_mode"], "piecewise")
                self.assertEqual(times(result), times(primary))

    def test_inverse_cut_with_frame_jitter(self):
        for jump in (7600, -7600):
            zh, en = tracks(144, seed=0, scale=25 / 24, cuts=((48, jump),), jitter=70)
            result = sub.merge_two_subtitles(zh, en, time_base="union")
            self.assertEqual(len(result), len(zh))
            for (start, end), (zs, ze) in zip(times(result), times(zh)):
                self.assertLessEqual(abs(start - zs), 150)
                self.assertLessEqual(abs(end - ze), 150)

    def test_insufficient_evidence_and_manual_modes(self):
        for n in (15, 25, 40, 70, 140):
            zh, _ = tracks(n, seed=38)
            _, en = tracks(n, seed=186)
            self.assertEqual(sub._estimate_track_time_warp(zh, en)["mode"], "none")
        zh, en = tracks(12, delay=42_000)
        self.assertEqual(sub._estimate_track_time_warp(zh[:4], en[:4])["mode"], "none")
        result, stats = sub.merge_two_subtitles(zh, en, align_mode="strict_time", return_stats=True)
        self.assertEqual(stats["matched_count"], 0)
        self.assertEqual(len(result), 24)
        self.assertEqual(times(sub.merge_two_subtitles(zh, en, align_mode="index")), times(zh))


class PairTests(unittest.TestCase):
    def test_spoken_quantities_and_conflicting_years(self):
        for zh, en, amount in (
            ("等十分钟", "Wait ten minutes.", 10),
            ("二十五美元", "Twenty-five dollars.", 25),
            ("三百五十人", "Three hundred and fifty people.", 350),
            ("一九八四年", "In 1984.", 1984),
            ("1,200元", "It costs 1,200.", 1200),
            ("1000万", "Ten million.", 10_000_000),
            ("15亿人口", "A billion and a half people.", 1_500_000_000),
        ):
            self.assertEqual(sub._extract_normalized_numbers(zh), {amount})
            self.assertEqual(sub._extract_normalized_numbers(en), {amount})
            self.assertFalse(sub._fast_bilingual_semantic_score(zh, en)[1])
        self.assertTrue(sub._fast_bilingual_semantic_score("一九八四年", "In 1942.")[1])
        self.assertFalse(sub._extract_normalized_numbers("万一他十分生气呢"))

    def test_independent_utterances_reversed(self):
        for a, b in ((("什么？", "Yeah."), ("对", "What?")),
                     (("谢谢", "Hello!"), ("你好", "Thanks.")),
                     (("房间12", "Room 42."), ("房间42", "Room 12."))):
            rows = [dict(id=1, start_ms=1000, end_ms=2100, zh=a[0], en=a[1]),
                    dict(id=2, start_ms=2130, end_ms=3200, zh=b[0], en=b[1])]
            self.assertEqual(sub.detect_misaligned_bilingual_cues(rows), [0, 1])
            for base in ("zh", "en"):
                result, stats = sub.repair_misaligned_bilingual_cues(rows, time_base=base)
                self.assertEqual(stats["remaining_suspect_count"], 0)
                self.assertEqual(times(result), times(rows))
                self.assertEqual([r[base] for r in result], [r[base] for r in rows])
                self.assertEqual({(r["zh"], r["en"]) for r in result}, {(a[0], b[1]), (b[0], a[1])})
                self.assertEqual(sub.repair_misaligned_bilingual_cues(result)[0], result)
            self.assertEqual((rows[0]["zh"], rows[0]["en"]), a)

    def test_tiny_overlap_is_not_a_split_translation(self):
        zh = [dict(id=1, start_ms=1000, end_ms=2010, zh="只有这一行", en=""),
              dict(id=2, start_ms=2030, end_ms=3600, zh="我们回家吧", en="")]
        en = [dict(id=1, start_ms=1970, end_ms=3620, zh="", en="Let's go home.")]
        for base in ("zh", "en", "union"):
            result = sub.merge_two_subtitles(en, zh, time_base=base)
            self.assertEqual([(r["zh"], r["en"]) for r in result],
                             [("只有这一行", ""), ("我们回家吧", "Let's go home.")])
            self.assertFalse(any(k.startswith("_") for r in result for k in r))

    def test_annotations_are_repair_boundaries(self):
        rows = [
            dict(id=1, start_ms=400, end_ms=980, zh="注释之前", en="Outside."),
            dict(id=2, start_ms=980, end_ms=1010, zh="地点", en="", pos="top"),
            dict(id=3, start_ms=1020, end_ms=2020, zh="什么？", en="Yeah."),
            dict(id=4, start_ms=2040, end_ms=3220, zh="", en="What?"),
        ]
        sent = []
        result, _ = sub.repair_misaligned_bilingual_cues(rows, translator_fn=lambda lines, _: sent.extend(lines) or [])
        self.assertEqual(sent, ["Yeah.", "What?"])
        self.assertEqual(result[:2], rows[:2])
        self.assertIn(("什么？", "What?"), [(r["zh"], r["en"]) for r in result])

    def test_uniform_intro_outro_does_not_false_shift(self):
        cn = [dict(id=i + 1, start_ms=i * 2000, end_ms=i * 2000 + 1500, zh=f"第{i}句", en="") for i in range(10)]
        en = [dict(id=i + 1, start_ms=(i + 1) * 2000, end_ms=(i + 1) * 2000 + 1500, zh="", en=f"Line {i + 1}") for i in range(10)]
        self.assertEqual(sub._estimate_track_time_warp(cn, en)["mode"], "none")

    def test_transient_noisy_block_does_not_create_fake_piecewise_spike(self):
        zh, en = tracks(160, seed=11, delay=45_000, jitter=70)
        # Corrupt one short 14-cue region's durations to mimic 2:1 splitting
        for i in range(72, 86):
            zh[i]["end_ms"] = zh[i]["start_ms"] + 450
        warp = sub._estimate_track_time_warp(zh, en)
        self.assertEqual(warp["mode"], "constant")
        self.assertAlmostEqual(warp["offset_ms"], 45_000, delta=100)

    def test_union_repair_on_already_merged_does_not_double_durations(self):
        shifted = [
            dict(id=1, start_ms=10_000, end_ms=11_000, zh="对", en=""),
            dict(id=2, start_ms=11_050, end_ms=12_000, zh="你才是骗子", en="Yeah."),
            dict(id=3, start_ms=12_050, end_ms=13_300, zh="什么", en="Okay, you're the liar."),
            dict(id=4, start_ms=13_350, end_ms=14_000, zh="对", en="What?"),
        ]
        repaired, _ = sub.repair_misaligned_bilingual_cues(shifted, time_base="union")
        paired = [r for r in repaired if r["zh"] and r["en"]]
        self.assertEqual(len(paired), 3)
        for a, b in zip(paired, paired[1:]):
            self.assertLessEqual(a["end_ms"], b["start_ms"])
        self.assertEqual(max(r["end_ms"] - r["start_ms"] for r in paired), 1250)

    def test_auto_merge_opposite_language_and_replace_same_language(self):
        import tempfile
        from app import DesktopBridgeApi

        api = DesktopBridgeApi()
        en_cues = [
            dict(id=1, start_ms=1000, end_ms=2500, zh="", en="Hello world."),
            dict(id=2, start_ms=3000, end_ms=4500, zh="", en="Good night."),
        ]
        with tempfile.TemporaryDirectory() as tmp:
            zh_path = Path(tmp) / "chs.srt"
            zh_path.write_text(
                "1\n00:00:01,000 --> 00:00:02,500\n你好世界\n\n2\n00:00:03,000 --> 00:00:04,500\n晚安\n",
                encoding="utf-8",
            )
            res = api.load_subtitle_by_path(str(zh_path), action="auto_merge", current_subtitles=en_cues)
            self.assertTrue(res["ok"] and res.get("merged"))
            self.assertEqual([(r["zh"], r["en"]) for r in res["subtitles"]], [("你好世界", "Hello world."), ("晚安", "Good night.")])

            en2_path = Path(tmp) / "eng2.srt"
            en2_path.write_text(
                "1\n00:00:01,000 --> 00:00:02,500\nFresh line.\n",
                encoding="utf-8",
            )
            res2 = api.load_subtitle_by_path(str(en2_path), action="auto_merge", current_subtitles=en_cues)
            self.assertTrue(res2["ok"] and not res2.get("merged"))
            self.assertEqual([r["en"] for r in res2["subtitles"]], ["Fresh line."])


if __name__ == "__main__":
    unittest.main()
