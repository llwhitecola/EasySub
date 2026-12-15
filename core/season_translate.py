"""Prepare, translate, and save an ordered season of timed subtitle files."""

from __future__ import annotations

import os
import re
import tempfile
import unicodedata
from collections.abc import Callable
from pathlib import Path
from threading import Event
from typing import Any

from core.export_naming import build_season_output_stems
from core.subtitles import detect_foreign_track_lang, export_srt, load_subtitle_file
from core.tmdb import parse_media_name


SEASON_SUBTITLE_EXTS = (".srt", ".ass", ".ssa", ".vtt")
_EPISODE_ONLY = re.compile(
    r"(?<![a-z0-9])e(?:p(?:isode)?)?[ ._-]*(\d{1,4})(?!\d)|第\s*(\d{1,4})\s*[集话話回]"
    r"|(?:^|\s+-\s+)(\d{1,3})(?:v\d+)?(?=$|[ ._\[(])",
    re.IGNORECASE,
)


def _natural_name(name: str) -> tuple:
    return tuple(int(part) if i % 2 else part for i, part in enumerate(re.split(r"(\d+)", name.casefold())))


def prepare_season_batch(paths: list[str]) -> dict[str, Any]:
    files = []
    seen_paths = set()
    seen_stems = set()
    seasons = set()
    titles = {}
    for raw in paths:
        path = Path(raw).resolve()
        if path.suffix.lower() not in SEASON_SUBTITLE_EXTS:
            raise ValueError(f"{path.name} 的格式不受支持，请选择 SRT、ASS、SSA 或 VTT。")
        path_key = os.path.normcase(str(path))
        if path_key in seen_paths:
            continue
        if path.stem.casefold() in seen_stems:
            raise ValueError(f"多份字幕的文件主名相同（{path.stem}），请每集只选择一份。")
        seen_paths.add(path_key)
        seen_stems.add(path.stem.casefold())

        info = parse_media_name(path.name)
        episode = info["episode"]
        if info["season"] is not None:
            seasons.add(info["season"])
        else:
            stem = unicodedata.normalize("NFKC", path.stem)
            stem = re.sub(r"^(?:\s*\[[^]]+\])+\s*", "", stem)
            match = _EPISODE_ONLY.search(stem)
            if match:
                episode = int(next(part for part in match.groups() if part is not None))
                info = parse_media_name(stem[:match.start()] + ".srt")

        title = info["title"]
        if title and episode is not None:
            key = "".join(char for char in title.casefold() if char.isalnum())
            if key:
                query = f"{title} ({info['year']})" if info["year"] else title
                titles.setdefault(key, query)
        files.append({"path": str(path), "name": path.name, "episode": episode, "multiple": info["multiple"]})

    if not files:
        raise ValueError("请先选择要翻译的字幕。")
    if len(seasons) > 1:
        raise ValueError("文件名包含不同的季号，请每次选择同一季的字幕。")
    files.sort(key=lambda item: (
        item["episode"] is None, item["episode"] or 0, _natural_name(item["name"]), item["path"],
    ))
    return {
        "files": files,
        "season": next(iter(seasons), None),
        "lookup_name": next(iter(titles.values())) if len(titles) == 1 else "",
        "output_dir": str(Path(files[0]["path"]).parent),
    }


def _write_new_subtitle(path: Path, content: str, *, keep_both: bool) -> Path:
    """Publish only a complete file and leave existing paths untouched."""
    temp_path = None
    try:
        with tempfile.NamedTemporaryFile(
            mode="w", encoding="utf-8-sig", suffix=".tmp", dir=path.parent, delete=False,
        ) as handle:
            temp_path = Path(handle.name)
            handle.write(content)
        destination = path
        attempt = 1
        while True:
            try:
                if os.name == "nt":
                    temp_path.rename(destination)
                else:
                    os.link(temp_path, destination)
                return destination
            except FileExistsError:
                if not keep_both:
                    raise
                attempt += 1
                destination = path.with_stem(f"{path.stem}.{attempt}")
    finally:
        if temp_path is not None:
            temp_path.unlink(missing_ok=True)


def _detect_season_target(files: list[dict[str, Any]], stop: Event) -> str:
    for item in files:
        if stop.is_set():
            break
        try:
            subtitles = load_subtitle_file(Path(item["path"]))
        except (OSError, ValueError):
            continue
        if language := detect_foreign_track_lang(subtitles):
            return language
    return "en"


def translate_season(
    files: list[dict[str, Any]],
    output_dir: Path,
    *,
    direction: str,
    overwrite: bool,
    metadata: dict[str, Any],
    config_for: Callable[[dict[str, Any]], dict[str, Any]],
    progress: Callable[[str, int], None],
    stop: Event,
) -> dict[str, Any]:
    from core.media_ai import TranslationStats, _resolve_translation_langs, translate_subtitles
    from core.translation_memory import open_memory_session_from_config

    episodes = metadata.get("episodes") or {}
    shared = {key: value for key, value in metadata.items() if key != "episodes"}
    base_cfg = config_for(shared)
    season_target = ""
    if direction == "zh_to_en":
        target_setting = str(base_cfg.get("foreign_lang") or "auto").strip()
        if target_setting in ("", "auto"):
            progress("正在识别整季的目标语种…", 3)
            season_target = _detect_season_target(files, stop)
    source_field = "en" if direction == "en_to_zh" else "zh"
    source_label = "外语" if source_field == "en" else "中文"
    accumulated_glossary: dict[str, tuple[str, str]] = {}
    results = []

    # Open the selected translation memory once for the entire season to avoid per-episode reloads.
    shared_mem_session = None
    owned_mem_store = None
    if base_cfg.get("provider") == "llm" and isinstance(base_cfg.get("memory"), dict) and base_cfg["memory"].get("enabled"):
        sample_cfg = {**base_cfg, **({"foreign_lang": season_target} if season_target else {})}
        s_lang, t_lang = _resolve_translation_langs(direction, sample_cfg)
        if direction == "en_to_zh" and s_lang in ("", "auto"):
            detected_fl = _detect_season_target(files, stop)
            if detected_fl:
                s_lang = detected_fl
        shared_mem_session, owned_mem_store = open_memory_session_from_config(
            sample_cfg, direction=direction, src_lang=s_lang, to_lang=t_lang,
        )

    try:
        output_stems = build_season_output_stems([Path(item["path"]) for item in files])
        for index, (item, clean_stem) in enumerate(zip(files, output_stems)):
            if stop.is_set():
                break
            path = Path(item["path"])
            dest = output_dir / f"{clean_stem}.双语.srt"
            try:
                if dest.resolve() == path.resolve():
                    dest = output_dir / f"{path.stem}.双语.srt"
            except OSError:
                pass
            row = {"path": item["path"], "name": item["name"]}
            results.append(row)

            def report(message: str, percent: int) -> None:
                overall = 4 + int(95 * (index + max(0, min(percent, 100)) / 100) / len(files))
                progress(f"{index + 1}/{len(files)} · {path.name} · {message}", overall)

            report("读取字幕", 0)
            if dest.is_file():
                row.update(status="skipped", output=str(dest))
                continue
            try:
                subtitles = load_subtitle_file(path)
                if not subtitles:
                    raise ValueError("没有读取到带时间轴的字幕。")
                if not any((cue.get(source_field) or "").strip() for cue in subtitles):
                    raise ValueError(f"没有识别到{source_label}原文，请检查翻译方向和字幕语种。")
            except (OSError, ValueError) as exc:
                row.update(status="failed", error=str(exc))
                continue

            episode = None if item["multiple"] else item["episode"]
            context = {**shared, "episode": episode, **episodes.get(str(episode), {})}
            stats: TranslationStats = {}
            ep_glossary: list[tuple[str, str]] = []
            try:
                config = config_for(context)
                if season_target:
                    config = {**config, "foreign_lang": season_target}
                if shared_mem_session is not None:
                    shared_mem_session.begin_run()
                    config = {**config, "memory_session": shared_mem_session}
                # Preserve punctuation inside model-generated terms. Only user input uses comma syntax.
                translated = translate_subtitles(
                    subtitles, direction=direction, overwrite_existing=overwrite,
                    config=config, progress=report, stats=stats,
                    inherited_glossary=list(accumulated_glossary.values()),
                    discovered_glossary_out=ep_glossary,
                )
                for src_term, dst_term in ep_glossary:
                    accumulated_glossary.setdefault(src_term.casefold(), (src_term, dst_term))
            except Exception as exc:
                # The remaining files use the same provider and configuration.
                row.update(status="failed", error=str(exc))
                break

            missing = stats["missing"]
            if missing:
                dest = dest.with_stem(f"{dest.stem}.待补译")
            try:
                saved = _write_new_subtitle(dest, export_srt(translated), keep_both=bool(missing))
                row.update(status="partial" if missing else "done", output=str(saved), **stats)
            except FileExistsError:
                row.update(status="skipped", output=str(dest))
            except (OSError, ValueError) as exc:
                row.update(status="failed", error=str(exc))
            if stats.get("service_error"):
                break
    finally:
        if owned_mem_store is not None:
            owned_mem_store.close()

    out: dict[str, Any] = {"files": results, "total": len(files), "stopped": stop.is_set()}
    if shared_mem_session is not None:
        out["memory_summary"] = shared_mem_session.total_stats_summary()
    return out
