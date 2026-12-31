"""Regression checks for the 5 foundation guarantees of bilingual subtitle parsing & merging.

    python tools/check_merge.py
"""

from __future__ import annotations

import os
import sys
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from core.subtitles import (  # noqa: E402
    DEFAULT_PRESETS,
    clean_credits_and_watermarks,
    clean_sdh_and_hearing_tags,
    clean_subtitle_tags,
    diagnose_bilingual_issues,
    export_ass,
    format_us_drama_punctuation,
    is_ass_vector_drawing,
    is_credits_or_watermark,
    is_english_clean,
    is_sdh_sound_cue,
    merge_internal_bilingual_lines,
    merge_two_subtitles,
    parse_ass,
    parse_srt_or_vtt,
    smart_split_long_subtitles,
    smart_wrap_subtitle_line,
    split_bilingual_lines,
    split_dual_speaker_and_clean_dashes,
    split_subtitle_cue_in_two,
)


def check_flaw1_symmetry_and_no_snowball() -> None:
    # 1) 1 long CN cue <-> 2 short EN cues: order of (primary, secondary) must NOT change result!
    cn_subs = [
        {"id": 1, "start_ms": 10_000, "end_ms": 14_000, "zh": "如果当时你没有拉住我 我早就掉下去了", "en": ""},
        {"id": 2, "start_ms": 14_500, "end_ms": 16_200, "zh": "谢谢你救了我?", "en": ""},
    ]
    en_subs = [
        {"id": 1, "start_ms": 10_050, "end_ms": 11_900, "zh": "", "en": "If you hadn't pulled me back,"},
        {"id": 2, "start_ms": 12_050, "end_ms": 13_950, "zh": "", "en": "I would have fallen down long ago."},
        {"id": 3, "start_ms": 14_480, "end_ms": 16_250, "zh": "", "en": "Thank you for saving me?"},
    ]

    for tb in ("union", "zh", "en"):
        m_cn_first, st1 = merge_two_subtitles(cn_subs, en_subs, align_mode="time", time_base=tb, return_stats=True)
        m_en_first, st2 = merge_two_subtitles(en_subs, cn_subs, align_mode="time", time_base=tb, return_stats=True)
        assert m_cn_first == m_en_first, f"Symmetry broken for time_base={tb}:\n{m_cn_first}\nvs\n{m_en_first}"
        assert len(m_cn_first) == 2, f"Expected 2 merged bilingual cues, got {len(m_cn_first)}"
        assert st1["matched_count"] == 2 and st2["matched_count"] == 2
        assert st1["unmatched_secondary"] == 0 and st2["unmatched_secondary"] == 0
        assert m_cn_first[0]["en"] == "If you hadn't pulled me back, I would have fallen down long ago."

    # 2) Mirror case: 2 short CN cues <-> 1 long EN cue
    cn_split = [
        {"id": 1, "start_ms": 20_000, "end_ms": 21_800, "zh": "不管发生什么事", "en": ""},
        {"id": 2, "start_ms": 21_950, "end_ms": 24_000, "zh": "都不要打开那扇门!", "en": ""},
    ]
    en_whole = [
        {"id": 1, "start_ms": 20_020, "end_ms": 23_980, "zh": "", "en": "No matter what happens, never open that door!"},
    ]
    a = merge_two_subtitles(cn_split, en_whole, align_mode="time", time_base="union")
    b = merge_two_subtitles(en_whole, cn_split, align_mode="time", time_base="union")
    assert a == b and len(a) == 1
    assert a[0]["zh"] == "不管发生什么事 都不要打开那扇门!"
    assert a[0]["en"] == "No matter what happens, never open that door!"

    # 3) Fast rapid-fire dialogue: no timestamp snowballing across adjacent 1:1 cues
    rapid_cn = [
        {"id": i + 1, "start_ms": i * 1000, "end_ms": i * 1000 + 900, "zh": f"第{i+1}句中文", "en": ""}
        for i in range(10)
    ]
    rapid_en = [
        {"id": i + 1, "start_ms": i * 1000 + 220, "end_ms": i * 1000 + 1120, "zh": "", "en": f"Line {i+1} English"}
        for i in range(10)
    ]
    merged_rapid = merge_two_subtitles(rapid_cn, rapid_en, align_mode="time", time_base="union")
    assert len(merged_rapid) == 10
    for i, row in enumerate(merged_rapid):
        assert row["zh"] == f"第{i+1}句中文" and row["en"] == f"Line {i+1} English"

    # 4) Merging into partially-bilingual list must NOT create 'Hello Hello' duplicates
    partial_bi = [
        {"id": 1, "start_ms": 1000, "end_ms": 3000, "zh": "你好", "en": "Hello"},
        {"id": 2, "start_ms": 4000, "end_ms": 6000, "zh": "再见", "en": ""},
    ]
    sec_en = [
        {"id": 1, "start_ms": 1000, "end_ms": 3000, "zh": "", "en": "Hello"},
        {"id": 2, "start_ms": 4000, "end_ms": 6000, "zh": "", "en": "Goodbye"},
    ]
    merged_partial, st_p = merge_two_subtitles(partial_bi, sec_en, align_mode="time", return_stats=True)
    assert len(merged_partial) == 2
    assert merged_partial[0]["en"] == "Hello"
    assert merged_partial[1]["en"] == "Goodbye"
    assert st_p["unmatched_secondary"] == 0


def check_flaw2_ass_vector_and_frame_dedup() -> None:
    # 1) Pure ASS vector drawing must be stripped completely, never classified as English
    vec = r"{\an7\pos(0,0)\p1}m 0 0 l 1920 0 1920 1080 0 1080"
    assert clean_subtitle_tags(vec) == ""
    assert is_ass_vector_drawing("m 0 0 l 100 0 100 50 0 50")
    assert not is_english_clean("m 0 0 l 100 0 100 50 0 50")

    # 2) Vector prefix + real text keeps real text; \pos and \pbo are untouched!
    mixed = r"{\p1}m 0 0 l 20 20{\p0}Hold the door!"
    assert split_bilingual_lines(mixed) == ("", "Hold the door!")
    positioned = r"{\pos(960,1020)\pbo-8}正常定位字幕\N{\rEng}Positioned line"
    assert split_bilingual_lines(positioned) == ("正常定位字幕", "Positioned line")

    # 3) Multi-layer glow clones & 25fps frame-by-frame sign slices collapse cleanly
    ass_lines = [
        "[Script Info]",
        "ScriptType: v4.00+",
        "[V4+ Styles]",
        "Format: Name, Fontname, Fontsize, Alignment",
        "Style: Default,Arial,48,2",
        "Style: TopSign,Arial,48,8",
        "[Events]",
        "Format: Layer, Start, End, Style, Name, MarginL, MarginR, MarginV, Effect, Text",
        # Vector mask event (should vanish)
        r"Dialogue: 0,0:00:01.00,0:00:05.00,Default,,0,0,0,,{\p1}m 0 0 l 500 0 500 80 0 80{\p0}",
        # Multi-layer glow + fill clone at exact same timestamp (should collapse to 1)
        r"Dialogue: 0,0:00:02.00,0:00:04.50,Default,,0,0,0,,{\blur6}欢迎来到沙丘\NWelcome to Arrakis",
        r"Dialogue: 1,0:00:02.00,0:00:04.50,Default,,0,0,0,,欢迎来到沙丘\NWelcome to Arrakis",
        # Repeated 'No!' separated by 400ms silence (must remain 2 separate cues!)
        r"Dialogue: 0,0:00:10.00,0:00:10.80,Default,,0,0,0,,不要!\NNo!",
        r"Dialogue: 0,0:00:11.20,0:00:12.00,Default,,0,0,0,,不要!\NNo!",
    ]
    # Add 30 contiguous 40ms frame-by-frame sign slices from 0:00:06.00 to 0:00:07.20
    for f in range(30):
        t0 = 6.0 + f * 0.04
        t1 = t0 + 0.04
        ass_lines.append(
            f"Dialogue: 2,0:00:{t0:05.2f},0:00:{t1:05.2f},TopSign,,0,0,0,,{{\\pos(960,{200+f})}}【帝国历 10191 年】"
        )

    parsed = parse_ass("\n".join(ass_lines))
    assert len(parsed) == 4, f"Expected 4 clean events after collapsing clones/frames, got {len(parsed)}: {parsed}"
    assert parsed[0]["zh"] == "欢迎来到沙丘" and parsed[0]["en"] == "Welcome to Arrakis"
    assert parsed[1]["zh"] == "【帝国历 10191 年】" and parsed[1].get("pos") == "top"
    assert parsed[1]["start_ms"] == 6000 and parsed[1]["end_ms"] == 7200
    assert parsed[2]["en"] == "No!" and parsed[3]["en"] == "No!"


def check_flaw3_top_plane_isolation() -> None:
    pri = [
        {"id": 1, "start_ms": 5000, "end_ms": 8500, "zh": "【华盛顿特区 白宫】", "en": "", "pos": "top"},
        {"id": 2, "start_ms": 5200, "end_ms": 8000, "zh": "总统先生 快来看这个", "en": ""},
    ]
    sec = [
        {"id": 1, "start_ms": 5250, "end_ms": 8050, "zh": "", "en": "Mr. President, come look at this."},
    ]
    merged = merge_two_subtitles(pri, sec, align_mode="time", time_base="union")
    assert len(merged) == 2
    top_rows = [r for r in merged if r.get("pos") == "top"]
    bot_rows = [r for r in merged if r.get("pos") != "top"]
    assert len(top_rows) == 1 and top_rows[0]["zh"] == "【华盛顿特区 白宫】" and top_rows[0]["en"] == ""
    assert len(bot_rows) == 1 and bot_rows[0]["zh"] == "总统先生 快来看这个"
    assert bot_rows[0]["en"] == "Mr. President, come look at this."


def check_flaw4_sdh_and_credits_isolation() -> None:
    assert is_sdh_sound_cue("(sighs)")
    assert is_sdh_sound_cue("[dramatic music playing]")
    assert is_sdh_sound_cue("♪ ♪")
    assert not is_sdh_sound_cue("[Three Years Later]")
    assert not is_sdh_sound_cue("（三年后）")

    assert is_credits_or_watermark("本字幕由衣柜字幕组原创翻译 仅供交流学习")
    assert is_credits_or_watermark("翻译：阿强  校对：阿珍  时间轴：老王")
    assert is_credits_or_watermark("Synced and corrected by ElderMan")
    assert not is_credits_or_watermark("快去把翻译叫过来核对这份文件")

    zh_subs = [
        {"id": 1, "start_ms": 1000, "end_ms": 4500, "zh": "本字幕由某某字幕组译制 严禁商用", "en": ""},
        {"id": 2, "start_ms": 10_700, "end_ms": 12_300, "zh": "我们走吧", "en": ""},
        {"id": 3, "start_ms": 20_000, "end_ms": 23_000, "zh": "三年后", "en": ""},
    ]
    en_subs = [
        {"id": 1, "start_ms": 1200, "end_ms": 4200, "zh": "", "en": "Previously on Severance..."},
        {"id": 2, "start_ms": 10_000, "end_ms": 11_200, "zh": "", "en": "(sighs deeply)"},
        {"id": 3, "start_ms": 11_250, "end_ms": 12_400, "zh": "", "en": "Let's go."},
        {"id": 4, "start_ms": 20_050, "end_ms": 22_950, "zh": "", "en": "[Three Years Later]"},
    ]
    merged = merge_two_subtitles(zh_subs, en_subs, align_mode="time", time_base="union")

    # Credits and 'Previously on...' must NOT merge together
    prev_row = next(r for r in merged if "Previously on" in r.get("en", ""))
    assert prev_row["zh"] == "", f"Credits polluted dialogue: {prev_row}"

    # '(sighs deeply)' must NOT steal '我们走吧' or attach to "Let's go."
    go_row = next(r for r in merged if r.get("zh") == "我们走吧")
    assert go_row["en"] == "Let's go.", f"SDH stole/polluted dialogue: {go_row}"

    # Genuine sign '[Three Years Later]' MUST still pair with '三年后'!
    sign_row = next(r for r in merged if r.get("zh") == "三年后")
    assert sign_row["en"] == "[Three Years Later]", f"Sign card failed to pair: {sign_row}"


def check_flaw5_dual_track_and_flattened_lines() -> None:
    # 1) Dual-track SRT where CN track was shifted by 240ms and extended by 400ms (> old 150ms limit)
    dual_srt = """1
00:00:05,000 --> 00:00:07,200
Stay close to me.

2
00:00:05,240 --> 00:00:07,600
紧跟着我

3
00:00:08,000 --> 00:00:09,200
Why?

4
00:00:09,350 --> 00:00:10,800
别问那么多
"""
    parsed = parse_srt_or_vtt(dual_srt)
    # #1 and #2 overlap strongly -> merged! #3 (08.0~09.2) and #4 (09.35~10.8) do NOT overlap -> stay separate!
    assert len(parsed) == 3, f"Expected 3 rows, got {len(parsed)}: {parsed}"
    assert parsed[0]["zh"] == "紧跟着我" and parsed[0]["en"] == "Stay close to me."
    assert parsed[1]["en"] == "Why?" and parsed[1]["zh"] == ""
    assert parsed[2]["zh"] == "别问那么多" and parsed[2]["en"] == ""

    # 2) Same-line flattened bilingual splitting vs code-switching protection
    assert split_bilingual_lines("别怕 我在这儿 Don't be afraid, I'm here.") == (
        "别怕 我在这儿",
        "Don't be afraid, I'm here.",
    )
    assert split_bilingual_lines("I'll be right back. 我马上回来") == (
        "我马上回来",
        "I'll be right back.",
    )
    assert split_bilingual_lines("晚上好 / Good evening") == ("晚上好", "Good evening")

    # Code-switching lines that MUST stay intact in `zh`!
    for code_switched in (
        "你拿到 VIP 卡了吗？",
        "发个 Email 给 Tom 吧",
        "我刚去了 New York City",
        "我最爱看 Lord of the Rings",
        "这很 OK",
        "请选 A / B",
    ):
        zh, en = split_bilingual_lines(code_switched)
        assert zh == code_switched and en == "", f"Falsely split code-switched line {code_switched!r} -> {(zh, en)}"


def check_large_movie_performance() -> None:
    n = 2000
    cn = [{"id": i + 1, "start_ms": i * 3000, "end_ms": i * 3000 + 2200, "zh": f"台词 {i}", "en": ""} for i in range(n)]
    en = [{"id": i + 1, "start_ms": i * 3000 + 80, "end_ms": i * 3000 + 2150, "zh": "", "en": f"Line {i}"} for i in range(n)]
    t0 = time.perf_counter()
    merged = merge_two_subtitles(cn, en, align_mode="time", time_base="union")
    elapsed_ms = (time.perf_counter() - t0) * 1000.0
    assert len(merged) == n
    # Shared CI runners have variable scheduling latency. Keep the local benchmark strict.
    budget_ms = float(os.environ.get("EASYSUB_MERGE_BUDGET_MS", "400"))
    assert elapsed_ms < budget_ms, f"2000-cue DP merge too slow: {elapsed_ms:.1f}ms"
    print(f"2000-cue symmetric DP alignment completed in {elapsed_ms:.1f} ms")

    internal_res = merge_internal_bilingual_lines(cn[:200] + en[:200], tolerance_ms=200, match_mode="tolerance")
    assert internal_res["matched_count"] == 200


def check_ready_made_bilingual_ass_upgrades() -> None:
    # 1) Clear full-width & half-width Chinese ！/! & ？/? + homophone typo fix + Scheme A dual-speaker split & orphan '-' removal
    cues = [
        # Clear internal & trailing ！/!/?/？ (turning internal clause boundaries into clean single spaces) + typo fix
        {"id": 1, "start_ms": 2580_010, "end_ms": 2582_760, "zh": "我说的算！跳! 斯温？", "en": "I do! Jump, Sven!"},
        # Clear trailing half-width & full-width ?/？ + typo fix
        {"id": 2, "start_ms": 2583_000, "end_ms": 2585_000, "zh": "这真是莫明其妙?!", "en": "Why is this happening?"},
        # #619: 2.38s (>=1.4s) dual-speaker cue with tight '-但我没有' -> splits into 2 dash-free single-speaker cues!
        {
            "id": 3,
            "start_ms": 2567_500,
            "end_ms": 2569_880,
            "zh": "- 你差点把我点着! -但我没有",
            "en": "- You almost set me on fire! - But I didn't.",
        },
        # <1.4s (950ms) rapid overlap dual-speaker -> kept on 1 cue with clean '- A - B' spacing & cleared Chinese ！/？
        {"id": 4, "start_ms": 2571_000, "end_ms": 2571_950, "zh": "-准备好了吗？ -迫不急待！", "en": "- Ready? - Can't wait!"},
        # Single-speaker orphan leading '-' with English hyphenated word 'well-known' -> strips leading '-', keeps 'well-known'!
        {
            "id": 5,
            "start_ms": 2573_000,
            "end_ms": 2575_200,
            "zh": "- 这是个众所周知的事实。",
            "en": "- It's a well-known fact.",
        },
    ]
    res = format_us_drama_punctuation(cues)
    out = res["subtitles"]
    assert res["split_count"] == 1 and len(out) == 6, f"Expected 1 dual-speaker split -> 6 cues, got {len(out)}: {out}"
    assert out[0]["zh"] == "我说了算 跳 斯温", f"Got: {out[0]['zh']!r}"
    assert out[1]["zh"] == "这真是莫名其妙", f"Got: {out[1]['zh']!r}"
    assert out[2]["zh"] == "你差点把我点着" and out[2]["en"] == "You almost set me on fire!", f"Got: {out[2]}"
    assert out[3]["zh"] == "但我没有" and out[3]["en"] == "But I didn't.", f"Got: {out[3]}"
    assert out[4]["zh"] == "- 准备好了吗 - 迫不及待", f"Got: {out[4]['zh']!r}"
    assert out[5]["zh"] == "这是个众所周知的事实" and out[5]["en"] == "It's a well-known fact.", f"Got: {out[5]}"

    # Manual split button on short dual-speaker cue also strips leading '-' cleanly
    ms1, ms2 = split_subtitle_cue_in_two(out[4])
    assert ms1["zh"] == "准备好了吗" and ms2["zh"] == "迫不及待"
    assert ms1["en"] == "Ready?" and ms2["en"] == "Can't wait!"

    # 2) Tiered split priority + cross-lingual ratio sync + waveform breath-valley snapping
    # Peaks @ 25Hz from 0ms..2000ms (50 bins): loud speech 0..680ms (bins 0..16), deep breath valley at 720..840ms (bins 18..20), loud speech 880..2000ms
    peaks = [65] * 17 + [20, 4, 3, 5, 22] + [72] * 28
    wf_hint = {"peaks_per_sec": 25, "slice_start_ms": 0, "peaks": peaks}
    long_cue = {
        "id": 1,
        "start_ms": 0,
        "end_ms": 2000,
        "zh": "我说了算！斯温快准备好跳过去！",
        "en": "I do! Get ready to jump right now, Sven!",
    }
    p1, p2 = split_subtitle_cue_in_two(long_cue, waveform_hint=wf_hint)
    assert p1["en"] == "I do!" and p2["en"] == "Get ready to jump right now, Sven!", f"Bad EN split: {(p1['en'], p2['en'])}"
    assert p1["zh"] == "我说了算！" and p2["zh"] == "斯温快准备好跳过去！", f"Bad ZH split: {(p1['zh'], p2['zh'])}"
    # Must snap into the breath valley around 720~840ms instead of naive character ratio (~360ms)!
    assert 680 <= p1["end_ms"] <= 840 and 720 <= p2["start_ms"] <= 880, f"Did not snap to waveform valley: {p1['end_ms']}..{p2['start_ms']}"

    # 3) YYeTs-style 384x288 ASS with single-line '翻译：珞珞珞小娘', upper-screen \pos(192,50), and 'Style: Lyrics'
    yyets_ass = "\n".join(
        [
            "[Script Info]",
            "ScriptType: v4.00+",
            "PlayResX: 384",
            "PlayResY: 288",
            "[V4+ Styles]",
            "Format: Name, Fontname, Fontsize, Alignment, MarginV",
            "Style: Default,微软雅黑,20,2,10",
            "Style: Lyrics,微软雅黑,18,2,15",
            "[Events]",
            "Format: Layer, Start, End, Style, Name, MarginL, MarginR, MarginV, Effect, Text",
            r"Dialogue: 0,0:00:05.00,0:00:07.00,Default,,0,0,0,,翻译：珞珞珞小娘",
            r"Dialogue: 0,0:00:07.00,0:00:09.00,Default,,0,0,0,,校对：somehacker",
            r"Dialogue: 0,0:00:12.00,0:00:15.00,Default,,0,0,0,,{\pos(192,55)}阿伦黛尔王国",
            r"Dialogue: 0,0:01:50.00,0:01:54.00,Lyrics,,0,0,0,,隆冬严寒 冰雪晶莹\N{\fnTahoma\fs14}Born of cold and winter air",
        ]
    )
    parsed = parse_ass(yyets_ass)
    assert len(parsed) == 4
    assert parsed[0].get("credit") is True and parsed[1].get("credit") is True
    assert parsed[2].get("pos") == "top" and parsed[2]["zh"] == "阿伦黛尔王国"
    assert parsed[3].get("lyric") is True and parsed[3]["zh"] == "隆冬严寒 冰雪晶莹"

    diag = diagnose_bilingual_issues(parsed)
    assert diag["credit_row_count"] == 2 and diag["missing_trans_count"] == 0, f"Bad diag: {diag}"

    cleaned, removed = clean_credits_and_watermarks(parsed)
    assert removed == 2 and len(cleaned) == 2


def check_smart_long_split_and_balanced_wrap() -> None:
    # 1) Exact user screenshot Case A: Preceding ZH-only orphan + asymmetric dual-speaker EN cue (with 150ms gap)
    orphan_pair = [
        {"id": 1, "start_ms": 1000, "end_ms": 2050, "zh": "她不能失去他", "en": ""},
        {
            "id": 2,
            "start_ms": 2200,
            "end_ms": 5400,
            "zh": "对,我们约好下周要跟艾瑞克会面",
            "en": "- She can't lose him. - Yeah. We, uh, we have a meeting with Eric on the books for next week,",
        },
    ]
    repaired, st_a = split_dual_speaker_and_clean_dashes(orphan_pair)
    assert len(repaired) == 2 and st_a["split_count"] == 1, f"Expected neighbor reunion, got: {repaired}"
    assert repaired[0]["zh"] == "她不能失去他" and repaired[0]["en"] == "She can't lose him."
    assert repaired[1]["zh"] == "对,我们约好下周要跟艾瑞克会面"
    assert repaired[1]["en"] == "Yeah. We, uh, we have a meeting with Eric on the books for next week,"

    # Row-level manual split with prev_cue context also reunites cleanly
    parts_ctx, meta_ctx = split_subtitle_cue_in_two(
        orphan_pair[1], prev_cue=orphan_pair[0], return_meta=True
    )
    assert meta_ctx.get("repaired_prev") and meta_ctx["repaired_prev"]["en"] == "She can't lose him."
    assert parts_ctx[0]["en"] == "Yeah. We, uh, we have a meeting with Eric on the books for next week,"

    # 2) Exact user screenshot Case B: No neighbor orphan (first speaker genuinely untranslated in ZH)
    lone_asym = [
        {
            "id": 1,
            "start_ms": 1000,
            "end_ms": 4800,
            "zh": "对,我们约好下周要跟艾瑞克会面",
            "en": "- She can't lose him. - Yeah. We, uh, we have a meeting with Eric on the books for next week,",
        }
    ]
    split_b, st_b = smart_split_long_subtitles(lone_asym, use_fast_anchor_hints=False)
    assert len(split_b) == 2 and st_b["split_count"] == 1, f"Got: {split_b}"
    # MUST NOT mangle '对,' onto 'She can't lose him.'!
    assert split_b[0]["zh"] == "" and split_b[0]["en"] == "She can't lose him.", f"Bad part 1: {split_b[0]}"
    assert split_b[1]["zh"] == "对,我们约好下周要跟艾瑞克会面"
    assert split_b[1]["en"] == "Yeah. We, uh, we have a meeting with Eric on the books for next week,"

    # 3) Exact user screenshot Case C: Un-dashed two-clause ZH + dashed dual-speaker EN
    undashed_zh_asym = [
        {
            "id": 1,
            "start_ms": 1000,
            "end_ms": 4800,
            "zh": "她不能失去他 对，我们约好下周要跟艾瑞克会面",
            "en": "- She can't lose him. - Yeah. We, uh, we have a meeting with Eric on the books for next week,",
        }
    ]
    split_c, _ = smart_split_long_subtitles(undashed_zh_asym, use_fast_anchor_hints=False)
    assert len(split_c) == 2
    assert split_c[0]["zh"] == "她不能失去他" and split_c[0]["en"] == "She can't lose him."
    assert split_c[1]["zh"] == "对，我们约好下周要跟艾瑞克会面"

    # 3b) Real Disney+ staggered [2:1] + [1:2] cross-row dual-speaker handoff (Reasonable Doubt S04E01)
    staggered_dsnp = [
        {
            "id": 1,
            "start_ms": 295_796,
            "end_ms": 299_131,
            "zh": "- 由于他是她最大的客户... - 她不能失去他",
            "en": "and given that he is her biggest client--",
        },
        {
            "id": 2,
            "start_ms": 298_507,
            "end_ms": 302_718,
            "zh": "对,我们约好下周要跟艾瑞克会面",
            "en": "- She can't lose him. - Yeah. We, uh, we have a meeting with Eric on the books for next week,",
        },
    ]
    split_stag, st_stag = smart_split_long_subtitles(staggered_dsnp, use_fast_anchor_hints=False)
    assert len(split_stag) == 3 and st_stag["split_count"] >= 2, f"Expected 3 clean turns, got: {split_stag}"
    assert split_stag[0]["zh"] == "由于他是她最大的客户..." and split_stag[0]["en"] == "and given that he is her biggest client--"
    assert split_stag[1]["zh"] == "她不能失去他" and split_stag[1]["en"] == "She can't lose him."
    assert split_stag[2]["zh"] == "对,我们约好下周要跟艾瑞克会面"
    assert split_stag[2]["en"] == "Yeah. We, uh, we have a meeting with Eric on the books for next week,"

    # 3c) 00:13.26 regression: 1 dual-speaker ZH cue <-> 2 separate EN cues (both at merge & post-merge split!)
    cn_dual_1 = [{"id": 1, "start_ms": 13_263, "end_ms": 16_432, "zh": "- 跟布兰蒂看好房子了 - 布兰蒂医师吗?", "en": ""}]
    en_sep_2 = [
        {"id": 1, "start_ms": 13_263, "end_ms": 15_097, "zh": "", "en": "Just closed on a place with Brandy."},
        {"id": 2, "start_ms": 15_098, "end_ms": 16_432, "zh": "", "en": "As in Dr. Brandy?"},
    ]
    for tb in ("union", "zh", "en"):
        m_a = merge_two_subtitles(cn_dual_1, en_sep_2, align_mode="time", time_base=tb)
        m_b = merge_two_subtitles(en_sep_2, cn_dual_1, align_mode="time", time_base=tb)
        assert m_a == m_b and len(m_a) == 2, f"Expected symmetric 2-cue direct pair for tb={tb}, got: {m_a} vs {m_b}"
        assert m_a[0]["zh"] == "跟布兰蒂看好房子了" and m_a[0]["en"] == "Just closed on a place with Brandy."
        assert m_a[1]["zh"] == "布兰蒂医师吗?" and m_a[1]["en"] == "As in Dr. Brandy?"
    m_union = merge_two_subtitles(cn_dual_1, en_sep_2, align_mode="time", time_base="union")
    assert m_union[0]["start_ms"] == 13_263 and m_union[0]["end_ms"] == 15_097
    assert m_union[1]["start_ms"] == 15_098 and m_union[1]["end_ms"] == 16_432

    # Even if already flattened onto 1 row before SmartFix, must NEVER blank out Turn 1's English!
    pre_merged_21 = [
        {
            "id": 1,
            "start_ms": 13_263,
            "end_ms": 16_432,
            "zh": "- 跟布兰蒂看好房子了 - 布兰蒂医师吗?",
            "en": "Just closed on a place with Brandy. As in Dr. Brandy?",
        },
        {
            "id": 2,
            "start_ms": 515_473,
            "end_ms": 518_100,
            "zh": "- 放手,贱人 - 晚餐是我规划的,我们要留下来",
            "en": "Let go, bitch. I planned this dinner. We are staying.",
        },
    ]
    split_21, _ = split_dual_speaker_and_clean_dashes(pre_merged_21)
    assert len(split_21) == 4, f"Expected 4 clean cues, got: {split_21}"
    assert split_21[0]["zh"] == "跟布兰蒂看好房子了" and split_21[0]["en"] == "Just closed on a place with Brandy."
    assert split_21[1]["zh"] == "布兰蒂医师吗?" and split_21[1]["en"] == "As in Dr. Brandy?"
    assert split_21[2]["zh"] == "放手,贱人" and split_21[2]["en"] == "Let go, bitch."
    assert split_21[3]["zh"] == "晚餐是我规划的,我们要留下来" and split_21[3]["en"] == "I planned this dinner. We are staying."

    # 4) Filler / stammer guard ('Yeah.', 'We, uh,') on long single-speaker cue
    filler_long = [
        {
            "id": 1,
            "start_ms": 0,
            "end_ms": 4200,
            "zh": "对，我们约好下周要跟艾瑞克会面，所以你完全不用担心这件事",
            "en": "Yeah. We, uh, we have a meeting with Eric on the books for next week, so don't worry about it.",
        }
    ]
    split_d, st_d = smart_split_long_subtitles(filler_long, use_fast_anchor_hints=False)
    assert len(split_d) == 2 and st_d["split_count"] == 1, f"Got: {split_d}"
    assert split_d[0]["en"].startswith("Yeah. We, uh, we have a meeting") and "Eric" in split_d[0]["en"]
    assert split_d[1]["en"] == "so don't worry about it."
    assert split_d[0]["zh"] == "对，我们约好下周要跟艾瑞克会面，" or split_d[0]["zh"] == "对，我们约好下周要跟艾瑞克会面"
    assert "不用担心" in split_d[1]["zh"]

    # Even without ', so...', syntactic split avoids 'Yeah.' / 'We, uh,' and breaks at prepositional boundary
    wrapped_en, n_ln = smart_wrap_subtitle_line(
        "Yeah. We, uh, we have a meeting with Eric on the books for next week, right before the board vote",
        47,
        95,
        30,
    )
    assert n_ln == 2 and r"\N" in wrapped_en, f"Expected 2-line wrap, got: {(wrapped_en, n_ln)}"
    w_left, w_right = wrapped_en.split(r"\N", 1)
    assert len(w_left) >= 25 and len(w_right) >= 25, f"Unbalanced syntactic wrap: {(w_left, w_right)}"

    # 5) Bidirectional waveform breath-valley resonance guides choice between two candidate commas
    two_comma_cue = {
        "id": 1,
        "start_ms": 0,
        "end_ms": 4000,
        "zh": "当你走进那间办公室的时候，一定要保持冷静，千万别露出任何破绽",
        "en": "When you walk into that office, stay completely calm, and never show any weakness at all.",
    }
    # Valley at ~34% (around 1360ms, bins 32..35 @ 25Hz) -> picks first comma!
    peaks_early = [70] * 32 + [15, 3, 3, 14] + [72] * 64
    wf_early = {"peaks_per_sec": 25, "slice_start_ms": 0, "peaks": peaks_early}
    e_p1, e_p2 = split_subtitle_cue_in_two(two_comma_cue, waveform_hint=wf_early)
    assert e_p1["en"] == "When you walk into that office,", f"Expected early comma cut, got: {e_p1['en']!r}"

    # Valley at ~62% (around 2480ms, bins 60..63 @ 25Hz) -> picks second comma!
    peaks_late = [70] * 60 + [14, 3, 3, 15] + [72] * 36
    wf_late = {"peaks_per_sec": 25, "slice_start_ms": 0, "peaks": peaks_late}
    l_p1, l_p2 = split_subtitle_cue_in_two(two_comma_cue, waveform_hint=wf_late)
    assert l_p1["en"] == "When you walk into that office, stay completely calm,", f"Expected late comma cut, got: {l_p1['en']!r}"

    # 6) Clause-inversion immunity + Spatial Balanced Wrap handoff (Solution 2 + Solution 4)
    inverted_cues = [
        {
            "id": 1,
            "start_ms": 0,
            "end_ms": 3800,
            "zh": "如果我知道你还在替他工作，我当初就绝不会回到这座城市来帮你",
            "en": "I never would have come back to this city to help you if I knew you were still working for him.",
        },
        # Fast-speech overlong cue (< 1.8s) -> protected from creating <0.8s flash cues!
        {
            "id": 2,
            "start_ms": 5000,
            "end_ms": 6350,
            "zh": "快把所有的紧急备用通道全部锁死千万不要让任何人溜进来",
            "en": "Lock down every single emergency backup corridor right now and do not let anybody slip inside!",
        },
    ]
    out_prot, st_prot = smart_split_long_subtitles(inverted_cues, use_fast_anchor_hints=False)
    assert len(out_prot) == 2 and st_prot["split_count"] == 0, f"Should protect inverted & fast cues: {st_prot}"
    assert st_prot["inverted_protected"] == 1 and st_prot["fast_protected"] == 1, f"Bad protection stats: {st_prot}"

    # And `export_ass` wraps the protected inverted English cue cleanly right before 'if I knew...'!
    ass_out = export_ass([out_prot[0]], DEFAULT_PRESETS[0], "bilingual")
    assert r"to help you\Nif I knew you were still working for him." in ass_out, f"Expected syntactic \\N before 'if I knew':\n{ass_out}"


def check_zh_sdh_alignment_punct_and_anim_blur() -> None:
    # 1) Chinese SDH inline & full-line cleaning (preserving foreign-lang notes & on-screen cards)
    cues = [
        {"id": 1, "start_ms": 1000, "end_ms": 2000, "zh": "[急促敲门声]", "en": ""},
        {"id": 2, "start_ms": 2100, "end_ms": 3100, "zh": "（轻笑）", "en": ""},
        {"id": 3, "start_ms": 3200, "end_ms": 4200, "zh": "- [女人] 阿列克谢？ - [门把手吱呀]", "en": "Alexei?"},
        {"id": 4, "start_ms": 4300, "end_ms": 5300, "zh": "- [倒吸气] - [柯蒂斯] 我——", "en": "- (gasps) - I--"},
        {"id": 5, "start_ms": 5400, "end_ms": 6400, "zh": "（重重叹气）好", "en": "Okay."},
        {"id": 6, "start_ms": 6500, "end_ms": 7500, "zh": "（法语）你好", "en": ""},
        {"id": 7, "start_ms": 7600, "end_ms": 8600, "zh": "（三年后）", "en": "Three Years Later"},
    ]
    diag = diagnose_bilingual_issues(cues)
    assert diag["pure_sdh_row_count"] == 2, f"Expected 2 pure ZH SDH rows, got {diag}"
    assert diag["inline_sdh_count"] == 3, f"Expected 3 inline SDH rows, got {diag}"

    cleaned, stats = clean_sdh_and_hearing_tags(cues)
    assert stats["removed_rows"] == 2
    assert len(cleaned) == 5
    assert cleaned[0]["zh"] == "阿列克谢？"
    assert cleaned[1]["zh"] == "我——" and cleaned[1]["en"] == "I--"
    assert cleaned[2]["zh"] == "好"
    assert cleaned[3]["zh"] == "（法语）你好"
    assert cleaned[4]["zh"] == "（三年后）" and cleaned[4]["en"] == "Three Years Later"

    # 2) Pure Chinese SDH must NOT pair with short spoken English lines (prevents 1-line shift)
    zh_side = [
        {"id": 1, "start_ms": 10_000, "end_ms": 11_000, "zh": "[低吼]", "en": ""},
        {"id": 2, "start_ms": 11_100, "end_ms": 12_500, "zh": "呃…你好", "en": ""},
    ]
    en_side = [
        {"id": 1, "start_ms": 10_800, "end_ms": 12_400, "zh": "", "en": "Uh... Hello."},
    ]
    merged = merge_two_subtitles(zh_side, en_side, align_mode="time", time_base="union")
    hello_row = next(r for r in merged if r.get("en") == "Uh... Hello.")
    assert hello_row["zh"] == "呃…你好", f"SDH stole short EN line: {merged}"

    # 3) Stray trailing slash / dash punctuation cleanup (no '火车！-！' or '他总得出门吧 /')
    dirty = [
        {"id": 1, "start_ms": 1000, "end_ms": 2000, "zh": "他总得出门吧 /", "en": "He's gotta go outside sometime."},
        {"id": 2, "start_ms": 2100, "end_ms": 3100, "zh": "那上学呢 /？", "en": "Well, what about school?"},
        {"id": 3, "start_ms": 3200, "end_ms": 4200, "zh": "火车！-", "en": "Train!"},
        {"id": 4, "start_ms": 4300, "end_ms": 5300, "zh": "哎哟…-", "en": "Ow..."},
    ]
    p_res = format_us_drama_punctuation(dirty)
    p_subs = p_res["subtitles"]
    assert p_subs[0]["zh"] == "他总得出门吧", p_subs[0]
    assert p_subs[1]["zh"] == "那上学呢", p_subs[1]
    assert p_subs[2]["zh"] == "火车", p_subs[2]
    assert p_subs[3]["zh"] == "哎哟……", p_subs[3]

    # 4) export_ass must NOT emit redundant leading \blur when anim tag already sets initial \blur
    lyric_cue = {
        "id": 1,
        "start_ms": 1000,
        "end_ms": 4000,
        "zh": "♪ 俄勒冈 ♪",
        "en": "♪ Oregon ♪",
        "pos": "top_right",
        "style_override": {"blur": 2.5, "anim": "shinkai_focus", "fade_in_ms": 150, "fade_out_ms": 150},
    }
    ass_lyric = export_ass([lyric_cue], DEFAULT_PRESETS[0], "bilingual")
    assert r"\blur2.5\fscx96" not in ass_lyric, f"Redundant \\blur2.5 emitted:\n{ass_lyric}"
    assert r"\fad(150,150)\fscx96\fscy96\blur3\t(0,400,0.45,\fscx100\fscy100\blur1.5)" in ass_lyric, ass_lyric

    # 5) 3-cue rapid-crosstalk slip ending in a ZH-only orphan must heal cleanly
    from core.subtitles import fix_split_orphan_lines, smart_wrap_subtitle_line
    slipped = [
        {"id": 1, "start_ms": 2729600, "end_ms": 2732920, "zh": "冷静点 我们好好谈", "en": "Stay calm. Let’s just talk about it, okay? I’m done with talking."},
        {"id": 2, "start_ms": 2732940, "end_ms": 2734070, "zh": "我没什么好谈的了！", "en": "No. No!"},
        {"id": 3, "start_ms": 2734070, "end_ms": 2735990, "zh": "不 别开枪", "en": ""},
    ]
    healed, cnt = fix_split_orphan_lines(slipped, mode="merge")
    assert cnt >= 1 and len(healed) == 3, (cnt, healed)
    assert healed[0]["en"] == "Stay calm. Let’s just talk about it, okay?", healed[0]
    assert healed[1]["en"] == "I’m done with talking.", healed[1]
    assert healed[2]["en"] == "No. No!", healed[2]

    # 6) 3+ speaker turns on one line should wrap cleanly at a speaker '-' boundary
    wrapped_multi, ln_cnt = smart_wrap_subtitle_line(
        "- 旺达…… - 嘿…… - 嘿 会没事的 好吗？ - 我去把车开过来", 70, 93, 21
    )
    assert ln_cnt == 2 and r"\N- " in wrapped_multi, (wrapped_multi, ln_cnt)


def check_sdh_colon_offset_lyrics_and_overlap_fixes() -> None:
    from core.subtitles import fix_overlapping_timestamps, remaining_overlaps

    # 1) English SDH speaker labels, compound speakers, dangling colons, empty ♪ ♪, & mixed lyrics
    dirty_sdh = [
        {"id": 1, "start_ms": 1000, "end_ms": 2000, "zh": "天啊", "en": "(whispering): Jesus."},
        {"id": 2, "start_ms": 2100, "end_ms": 3100, "zh": "你好", "en": "- (PAM): Hi. - (GREG): Hi."},
        {"id": 3, "start_ms": 3200, "end_ms": 4200, "zh": "哇", "en": "GREG and SAMANTHA: Whoa."},
        {"id": 4, "start_ms": 4300, "end_ms": 5300, "zh": "- 你没事吧 - 没事", "en": "- Hey! - PAM: You okay? - OFFICER 2: Get back!"},
        {"id": 5, "start_ms": 5400, "end_ms": 6400, "zh": "别说了", "en": "Please stop talking. - : Okay."},
        {"id": 6, "start_ms": 6500, "end_ms": 7500, "zh": "省省吧", "en": "Henry. : Save it."},
        {"id": 7, "start_ms": 7600, "end_ms": 8600, "zh": "我最怕的：你爸", "en": "I've become what I feared most: your dad."},
        {"id": 8, "start_ms": 8700, "end_ms": 9700, "zh": "", "en": "♪ ♪", "lyric": True, "pos": "top_right"},
        {"id": 9, "start_ms": 9800, "end_ms": 11800, "zh": "", "en": "(slow, distorted): ♪ Does his teeth ♪", "lyric": True, "pos": "top_right"},
        {"id": 10, "start_ms": 12000, "end_ms": 14000, "zh": "", "en": "- ♪ And he's rolling... ♪ - (growling)", "lyric": True, "pos": "top_right"},
        {"id": 11, "start_ms": 14100, "end_ms": 15100, "zh": "", "en": "(Lazarus snuffling)"},
        {"id": 12, "start_ms": 15200, "end_ms": 16200, "zh": "", "en": "(Greg mouthing)"},
        {"id": 13, "start_ms": 16300, "end_ms": 17300, "zh": "", "en": '- (bicycle bell dings) - ("I Need You" by Jon Batiste)'},
        {"id": 14, "start_ms": 17400, "end_ms": 18400, "zh": "三年后", "en": "[Three Years Later]"},
    ]
    cleaned, sdh_st = clean_sdh_and_hearing_tags(dirty_sdh)
    assert sdh_st["removed_rows"] == 4, f"Expected 4 pure SDH rows removed: {sdh_st}"
    by_s = {r["start_ms"]: r for r in cleaned}
    assert by_s[1000]["en"] == "Jesus.", by_s[1000]
    assert by_s[2100]["en"] == "- Hi. - Hi.", by_s[2100]
    assert by_s[3200]["en"] == "Whoa.", by_s[3200]
    assert by_s[4300]["en"] == "- Hey! - You okay? - Get back!", by_s[4300]
    assert by_s[5400]["en"] == "Please stop talking. - Okay.", by_s[5400]
    assert by_s[6500]["en"] == "Henry. Save it.", by_s[6500]
    assert by_s[7600]["en"] == "I've become what I feared most: your dad.", by_s[7600]
    assert 8700 not in by_s, "Empty ♪ ♪ row must be removed"
    assert by_s[9800]["en"] == "♪ Does his teeth ♪", by_s[9800]
    assert by_s[12000]["en"] == "♪ And he's rolling... ♪", by_s[12000]
    assert 16300 not in by_s, "Paired sound+song credit SDH row must be removed"
    assert by_s[17400]["en"] == "[Three Years Later]", by_s[17400]

    # 2) Global time offset auto-detection & compensation (-1100ms CN shift) in merge_two_subtitles
    en_base = [
        {"id": i + 1, "start_ms": 5000 + i * 1600, "end_ms": 5000 + i * 1600 + 1300, "zh": "", "en": f"Line {i}"}
        for i in range(40)
    ]
    cn_shifted = [
        {"id": i + 1, "start_ms": 5000 + i * 1600 - 1100, "end_ms": 5000 + i * 1600 + 200, "zh": f"台词 {i}", "en": ""}
        for i in range(40)
    ]
    merged_off, st_off = merge_two_subtitles(en_base, cn_shifted, align_mode="time", time_base="union", return_stats=True)
    assert abs(st_off["detected_offset_ms"] - 1100) <= 50, f"Offset not detected: {st_off}"
    assert len(merged_off) == 40 and st_off["matched_count"] == 40, st_off
    for i, row in enumerate(merged_off):
        assert row["zh"] == f"台词 {i}" and row["en"] == f"Line {i}", f"Row {i} misaligned: {row}"
        assert row["end_ms"] - row["start_ms"] <= 1400, f"Union time bloated by offset: {row}"

    # 3) Cross-plane lyric pairing (top_right EN ♪ + bottom CN without ♪), isolating scene cards
    en_lyrics = [
        {"id": 1, "start_ms": 50_000, "end_ms": 52_000, "zh": "", "en": "♪ And I'm so dizzy ♪", "pos": "top_right", "lyric": True},
        {"id": 2, "start_ms": 52_100, "end_ms": 54_000, "zh": "", "en": "♪ Don't know what hit me ♪", "pos": "top_right", "lyric": True},
        {"id": 3, "start_ms": 54_100, "end_ms": 56_000, "zh": "", "en": "♪ But I'll be all right ♪", "pos": "top_right", "lyric": True},
        {"id": 4, "start_ms": 70_000, "end_ms": 74_000, "zh": "", "en": "♪ When you're a fool in love ♪", "pos": "top_right", "lyric": True},
    ]
    cn_lyrics = [
        {"id": 1, "start_ms": 50_100, "end_ms": 55_900, "zh": "天旋地转 不知是什么击中我 但我不会有事", "en": ""},
        {"id": 2, "start_ms": 71_000, "end_ms": 73_000, "zh": "（芝加哥纪念医院）", "en": ""},
    ]
    merged_lyr = merge_two_subtitles(en_lyrics, cn_lyrics, align_mode="time", time_base="union")
    song_row = next(r for r in merged_lyr if "天旋地转" in r.get("zh", ""))
    assert song_row.get("pos") == "top_right" and song_row.get("lyric"), song_row
    assert "dizzy" in song_row["en"] and "all right" in song_row["en"], song_row
    card_row = next(r for r in merged_lyr if "芝加哥纪念医院" in r.get("zh", ""))
    assert card_row.get("en", "") == "" and card_row.get("pos", "") != "top_right", card_row

    # 4) Contained/out-of-order overlap must NOT crush long later cue to a ~0.37s flash cue
    overlap_cues = [
        {"id": 1, "start_ms": 139_650, "end_ms": 140_310, "zh": "早", "en": "Hey, man."},
        {"id": 2, "start_ms": 139_260, "end_ms": 143_830, "zh": "爱德华多 亲爱的 我们不是说过你不能用我们的浴室", "en": "Uh, Eduardo, sweetheart, we talked about you using our bathroom."},
    ]
    fixed_ov, ov_cnt = fix_overlapping_timestamps(overlap_cues)
    assert ov_cnt == 1 and remaining_overlaps(fixed_ov) == 0, (ov_cnt, fixed_ov)
    assert fixed_ov[0]["start_ms"] == 139_650 and fixed_ov[0]["end_ms"] == 140_310
    assert fixed_ov[1]["start_ms"] == 140_330 and fixed_ov[1]["end_ms"] == 143_830, fixed_ov[1]

    # 5) Staggered multi-row dual-speaker chain (Focker.In-Law 1:16:36 liar scene) must align turn-by-turn!
    from core.subtitles import detect_misaligned_bilingual_cues, repair_misaligned_bilingual_cues
    cn_liar = [
        {"id": 1, "start_ms": 4597_680, "end_ms": 4599_260, "zh": "-我？骗子？ -对", "en": ""},
        {"id": 2, "start_ms": 4599_350, "end_ms": 4602_350, "zh": "-你才是骗子 -什么？", "en": ""},
        {"id": 3, "start_ms": 4602_430, "end_ms": 4603_310, "zh": "-对 -什么叫我才是？", "en": ""},
        {"id": 4, "start_ms": 4603_390, "end_ms": 4604_640, "zh": "你满嘴谎话", "en": ""},
    ]
    en_liar = [
        {"id": 1, "start_ms": 4596_840, "end_ms": 4598_590, "zh": "", "en": "I'm a liar?"},
        {"id": 2, "start_ms": 4598_720, "end_ms": 4601_390, "zh": "", "en": "- Yeah. - Okay, you're the liar."},
        {"id": 3, "start_ms": 4601_600, "end_ms": 4602_720, "zh": "", "en": "- What? - Yeah."},
        {"id": 4, "start_ms": 4602_850, "end_ms": 4604_350, "zh": "", "en": "- Okay, how? - You... All you do is lie."},
    ]
    merged_liar = merge_two_subtitles(en_liar, cn_liar, align_mode="time", time_base="union")
    pairs_liar = [(r["zh"], r["en"]) for r in merged_liar]
    assert pairs_liar == [
        ("我？骗子？", "I'm a liar?"),
        ("对", "Yeah."),
        ("你才是骗子", "Okay, you're the liar."),
        ("什么？", "What?"),
        ("对", "Yeah."),
        ("什么叫我才是？", "Okay, how?"),
        ("你满嘴谎话", "You... All you do is lie."),
    ], f"Staggered dual-speaker chain misaligned: {pairs_liar}"

    # 6) Already-merged misaligned window must be detected and repaired (with optional translation hints)
    already_bad = [
        {"id": 1, "start_ms": 10_000, "end_ms": 11_000, "zh": "对", "en": ""},
        {"id": 2, "start_ms": 11_050, "end_ms": 12_000, "zh": "你才是骗子", "en": "Yeah."},
        {"id": 3, "start_ms": 12_050, "end_ms": 13_300, "zh": "什么", "en": "Okay, you're the liar."},
        {"id": 4, "start_ms": 13_350, "end_ms": 14_000, "zh": "对", "en": "What?"},
        {"id": 5, "start_ms": 14_050, "end_ms": 14_800, "zh": "什么叫我才是", "en": "Yeah."},
        {"id": 6, "start_ms": 14_850, "end_ms": 16_000, "zh": "你满嘴谎话", "en": "Okay, how?"},
    ]
    flagged_bad = detect_misaligned_bilingual_cues(already_bad)
    assert len(flagged_bad) >= 4, f"Expected misaligned rows to be flagged: {flagged_bad}"
    fake_trans = {
        "Yeah.": "对",
        "Okay, you're the liar.": "好吧，你才是骗子。",
        "What?": "什么？",
        "Okay, how?": "好吧，怎么说？",
    }
    repaired_bad, rep_st = repair_misaligned_bilingual_cues(
        already_bad,
        translator_fn=lambda txts, _d: [fake_trans.get(t, "") for t in txts],
    )
    assert rep_st["repaired_windows"] == 1, rep_st
    rep_pairs = [(r["zh"], r["en"]) for r in repaired_bad if r["zh"] and r["en"]]
    assert ("你才是骗子", "Okay, you're the liar.") in rep_pairs, rep_pairs
    assert ("什么", "What?") in rep_pairs, rep_pairs


def check_advanced_alignment_capabilities() -> None:
    from core.subtitles import detect_misaligned_bilingual_cues, repair_misaligned_bilingual_cues

    # 1) Large constant offset (+9.5s studio logo difference)
    en_logo = [
        {"id": i + 1, "start_ms": 15_000 + i * 2400 + (i % 3) * 180, "end_ms": 15_000 + i * 2400 + (i % 3) * 180 + 1600, "zh": "", "en": f"Dialogue {i}"}
        for i in range(45)
    ]
    cn_logo = [
        {"id": i + 1, "start_ms": en_logo[i]["start_ms"] - 9500, "end_ms": en_logo[i]["end_ms"] - 9500, "zh": f"台词 {i}", "en": ""}
        for i in range(45)
    ]
    m_logo, st_logo = merge_two_subtitles(en_logo, cn_logo, align_mode="time", time_base="union", return_stats=True)
    assert abs(st_logo["detected_offset_ms"] - 9500) <= 60, st_logo
    assert st_logo["matched_count"] == 45 and len(m_logo) == 45, st_logo
    assert all(m_logo[i]["zh"] == f"台词 {i}" and m_logo[i]["en"] == f"Dialogue {i}" for i in range(45))

    # 2) Cinema FPS linear drift (23.976fps vs 25fps PAL speedup -> >15s cumulative drift!)
    fps_ratio = 25.0 / 23.976023976
    cn_fps = [
        {"id": i + 1, "start_ms": 10_000 + i * 5200 + (i % 5) * 370, "end_ms": 10_000 + i * 5200 + (i % 5) * 370 + 1800, "zh": f"第{i}句", "en": ""}
        for i in range(100)
    ]
    en_fps = [
        {
            "id": i + 1,
            "start_ms": int(round(c["start_ms"] * fps_ratio)) + 400,
            "end_ms": int(round(c["end_ms"] * fps_ratio)) + 400,
            "zh": "",
            "en": f"Line {i}",
        }
        for i, c in enumerate(cn_fps)
    ]
    m_fps, st_fps = merge_two_subtitles(en_fps, cn_fps, align_mode="time", time_base="en", return_stats=True)
    assert st_fps["detected_warp_mode"] == "linear" and st_fps["detected_drift_ms"] >= 15_000, st_fps
    assert st_fps["matched_count"] == 100 and len(m_fps) == 100, st_fps
    assert all(m_fps[i]["zh"] == f"第{i}句" and m_fps[i]["en"] == f"Line {i}" for i in range(100))

    # 3) Piecewise step-cut offset (Act 1 offset=0ms, Act 2 jumps +3200ms after mid-episode cut)
    en_step = []
    cn_step = []
    t_cur = 5_000
    for i in range(120):
        dur = 1400 + (i % 4) * 350
        en_step.append({"id": i + 1, "start_ms": t_cur, "end_ms": t_cur + dur, "zh": "", "en": f"Step {i}"})
        shift = 0 if i < 60 else -3200
        cn_step.append({"id": i + 1, "start_ms": t_cur + shift, "end_ms": t_cur + dur + shift, "zh": f"分段 {i}", "en": ""})
        t_cur += dur + 800 + (i % 5) * 290
    m_step, st_step = merge_two_subtitles(en_step, cn_step, align_mode="time", time_base="en", return_stats=True)
    assert st_step["detected_warp_mode"] == "piecewise" and st_step["detected_drift_ms"] >= 2800, st_step
    matched_exact = sum(1 for r in m_step if r["zh"] and r["en"] and r["zh"].split()[-1] == r["en"].split()[-1])
    assert matched_exact >= 116, f"Expected >=116/120 exact piecewise matches, got {matched_exact}"

    # 4) Unified cross-plane lyric DP competition (prevents bottom spoken cue from stealing lyric translation!)
    en_song_mix = [
        {"id": 1, "start_ms": 4230_100, "end_ms": 4233_900, "zh": "", "en": "♪ How many times do I have to tell you? ♪", "pos": "top_right", "lyric": True},
        {"id": 2, "start_ms": 4234_000, "end_ms": 4235_400, "zh": "", "en": "♪ Even when you cry, you're beaut... ♪", "pos": "top_right", "lyric": True},
        {"id": 3, "start_ms": 4234_700, "end_ms": 4236_100, "zh": "", "en": "That's enough."},
        {"id": 4, "start_ms": 4236_200, "end_ms": 4237_000, "zh": "", "en": "Okay. Okay."},
    ]
    cn_song_mix = [
        {"id": 1, "start_ms": 4230_229, "end_ms": 4234_107, "zh": "我到底要说多少遍才行？", "en": ""},
        {"id": 2, "start_ms": 4234_191, "end_ms": 4235_484, "zh": "即使你哭起来也美得...", "en": ""},
        {"id": 3, "start_ms": 4235_567, "end_ms": 4236_200, "zh": "好了 够了", "en": ""},
        {"id": 4, "start_ms": 4236_220, "end_ms": 4236_950, "zh": "好", "en": ""},
    ]
    m_song = merge_two_subtitles(en_song_mix, cn_song_mix, align_mode="time", time_base="union")
    cry_row = next(r for r in m_song if "哭" in r.get("zh", ""))
    assert cry_row.get("pos") == "top_right" and "cry" in cry_row["en"], f"Lyric stolen by spoken dialogue: {m_song}"
    enough_row = next(r for r in m_song if "够了" in r.get("zh", ""))
    assert "enough" in enough_row["en"].lower() and enough_row.get("pos", "") != "top_right", m_song

    # Simultaneous untranslated background lyric + bilingual spoken dialogue must NOT steal spoken dialogue
    en_bg_lyr = [
        {"id": 1, "start_ms": 10_000, "end_ms": 14_000, "zh": "", "en": "♪ Background song playing softly ♪", "pos": "top_right", "lyric": True},
        {"id": 2, "start_ms": 10_200, "end_ms": 12_000, "zh": "", "en": "Let's go home now."},
        {"id": 3, "start_ms": 12_200, "end_ms": 13_900, "zh": "", "en": "Wait for me."},
    ]
    cn_bg_lyr = [
        {"id": 1, "start_ms": 10_250, "end_ms": 11_950, "zh": "我们现在回家吧", "en": ""},
        {"id": 2, "start_ms": 12_250, "end_ms": 13_850, "zh": "等等我", "en": ""},
    ]
    m_bg = merge_two_subtitles(en_bg_lyr, cn_bg_lyr, align_mode="time", time_base="union")
    home_row = next(r for r in m_bg if "回家" in r.get("zh", ""))
    assert home_row["en"] == "Let's go home now." and home_row.get("pos", "") != "top_right", m_bg
    lyr_unmatched = next(r for r in m_bg if "Background song" in r.get("en", ""))
    assert lyr_unmatched["zh"] == "" and lyr_unmatched.get("pos") == "top_right", m_bg

    # 5) Number normalization, scale shorthand, repetition & evaluative reaction protection (zero false positives!)
    clean_num_cues = [
        {"id": 1, "start_ms": 1000, "end_ms": 4000, "zh": "总统先生 一枚炸弹之母就要1600万美元", "en": "Mr. President, the GBUs cost us $16 million apiece, sir."},
        {"id": 2, "start_ms": 5000, "end_ms": 7000, "zh": "休息10分钟", "en": "That's ten minutes, everybody."},
        {"id": 3, "start_ms": 8000, "end_ms": 10000, "zh": "20座左右", "en": "Twenty or so."},
        {"id": 4, "start_ms": 11000, "end_ms": 13000, "zh": "好的 1200美元", "en": "Um, okay. 1,200? Mm-hmm."},
        {"id": 5, "start_ms": 14000, "end_ms": 16000, "zh": "还是付1200", "en": "And we just stay at 12."},
        {"id": 6, "start_ms": 17000, "end_ms": 20000, "zh": "毁掉……", "en": "Blow it up. Blow it up. Blow it up. Blow it up..."},
        {"id": 7, "start_ms": 21000, "end_ms": 23000, "zh": "好了 够了 好", "en": "Okay. Okay."},
        {"id": 8, "start_ms": 24000, "end_ms": 26500, "zh": "上帝保佑 上帝保佑", "en": "Godspeed. Godspeed."},
        {"id": 9, "start_ms": 27000, "end_ms": 29500, "zh": "也许四千亿 甚至更高", "en": "Maybe 400, maybe. Upward."},
        {"id": 10, "start_ms": 30000, "end_ms": 32000, "zh": "说了 很顺利", "en": "Oh, yeah, yeah. Good."},
        {"id": 11, "start_ms": 32100, "end_ms": 34000, "zh": "太好了", "en": "That would be amazing."},
        {"id": 12, "start_ms": 34100, "end_ms": 36000, "zh": "我去跟杰克说", "en": "I'll talk to Jack."},
        # Donor-row protection: healthy row #13 must not cause #14/#15 to be flagged
        {"id": 13, "start_ms": 40000, "end_ms": 41000, "zh": "好", "en": "Okay, okay. Okay, okay."},
        {"id": 14, "start_ms": 41050, "end_ms": 41900, "zh": "行了 够了", "en": "That's enough."},
        {"id": 15, "start_ms": 41950, "end_ms": 42800, "zh": "好了 那……", "en": "That's..."},
    ]
    assert detect_misaligned_bilingual_cues(clean_num_cues) == [], f"False positives: {detect_misaligned_bilingual_cues(clean_num_cues)}"

    # Clean 2-cue human clause inversion must NOT be flagged or corrupted by DP repair!
    clause_inv = [
        {"id": 1, "start_ms": 484_610, "end_ms": 486_380, "zh": "你要我做什么", "en": "So what do you want me to do, Sandy?"},
        {"id": 2, "start_ms": 486_400, "end_ms": 488_130, "zh": "为了比它大十倍的东西", "en": "Shut down a billion-dollar platform"},
        {"id": 3, "start_ms": 488_150, "end_ms": 490_510, "zh": "关掉一座十亿美元的钻油平台", "en": "over something that's ten times the size of my dick?"},
    ]
    assert detect_misaligned_bilingual_cues(clause_inv) == [], f"Clause inversion falsely flagged: {detect_misaligned_bilingual_cues(clause_inv)}"
    inv_rep, inv_st = repair_misaligned_bilingual_cues(clause_inv, use_translation_hints=False)
    assert inv_st["repaired_windows"] == 0 and len(inv_rep) == 3, (inv_st, inv_rep)

    # Genuine number conflict IS still detected
    bad_num = [{"id": 1, "start_ms": 1000, "end_ms": 3000, "zh": "他在1942年出生", "en": "He was born in 1984."}]
    assert detect_misaligned_bilingual_cues(bad_num) == [0]

    # 6) Offline local shift & orphan-neighbor repair (no translator needed!)
    shifted_offline = [
        {"id": 1, "start_ms": 1824_100, "end_ms": 1825_010, "zh": "怎么回事", "en": "Honey, what do you need?"},
        {"id": 2, "start_ms": 1825_030, "end_ms": 1825_650, "zh": "亲爱的 你要什么", "en": "Water?"},
        {"id": 3, "start_ms": 1825_660, "end_ms": 1826_160, "zh": "水", "en": "Oh. Oh, my God."},
        {"id": 4, "start_ms": 1826_160, "end_ms": 1827_240, "zh": "老天 我们该怎么帮他", "en": "How-how do we help?"},
        {"id": 5, "start_ms": 1827_330, "end_ms": 1828_140, "zh": "福克先生", "en": "How do we help?"},
        {"id": 6, "start_ms": 1828_160, "end_ms": 1828_660, "zh": "好……", "en": "Mr. F!"},
        {"id": 7, "start_ms": 1828_580, "end_ms": 1830_540, "zh": "借过", "en": "Okay, um..."},
    ]
    rep_off, st_off_rep = repair_misaligned_bilingual_cues(shifted_offline, use_translation_hints=False)
    assert st_off_rep["repaired_windows"] == 1, st_off_rep
    pairs_off = {(r["zh"], r["en"]) for r in rep_off if r["zh"] and r["en"]}
    assert ("亲爱的 你要什么", "Honey, what do you need?") in pairs_off, pairs_off
    assert ("水", "Water?") in pairs_off, pairs_off
    assert ("好……", "Okay, um...") in pairs_off, pairs_off

    # Orphan-neighbor shift repair (EN-only orphan after shifted bilingual chain)
    orphan_shift = [
        {"id": 1, "start_ms": 3983_810, "end_ms": 3984_630, "zh": "好 谢谢你", "en": "All right? We'll go find it."},
        {"id": 2, "start_ms": 3984_650, "end_ms": 3985_500, "zh": "没事 应该的", "en": "Thank you. Okay. Okay."},
        {"id": 3, "start_ms": 3985_520, "end_ms": 3986_730, "zh": "我不知道还能丢在哪儿", "en": "Yeah, yeah, yeah. Of course."},
        {"id": 4, "start_ms": 3986_730, "end_ms": 3987_400, "zh": "", "en": "I just don't know where else it could be."},
    ]
    rep_orp, st_orp = repair_misaligned_bilingual_cues(orphan_shift, use_translation_hints=False)
    assert st_orp["repaired_windows"] == 1, st_orp
    assert any(
        r["zh"] == "我不知道还能丢在哪儿" and r["en"] == "I just don't know where else it could be."
        for r in rep_orp
    ), rep_orp

    # 7) Cross-cue clause boundary rebalancing
    straddle = [
        {"id": 1, "start_ms": 325_700, "end_ms": 327_260, "zh": "拜托 这也太荒唐了 你们还要搜我的身吗", "en": "Come on. This is ridiculous."},
        {"id": 2, "start_ms": 327_280, "end_ms": 330_020, "zh": "没错 请你帮忙", "en": "You want to search me? I'm... Yes. Yes, actually. I'm... I'd like for you to."},
        {"id": 3, "start_ms": 420_340, "end_ms": 421_230, "zh": "不是吧", "en": "Oh, no. What are you talking about?"},
        {"id": 4, "start_ms": 421_250, "end_ms": 422_730, "zh": "你们在说什么 这就是避孕药", "en": "It's birth control."},
        {"id": 5, "start_ms": 4407_780, "end_ms": 4408_890, "zh": "不用了 谢谢", "en": "Nah. No, thanks. Hey, have you seen that bag"},
        {"id": 6, "start_ms": 4408_910, "end_ms": 4410_640, "zh": "对了 你见过凯文送我们的那个包吗 就是放在书房里的那个", "en": "that Kevin gave us that was in the den?"},
    ]
    rep_str, st_str = repair_misaligned_bilingual_cues(straddle, use_translation_hints=False)
    assert st_str["rebalanced_boundaries"] == 3, st_str
    assert rep_str[0]["en"] == "Come on. This is ridiculous. You want to search me?", rep_str[0]
    assert rep_str[2]["en"] == "Oh, no. What are you talking about?" and rep_str[2]["zh"] == "不是吧 你们在说什么", rep_str[2]
    assert rep_str[4]["en"] == "Nah. No, thanks.", rep_str[4]
    assert rep_str[5]["en"] == "Hey, have you seen that bag that Kevin gave us that was in the den?", rep_str[5]

    # 8) ASS duplicate-event collapsing must preserve consecutive repeated spoken lines separated by 20ms!
    rep_ass = "\n".join([
        "[Script Info]",
        "ScriptType: v4.00+",
        "[V4+ Styles]",
        "Format: Name, Fontname, Fontsize, Alignment",
        "Style: ZH,Arial,48,2",
        "Style: EN,Arial,36,2",
        "[Events]",
        "Format: Layer, Start, End, Style, Name, MarginL, MarginR, MarginV, Effect, Text",
        r"Dialogue: 1,0:09:21.35,0:09:22.71,ZH,,0,0,56,,同款哦",
        r"Dialogue: 0,0:09:21.35,0:09:22.71,EN,,0,0,15,,Twinsies.",
        r"Dialogue: 1,0:09:22.73,0:09:23.79,ZH,,0,0,56,,同款",
        r"Dialogue: 0,0:09:22.73,0:09:23.79,EN,,0,0,15,,Twinsies.",
    ])
    parsed_rep = parse_ass(rep_ass)
    assert len(parsed_rep) == 2, f"Consecutive spoken Twinsies collapsed wrongly: {parsed_rep}"
    assert parsed_rep[0]["zh"] == "同款哦" and parsed_rep[0]["en"] == "Twinsies."
    assert parsed_rep[1]["zh"] == "同款" and parsed_rep[1]["en"] == "Twinsies."

    # 9) Isolated 1-vs-1 asymmetric dual-speaker cue keeps `-` intact instead of stripping it during merge
    iso_cn = [{"id": 1, "start_ms": 888_300, "end_ms": 889_980, "zh": "嗨", "en": ""}]
    iso_en = [{"id": 1, "start_ms": 888_300, "end_ms": 889_980, "zh": "", "en": "- You look good. And, uh... - Hi."}]
    m_iso = merge_two_subtitles(iso_en, iso_cn, align_mode="time", time_base="union")
    assert len(m_iso) == 1 and "- You look good." in m_iso[0]["en"] and "- Hi." in m_iso[0]["en"], m_iso

    # 10) Short 1-2 word spoken EN ('Good luck.') must NOT be stolen by a Chinese title card ('《拿钱就跑》'),
    #     and a dual-speaker turn ('- 坐下吧…… - 祝你好运') must cleanly spill '祝你好运' across a 20ms frame gap
    #     to reunite with 'Good luck.' — both at merge time (symmetric) and via SmartFix on already-merged cues!
    from core.subtitles import _is_en_spoken_dialogue_not_note

    for spoken_s in ("Good luck.", "Thanks.", "Wait.", "No!", "Really?", "- Good luck", "I think we should go"):
        assert _is_en_spoken_dialogue_not_note(spoken_s), f"Expected spoken=True: {spoken_s!r}"
    for card_s in (
        "Take the Money and Run",
        '"Take the Money and Run."',
        "Three Years Later",
        "St. Mary",
        "NEW YORK",
        "Mr. Smith",
        "U.S.A.",
        "8:00 a.m.",
    ):
        assert not _is_en_spoken_dialogue_not_note(card_s), f"Expected spoken=False: {card_s!r}"

    card_cn = [
        {"id": 1, "start_ms": 224_000, "end_ms": 226_510, "zh": "好的 嗯……我觉得我们该找座位了", "en": ""},
        {"id": 2, "start_ms": 226_530, "end_ms": 227_610, "zh": "- 先走了 - 我们该……", "en": ""},
        {"id": 3, "start_ms": 227_630, "end_ms": 228_760, "zh": "- 坐下吧…… - 祝你好运", "en": ""},
        {"id": 4, "start_ms": 228_780, "end_ms": 229_080, "zh": "《拿钱就跑》", "en": ""},
    ]
    card_en = [
        {"id": 1, "start_ms": 224_000, "end_ms": 226_510, "zh": "", "en": "Okay. Um... ...I think we should find our seats."},
        {"id": 2, "start_ms": 226_530, "end_ms": 227_610, "zh": "", "en": "- Yeah. We'll go. Okay. - We should..."},
        {"id": 3, "start_ms": 227_630, "end_ms": 228_760, "zh": "", "en": "You get some seats. Get some seats."},
        {"id": 4, "start_ms": 228_780, "end_ms": 229_080, "zh": "", "en": "Good luck."},
    ]
    for a, b in ((card_en, card_cn), (card_cn, card_en)):
        for tb in ("union", "en", "zh"):
            m_card = merge_two_subtitles(a, b, align_mode="time", time_base=tb)
            assert all(not any(k.startswith("_") for k in r) for r in m_card), m_card
            assert any(r["zh"] == "坐下吧……" and r["en"] == "You get some seats. Get some seats." for r in m_card), m_card
            assert any(r["zh"] == "祝你好运" and r["en"] == "Good luck." for r in m_card), m_card
            assert any(r["zh"] == "《拿钱就跑》" and r["en"] == "" for r in m_card), m_card

    # Already-merged SmartFix repair rescues polluted title-card row & preserves genuine title-card pairs
    polluted_merged = [
        {"id": 1, "start_ms": 226_530, "end_ms": 227_610, "zh": "- 先走了 - 我们该……", "en": "- Yeah. We'll go. Okay. - We should..."},
        {"id": 2, "start_ms": 227_630, "end_ms": 228_760, "zh": "- 坐下吧…… - 祝你好运", "en": "You get some seats. Get some seats."},
        {"id": 3, "start_ms": 228_780, "end_ms": 229_080, "zh": "《拿钱就跑》", "en": "Good luck."},
        {"id": 4, "start_ms": 240_000, "end_ms": 242_000, "zh": "《拿钱就跑》", "en": "Take the Money and Run"},
        {"id": 5, "start_ms": 245_000, "end_ms": 246_000, "zh": "（好吧）", "en": "Okay."},
    ]
    rep_card, st_card = repair_misaligned_bilingual_cues(polluted_merged, use_translation_hints=False, time_base="union")
    assert st_card["repaired_cues"] >= 2 and st_card["remaining_suspect_count"] == 0, st_card
    assert any(r["zh"] == "坐下吧……" and r["en"] == "You get some seats. Get some seats." for r in rep_card), rep_card
    assert any(r["zh"] == "祝你好运" and r["en"] == "Good luck." for r in rep_card), rep_card
    assert any(r["zh"] == "《拿钱就跑》" and r["en"] == "" for r in rep_card), rep_card
    assert any(r["zh"] == "《拿钱就跑》" and r["en"] == "Take the Money and Run" for r in rep_card), rep_card
    assert any(r["zh"] == "（好吧）" and r["en"] == "Okay." for r in rep_card), rep_card

    # 11) Cascaded multi-cue clause straddling + scene-note bridging + quoted title card pairing
    #     (real patterns from Apple TV+ bilingual subtitles)
    cascaded_real = [
        # 4-cue cascade (#38-#41)
        {"id": 1, "start_ms": 145_320, "end_ms": 147_290, "zh": "你说安珀琳恩知道我会去的", "en": "And you said Amber-Linn knows I’m coming, right?"},
        {"id": 2, "start_ms": 147_310, "end_ms": 148_900, "zh": "对吧", "en": "Yes, she does, and she’s excited."},
        {"id": 3, "start_ms": 148_910, "end_ms": 149_840, "zh": "她知道 她很激动", "en": "Really?"},
        {"id": 4, "start_ms": 149_850, "end_ms": 152_340, "zh": "真的吗 感觉她一直都不喜欢我", "en": "’Cause she never seemed to like me."},
        # Scene note sitting between dual-speaker cue and spilled EN + quoted Title Case card (#71-#74)
        {"id": 5, "start_ms": 227_640, "end_ms": 228_760, "zh": "- 坐下吧…… - 祝你好运", "en": "You get some seats. Get some seats."},
        {"id": 6, "start_ms": 228_780, "end_ms": 229_280, "zh": "《拿钱就跑》", "en": ""},
        {"id": 7, "start_ms": 228_780, "end_ms": 229_280, "zh": "", "en": "Good luck."},
        {"id": 8, "start_ms": 229_110, "end_ms": 231_140, "zh": "", "en": '"Take the Money and Run."'},
        # 3-cue cascade (#301-#303)
        {"id": 9, "start_ms": 1057_600, "end_ms": 1060_710, "zh": "不好意思 请为单身女士让道……", "en": "Excuse us. Single lady coming through. Single lady, go ahead. I’m not going."},
        {"id": 10, "start_ms": 1060_730, "end_ms": 1061_640, "zh": "我不去", "en": "No, no, you have to."},
        {"id": 11, "start_ms": 1061_670, "end_ms": 1062_580, "zh": "不 你必须的 你是单身", "en": "You’re single."},
        # 3-cue cascade (#409-#411)
        {"id": 12, "start_ms": 1388_230, "end_ms": 1389_040, "zh": "抛媚眼", "en": "I made eyes? Who are you, my grandmother?"},
        {"id": 13, "start_ms": 1389_060, "end_ms": 1390_220, "zh": "你是我奶奶那辈的", "en": "Oh, shut up!"},
        {"id": 14, "start_ms": 1390_220, "end_ms": 1392_000, "zh": "闭嘴 你总是喜欢小题大做", "en": "You were always looking for drama."},
        # 2-cue short-question straddle (#513-#514)
        {"id": 15, "start_ms": 1852_230, "end_ms": 1853_820, "zh": "我和你分享实时定位了", "en": "I shared my location with you. Why?"},
        {"id": 16, "start_ms": 1853_840, "end_ms": 1856_110, "zh": "为什么 我要回萝瑞尔家", "en": "Uh, I’m going back to Laurel’s place."},
    ]
    rep_cas, st_cas = repair_misaligned_bilingual_cues(cascaded_real, use_translation_hints=False, time_base="union")
    assert st_cas["remaining_suspect_count"] == 0, st_cas
    assert all(not any(k.startswith("_") for k in r) for r in rep_cas), rep_cas
    assert any(r["zh"] == "真的吗" and r["en"] == "Really?" for r in rep_cas), rep_cas
    assert any(r["zh"] == "祝你好运" and r["en"] == "Good luck." for r in rep_cas), rep_cas
    assert any(r["zh"] == "《拿钱就跑》" and r["en"] == '"Take the Money and Run."' for r in rep_cas), rep_cas
    assert any(r["zh"] == "我不去" and r["en"] == "I’m not going." for r in rep_cas), rep_cas
    assert any(r["zh"] == "不 你必须的" and r["en"] == "No, no, you have to." for r in rep_cas), rep_cas
    assert any(r["zh"] == "你是单身" and r["en"] == "You’re single." for r in rep_cas), rep_cas
    assert any(r["zh"] == "你是我奶奶那辈的" and r["en"] == "Who are you, my grandmother?" for r in rep_cas), rep_cas
    assert any(r["zh"] == "闭嘴" and r["en"] == "Oh, shut up!" for r in rep_cas), rep_cas
    assert any(r["zh"] == "为什么" and r["en"] == "Why?" for r in rep_cas), rep_cas


if __name__ == "__main__":
    check_flaw1_symmetry_and_no_snowball()
    check_flaw2_ass_vector_and_frame_dedup()
    check_flaw3_top_plane_isolation()
    check_flaw4_sdh_and_credits_isolation()
    check_flaw5_dual_track_and_flattened_lines()
    check_ready_made_bilingual_ass_upgrades()
    check_smart_long_split_and_balanced_wrap()
    check_zh_sdh_alignment_punct_and_anim_blur()
    check_sdh_colon_offset_lyrics_and_overlap_fixes()
    check_advanced_alignment_capabilities()
    check_large_movie_performance()
    print("All bilingual merge & parsing checks passed.")
