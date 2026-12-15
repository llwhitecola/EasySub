"""Smart, player-friendly export filename resolution for EasySub Studio."""

from __future__ import annotations

from datetime import datetime
from pathlib import Path
import re
from typing import Any

from core.subtitles import detect_foreign_track_lang

LEGACY_PLACEHOLDER_STEM = "双语字幕"
EXPORT_NAMING_STYLES = ("cn_label", "chs_eng", "media_iso", "none")
DEFAULT_EXPORT_NAMING_STYLE = "cn_label"

_INVALID_WIN_CHARS = re.compile(r'[<>:"/\\|?*\x00-\x1f]')
_WINDOWS_RESERVED = frozenset({
    "CON", "PRN", "AUX", "NUL",
    *(f"COM{i}" for i in range(1, 10)),
    *(f"LPT{i}" for i in range(1, 10)),
})

_SUBTITLE_EXT_RE = re.compile(
    r"(?:\.ebsub\.json|\.(?:srt|ass|ssa|vtt|txt|json|sup))$",
    re.IGNORECASE,
)

# Trailing language / export markers separated by '.', '_' or whitespace, or enclosed in [] / ().
_CN_TAG = (
    r"中[英日韩法德西俄葡意泰越阿印土外]双语"
    r"|[简繁][英日韩法德西俄葡意泰越阿印土外]双语"
    r"|双语字幕|双语|中英|中日|中韩|中法|中德|中西|中俄"
    r"|中文字幕|简体中字|繁体中字|简体中文|繁体中文|简体|繁体|简中|繁中|中字"
    r"|外语字幕|[英日韩法德西俄葡意泰越阿]文字幕|[西葡意泰越阿印土]语字幕|印尼字幕|印地字幕"
    r"|待补译"
)
_ZH_CODE = r"(?:zh(?:-(?:cn|tw|hk|sg|hans|hant))?|chi|zho|chs|cht|sc|tc|gb|big5)"
_FOR_CODE = (
    r"(?:en(?:-(?:us|gb))?|eng|ja|jp|jpn|ko|kr|kor|fr|fra|fre|de|deu|ger|"
    r"es|spa|ru|rus|pt(?:-br)?|por|it|ita|th|tha|vi|vie|ar|ara|id|ind|hi|hin|tr|tur|yue)"
)
_BILINGUAL_PAIR = (
    rf"(?:{_ZH_CODE}[&+_-]{_FOR_CODE}|{_FOR_CODE}[&+_-]{_ZH_CODE}|{_ZH_CODE}[&+_-]bi|bilingual)"
)
_UNAMBIGUOUS_SINGLE = (
    r"(?:zh(?:-(?:cn|tw|hk|sg|hans|hant))?|chi|zho|chs|cht|sc|tc|gb|big5|"
    r"en(?:-(?:us|gb))?|eng|ja|jp|jpn|ko|kr|kor|fr|fra|fre|de|deu|ger|"
    r"es|spa|ru|rus|pt(?:-br)?|por|ita|th|tha|vi|vie|ara|"
    r"ind|hin|tr|tur|yue|forced|sdh|cc|default|orig|original|ebsub)"
)

_TRAILING_DELIMITER_TAG_RE = re.compile(
    rf"(?:[._\s]+)(?:{_CN_TAG}|{_BILINGUAL_PAIR}|{_UNAMBIGUOUS_SINGLE})$",
    re.IGNORECASE,
)
_TRAILING_BRACKET_TAG_RE = re.compile(
    rf"\s*[\[(](?:{_CN_TAG}|{_BILINGUAL_PAIR}|{_UNAMBIGUOUS_SINGLE})[\])]$",
    re.IGNORECASE,
)
# Ambiguous 2-letter language codes that are also English words (e.g. "Let.It", "Say.Hi"):
# strip only when dot-separated and NOT Title-Cased (i.e. all-lower `.it` or ALL-CAPS `.IT`).
_TRAILING_AMBIGUOUS_DOT_RE = re.compile(r"\.(it|hi|id|ar)$", re.IGNORECASE)

EXPORT_PAIR_LABELS: dict[str, tuple[str, str]] = {
    "en": ("中英双语", "英文字幕"),
    "ja": ("中日双语", "日文字幕"),
    "ko": ("中韩双语", "韩文字幕"),
    "fr": ("中法双语", "法文字幕"),
    "de": ("中德双语", "德文字幕"),
    "es": ("中西双语", "西语字幕"),
    "ru": ("中俄双语", "俄文字幕"),
    "pt": ("中葡双语", "葡语字幕"),
    "it": ("中意双语", "意语字幕"),
    "th": ("中泰双语", "泰文字幕"),
    "vi": ("中越双语", "越语字幕"),
    "ar": ("中阿双语", "阿语字幕"),
    "id": ("中印双语", "印尼字幕"),
    "hi": ("中印双语", "印地字幕"),
    "tr": ("中土双语", "土语字幕"),
}

_ISO3_LANG_CODES: dict[str, str] = {
    "en": "eng",
    "ja": "jpn",
    "ko": "kor",
    "fr": "fra",
    "de": "deu",
    "es": "spa",
    "ru": "rus",
    "pt": "por",
    "it": "ita",
    "th": "tha",
    "vi": "vie",
    "ar": "ara",
    "id": "ind",
    "hi": "hin",
    "tr": "tur",
}


def sanitize_filename_stem(raw: str, max_len: int = 180) -> str:
    """Clean a candidate filename stem so it is always valid on Windows/macOS/Linux."""
    text = str(raw or "").strip()
    if not text:
        return ""
    text = _INVALID_WIN_CHARS.sub(" ", text)
    text = re.sub(r"\s+", " ", text).strip(" .")
    if not text:
        return ""
    if len(text) > max_len:
        text = text[:max_len].rstrip(" .")
    if not text:
        return ""
    head, sep, tail = text.partition(".")
    if head.upper() in _WINDOWS_RESERVED:
        text = f"{head}_sub{sep}{tail}" if sep else f"{head}_sub"
    return text


def strip_subtitle_stem_tags(filename_or_stem: str) -> str:
    """Strip subtitle extensions and trailing language/export tags from a subtitle filename."""
    raw = str(filename_or_stem or "").strip()
    if not raw:
        return ""
    base = re.split(r"[/\\]", raw)[-1].strip()
    stem = _SUBTITLE_EXT_RE.sub("", base).strip()
    if not stem:
        return ""

    while True:
        prev = stem
        for pattern in (_TRAILING_BRACKET_TAG_RE, _TRAILING_DELIMITER_TAG_RE):
            m = pattern.search(stem)
            if m:
                candidate = stem[: m.start()].rstrip(" ._-")
                if candidate:
                    stem = candidate
                    break
        if stem == prev:
            m = _TRAILING_AMBIGUOUS_DOT_RE.search(stem)
            if m:
                token = m.group(1)
                if token.islower() or token.isupper():
                    candidate = stem[: m.start()].rstrip(" ._-")
                    if candidate:
                        stem = candidate
        if stem == prev:
            break

    return sanitize_filename_stem(stem)


def stem_from_tmdb_metadata(meta: dict[str, Any] | None) -> str:
    """Build a clean filename stem from attached TMDB metadata."""
    if not isinstance(meta, dict):
        return ""
    title = sanitize_filename_stem(str(meta.get("title") or meta.get("original_title") or ""))
    if not title:
        return ""
    season = meta.get("season")
    episode = meta.get("episode")
    year = meta.get("year")
    if isinstance(season, int) and season >= 0:
        if isinstance(episode, int) and episode >= 0:
            return sanitize_filename_stem(f"{title}.S{season:02d}E{episode:02d}")
        return sanitize_filename_stem(f"{title}.S{season:02d}")
    if isinstance(year, int) and 1880 <= year <= 2100:
        return sanitize_filename_stem(f"{title}.{year}")
    return title


def normalize_naming_style(style: str | None) -> str:
    val = str(style or "").strip().lower()
    return val if val in EXPORT_NAMING_STYLES else DEFAULT_EXPORT_NAMING_STYLE


def resolve_export_suffix(
    lang_mode: str,
    subtitles: list[dict[str, Any]],
    settings: dict[str, Any] | None = None,
    naming_style: str | None = None,
) -> str:
    """Resolve the language tag appended before the file extension."""
    s = settings or {}
    style = normalize_naming_style(
        naming_style if naming_style is not None else s.get("export_naming_style")
    )
    if style == "none":
        return ""

    zh_tw = str(s.get("trans_zh_variant") or "").strip().lower() == "zh-tw"
    cfg_fl = str(s.get("trans_foreign_lang") or "auto").strip().lower()
    fl = detect_foreign_track_lang(subtitles) if cfg_fl in ("", "auto") else cfg_fl

    if style == "cn_label":
        if lang_mode == "zh_only":
            return "繁体中字" if zh_tw else "中文字幕"
        bi_lbl, for_lbl = EXPORT_PAIR_LABELS.get(fl, ("双语字幕", "外语字幕"))
        return for_lbl if lang_mode == "en_only" else bi_lbl

    if style == "chs_eng":
        zh_tag = "cht" if zh_tw else "chs"
        for_tag = _ISO3_LANG_CODES.get(fl, "")
        if lang_mode == "zh_only":
            return zh_tag
        if lang_mode == "en_only":
            return for_tag or "for"
        return f"{zh_tag}&{for_tag}" if for_tag else f"{zh_tag}&bi"

    # style == "media_iso" (Plex / Infuse / Emby / Jellyfin / Kodi BCP-47)
    zh_iso = "zh-TW" if zh_tw else "zh-CN"
    if lang_mode in ("bilingual", "zh_only"):
        return zh_iso
    return fl if fl in _ISO3_LANG_CODES else "und"


def resolve_export_stem(
    *,
    custom_stem: str = "",
    video_path: Path | str | None = None,
    subtitle_path: Path | str | None = None,
    subtitle_name: str = "",
    tmdb_metadata: dict[str, Any] | None = None,
    default_stem: str = "",
    now: datetime | None = None,
) -> tuple[str, str]:
    """Resolve (stem, source_kind) using priority: custom > video > subtitle > tmdb > default > date fallback."""
    custom_clean = sanitize_filename_stem(custom_stem)
    if custom_clean:
        return custom_clean, "custom"

    if video_path:
        vp = Path(video_path)
        video_clean = sanitize_filename_stem(vp.stem)
        if video_clean:
            return video_clean, "video"

    sub_source = str(subtitle_path or "").strip() or str(subtitle_name or "").strip()
    if sub_source:
        sub_clean = strip_subtitle_stem_tags(sub_source)
        if sub_clean:
            return sub_clean, "subtitle"

    tmdb_clean = stem_from_tmdb_metadata(tmdb_metadata)
    if tmdb_clean:
        return tmdb_clean, "tmdb"

    default_clean = sanitize_filename_stem(default_stem)
    if default_clean and default_clean != LEGACY_PLACEHOLDER_STEM:
        return default_clean, "default"

    stamp = (now or datetime.now()).strftime("%Y%m%d")
    return f"字幕_{stamp}", "fallback"


def _stem_has_suffix(stem: str, suffix: str) -> bool:
    if not stem or not suffix:
        return False
    low_stem = stem.casefold()
    low_suf = suffix.casefold()
    return (
        low_stem == low_suf
        or low_stem.endswith(f".{low_suf}")
        or low_stem.endswith(f"_{low_suf}")
    )


def build_export_filename(
    stem: str,
    fmt: str,
    suffix: str = "",
    *,
    naming_style: str = DEFAULT_EXPORT_NAMING_STYLE,
    resolution: str = "1080p",
) -> str:
    """Build the final suggested filename for ass / srt / sup / project exports."""
    style = normalize_naming_style(naming_style)
    clean_stem = sanitize_filename_stem(stem)
    clean_suffix = str(suffix or "").strip()

    if fmt == "project":
        proj_stem = re.sub(r"\.ebsub$", "", clean_stem, flags=re.IGNORECASE).strip(" .") or "字幕项目"
        return f"{proj_stem}.ebsub.json"

    if fmt == "sup":
        base = clean_stem or "字幕"
        res_tag = str(resolution or "").strip()
        if style == "none":
            return f"{base}.sup"
        parts = [base]
        if style == "media_iso":
            if clean_suffix and not _stem_has_suffix(base, clean_suffix):
                parts.append(clean_suffix)
        elif style == "chs_eng":
            if res_tag and not _stem_has_suffix(base, res_tag):
                parts.append(res_tag)
            if clean_suffix and not _stem_has_suffix(base, clean_suffix):
                parts.append(clean_suffix)
        else:  # cn_label
            if clean_suffix and not _stem_has_suffix(base, clean_suffix):
                parts.append(clean_suffix)
            if res_tag and not _stem_has_suffix(base, res_tag):
                parts.append(res_tag)
        return ".".join(parts) + ".sup"

    ext = ".ass" if fmt == "ass" else ".srt"
    if clean_suffix:
        if not clean_stem:
            return f"{clean_suffix}{ext}"
        if _stem_has_suffix(clean_stem, clean_suffix):
            return f"{clean_stem}{ext}"
        return f"{clean_stem}.{clean_suffix}{ext}"
    return f"{clean_stem or '字幕'}{ext}"


def build_season_output_stems(paths: list[Path]) -> list[str]:
    """Compute clean output stems for a season batch, falling back to raw stems on collisions."""
    cleaned = [strip_subtitle_stem_tags(p.name) or p.stem for p in paths]
    counts: dict[str, int] = {}
    for stem in cleaned:
        key = stem.casefold()
        counts[key] = counts.get(key, 0) + 1
    out: list[str] = []
    for path, stem in zip(paths, cleaned):
        if counts.get(stem.casefold(), 0) > 1:
            out.append(path.stem)
        else:
            out.append(stem)
    return out
