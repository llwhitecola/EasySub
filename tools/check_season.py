"""Offline regression for season lookup, per-episode context, and ordered output."""

from __future__ import annotations

import sys
from pathlib import Path
from tempfile import TemporaryDirectory
from threading import Event
from unittest.mock import patch

import httpx

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from app import _build_trans_cfg
from core import media_ai, tmdb
from core.season_translate import prepare_season_batch, translate_season


def main() -> None:
    requests = []

    def tmdb_api(request: httpx.Request) -> httpx.Response:
        path = request.url.path
        requests.append(path)
        if path == "/3/search/tv":
            assert request.url.params["query"] == "Example Show"
            return httpx.Response(200, json={
                "results": [{"id": 123, "name": "Example Show", "original_name": "Example Show"}],
            })
        if path == "/3/tv/123":
            return httpx.Response(200, json={"name": "Example Show", "overview": "Shared show context."})
        assert path == "/3/tv/123/season/2"
        return httpx.Response(200, json={
            "name": "Second season", "overview": "Shared season context.",
            "episodes": [
                {"episode_number": n, "name": f"Episode {n}", "overview": f"Plot of episode {n}."}
                for n in (1, 2, 10)
            ],
        })

    original_client = httpx.Client
    transport = httpx.MockTransport(tmdb_api)
    with TemporaryDirectory(prefix="easysub_check_season_") as folder:
        root = Path(folder)
        output = root / "output"
        output.mkdir()
        sources = {}
        for episode in (10, 2, 1, 12):
            path = root / f"Example.Show.S02E{episode:d}.srt"
            source = f"1\n00:00:01,000 --> 00:00:02,000\nThis is episode {episode}.\n"
            path.write_text(source if episode != 12 else "invalid subtitle", encoding="utf-8")
            sources[episode] = path
        batch = prepare_season_batch([str(path) for path in sources.values()])
        assert batch["season"] == 2 and batch["lookup_name"] == "Example Show"
        assert [row["episode"] for row in batch["files"]] == [1, 2, 10, 12]
        unscoped = prepare_season_batch([
            str(root / "剧名第10集.srt"), str(root / "剧名_EP2.srt"), str(root / "剧名 - 01 [WEB].srt"),
        ])
        assert [row["episode"] for row in unscoped["files"]] == [1, 2, 10]
        assert unscoped["lookup_name"] == "剧名"
        try:
            prepare_season_batch([str(sources[1]), str(root / "Example.Show.S03E01.srt")])
        except ValueError:
            pass
        else:
            raise AssertionError("Expected mixed seasons to be rejected")

        with patch.object(tmdb.httpx, "Client", side_effect=lambda **kw: original_client(transport=transport, **kw)):
            candidate = tmdb.search_media(
                "fake.token", batch["lookup_name"], filename=False, series_only=True,
            )["match"]
            metadata = tmdb.load_metadata("fake.token", {**candidate, "season": 2}, whole_season=True)
        assert metadata["episode"] is None
        assert metadata["tmdb_url"].endswith("/tv/123/season/2")
        assert requests == ["/3/search/tv", "/3/tv/123", "/3/tv/123/season/2"]

        stop = Event()
        translated_episodes = []
        settings = {"trans_provider": "llm", "trans_context": "用户背景", "trans_glossary": "Tim=蒂姆"}
        fail_episode_two = True
        stop_after_first = True

        def translate(cues, *, config, stats, progress, **kwargs):
            episode = int(cues[0]["en"].rstrip(".").split()[-1])
            translated_episodes.append(episode)
            context = config["story_context"]
            assert f"S02E{episode:02d}" in context and f"Plot of episode {episode}." in context
            assert all(f"Plot of episode {other}." not in context for other in (1, 2, 10) if other != episode)
            assert "Shared season context." in context and "用户背景" in context
            assert config["glossary"] == "Tim=蒂姆"
            progress("翻译进行中", 50)
            if stop_after_first:
                stop.set()
            if fail_episode_two and episode == 2:
                stats.update(translated=0, missing=1)
                return cues
            stats.update(translated=1, missing=0)
            return [{**cue, "zh": f"这是第 {episode} 集"} for cue in cues]

        args = {
            "direction": "en_to_zh", "overwrite": False, "metadata": metadata,
            "config_for": lambda info: _build_trans_cfg(settings, info),
            "progress": lambda *_: None, "stop": stop,
        }
        with patch.object(media_ai, "translate_subtitles", side_effect=translate):
            first = translate_season(batch["files"], output, **args)
            assert first["stopped"] and [row["status"] for row in first["files"]] == ["done"]
            assert translated_episodes == [1]
            assert "00:00:01,000 --> 00:00:02,000" in Path(first["files"][0]["output"]).read_text("utf-8-sig")
            stop.clear()
            stop_after_first = False
            second = translate_season(batch["files"], output, **args)
            assert [row["status"] for row in second["files"]] == ["skipped", "partial", "done", "failed"]
            assert translated_episodes == [1, 2, 10]
            partial = Path(second["files"][1]["output"])
            assert partial.name.endswith(".待补译.srt") and partial.is_file()
            fail_episode_two = False
            third = translate_season(batch["files"], output, **args)
            assert [row["status"] for row in third["files"]] == ["skipped", "done", "skipped", "failed"]
            assert translated_episodes == [1, 2, 10, 2]
            assert partial.is_file()
        assert len(requests) == 3
        assert sources[2].read_text(encoding="utf-8").endswith("This is episode 2.\n")
        assert not list(output.glob("*.tmp"))

        forward = root / "Forward.S02E01.srt"
        later = root / "Forward.S02E02.srt"
        chinese = "1\n00:00:01,000 --> 00:00:02,000\n我们先回家吧。\n"
        forward.write_text(chinese, encoding="utf-8")
        later.write_text(chinese + "\n2\n00:00:04,000 --> 00:00:06,000\n你好\nこんにちは\n", encoding="utf-8")
        auto_batch = prepare_season_batch([str(forward), str(later)])
        with patch.object(media_ai, "_translate_batch_google_clients5", return_value=(["まず家に帰りましょう"], "")) as google:
            auto_result = translate_season(
                auto_batch["files"], output, **{**args, "direction": "zh_to_en", "config_for": lambda _: {}},
            )
        assert [row["status"] for row in auto_result["files"]] == ["done", "done"]
        assert [call.args[1] for call in google.call_args_list] == ["ja", "ja"]

        interrupted_output = root / "interrupted"
        interrupted_output.mkdir()

        def interrupted(cues, *, stats, **_):
            stats.update(translated=1, missing=1, service_error="请求过于频繁（HTTP 429）")
            return [{**cue, "en": "まず家に帰りましょう"} for cue in cues]

        with patch.object(media_ai, "translate_subtitles", side_effect=interrupted) as translate:
            interrupted_result = translate_season(
                auto_batch["files"], interrupted_output, **{**args, "direction": "zh_to_en", "config_for": lambda _: {}},
            )
        assert translate.call_count == 1 and interrupted_result["total"] == 2
        row = interrupted_result["files"][0]
        assert row["status"] == "partial" and "429" in row["service_error"]
        assert "まず家に帰りましょう" in Path(row["output"]).read_text("utf-8-sig")

    print("Season order, single TMDB season load, per-episode context, stop, and output retry passed")


if __name__ == "__main__":
    main()
