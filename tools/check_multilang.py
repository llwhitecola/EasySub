"""Offline regression suite for multi-language (JP / KO / EU / ZH-TW) parsing, ASR & translation.

    python tools/check_multilang.py
"""

from __future__ import annotations

import json
import sys
import tempfile
from pathlib import Path
from urllib.parse import parse_qs
from unittest.mock import patch

import httpx

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

import app  # noqa: E402
from app import _build_trans_cfg, _resolve_export_lang_suffix  # noqa: E402
from core import media_ai, tmdb  # noqa: E402
from core.subtitles import (  # noqa: E402
    clean_sdh_and_hearing_tags,
    detect_foreign_track_lang,
    diagnose_bilingual_issues,
    export_srt,
    is_overlong_cue,
    is_sdh_sound_cue,
    load_subtitle_file,
    merge_two_subtitles,
    parse_ass,
    parse_plain_text,
    parse_srt_or_vtt,
    read_text_auto_encoding,
    smart_split_long_subtitles,
    split_bilingual_lines,
)


def check_legacy_encodings() -> None:
    with tempfile.TemporaryDirectory() as td:
        p_sjis = Path(td) / "jp_shift_jis.srt"
        jp_text = "1\n00:00:01,000 --> 00:00:03,000\nおはようございます、先生！今日はいい天気ですね。\n"
        p_sjis.write_bytes(jp_text.encode("cp932"))
        assert read_text_auto_encoding(p_sjis) == jp_text

        p_cp949 = Path(td) / "ko_euckr.srt"
        ko_text = "1\n00:00:01,000 --> 00:00:03,000\n안녕하세요, 선배님! 오늘 정말 반갑습니다.\n"
        p_cp949.write_bytes(ko_text.encode("cp949"))
        assert read_text_auto_encoding(p_cp949) == ko_text

        p_gbk = Path(td) / "zh_gbk.srt"
        zh_text = "1\n00:00:01,000 --> 00:00:03,000\n早上好，我们已经准备好了，随时可以出发。\n"
        p_gbk.write_bytes(zh_text.encode("gb18030"))
        assert read_text_auto_encoding(p_gbk) == zh_text

        p_big5 = Path(td) / "zh_big5.srt"
        tw_text = "1\n00:00:01,000 --> 00:00:03,000\n早安，我們已經準備好了，隨時可以出發。\n"
        p_big5.write_bytes(tw_text.encode("big5"))
        assert read_text_auto_encoding(p_big5) == tw_text

        p_ru = Path(td) / "ru_cp1251.srt"
        ru_text = "1\n00:00:01,000 --> 00:00:03,000\nДоброе утро, Алексей! Мы уже готовы отправляться.\n"
        p_ru.write_bytes(ru_text.encode("cp1251"))
        assert read_text_auto_encoding(p_ru) == ru_text


def check_japanese_korean_and_world_parsing() -> None:
    # 1) Bilingual Chinese + Japanese multi-line & ASS \rJP inline reset
    assert split_bilingual_lines("你的名字是？\n君の名は？") == ("你的名字是？", "君の名は？")
    assert split_bilingual_lines(r"早上好 老师\N{\rJP}おはようございます、先生") == (
        "早上好 老师",
        "おはようございます、先生",
    )
    assert split_bilingual_lines("早上好 / おはようございます") == ("早上好", "おはようございます")

    # Chinese line quoting a Japanese anime title must remain intact in `zh`!
    quoted_zh = "你看过《ぼっち・ざ・ろっく》这部动画吗？"
    assert split_bilingual_lines(quoted_zh) == (quoted_zh, "")

    # 2) Pure Japanese SRT with short Kanji-only utterances ('先生！', '本当？') -> all stay unified in `en`!
    pure_jp_srt = """1
00:00:01,000 --> 00:00:03,000
おはようございます！

2
00:00:03,500 --> 00:00:04,800
先生！

3
00:00:05,200 --> 00:00:07,500
本当に大丈夫ですか？

4
00:00:08,000 --> 00:00:09,200
本当？

5
00:00:10,000 --> 00:00:12,400
すぐに東京駅へ向かいましょう。
"""
    jp_cues = parse_srt_or_vtt(pure_jp_srt)
    assert len(jp_cues) == 5
    assert all(c["en"] and not c["zh"] for c in jp_cues), f"Kanji-only JP lines leaked to zh: {jp_cues}"
    assert detect_foreign_track_lang(jp_cues) == "ja"

    # 3) Dual-track Chinese + Korean SRT auto-pairing & flattened line
    assert split_bilingual_lines("很高兴见到你 만나서 반가워요") == ("很高兴见到你", "만나서 반가워요")
    dual_ko_srt = """1
00:00:02,000 --> 00:00:04,200
선배님, 잠시만 기다려 주세요.

2
00:00:02,100 --> 00:00:04,300
前辈 请稍微等一下
"""
    ko_paired = parse_srt_or_vtt(dual_ko_srt)
    assert len(ko_paired) == 1
    assert ko_paired[0]["zh"] == "前辈 请稍微等一下"
    assert ko_paired[0]["en"] == "선배님, 잠시만 기다려 주세요."
    assert detect_foreign_track_lang(ko_paired) == "ko"

    # 4) European / Cyrillic / Thai / Arabic track routing & detection
    assert split_bilingual_lines("Привет, Алексей! Как твои дела?") == ("", "Привет, Алексей! Как твои дела?")
    assert detect_foreign_track_lang(["Привет, Алексей! Как твои дела?"]) == "ru"
    assert detect_foreign_track_lang(["C'est une très belle journée pour nous."]) == "fr"
    assert detect_foreign_track_lang(["¿Dónde está la estación de trenes, por favor?"]) == "es"
    assert detect_foreign_track_lang(["Ich weiß nicht, was wir jetzt machen sollen."]) == "de"
    assert detect_foreign_track_lang(["สวัสดีครับ ยินดีที่ได้รู้จัก"]) == "th"
    indonesian = [{"en": "Apa yang kamu lakukan di sini?"}, {"en": "Saya sedang menunggu teman saya."}]
    assert detect_foreign_track_lang(indonesian) == "id"
    assert media_ai._resolve_translation_langs("en_to_zh", {}, indonesian) == ("id", "zh-CN")
    assert _resolve_export_lang_suffix("bilingual", indonesian) == "中印双语"
    english = [{"en": "Where are you going?"}]
    assert detect_foreign_track_lang(english) == "en"
    assert _resolve_export_lang_suffix("en_only", english, {"trans_foreign_lang": "id"}) == "印尼字幕"

    # 5) Plain-text paste auto-pairing for Chinese + Japanese & Chinese + Korean
    pasted = parse_plain_text("太感谢你了\n本当にありがとうございます\n不用客气\n천만에요")
    assert len(pasted) == 2
    assert pasted[0]["zh"] == "太感谢你了" and pasted[0]["en"] == "本当にありがとうございます"
    assert pasted[1]["zh"] == "不用客气" and pasted[1]["en"] == "천만에요"

    # 6) Merging separate Chinese & Japanese single-language files
    zh_list = [{"id": 1, "start_ms": 1000, "end_ms": 3500, "zh": "我们走吧 老师", "en": ""}]
    ja_list = [{"id": 1, "start_ms": 1050, "end_ms": 3480, "zh": "", "en": "行きましょう、先生。"}]
    merged_jz = merge_two_subtitles(zh_list, ja_list, align_mode="time")
    assert len(merged_jz) == 1 and merged_jz[0]["zh"] == "我们走吧 老师" and merged_jz[0]["en"] == "行きましょう、先生。"

    # 7) ASS export style reset with \rKor
    ass_ko = "\n".join([
        "[Script Info]",
        "ScriptType: v4.00+",
        "[V4+ Styles]",
        "Format: Name, Fontname, Fontsize, Alignment",
        "Style: Default,微软雅黑,48,2",
        "[Events]",
        "Format: Layer, Start, End, Style, Name, MarginL, MarginR, MarginV, Effect, Text",
        r"Dialogue: 0,0:00:01.00,0:00:03.50,Default,,0,0,0,,别担心\N{\rKor}걱정하지 마세요",
    ])
    parsed_ass = parse_ass(ass_ko)
    assert len(parsed_ass) == 1 and parsed_ass[0]["zh"] == "别担心" and parsed_ass[0]["en"] == "걱정하지 마세요"


def check_sdh_and_long_split_multilang() -> None:
    # Acoustic SDH vs genuine Korean/Japanese location title cards
    assert is_sdh_sound_cue("（ため息）")
    assert is_sdh_sound_cue("（ドアが開く音）")
    assert is_sdh_sound_cue("[한숨]")
    assert is_sdh_sound_cue("[문 닫히는 소리]")
    assert not is_sdh_sound_cue("[서울역]")
    assert not is_sdh_sound_cue("（東京・三年後）")

    cues = [
        {"id": 1, "start_ms": 1000, "end_ms": 2000, "zh": "", "en": "（ため息）"},
        {"id": 2, "start_ms": 2200, "end_ms": 4000, "zh": "首尔站", "en": "[서울역]"},
    ]
    cleaned, st = clean_sdh_and_hearing_tags(cues, remove_empty_rows=True, clean_inline=False)
    assert st["removed_rows"] == 1 and len(cleaned) == 1
    assert cleaned[0]["en"] == "[서울역]"

    # Overlong detection & space-free Japanese smart splitting
    long_jp = {
        "id": 1,
        "start_ms": 0,
        "end_ms": 4800,
        "zh": "那天所看见的花的名字我们至今仍未知道，但我相信总有一天我们一定会再重逢",
        "en": "あの日見た花の名前を僕達はまだ知らないけれど、いつの日かきっとまた巡り会えると信じているよ。",
    }
    assert is_overlong_cue(long_jp)
    split_jp, split_st = smart_split_long_subtitles([long_jp], use_fast_anchor_hints=False)
    assert len(split_jp) == 2 and split_st["split_count"] == 1, f"Failed to split long JP cue: {split_jp}"
    assert split_jp[0]["en"].endswith("けれど、")
    assert split_jp[1]["en"].startswith("いつの日か")


def check_japanese_srt_and_smart_cleanup() -> None:
    bilingual = [
        {"start_ms": 1000, "end_ms": 2000, "zh": "謝謝", "en": "ありがとう"},
        {"start_ms": 2500, "end_ms": 3500, "zh": "老師！", "en": "先生！"},
        {"start_ms": 4000, "end_ms": 5000, "zh": "好的", "en": "わかった"},
    ]
    for order in ("zh_top", "en_top"):
        reopened = parse_srt_or_vtt(export_srt(bilingual, order=order))
        assert [(row["zh"], row["en"]) for row in reopened] == [(row["zh"], row["en"]) for row in bilingual]

    bilingual[2]["style_override"] = {"order": "en_top"}
    mixed_order = parse_srt_or_vtt(export_srt(bilingual))
    assert (mixed_order[1]["zh"], mixed_order[1]["en"]) == ("老師！ 先生！", "")

    dialogue = [
        "（早生）心配？　ハッ！",
        "（早生）瑶太！\n（瑶太）来るな！",
        "（早生）先生！",
        "（相机卷片声）",
        "（カメラのフィルムを巻き上げる音）",
        "（瑶太のうめき声）\n（花梨）瑶太 大丈夫？",
        "（スマホ：花梨）助けて！",
        "（東京・三年後）",
        "♪ （歌声）明日へ",
        "ニュースを見てください（速報）",
        "（速報）",
        "この名前を覚えてね（早生）",
        *(["本当にありがとうございます"] * 44),
    ]
    content = "\n\n".join(
        f"{i+1}\n00:00:{i:02},000 --> 00:00:{i:02},900\n{text}"
        for i, text in enumerate(dialogue)
    )
    with tempfile.TemporaryDirectory() as td:
        path = Path(td) / "film.MagicStar.Jpn.srt"
        path.write_text(content, encoding="utf-8")
        parsed = load_subtitle_file(path)
    assert parsed == parse_srt_or_vtt(content)
    assert len(parsed) == len(dialogue)
    assert all(not row["zh"] and row["en"] for row in parsed)

    parsed[0]["zh"] = "（早生）担心？哼！"
    parsed[1]["zh"] = "（早生）瑶太！（瑶太）别过来！"
    parsed[3]["zh"] = "（相机卷片声）"
    diag = diagnose_bilingual_issues(parsed)
    cleaned, stat = clean_sdh_and_hearing_tags(parsed)
    by_time = {r["start_ms"]: r for r in cleaned}
    assert diag["pure_sdh_row_count"] == stat["removed_rows"] == 2
    assert by_time[0]["zh"] == "担心？哼！" and by_time[0]["en"] == "心配？　ハッ！"
    assert by_time[1000]["zh"] == "- 瑶太！ - 别过来！"
    assert by_time[1000]["en"] == "- 瑶太！ - 来るな！"
    assert by_time[2000]["en"] == "先生！"
    assert by_time[5000]["en"] == "瑶太 大丈夫？"
    assert by_time[6000]["en"] == dialogue[6]
    assert by_time[7000]["en"] == dialogue[7]
    assert by_time[8000]["en"] == dialogue[8] and by_time[8000]["lyric"]
    assert [by_time[ms]["en"] for ms in (9000, 10000, 11000)] == dialogue[9:12]

    ass = """[Events]
Format: Layer, Start, End, Style, Name, MarginL, MarginR, MarginV, Effect, Text
Dialogue: 1,0:00:01.00,0:00:02.00,默认文泉,,0,0,58,,没事了
Dialogue: 0,0:00:01.00,0:00:02.00,Eng - ITC,,0,0,15,,大丈夫
"""
    pair = parse_ass(ass)
    assert len(pair) == 1 and pair[0]["zh"] == "没事了" and pair[0]["en"] == "大丈夫"


def check_translation_missing_results() -> None:
    calls: list[tuple[str, list[str]]] = []

    def mock_free(request: httpx.Request) -> httpx.Response:
        if request.url.host == "clients5.google.com":
            form = parse_qs(request.content.decode())
            assert form["sl"] == ["ja"] and form["tl"] == ["zh-CN"]
            assert request.headers["content-type"] == "application/x-www-form-urlencoded"
            calls.append(("google", form["q"]))
            # No IDs. The first item might belong to the second source.
            return httpx.Response(200, json=["这条批次无法对齐"])
        line = request.url.params["q"]
        calls.append(("mymemory", [line]))
        if line == "危ない！":
            return httpx.Response(503)
        return httpx.Response(200, json={"responseData": {"translatedText": "记得我吗？"}})

    orig_client = httpx.Client
    free_transport = httpx.MockTransport(mock_free)
    free_rows = [
        {"en": "覚えてる？", "zh": ""},
        {"en": "危ない！", "zh": "小心！"},
    ]
    stats: dict[str, int] = {}
    with patch.object(media_ai.httpx, "Client", side_effect=lambda **opts: orig_client(transport=free_transport, **opts)):
        result = media_ai.translate_subtitles(free_rows, overwrite_existing=True, stats=stats)
    assert [r["zh"] for r in result] == ["记得我吗？", "小心！"]
    assert stats == {"translated": 1, "missing": 1} and len(calls) == 3

    with (
        patch.object(media_ai, "_translate_batch_google_clients5", return_value=(["记得我吗？", ""], "")),
        patch.object(media_ai, "_translate_batch_mymemory", return_value=(["小心！"], "")) as fallback,
    ):
        result = media_ai.translate_texts_list(["覚えてる？", "危ない！"])
    assert result == ["记得我吗？", "小心！"]
    assert fallback.call_args.args[0] == ["危ない！"]

    with (
        patch.object(media_ai, "_translate_batch_google_clients5", return_value=(["I do.", "지금 뭐 하는 거야?", "Taylor Swift"], "")),
        patch.object(media_ai, "_translate_batch_mymemory", return_value=(["我愿意", "你在干什么？"], "")) as fallback,
    ):
        result = media_ai.translate_texts_list(["I do.", "지금 뭐 하는 거야?", "Taylor Swift"])
    assert result == ["我愿意", "你在干什么？", "Taylor Swift"]
    assert fallback.call_args.args[0] == ["I do.", "지금 뭐 하는 거야?"]

    with patch.object(media_ai, "_translate_batch_google_clients5", return_value=([""], "")) as google:
        with patch.object(media_ai.httpx, "Client") as client:
            unknown = media_ai.translate_texts_list(["Zanzibar"])
    assert unknown == [""] and google.call_args.kwargs["src_lang"] == "auto"
    client.assert_not_called()

    # A missing Kanji-only cue inherits Japanese from the complete track, not just the untranslated subset.
    with patch.object(media_ai, "_translate_batch_google_clients5", return_value=(["没事了"], "")) as google:
        kanji_only = media_ai.translate_subtitles([{"en": "うん", "zh": "嗯"}, {"en": "大丈夫", "zh": ""}])
    assert kanji_only[1]["zh"] == "没事了" and google.call_args.kwargs["src_lang"] == "ja"

    retry_sizes = []

    def mock_llm(request: httpx.Request) -> httpx.Response:
        payload = json.loads(request.content)
        lines = json.loads(payload["messages"][1]["content"])["target_lines"]
        retry = "这是补译" in payload["messages"][0]["content"]
        if not retry:
            translated = {k: "快跑！" for k, v in lines.items() if "助けて" in v}
            translated["17"] = []  # Non-string values must not be inserted.
        else:
            retry_sizes.append(len(lines))
            translated = {
                k: "- 救命！ - 快跑！" if "助けて" in v else "是我"
                for k, v in lines.items()
                if "通じない" not in v
            }
        return httpx.Response(200, json={
            "choices": [{"message": {"content": json.dumps({"translations": translated}, ensure_ascii=False)}}],
        })

    llm_rows = [{"en": "私だよ", "zh": ""} for _ in range(28)]
    llm_rows.extend([
        {"en": "- 助けて！ - 逃げて！", "zh": ""},
        {"en": "通じない", "zh": "暂译"},
    ])
    llm_transport = httpx.MockTransport(mock_llm)
    cfg = {"provider": "llm", "llm_base": "http://localhost/v1", "agent_mode": False}
    with patch.object(media_ai.httpx, "Client", side_effect=lambda **opts: orig_client(transport=llm_transport, **opts)):
        result = media_ai.translate_subtitles(llm_rows, config=cfg, overwrite_existing=True, stats=stats)
    assert [r["zh"] for r in result[:28]] == ["是我"] * 28
    assert result[28]["zh"] == "- 救命！ - 快跑！" and result[29]["zh"] == "暂译"
    assert stats == {"translated": 29, "missing": 1}
    assert max(retry_sizes) <= 5 and 1 in retry_sizes


def check_whisper_and_translation_agent() -> None:
    # 1) Whisper track assignment must never drop Japanese Kanji lines into `zh`
    assert not media_ai._is_whisper_zh_segment("ja", "ja", "先生、本当に大丈夫ですか？")
    assert not media_ai._is_whisper_zh_segment("auto", "ja", "東京駅")
    assert not media_ai._is_whisper_zh_segment("auto", "japanese", "約束だ")
    assert not media_ai._is_whisper_zh_segment("auto", "ko", "선배님 안녕하세요")
    assert media_ai._is_whisper_zh_segment("zh", "zh", "老师，真的没关系吗？")
    assert media_ai._is_whisper_zh_segment("auto", "chinese", "我们走吧")
    assert media_ai._is_whisper_zh_segment("yue", "yue", "唔好意思")

    # 2) Multi-language proper-noun anchor mining (JP Katakana/honorifics, KO honorifics, EU/Cyrillic)
    sample_bi = [
        {"zh": "芙莉莲大人在找费伦", "en": "フリーレン様がフェルンを探している"},
        {"zh": "道贤前辈昨天来过了", "en": "어제 도현 선배가 왔었어요"},
        {"zh": "弗朗索瓦已经到了巴黎", "en": "François est déjà arrivé à Paris."},
        {"zh": "阿列克谢在等我们", "en": "Алексей ждёт нас здесь."},
    ]
    anchors = media_ai._mine_existing_bilingual_anchors(sample_bi)
    assert len(anchors) == 4, f"Expected all 4 multi-lang anchors mined, got: {anchors}"

    # 3) Glossary placeholder masking across space-free JP/KO & accented European scripts
    pairs = media_ai.parse_glossary_pairs("フリーレン=芙莉莲, 도현=道贤, François=弗朗索瓦")
    masked = media_ai._apply_glossary_placeholders(
        ["フリーレンが来た", "도현아 빨리 와", "bonjour françois!"], pairs
    )
    assert all("[[EZG" in m for m in masked), masked
    restored = [media_ai._restore_glossary_placeholders(text, text, pairs) for text in masked]
    assert restored == ["芙莉莲が来た", "道贤아 빨리 와", "bonjour 弗朗索瓦!"]

    # 4) Offline 3-stage LLM Agent check for auto-detected Japanese -> Traditional Chinese (zh-TW)
    subs = [
        {"id": i + 1, "start_ms": i * 2000, "end_ms": i * 2000 + 1800, "zh": "", "en": f"フリーレンさん、第{i+1}話の旅を始めましょう。"}
        for i in range(9)
    ]
    captured_prompts: list[str] = []

    def mock_llm(request: httpx.Request) -> httpx.Response:
        body = json.loads(request.content.decode("utf-8"))
        sys_p = body["messages"][0]["content"]
        user_p = body["messages"][1]["content"]
        captured_prompts.append(sys_p + "\n" + user_p)
        if '"glossary"' in sys_p:
            return httpx.Response(200, json={
                "choices": [{"message": {"content": json.dumps({
                    "brief": "奇幻冒險日漫，精靈魔法使芙莉蓮與同伴的旅途對話",
                    "glossary": {"フリーレン": "芙莉蓮"},
                }, ensure_ascii=False)}}]
            })
        payload = json.loads(user_p)
        out = {k: f"芙莉蓮小姐，開始第{int(k)+1}話的旅程吧。" for k in payload["target_lines"]}
        return httpx.Response(200, json={"choices": [{"message": {"content": json.dumps(out, ensure_ascii=False)}}]})

    orig_client = httpx.Client
    transport = httpx.MockTransport(mock_llm)
    cfg = _build_trans_cfg({
        "trans_provider": "llm",
        "trans_foreign_lang": "auto",
        "trans_zh_variant": "zh-TW",
        "trans_preset": "us_drama",
        "trans_agent_mode": True,
        "llm_base": "https://api.deepseek.com/v1",
        "llm_key": "test-key",
        "llm_model": "deepseek-chat",
    })
    with patch.object(media_ai.httpx, "Client", side_effect=lambda **opts: orig_client(transport=transport, **opts)):
        translated = media_ai.translate_subtitles(subs, direction="en_to_zh", config=cfg)

    assert all("芙莉蓮小姐 开始" not in r["zh"] and "芙莉蓮小姐 開始" in r["zh"] for r in translated), translated
    assert any("日语" in p and "繁體中文" in p for p in captured_prompts), "Auto-detected JP -> ZH-TW guidance missing"

    # 5) Auto-inferring Japanese target when filling missing `en` row (`zh_to_en`) in a Japanese subtitle table
    partial_jp_table = [
        {"id": 1, "start_ms": 0, "end_ms": 2000, "zh": "早上好", "en": "おはようございます"},
        {"id": 2, "start_ms": 2100, "end_ms": 4000, "zh": "谢谢你", "en": "ありがとうございます"},
        {"id": 3, "start_ms": 4100, "end_ms": 6000, "zh": "明天见", "en": ""},
    ]
    src_l, dst_l = media_ai._resolve_translation_langs("zh_to_en", {"foreign_lang": "auto"}, partial_jp_table)
    assert dst_l == "ja", f"Expected auto-inferred 'ja' target from existing table, got {dst_l}"

    # 6) Export filename suffix & TMDB multi-language filename cleanup
    assert _resolve_export_lang_suffix("bilingual", partial_jp_table, {}) == "中日双语"
    assert _resolve_export_lang_suffix("en_only", partial_jp_table, {}) == "日文字幕"
    assert _resolve_export_lang_suffix("zh_only", partial_jp_table, {"trans_zh_variant": "zh-TW"}) == "繁体中字"
    assert _resolve_export_lang_suffix("bilingual", ko_cues := [{"zh": "你好", "en": "안녕하세요"}], {}) == "中韩双语"

    assert tmdb.parse_media_name("[Sub] Sousou no Frieren 第1期第3話.中日双语.ass") == {
        "title": "Sousou no Frieren", "year": None, "season": 1, "episode": 3, "multiple": False
    }
    assert tmdb.parse_media_name("더 글로리 시즌1 3화.ko.srt") == {
        "title": "더 글로리", "year": None, "season": 1, "episode": 3, "multiple": False
    }


def check_translation_service_and_validation() -> None:
    rows = [{"zh": "", "en": f"This is line {i}."} for i in range(36)]
    cfg = {"provider": "llm", "llm_base": "http://localhost/v1", "agent_mode": False}

    for base in ("https://example.test/v1", "https://localhost.example.test/v1"):
        missing_key = {**cfg, "llm_base": base}
        with patch.object(media_ai.httpx, "Client") as client:
            for translate in (
                lambda: media_ai.translate_single_cue_with_context(rows, 0, config=missing_key),
                lambda: media_ai.translate_texts_list([rows[0]["en"]], config=missing_key),
                lambda: media_ai.translate_subtitles(rows, config=missing_key),
            ):
                try:
                    translate()
                except ValueError as exc:
                    assert "API Key" in str(exc)
                else:
                    raise AssertionError("A remote LLM without a key must not translate")
            client.assert_not_called()

    call_count = 0
    request = httpx.Request("POST", "http://localhost/v1/chat/completions")
    limit = httpx.HTTPStatusError(
        "Rate limited", request=request, response=httpx.Response(429, headers={"Retry-After": "2"}, request=request),
    )

    def reply_then_limit(_client, **opts):
        nonlocal call_count
        call_count += 1
        if call_count > 1:
            raise limit
        keys = json.loads(opts["messages"][-1]["content"])["target_lines"]
        return json.dumps({key: "已翻译台词" for key in keys})

    stats: media_ai.TranslationStats = {}
    with (
        patch.object(media_ai, "_post_chat_completion", side_effect=reply_then_limit),
        patch.object(media_ai.time, "sleep") as sleep,
    ):
        result = media_ai.translate_subtitles(rows, config=cfg, stats=stats)
    assert call_count == 4 and [call.args[0] for call in sleep.call_args_list] == [2, 2]
    assert all(row["zh"] == "已翻译台词" for row in result[:18]) and result[18:] == rows[18:]
    assert stats["translated"] == 18 and stats["missing"] == 18 and "429" in stats["service_error"]

    with (
        patch.object(media_ai, "_post_chat_completion", side_effect=httpx.ConnectError("offline")) as post,
        patch.object(media_ai.time, "sleep"),
    ):
        try:
            media_ai.translate_subtitles(rows, config=cfg)
        except media_ai.TranslationServiceError:
            pass
        else:
            raise AssertionError("A persistent service outage must stop the job")
    assert post.call_count == 3

    with patch.object(media_ai, "_post_chat_completion", side_effect=['{"0":"我们先回家吧"}', '{"0":"Let’s go home first."}']) as post:
        reverse = media_ai.translate_subtitles([{"zh": "我们先回家吧。", "en": ""}], direction="zh_to_en", config=cfg, stats=stats)
    assert reverse[0]["en"] == "Let’s go home first." and post.call_count == 2
    assert "service_error" not in stats and stats["missing"] == 0
    assert media_ai._validated_translation("東京", "東京", "ja", "us_drama") == "東京"

    with (
        patch.object(media_ai, "_translate_batch_google_clients5", return_value=(["请 [[EZG 0]] 等一下", "请直接进来"], "")),
        patch.object(media_ai, "_translate_batch_mymemory", return_value=(["请让 [[EZG0]] 进来"], "")) as fallback,
    ):
        glossary = media_ai.translate_texts_list(["Wait here, Will.", "Come in, Will."], config={"glossary": "Will=威尔"})
    assert glossary == ["请 威尔 等一下", "请让 威尔 进来"]
    assert fallback.call_args.args[0] == ["Come in, [[EZG0]]."]


def check_provider_interruptions() -> None:
    rows = [{"zh": "", "en": f"This is line {i}."} for i in range(90)]
    real_client = httpx.Client

    def use_transport(handler):
        transport = httpx.MockTransport(handler)
        return patch.object(media_ai.httpx, "Client", side_effect=lambda **opts: real_client(transport=transport, **opts))

    visited: list[str] = []

    def free_provider(request: httpx.Request) -> httpx.Response:
        host = request.url.host
        visited.append(host)
        if host == "clients5.google.com" and len(visited) == 1:
            source = parse_qs(request.content.decode())["q"]
            return httpx.Response(200, json=["保留这条译文"] * len(source))
        raise httpx.ConnectError("offline", request=request)

    stats: media_ai.TranslationStats = {}
    with use_transport(free_provider):
        partial = media_ai.translate_subtitles(rows, config={"foreign_lang": "en"}, stats=stats)
    assert all(row["zh"] == "保留这条译文" for row in partial[:25]) and partial[25:] == rows[25:]
    assert stats["translated"] == 25 and stats["missing"] == 65 and stats["service_error"]
    assert visited.count("clients5.google.com") == 3
    assert visited.count("api.mymemory.translated.net") == 12

    visited.clear()

    def free_provider_limited(request: httpx.Request) -> httpx.Response:
        visited.append(request.url.host)
        if request.url.host == "clients5.google.com":
            return httpx.Response(429)
        return httpx.Response(200, json={"responseStatus": 429})

    with use_transport(free_provider_limited):
        try:
            media_ai.translate_subtitles(rows, config={"foreign_lang": "en"})
        except media_ai.TranslationServiceError as exc:
            assert "429" in str(exc)
        else:
            raise AssertionError("Free provider limits must be reported as service failures")
    assert visited.count("clients5.google.com") == 1
    assert visited.count("api.mymemory.translated.net") == 6

    cfg = {"provider": "llm", "llm_base": "http://localhost/v1"}
    for response, agent_mode, expected in (
        (lambda: httpx.Response(429, headers={"Retry-After": "60"}), True, "429"),
        (lambda: httpx.Response(200, json={"error": {"code": "provider_unavailable"}}), False, "有效的消息"),
        (lambda: httpx.Response(200, text="<html>Bad gateway</html>"), False, "可解析的 JSON"),
        (lambda: httpx.Response(200, json={"choices": [{"message": {"content": None}}]}), False, "未返回可用内容"),
    ):
        visited.clear()

        def llm_provider(request: httpx.Request) -> httpx.Response:
            visited.append(request.url.host)
            return response()

        with use_transport(llm_provider), patch.object(media_ai.time, "sleep") as sleep:
            try:
                media_ai.translate_subtitles(rows, config={**cfg, "agent_mode": agent_mode})
            except media_ai.TranslationServiceError as exc:
                assert expected in str(exc)
            else:
                raise AssertionError("A provider-wide failure must stop further translation calls")
        assert visited == ["localhost"]
        sleep.assert_not_called()

    def llm_truncated_batch(request: httpx.Request) -> httpx.Response:
        payload = json.loads(request.content)
        keys = json.loads(payload["messages"][-1]["content"])["target_lines"]
        if len(keys) > 5:
            choice = {"finish_reason": "length", "message": {"content": None}}
        else:
            choice = {"message": {"content": json.dumps({key: "补译成功" for key in keys})}}
        return httpx.Response(200, json={"choices": [choice]})

    with use_transport(llm_truncated_batch):
        recovered = media_ai.translate_subtitles(rows[:18], config={**cfg, "agent_mode": False})
    assert all(row["zh"] == "补译成功" for row in recovered)

    for content in (None, "<think>Reasoning only", {"text": "OK"}, "<think>Done</think>OK"):
        def llm_probe(_request: httpx.Request) -> httpx.Response:
            return httpx.Response(200, json={"choices": [{"message": {"content": content}}]})

        with use_transport(llm_probe):
            status = media_ai.test_llm_api_connection(cfg["llm_base"], "", "test-model")
        if content == "<think>Done</think>OK":
            assert status["ok"] and status["reply"] == "OK"
        else:
            assert not status["ok"] and "未返回可用内容" in status["error"]


def check_asr_keeps_cues_after_translation_failure() -> None:
    rows = [{"en": "Hello there.", "zh": "", "start_ms": 0, "end_ms": 1000}]
    with tempfile.TemporaryDirectory() as td:
        video = Path(td) / "test.mp4"
        video.touch()
        for base, attempts, reason in (
            ("http://localhost/v1", 3, "无法连接翻译服务"),
            ("https://example.test/v1", 0, "API Key"),
        ):
            state = app.AppState()
            state.video_path = video
            with (
                patch.object(app, "STATE", state),
                patch.object(app, "save_settings", return_value={"trans_provider": "llm", "llm_base": base}),
                patch.object(app.threading, "Thread") as thread,
                patch.object(media_ai, "transcribe_video", return_value=rows),
                patch.object(media_ai, "_post_chat_completion", side_effect=httpx.ConnectError("offline")) as post,
                patch.object(media_ai.time, "sleep"),
            ):
                thread.return_value.start.side_effect = lambda: thread.call_args.kwargs["target"]()
                assert app.DesktopBridgeApi().start_ai_workflow("asr_and_translate", [], {})["ok"]
            status = state.get_task()
            assert not status["running"] and not status["error"]
            assert status["result"]["subtitles"] == rows
            assert "听写完成" in status["message"] and "翻译失败" in status["message"] and reason in status["message"]
            assert post.call_count == attempts


def check_ui_dom_bindings() -> None:
    import re

    html = (ROOT / "ui" / "index.html").read_text(encoding="utf-8")
    ids = set(re.findall(r'id="([^"]+)"', html))
    js_ids: set[str] = set()
    for p in (ROOT / "ui" / "js").glob("*.js"):
        txt = p.read_text(encoding="utf-8")
        js_ids.update(re.findall(r'byId\("([^"]+)"\)', txt))
    missing = js_ids - ids
    assert not missing, f"Missing DOM IDs referenced by JS: {missing}"
    for required_id in ("aiAsrLang", "aiTransLang", "aiZhVariant", "aiTransPreset"):
        assert required_id in ids, f"Missing UI control #{required_id}"


if __name__ == "__main__":
    check_legacy_encodings()
    check_japanese_korean_and_world_parsing()
    check_sdh_and_long_split_multilang()
    check_japanese_srt_and_smart_cleanup()
    check_translation_missing_results()
    check_whisper_and_translation_agent()
    check_translation_service_and_validation()
    check_provider_interruptions()
    check_asr_keeps_cues_after_translation_failure()
    check_ui_dom_bindings()
    print("All multi-language encoding, parsing, SDH, split, ASR & Agent translation checks passed.")
