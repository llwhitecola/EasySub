"""Offline regression checks for smart export filename resolution & StudioAPI integration.

    python tools/check_export_naming.py
"""

from __future__ import annotations

from datetime import datetime
from pathlib import Path
import sys
from tempfile import TemporaryDirectory
from unittest.mock import Mock, patch

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

import app  # noqa: E402
from core.export_naming import (  # noqa: E402
    build_export_filename,
    build_season_output_stems,
    resolve_export_stem,
    resolve_export_suffix,
    sanitize_filename_stem,
    stem_from_tmdb_metadata,
    strip_subtitle_stem_tags,
)
from core.subtitles import DEFAULT_PRESETS  # noqa: E402


def check_sanitization_and_tag_stripping() -> None:
    assert sanitize_filename_stem('Dune: Part Two? / 2024...') == "Dune Part Two 2024"
    assert sanitize_filename_stem("CON") == "CON_sub"
    assert sanitize_filename_stem("nul.txt") == "nul_sub.txt"
    assert sanitize_filename_stem("   ") == ""

    cases = {
        "Breaking.Bad.S01E01.eng.srt": "Breaking.Bad.S01E01",
        "Breaking.Bad.S01E01.en.forced.srt": "Breaking.Bad.S01E01",
        "Dune.Part.Two.2024.1080p.BluRay.x264.zh-CN.ass": "Dune.Part.Two.2024.1080p.BluRay.x264",
        "Inception.2010.中英双语.ass": "Inception.2010",
        "Inception.2010.chs&eng.ass": "Inception.2010",
        "Your.Name.2016.中日双语.待补译.srt": "Your.Name.2016",
        "My.Show.S02E03.ebsub.json": "My.Show.S02E03",
        "Anime.EP05 [CHS&JPN].ass": "Anime.EP05",
        "Film.2024.it.srt": "Film.2024",
        # Protect meaningful English words & short titles
        "Let.It.srt": "Let.It",
        "Say.Hi.srt": "Say.Hi",
        "It.srt": "It",
    }
    for raw, expected in cases.items():
        actual = strip_subtitle_stem_tags(raw)
        assert actual == expected, f"{raw!r} -> {actual!r} (expected {expected!r})"


def check_stem_priority_and_tmdb() -> None:
    fixed_now = datetime(2026, 12, 15, 11, 30, 0)

    assert stem_from_tmdb_metadata({"title": "绝命毒师", "season": 1, "episode": 2}) == "绝命毒师.S01E02"
    assert stem_from_tmdb_metadata({"title": "沙丘: 第二部", "year": 2024}) == "沙丘 第二部.2024"
    assert stem_from_tmdb_metadata({"original_title": "Spirited Away"}) == "Spirited Away"

    # Priority: custom > video > subtitle > tmdb > default > fallback
    assert resolve_export_stem(
        custom_stem="手动片名",
        video_path="D:/Videos/Movie.2024.mkv",
        subtitle_name="Sub.en.srt",
        tmdb_metadata={"title": "TMDB片名", "year": 2024},
        now=fixed_now,
    ) == ("手动片名", "custom")

    assert resolve_export_stem(
        video_path="D:/Videos/Dune.2024.1080p.mkv",
        subtitle_name="Dune.en.srt",
        now=fixed_now,
    ) == ("Dune.2024.1080p", "video")

    # Subtitle-only workflow must use cleaned subtitle stem, never "双语字幕"
    assert resolve_export_stem(
        subtitle_path="D:/Subs/Severance.S02E01.eng.srt",
        default_stem="双语字幕",
        now=fixed_now,
    ) == ("Severance.S02E01", "subtitle")

    # TMDB fallback when no video or subtitle file exists
    assert resolve_export_stem(
        tmdb_metadata={"title": "黑镜", "season": 7, "episode": 1},
        default_stem="双语字幕",
        now=fixed_now,
    ) == ("黑镜.S07E01", "tmdb")

    # Truly untitled fallback must NOT repeat "双语字幕"
    stem, source = resolve_export_stem(default_stem="双语字幕", now=fixed_now)
    assert (stem, source) == ("字幕_20261215", "fallback")
    assert "双语字幕" not in build_export_filename(stem, "ass", "中英双语")


def check_suffixes_and_filenames() -> None:
    en_cues = [{"zh": "你今天要去哪里？", "en": "Where are you going today?"}]
    ja_cues = [{"zh": "早上好", "en": "おはようございます"}]
    unknown_cues = [{"zh": "只有中文", "en": ""}]

    # cn_label
    assert resolve_export_suffix("bilingual", en_cues, {}, "cn_label") == "中英双语"
    assert resolve_export_suffix("bilingual", ja_cues, {}, "cn_label") == "中日双语"
    assert resolve_export_suffix("zh_only", en_cues, {"trans_zh_variant": "zh-TW"}, "cn_label") == "繁体中字"
    assert resolve_export_suffix("en_only", ja_cues, {}, "cn_label") == "日文字幕"

    # chs_eng
    assert resolve_export_suffix("bilingual", en_cues, {}, "chs_eng") == "chs&eng"
    assert resolve_export_suffix("bilingual", ja_cues, {}, "chs_eng") == "chs&jpn"
    assert resolve_export_suffix("bilingual", en_cues, {"trans_zh_variant": "zh-TW"}, "chs_eng") == "cht&eng"
    assert resolve_export_suffix("zh_only", en_cues, {}, "chs_eng") == "chs"
    assert resolve_export_suffix("en_only", ja_cues, {}, "chs_eng") == "jpn"

    # media_iso (Plex / Infuse / Emby / Jellyfin)
    assert resolve_export_suffix("bilingual", en_cues, {}, "media_iso") == "zh-CN"
    assert resolve_export_suffix("bilingual", en_cues, {"trans_zh_variant": "zh-TW"}, "media_iso") == "zh-TW"
    assert resolve_export_suffix("en_only", en_cues, {}, "media_iso") == "en"
    assert resolve_export_suffix("en_only", ja_cues, {}, "media_iso") == "ja"

    # none
    assert resolve_export_suffix("bilingual", en_cues, {}, "none") == ""

    # Unknown / empty foreign track fallback
    assert resolve_export_suffix("bilingual", unknown_cues, {}, "cn_label") == "双语字幕"
    assert resolve_export_suffix("bilingual", unknown_cues, {}, "chs_eng") == "chs&bi"
    assert resolve_export_suffix("bilingual", unknown_cues, {}, "media_iso") == "zh-CN"

    # Filename construction & deduplication
    assert build_export_filename("Movie", "ass", "中英双语", naming_style="cn_label") == "Movie.中英双语.ass"
    assert build_export_filename("Movie.中英双语", "ass", "中英双语", naming_style="cn_label") == "Movie.中英双语.ass"
    assert build_export_filename("Movie", "srt", "", naming_style="none") == "Movie.srt"
    assert build_export_filename("Movie.ebsub", "project", "") == "Movie.ebsub.json"

    # SUP naming per style (language code placed last for media servers / PT players)
    assert build_export_filename("Movie", "sup", "中英双语", naming_style="cn_label", resolution="1080p") == "Movie.中英双语.1080p.sup"
    assert build_export_filename("Movie", "sup", "chs&eng", naming_style="chs_eng", resolution="1080p") == "Movie.1080p.chs&eng.sup"
    assert build_export_filename("Movie", "sup", "zh-CN", naming_style="media_iso", resolution="1080p") == "Movie.zh-CN.sup"
    assert build_export_filename("Movie", "sup", "", naming_style="none", resolution="1080p") == "Movie.sup"

    # Season batch stems strip stale language tags without introducing collisions
    stems = build_season_output_stems([
        Path("Show.S01E01.eng.srt"),
        Path("Show.S01E02.eng.srt"),
    ])
    assert stems == ["Show.S01E01", "Show.S01E02"]
    colliding = build_season_output_stems([
        Path("Show.S01E01.en.srt"),
        Path("Show.S01E01.ja.srt"),
    ])
    assert colliding == ["Show.S01E01.en", "Show.S01E01.ja"]


def check_studio_api_integration() -> None:
    api = app.DesktopBridgeApi()
    prev_video = app.STATE.video_path
    prev_sub = app.STATE.subtitle_path
    prev_dir = app.STATE.last_export_dir
    prev_win = app.STATE.window
    try:
        with TemporaryDirectory(prefix="easysub_export_name_") as td:
            root = Path(td)
            sub_dir = root / "subs"
            sub_dir.mkdir()
            src_srt = sub_dir / "The.Bear.S03E01.eng.srt"
            src_srt.write_text("1\n00:00:01,000 --> 00:00:03,000\nYes, chef!\n", encoding="utf-8")

            app.STATE.video_path = None
            app.STATE.subtitle_path = None
            app.STATE.last_export_dir = None

            loaded = api.load_subtitle_by_path(str(src_srt))
            assert loaded["ok"]
            assert loaded["file_path"] == str(src_srt)
            assert loaded["file_stem"] == "The.Bear.S03E01"

            cues = [{"id": 1, "start_ms": 1000, "end_ms": 3000, "zh": "你去哪儿 我们现在必须离开厨房", "en": "Where are you going? We have to leave the kitchen right now."}]
            with patch.object(app, "load_settings", return_value={"export_naming_style": "cn_label"}):
                preview = api.preview_export_names(
                    "bilingual", cues, subtitle_name=loaded["file_name"], subtitle_path=loaded["file_path"],
                )
                assert preview["auto_stem"] == "The.Bear.S03E01"
                assert preview["auto_source"] == "subtitle"
                assert preview["files"]["ass"] == "The.Bear.S03E01.中英双语.ass"
                assert preview["files"]["srt"] == "The.Bear.S03E01.中英双语.srt"
                assert preview["files"]["sup"] == "The.Bear.S03E01.中英双语.1080p.sup"
                assert preview["files"]["project"] == "The.Bear.S03E01.ebsub.json"

                win = Mock()
                out_file = sub_dir / "The.Bear.S03E01.zh-CN.ass"
                win.create_file_dialog.return_value = str(out_file)
                app.STATE.window = win
                res = api.export_subtitle_dialog(
                    "ass",
                    "bilingual",
                    cues,
                    DEFAULT_PRESETS[0],
                    naming_style="media_iso",
                    subtitle_name=loaded["file_name"],
                    subtitle_path=loaded["file_path"],
                )
                assert res["ok"] and out_file.is_file()
                call_kwargs = win.create_file_dialog.call_args.kwargs
                assert call_kwargs["save_filename"] == "The.Bear.S03E01.zh-CN.ass"
                assert Path(call_kwargs["directory"]) == sub_dir

                # Pasted script resets subtitle_path so old subtitle name does not leak
                pasted = api.import_pasted_script("你好\nHello", "auto_pair", False, [])
                assert pasted["ok"] and app.STATE.subtitle_path is None
                preview_pasted = api.preview_export_names(
                    "bilingual", cues, subtitle_name="", subtitle_path="",
                )
                assert preview_pasted["auto_source"] == "fallback"
                assert not preview_pasted["files"]["ass"].startswith("双语字幕.")
    finally:
        app.STATE.video_path = prev_video
        app.STATE.subtitle_path = prev_sub
        app.STATE.last_export_dir = prev_dir
        app.STATE.window = prev_win


def main() -> None:
    check_sanitization_and_tag_stripping()
    check_stem_priority_and_tmdb()
    check_suffixes_and_filenames()
    check_studio_api_integration()
    print("All export naming, tag stripping, player styles, and StudioAPI checks passed.")


if __name__ == "__main__":
    main()
