"""Offline regression cases for import, export, editing and translation."""
import json
import subprocess
import sys
import tempfile
import threading
import unittest
import wave
from http.server import ThreadingHTTPServer
from pathlib import Path
from unittest.mock import Mock, patch
from urllib.parse import parse_qs

import httpx
import numpy as np

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
import app
from core.frame_reader import FrameReader
from core import media_ai as ai, subtitles as sub


def cue(start=0, end=2000, zh="", en="", **extra):
    return dict(start_ms=start, end_ms=end, zh=zh, en=en, **extra)


class SubtitleTests(unittest.TestCase):
    def test_sdh_prefixes(self):
        text = "字幕（田中）ですよ。\n（田中）次の文"
        self.assertEqual(sub._sdh_speaker_prefixes(text), {text.rindex("（"): "田中"})
        tags = "[]" * 4000
        self.assertEqual(len(sub._sdh_speaker_prefixes(tags + "こんにちは")), 4000)
        self.assertEqual(sub._sdh_speaker_prefixes(tags), {})

    def test_missing_separator(self):
        text = "1\n00:00:01,000 --> 00:00:02,000\nHello\n2\n00:00:03,000 --> 00:00:04,000\nWorld"
        for data in (text, "WEBVTT\n\n" + text.replace(",", "."), text.replace("\n2\n", "\n\n2\n")):
            self.assertEqual([(r["start_ms"], r["en"]) for r in sub.parse_srt_or_vtt(data)],
                             [(1000, "Hello"), (3000, "World")])
        data = "WEBVTT\n\nNOTE note\n00:00.000 --> 00:02.000\nskip\n\nname\n00:02.000 --> 00:03.000 align:start\n42\n00:03.000 --> 00:05.000\nA --> B"
        self.assertEqual([r["en"] or r["zh"] for r in sub.parse_srt_or_vtt(data)], ["42", "A --> B"])

    def test_srt_timing_compatibility(self):
        data = ("1 00:00:01,000 --> 00:00:03,000\n{i}Look{/i}\n"
                "00:10.000 --> 00:20.000 is an example")
        rows = sub.parse_srt_or_vtt(data, "en")
        self.assertEqual(len(rows), 1)
        self.assertEqual(rows[0]["en"], "Look 00:10.000 --> 00:20.000 is an example")
        data = "WEBVTT\n\n00:01.000 --> 00:02.000\nA\n00:03.000 --> 00:04.000 line:90% align:start\nB"
        self.assertEqual([r["en"] for r in sub.parse_srt_or_vtt(data)], ["A", "B"])

    def test_literal_text(self):
        text = r"Look {this} up a\Nb \new \home {x} C:\docs"
        raw = "1\n00:00:00,000 --> 00:00:02,000\n<i>" + text + "</i>"
        self.assertEqual(sub.parse_srt_or_vtt(raw)[0]["en"], text)
        self.assertEqual(sub.parse_srt_or_vtt(raw.replace("<i>", r"{\an8}<i>"))[0]["en"], text)
        ass = sub.export_ass([cue(en=text)], {"en": {"size": 30}})
        self.assertEqual(sub.parse_ass(ass, "en")[0]["en"], text)
        self.assertEqual(sub.clean_subtitle_tags(r"{\i1}A\NB{\i0}"), "A\nB")

    def test_escape_after_wrapping(self):
        for token in (r"\N", r"\home", "{foo}", r"{\an8}", r"\{here\}"):
            for left in range(25, 36):
                text = "中" * left + token + "文" * (60 - left)
                ass = sub.export_ass([cue(zh=text)], sub.DEFAULT_PRESETS[0])
                body = next(line.split(",", 9)[-1] for line in ass.splitlines() if line.startswith("Dialogue:"))
                self.assertIn(r"\N", body)
                self.assertEqual(sub.clean_subtitle_tags(body).replace("\n", ""), text)

    def test_libass(self):
        with tempfile.TemporaryDirectory() as folder:
            def render(text):
                data = sub.export_ass([cue(en=text)], {"en": {"font": "Arial", "size": 64}, "blur": 0})
                Path(folder, "cue.ass").write_text(data, encoding="utf-8-sig")
                raw = subprocess.check_output([
                    "ffmpeg", "-nostdin", "-v", "error", "-f", "lavfi", "-i", "color=black:s=960x540:d=1",
                    "-vf", "ass=cue.ass", "-frames:v", "1", "-f", "rawvideo", "-pix_fmt", "gray", "-",
                ], cwd=folder, timeout=20)
                y, x = np.nonzero(np.frombuffer(raw, np.uint8).reshape(540, 960) > 60)
                return int(np.ptp(x)), int(np.ptp(y))
            self.assertGreater(render("Look {this} up")[0], render("Look  up")[0] + 30)
            width, height = render(r"a\Nb")
            self.assertGreater(width, render("aNb")[0])
            self.assertLess(height, 35)

    def test_bad_ass(self):
        good = "[Events]\nDialogue: 0,0:00:01.00,0:00:02.00,Default,,0,0,0,,Hello, world"
        self.assertEqual(sub.parse_ass(good)[0]["en"], "Hello, world")
        with self.assertRaisesRegex(ValueError, "第 3 行"):
            sub.parse_ass(good + "\nDialogue: 0,0:00:03.00,0:00:04.00,Default,,0,0,0,Hello")

    def test_motion(self):
        for mode, want in [("bilingual", r"出口\NExit"), ("en_only", "Exit"), ("zh_only", "出口")]:
            row = cue(zh="出口", en="Exit", motion=[[0, .4, .3], [2000, .5, .4]])
            ass = sub.export_ass([row], sub.DEFAULT_PRESETS[0], mode)
            self.assertIn(r"\move(", ass)
            self.assertTrue(ass.strip().endswith("}" + want))
        row["zh"] = ""
        self.assertIn("Exit", sub.export_ass([row], sub.DEFAULT_PRESETS[0]))

    def ordered(self, rows, start, end):
        for row in rows:
            self.assertLessEqual(start, row["start_ms"])
            self.assertLess(row["start_ms"], row["end_ms"])
            start = row["end_ms"]
        self.assertLessEqual(start, end)

    def test_timing_invariants(self):
        for duration in range(500, 2001, 17):
            for ratio in (.18, .5, .82):
                left, right = sub._snap_split_ms_to_waveform_valley(0, duration, round(duration * ratio), None)
                self.assertTrue(250 <= left <= right <= duration - 250)
                if duration >= 750:
                    rows = sub._emit_three_staggered_cues(cue(0, duration - 100), cue(450, duration),
                                                           "甲", "a" * 80, "乙", "b", "丙", "c")
                    self.ordered(rows, 0, duration)
                    self.assertTrue(all(r["end_ms"] - r["start_ms"] >= 250 for r in rows))
        reverse = [cue(5000, 6000), cue(2000, 2500), cue(0, 10000, pos="top")]
        self.assertEqual(sub.remaining_overlaps(reverse), 0)
        self.assertEqual(sub.fix_overlapping_timestamps(reverse), (reverse, 0))
        identical = [cue(0, 1), cue(0, 1)]
        self.assertEqual(sub.remaining_overlaps(sub.fix_overlapping_timestamps(identical)[0]), 1)

    def test_short_splits(self):
        for txt in ("Stop. If you keep talking there will be consequences.", "Hello, world!",
                    "Yes, I did not expect you to come back so soon."):
            rows = sub.split_subtitle_cue_in_two(cue(1000, 1800, en=txt))
            self.assertEqual(len(rows), 2)
            self.ordered(rows, 1000, 1800)
        tiny = cue(0, 300, en="Hello, world!")
        self.assertEqual(sub.split_subtitle_cue_in_two(tiny), [tiny])
        rows = sub._emit_three_staggered_cues(cue(0, 800), cue(700, 1200), "甲", "A", "乙", "B", "丙", "C")
        self.assertEqual(len(rows), 3)
        self.ordered(rows, 0, 1200)
        rows, _ = sub.fix_split_orphan_lines([cue(0, 200, "我知道"), cue(100, 300, "你在哪里", "I know where you are")],
                                             mode="ai_split", translator_fn=lambda *_: ["I know"])
        self.ordered(rows, 0, 300)

    def test_overlap(self):
        for first, second in [(cue(1000, 3000), cue(1200, 1300)), (cue(0, 200), cue(100, 200))]:
            top = cue(0, 9000, pos="top")
            rows, n = sub.fix_overlapping_timestamps([first, top, second])
            self.assertEqual(n, 1)
            self.assertEqual(rows[1], top)
            self.ordered(rows[::2], first["start_ms"], max(first["end_ms"], second["end_ms"]))
        pair = [cue(0, 150), cue(100, 200)]
        sub._repair_adjacent_cue_boundary(*pair)
        self.ordered(pair, 0, 200)


class MediaTests(unittest.TestCase):
    def test_stalled_frame(self):
        for cancel in (False, True):
            with subprocess.Popen([sys.executable, "-c", "import time; time.sleep(4)"],
                                  stdout=subprocess.PIPE) as proc:
                reader = FrameReader(proc, timeout=1 if cancel else .1, cancelled=lambda: cancel)
                try:
                    if cancel:
                        self.assertEqual(reader.read(1), b"")
                    else:
                        with self.assertRaisesRegex(RuntimeError, "读取画面超时"):
                            reader.read(1)
                    self.assertNotEqual(proc.wait(timeout=2), 0)
                finally:
                    reader.close()
                    if proc.poll() is None:
                        proc.kill()

class DesktopTests(unittest.TestCase):
    def setUp(self):
        td = tempfile.TemporaryDirectory()
        self.addCleanup(td.cleanup)
        self.root = Path(td.name)
        isolated = patch.multiple(app, USER_DATA_DIR=self.root, SETTINGS_PATH=self.root / "settings.json",
                                  CUSTOM_PRESETS_PATH=self.root / "presets.json",
                                  AUTOSAVE_PATH=self.root / "autosave.json",
                                  STATE=app.AppState(), _SETTINGS_WARNING="")
        isolated.start()
        self.addCleanup(isolated.stop)
        self.api = app.DesktopBridgeApi()

    def test_optional_review_setting_and_workflow(self):
        self.assertFalse(app.load_settings()["trans_review_mode"])
        self.assertFalse(app._build_trans_cfg({"trans_review_mode": True})["review_mode"])
        self.api.update_user_settings({
            "trans_provider": "llm", "llm_base": "http://localhost/v1",
            "trans_agent_mode": False, "trans_review_mode": True,
        })
        self.assertTrue(self.api.get_initial_bootstrap()["settings"]["trans_review_mode"])
        with (
            patch.object(app.threading, "Thread") as thread,
            patch.object(ai, "_post_chat_completion", side_effect=[
                '{"0":"走吧"}', '{"r1":{"revision":"别走"}}',
            ]),
        ):
            thread.return_value.start.side_effect = lambda: thread.call_args.kwargs["target"]()
            self.assertTrue(self.api.start_ai_workflow("translate_only", [cue(en="Don't go!")], {})["ok"])
        status = app.STATE.get_task()
        self.assertEqual(status["result"]["subtitles"][0]["zh"], "别走")
        self.assertIn("已审校 1 句，修订 1 句", status["message"])
        self.api.update_user_settings({"trans_review_mode": False})
        self.assertFalse(app._build_trans_cfg(app.load_settings())["review_mode"])

    def test_settings(self):
        app.SETTINGS_PATH.write_text("{invalid", encoding="utf-8")
        boot = self.api.get_initial_bootstrap()
        self.assertIn("备份", boot["settings_warning"])
        backup, = self.root.glob("settings.corrupt-*.json")
        self.assertEqual(backup.read_text(), "{invalid")
        keys = {field: f"sample-value-{field}" for field in ("llm_key", "tmdb_credential")}
        saved = self.api.update_user_settings(keys)
        self.assertNotIn("sample-value-", repr(saved))
        values = self.api.get_initial_bootstrap()["settings"]
        self.assertNotIn("sample-value-", repr(values))
        self.api.update_user_settings(values)
        for field, value in keys.items():
            self.assertEqual(app.load_settings()[field], value)
        self.assertEqual(self.api.reveal_api_key("llm_key")["value"], keys["llm_key"])
        self.assertFalse(self.api.reveal_api_key("asr_api_key")["ok"])
        self.assertFalse(self.api.reveal_api_key("other")["ok"])
        # Legacy settings.json with an old asr_api_key must never leak it to the frontend
        raw = json.loads(app.SETTINGS_PATH.read_text(encoding="utf-8"))
        raw["asr_api_key"] = "legacy-secret-asr-key"
        app.SETTINGS_PATH.write_text(json.dumps(raw), encoding="utf-8")
        boot_after = self.api.get_initial_bootstrap()["settings"]
        self.assertNotIn("asr_api_key", boot_after)
        self.assertNotIn("legacy-secret-asr-key", repr(boot_after))
        self.api.update_user_settings({"llm_key": ""})
        self.assertEqual(app.load_settings()["llm_key"], "")

    def test_diagnostics(self):
        import logging
        logger = logging.getLogger("easysub.tasks")
        try:
            try:
                raise RuntimeError("private details")
            except RuntimeError as exc:
                app._report_failure(exc)
            log = (self.root / "easysub.log").read_text(encoding="utf-8")
            self.assertIn("RuntimeError", log)
            self.assertNotIn("private details", log)
        finally:
            for handler in list(logger.handlers):
                logger.removeHandler(handler)
                handler.close()

    def test_media(self):
        video = self.root / "demo.mp4"
        video.write_bytes(b"abcdef")
        app.STATE.playable_path = video
        app.STATE.media["1"] = video
        with ThreadingHTTPServer(("127.0.0.1", 0), app.LocalStudioHTTPHandler) as server:
            thread = threading.Thread(target=server.serve_forever, args=(.02,), daemon=True)
            thread.start()
            try:
                with httpx.Client(base_url=f"http://127.0.0.1:{server.server_port}", trust_env=False) as client:
                    self.assertEqual(client.head("/media?id=1").status_code, 200)
                    data = client.get("/media?id=1", headers={"Range": "bytes=2-4"})
                    self.assertEqual((data.status_code, data.content), (206, b"cde"))
                    self.assertEqual(client.get("/media?id=missing").status_code, 404)
                    self.assertEqual(client.head("/media").status_code, 404)
                    self.assertEqual(client.get("/media?id=1", headers={"Host": "example.invalid"}).status_code, 403)
            finally:
                server.shutdown()
                thread.join()

    def test_import_warning(self):
        path = self.root / "test.ass"
        path.write_text("[Events]\nDialogue: 0,0:00:01.00,0:00:02.00,Default,,0,0,0,,Hello, world\n"
                        "Dialogue: 0,0:00:03.00,0:00:04.00,Default,,0,0,0,Oops", encoding="utf-8")
        result = self.api.load_subtitle_by_path(str(path))
        self.assertEqual(result["count"], 1)
        self.assertIn("第 3 行", result["warning"])

    def test_sup_failure_releases_slot(self):
        app.STATE.window = Mock()
        app.STATE.window.create_file_dialog.return_value = str(self.root / "output.sup")
        with (
            patch("core.sup_export.export_editor_subtitles_to_sup", side_effect=RuntimeError("读取画面超时")),
            patch.object(app, "_report_failure"),
            patch.object(app.threading, "Thread", side_effect=lambda target, **kw: Mock(start=target)),
        ):
            self.api.export_current_to_sup_dialog("bilingual", [cue(en="hello")], sub.DEFAULT_PRESETS[0])
            self.assertIn("读取画面超时", app.STATE.get_task()["error"])
            self.assertTrue(app.STATE.try_start_task("next task"))

    def test_punctuation_respects_dual_option(self):
        rows = [cue(0, 3000, "- 你去哪 - 我去车站", "- Where to? - The station.")]
        self.assertEqual(len(self.api.clean_us_drama_punctuation(rows, False)["subtitles"]), 1)
        self.assertEqual(len(self.api.clean_us_drama_punctuation(rows)["subtitles"]), 2)

    def test_batch_is_local(self):
        row = cue(0, 9000, "因为我相信经过这么长时间的等待，你终于能明白我一直想要告诉你的这件事了。",
                  "I believe that after all this time you can finally understand what I have been trying to tell you.")
        with patch.object(sub, "_fetch_fast_zh_anchor_hints", return_value=[]) as fetch:
            self.api.split_long_cues_batch([row])
            fetch.assert_not_called()
            with patch.object(app.threading, "Thread", side_effect=lambda target, **kw: Mock(start=target)):
                self.api.start_smart_bilingual_autofix([row], {})
                fetch.assert_not_called()
                self.api.start_smart_bilingual_autofix([row], {"online_anchors": True})
                fetch.assert_called()

    def test_embedded_subtitle_tracks(self):
        video = self.root / "movie.mkv"
        video.write_bytes(b"fake-mkv")
        app.STATE.video_path = video
        app.STATE.load_seq = 1

        probe_json = json.dumps({
            "streams": [
                {"index": 2, "codec_name": "subrip", "tags": {"language": "eng", "title": "English"}, "disposition": {"default": 0, "forced": 0}},
                {"index": 3, "codec_name": "ass", "tags": {"language": "chi", "title": "简体特效"}, "disposition": {"default": 1, "forced": 0}},
                {"index": 4, "codec_name": "hdmv_pgs_subtitle", "tags": {"language": "jpn"}, "disposition": {"default": 0, "forced": 0}},
            ]
        })

        def fake_run(cmd, **kwargs):
            if cmd[0] == "ffprobe":
                return Mock(returncode=0, stdout=probe_json, stderr="")
            # Single-pass ffmpeg extraction: write valid srt & ass outputs
            for arg in cmd:
                if arg.endswith(".srt"):
                    Path(arg).write_text("1\n00:00:01,000 --> 00:00:03,000\nHello world\n", encoding="utf-8")
                elif arg.endswith(".ass"):
                    Path(arg).write_text(
                        "[Events]\nDialogue: 0,0:00:01.00,0:00:03.00,Default,,0,0,0,,你好世界\n",
                        encoding="utf-8",
                    )
            return Mock(returncode=0, stdout=b"", stderr=b"")

        with (
            patch.object(app, "TEMP_MEDIA_DIR", self.root / "temp_media"),
            patch.object(ai.subprocess, "run", side_effect=fake_run),
        ):
            res = self.api.get_embedded_subtitles()
            self.assertTrue(res["ok"])
            self.assertEqual(len(res["tracks"]), 3)
            self.assertEqual(res["extracted_count"], 2)
            # Default Chinese ASS track should be selected as default
            self.assertEqual(res["default_sub_index"], 1)
            self.assertFalse(res["tracks"][2]["extractable"])

            loaded = self.api.load_embedded_subtitle(1, "replace")
            self.assertTrue(loaded["ok"])
            self.assertEqual(loaded["subtitles"][0]["zh"], "你好世界")
            self.assertEqual(loaded["file_path"], "")
            self.assertIsNone(app.STATE.subtitle_path)

            merged = self.api.load_embedded_subtitle(0, "merge", "time", loaded["subtitles"])
            self.assertTrue(merged["ok"])
            self.assertEqual(merged["subtitles"][0]["zh"], "你好世界")
            self.assertEqual(merged["subtitles"][0]["en"], "Hello world")
            self.assertFalse(self.api.load_embedded_subtitle(2, "replace")["ok"])

    def test_mkv_embedded_webvtt_extraction_and_cleaning(self):
        video = self.root / "netflix.mkv"
        video.write_bytes(b"fake-mkv")
        app.STATE.video_path = video
        app.STATE.load_seq = 2

        probe_json = json.dumps({
            "streams": [
                {"index": 2, "codec_name": "webvtt", "tags": {"language": "jpn", "title": "日本語"}, "disposition": {"default": 0, "forced": 0}},
                {"index": 3, "codec_name": "webvtt", "tags": {"language": "chi", "title": "简体中文"}, "disposition": {"default": 1, "forced": 0}},
            ]
        })
        vtt_jp = (
            "WEBVTT\n\n"
            "NOTE streaming metadata\n\n"
            "00:01.000 --> 00:02.500 align:middle\n"
            "<ruby>東京<rp>(</rp><rt>とうきょう</rt><rp>)</rp></ruby>へ&nbsp;行こう&amp;楽しむ\n\n"
            "00:02.520 --> 00:04.000\n"
            "<ruby>東京<rp>(</rp><rt>とうきょう</rt><rp>)</rp></ruby>へ&nbsp;行こう&amp;楽しむ\n\n"
            "00:05.000 --> 00:06.000\n"
            "&lrm;\n"
        )
        vtt_zh = (
            "WEBVTT\n\n"
            "00:01.000 --> 00:04.000 position:50%\n"
            "<c.white>去东京玩吧 &lt;3</c>\n"
        )
        seen_cmds = []

        def fake_run(cmd, **kwargs):
            seen_cmds.append(cmd)
            if cmd[0] == "ffprobe":
                return Mock(returncode=0, stdout=probe_json, stderr="")
            for arg in cmd:
                if arg.endswith(".vtt") and "track01" in arg:
                    Path(arg).write_text(vtt_jp, encoding="utf-8")
                elif arg.endswith(".vtt") and "track02" in arg:
                    Path(arg).write_text(vtt_zh, encoding="utf-8")
            return Mock(returncode=0, stdout=b"", stderr=b"")

        with (
            patch.object(app, "TEMP_MEDIA_DIR", self.root / "temp_media"),
            patch.object(ai.subprocess, "run", side_effect=fake_run),
        ):
            res = self.api.get_embedded_subtitles()
            self.assertTrue(res["ok"])
            self.assertEqual([t["format"] for t in res["tracks"]], ["VTT", "VTT"])
            self.assertEqual(res["extracted_count"], 2)
            # Single-pass ffmpeg uses stream copy for WebVTT
            ffmpeg_cmd = next(c for c in seen_cmds if c[0] == "ffmpeg")
            self.assertIn("copy", ffmpeg_cmd)

            jp_loaded = self.api.load_embedded_subtitle(0, "replace")
            self.assertTrue(jp_loaded["ok"])
            # Ruby furigana stripped, HTML entities unescaped, empty &lrm; cue dropped, duplicate collapsed
            self.assertEqual(len(jp_loaded["subtitles"]), 1)
            self.assertEqual(jp_loaded["subtitles"][0]["en"], "東京へ 行こう&楽しむ")
            self.assertEqual(jp_loaded["subtitles"][0]["end_ms"], 4000)

            zh_loaded = self.api.load_embedded_subtitle(1, "replace")
            self.assertTrue(zh_loaded["ok"])
            self.assertEqual(zh_loaded["subtitles"][0]["zh"], "去东京玩吧 <3")

    def test_mkv_s_text_webvtt_native_ebml_extractor(self):
        import struct
        import zlib

        def vint_size(n: int) -> bytes:
            if n < 0x7F:
                return bytes([0x80 | n])
            if n < 0x3FFF:
                return struct.pack(">H", 0x4000 | n)
            return struct.pack(">I", 0x10000000 | n)

        def elem(eid_bytes: bytes, data: bytes) -> bytes:
            return eid_bytes + vint_size(len(data)) + data

        ebml = elem(b"\x1a\x45\xdf\xa3", elem(b"\x42\x82", b"matroska"))
        info = elem(b"\x15\x49\xa9\x66", elem(b"\x2a\xd7\xb1", (1_000_000).to_bytes(3, "big")))
        t1 = elem(b"\xae", elem(b"\xd7", b"\x01") + elem(b"\x83", b"\x01") + elem(b"\x86", b"V_MPEG4/ISO/AVC"))
        comp = elem(b"\x50\x34", elem(b"\x42\x54", b"\x00"))
        t3 = elem(
            b"\xae",
            elem(b"\xd7", b"\x03") + elem(b"\x83", b"\x11")
            + elem(b"\x86", b"S_TEXT/WEBVTT")
            + elem(b"\x22\xb5\x9c", b"eng")
            + elem(b"\x53\x6e", b"English")
            + elem(b"\x63\xa2", b"WEBVTT\n")
            + elem(b"\x6d\x80", elem(b"\x62\x40", comp)),
        )
        tracks_el = elem(b"\x16\x54\xae\x6b", t1 + t3)
        vid_sb = elem(b"\xa3", b"\x81" + struct.pack(">h", 0) + b"\x80" + (b"\x00" * 512))
        payload = zlib.compress(b"Up next,\na story from listener 7886.")
        bg = elem(
            b"\xa0",
            elem(b"\xa1", b"\x83" + struct.pack(">h", 7150) + b"\x00" + payload)
            + elem(b"\x9b", (2969).to_bytes(2, "big")),
        )
        cluster = elem(b"\x1f\x43\xb6\x75", elem(b"\xe7", (60000).to_bytes(2, "big")) + vid_sb + bg)
        mkv = self.root / "Sister.2026.WEB-DL.mkv"
        mkv.write_bytes(ebml + elem(b"\x18\x53\x80\x67", info + tracks_el + cluster))

        app.STATE.video_path = mkv
        app.STATE.load_seq = 3
        # Simulate FFmpeg reporting S_TEXT/WEBVTT with missing codec_name
        ffprobe_unknown = json.dumps({"streams": [{"index": 2, "disposition": {"default": 0, "forced": 0}}]})
        with (
            patch.object(app, "TEMP_MEDIA_DIR", self.root / "temp_media"),
            patch.object(ai.subprocess, "run", return_value=Mock(returncode=0, stdout=ffprobe_unknown, stderr="")),
        ):
            res = self.api.get_embedded_subtitles()
            self.assertTrue(res["ok"])
            self.assertEqual(res["extracted_count"], 1)
            self.assertEqual(res["tracks"][0]["format"], "VTT")
            self.assertEqual(res["tracks"][0]["language"], "eng")
            loaded = self.api.load_embedded_subtitle(0, "replace")
            self.assertTrue(loaded["ok"])
            self.assertEqual(loaded["subtitles"][0]["start_ms"], 67150)
            self.assertEqual(loaded["subtitles"][0]["end_ms"], 70119)
            self.assertIn("listener 7886", loaded["subtitles"][0]["en"])


class TranslationTests(unittest.TestCase):
    def transport(self, fn):
        client = httpx.Client
        return patch.object(httpx, "Client", side_effect=lambda **kw: client(transport=httpx.MockTransport(fn), **kw))

    def test_alignment_opt_in(self):
        row = cue(0, 9000, "我说如果明天下雨我们就留在家里，否则我们就一起去公园里散步。",
                  "I said we should probably stay home if it rains tomorrow, otherwise we can take a walk in the park.")
        with patch.object(sub, "_fetch_fast_zh_anchor_hints", return_value=[]) as fetch:
            sub.smart_split_long_subtitles([row])
            fetch.assert_not_called()
            sub.smart_split_long_subtitles([row], use_fast_anchor_hints=True)
            fetch.assert_called()
        sent = []
        def handler(req):
            sent.extend(parse_qs(req.content.decode())["q"])
            return httpx.Response(200, json=["甲", "乙"])
        with self.transport(handler):
            self.assertEqual(sub._fetch_fast_zh_anchor_hints(["A", "B", "A"]), ["甲", "乙", "甲"])
        self.assertEqual(sent, ["A", "B"])

    def test_http_failures(self):
        with self.transport(lambda req: httpx.Response(400)), self.assertRaisesRegex(ai.TranslationServiceError, "400"):
            ai.translate_subtitles([cue(en="Do you hear that?")])
        with self.transport(lambda req: httpx.Response(400) if req.method == "POST" else
                            httpx.Response(200, json={"responseData": {"translatedText": "听到了吗？"}})):
            stats = {}
            ai.translate_subtitles([cue(en="Do you hear that?")], stats=stats)
            self.assertEqual(stats["translated"], 1)
            self.assertNotIn("service_error", stats)

    def test_retry_deadline(self):
        request = Mock(return_value='{"0":"听见了"}')
        with patch.object(ai.time, "monotonic", side_effect=[0, 1, 181]):
            result, error = ai._translate_indexed_with_retry({"0": "I hear it", "1": "Bye"}, request, "zh-CN", "")
        request.assert_called_once()
        self.assertEqual(result, {"0": "听见了"})
        self.assertIn("补译", error)

    def test_retry_budget(self):
        calls = []
        def request(keys, retry):
            calls.append(keys)
            return '{"0":"听见了"}' if not retry else '{}'
        result, error = ai._translate_indexed_with_retry({str(i): "Hello" for i in range(18)}, request, "zh-CN", "")
        self.assertEqual(result, {"0": "听见了"})
        self.assertIn("补译", error)
        self.assertLessEqual(len(calls), 12)

    def test_polish_and_json_resilience(self):
        self.assertEqual(ai._polish_subtitle_output_line("等等...", "zh-CN", "us_drama"), "等等……")
        self.assertEqual(ai._polish_subtitle_output_line("好吧。", "zh-CN", "us_drama"), "好吧")
        self.assertEqual(
            ai._polish_subtitle_output_line("－[1.2s] 不，没有反应！\n－这个更重。", "zh-CN", "us_drama"),
            "- 不 没有反应！ - 这个更重",
        )
        parsed = ai._strip_reasoning_and_parse_json('<think>plan</think>```json\n{"0": "你好",}\n```')
        self.assertEqual(parsed, {"0": "你好"})

    def test_agent_batching_and_proper_nouns(self):
        rows = [cue(i * 1500, i * 1500 + 1200, en=f"Line {i} for Vance.") for i in range(25)]
        # Insert a 10-second scene break between cue 11 and 12
        for i in range(12, 25):
            rows[i]["start_ms"] += 10_000
            rows[i]["end_ms"] += 10_000
        batches = ai._plan_translation_batches(rows, list(range(25)), max_batch=18)
        self.assertEqual(batches[0], (list(range(12)), False))
        self.assertEqual(batches[1], (list(range(12, 25)), False))

        # Sparse scattered missing rows should be packed as sparse batches
        sparse_indices = [0, 10, 20, 30, 40, 50]
        sparse_rows = [cue(i * 1000, i * 1000 + 800, zh="已有", en=f"Row {i}") for i in range(55)]
        sparse_batches = ai._plan_translation_batches(sparse_rows, sparse_indices, max_batch=18)
        self.assertTrue(any(is_sparse for _, is_sparse in sparse_batches))

        terms = ai._extract_frequent_proper_noun_candidates(rows, list(range(25)), "en")
        self.assertIn("Vance", terms)

    def test_agent_retry_feedback_and_dynamic_context(self):
        import json as _json

        rows = [
            cue(0, 1500, en="Where is Vance?"),
            cue(1600, 3200, en="- No, it's not! - This one's heavier."),
        ]
        captured = []

        def handler(req: httpx.Request) -> httpx.Response:
            body = _json.loads(req.content.decode("utf-8"))
            captured.append(body)
            if len(captured) == 1:
                # First try: key 0 succeeds, key 1 forgets '- ' dual-speaker separator
                reply = '{"0": "万斯在哪", "1": "不没有反应 这个更重"}'
            else:
                # Retry should include key 0's fresh translation in prev_context_readonly and feedback hint
                reply = '{"1": "- 不 没有反应！ - 这个更重"}'
            return httpx.Response(200, json={"choices": [{"message": {"content": reply}, "finish_reason": "stop"}]})

        cfg = {"provider": "llm", "llm_base": "http://127.0.0.1:8000/v1", "llm_key": "k", "llm_model": "test-model", "agent_mode": False}
        stats = {}
        with self.transport(handler):
            out = ai.translate_subtitles(rows, direction="en_to_zh", config=cfg, stats=stats)
        self.assertEqual(stats["translated"], 2)
        self.assertEqual(stats["missing"], 0)
        self.assertEqual(out[0]["zh"], "万斯在哪")
        self.assertEqual(out[1]["zh"], "- 不 没有反应！ - 这个更重")
        self.assertEqual(len(captured), 2)
        retry_sys = captured[1]["messages"][0]["content"]
        retry_user = _json.loads(captured[1]["messages"][1]["content"])
        self.assertIn("同轴对话", retry_sys)
        self.assertTrue(any("万斯在哪" in line for line in retry_user["prev_context_readonly"]))

    def test_single_cue_retry_keeps_context(self):
        import json as _json

        rows = [
            cue(0, 1500, zh="你认识万斯吗", en="Do you know Vance?"),
            cue(1600, 3200, zh="", en="- No! - Yes!"),
            cue(3300, 4800, zh="走吧", en="Let's go."),
        ]
        calls = []

        def handler(req: httpx.Request) -> httpx.Response:
            body = _json.loads(req.content.decode("utf-8"))
            calls.append(body)
            reply = '{"translation": "不 是的"}' if len(calls) == 1 else '{"translation": "- 不！ - 是的！"}'
            return httpx.Response(200, json={"choices": [{"message": {"content": reply}, "finish_reason": "stop"}]})

        cfg = {"provider": "llm", "llm_base": "http://127.0.0.1:8000/v1", "llm_key": "k", "llm_model": "test-model"}
        with self.transport(handler):
            res = ai.translate_single_cue_with_context(rows, 1, direction="en_to_zh", config=cfg)
        self.assertEqual(res, "- 不！ - 是的！")
        self.assertEqual(len(calls), 2)
        self.assertIn("Do you know Vance?", calls[1]["messages"][1]["content"])
        self.assertIn("同轴对话", calls[1]["messages"][0]["content"])


if __name__ == "__main__":
    unittest.main()
