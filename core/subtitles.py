"""
Subtitle parsing, bilingual auto-splitting, merging/alignment,
style presets, and ASS v4+ / SRT export engine.
"""

from __future__ import annotations

import bisect
import json
import math
import re
from pathlib import Path
from typing import Any
from core.lyrics_fx import (
    VALID_ANIM_IDS,
    build_ass_anim_tag,
    build_ass_gradient_tag,
    is_valid_gradient,
)

# Regex to detect CJK characters (Chinese/Japanese/Korean ideographs)
CJK_RE = re.compile(r"[\u4e00-\u9fff\u3400-\u4dbf\uf900-\ufaff]")
LATIN_RE = re.compile(r"[A-Za-z]")
ASS_TAG_RE = re.compile(r"\{[^}]*\}")
ASS_DRAWING_SPAN_RE = re.compile(
    r"\{[^}]*\\p[1-9]\d*(?![a-zA-Z])[^}]*\}.*?(?:\{[^}]*\\p0(?![a-zA-Z0-9])[^}]*\}|(?=\{[^}]*\\r[^}]*\})|$)",
    re.DOTALL,
)
ASS_VECTOR_PATH_RE = re.compile(
    r"^\s*m\s+-?\d+(?:\.\d+)?\s+-?\d+(?:\.\d+)?(?:\s+(?:[mnlbspc]|-?\d+(?:\.\d+)?))+\s*$",
    re.IGNORECASE,
)
HTML_TAG_RE = re.compile(r"<[^>]+>")
DEFAULT_LINE_GAP = 13


DEFAULT_PRESETS: list[dict[str, Any]] = [
    {
        "id": "us_drama_default",
        "name": "美剧双语经典 (默认)",
        "desc": "文泉驿微米黑银灰白 + ITC 暖沙金英文，可见像素行距、93%窄字宽与柔边羽化(\\blur2)",
        "order": "zh_top",
        "margin_v": 15,
        "line_gap": DEFAULT_LINE_GAP,
        "blur": 2.0,
        "ycbcr_matrix": "None",
        "box_mode": False,
        "box_color": "#000000",
        "box_opacity": 0.55,
        "zh": {
            "style_name": "默认文泉",
            "font": "WenQuanYi Micro Hei",
            "size": 70,
            "color": "#B7B7B7",
            "secondary_color": "#000000",
            "outline_color": "#000000",
            "back_color": "#000000",
            "back_opacity": 1.0,
            "outline": 0.8,
            "shadow": 0.7,
            "scale_x": 93,
            "margin_l": 10,
            "margin_r": 11,
            "bold": True,
            "italic": False,
        },
        "en": {
            "style_name": "Eng - ITC",
            "font": "ITCAvantGardePro-Demi",
            "size": 47,
            "color": "#C0A783",
            "secondary_color": "#FF0000",
            "outline_color": "#040000",
            "back_color": "#091703",
            "back_opacity": 1.0,
            "outline": 0.8,
            "shadow": 0.8,
            "scale_x": 95,
            "margin_l": 15,
            "margin_r": 15,
            "bold": True,
            "italic": False,
        },
    },
    {
        "id": "cinema_classic",
        "name": "经典蓝光",
        "desc": "方正黑体浅灰中文与 Tahoma 粗体亮白英文，沿用默认模板的中英间距",
        "order": "zh_top",
        "margin_v": 20,
        "line_gap": DEFAULT_LINE_GAP,
        "blur": 0,
        "ycbcr_matrix": "None",
        "box_mode": False,
        "box_color": "#000000",
        "box_opacity": 0.55,
        "zh": {
            "style_name": "chs",
            "font": "方正黑体_GBK",
            "size": 66,
            "color": "#DBDBDB",
            "secondary_color": "#FF0000",
            "outline_color": "#000000",
            "outline": 1,
            "shadow": 1,
            "scale_x": 100,
            "margin_l": 10,
            "margin_r": 10,
            "bold": False,
            "italic": False,
        },
        "en": {
            "style_name": "eng",
            "font": "Tahoma",
            "size": 45,
            "color": "#FFFFFF",
            "secondary_color": "#FF0000",
            "outline_color": "#000000",
            "outline": 1,
            "shadow": 1,
            "scale_x": 100,
            "margin_l": 10,
            "margin_r": 10,
            "bold": True,
            "italic": False,
        },
    },
    {
        "id": "doc_immersive_box",
        "name": "纪录片黑底沉浸盒",
        "desc": "半透明暗黑衬底条，即使画面纯白或背景杂乱也能丝滑阅读",
        "order": "zh_top",
        "margin_v": 48,
        "line_gap": 4,
        "box_mode": True,
        "box_color": "#0F172A",
        "box_opacity": 0.72,
        "zh": {
            "font": "Microsoft YaHei",
            "size": 52,
            "color": "#FFFFFF",
            "outline_color": "#0F172A",
            "outline": 1.5,
            "shadow": 0.0,
            "bold": True,
            "italic": False,
        },
        "en": {
            "font": "Segoe UI",
            "size": 32,
            "color": "#CBD5E1",
            "outline_color": "#0F172A",
            "outline": 1.2,
            "shadow": 0.0,
            "bold": False,
            "italic": False,
        },
    },
    {
        "id": "lyrics_yellow",
        "name": "歌词 · 经典亮黄",
        "desc": "蜘蛛体双语歌词，亮黄纯色、2.5 柔边，中英间距 9，副字幕降亮 20%",
        "order": "zh_top",
        "margin_v": 30,
        "line_gap": 9,
        "blur": 2.5,
        "box_mode": False,
        "box_color": "#000000",
        "box_opacity": 0.5,
        "zh": {
            "style_name": "Lyrics", "font": "【嵐】蜘蛛体", "size": 68,
            "color": "#FFF200", "outline_color": "#463C37",
            "outline": 3.0, "shadow": 1.0, "scale_x": 100, "margin_l": 10, "margin_r": 10,
            "bold": False, "italic": False,
        },
        "en": {
            "style_name": "LyricsENG", "font": "【嵐】蜘蛛体", "size": 45,
            "color": "#CCC200", "outline_color": "#463C37",
            "outline": 3.0, "shadow": 1.0, "scale_x": 100, "margin_l": 10, "margin_r": 10,
            "bold": False, "italic": False,
        },
    },
    {
        "id": "lyrics_shinkai",
        "name": "歌词 · 新海诚黄昏",
        "desc": "蜘蛛体暮紫×晚霞橙四角渐变，镜头聚焦动效、150ms 淡入淡出与副字幕降亮 20%",
        "order": "zh_top",
        "margin_v": 30,
        "line_gap": 9,
        "blur": 2.5,
        "fade_in_ms": 150,
        "fade_out_ms": 150,
        "anim": "shinkai_focus",
        "anim_mult": 1.0,
        "sub_anim": True,
        "box_mode": False,
        "box_color": "#000000",
        "box_opacity": 0.5,
        "zh": {
            "style_name": "Lyrics", "font": "【嵐】蜘蛛体", "size": 68,
            "color": "#AC6782",
            "gradient": ["#764EB2", "#EE8A3A", "#EE8A3A", "#764EB2"],
            "outline_color": "#000A1A", "back_color": "#1A0010",
            "back_opacity": 0.40, "outline": 2.8, "shadow": 1.5, "scale_x": 100,
            "margin_l": 10, "margin_r": 10, "bold": False, "italic": False,
        },
        "en": {
            "style_name": "LyricsENG", "font": "【嵐】蜘蛛体", "size": 45,
            "color": "#8A5268",
            "gradient": ["#5E3E8E", "#BE6E2E", "#BE6E2E", "#5E3E8E"],
            "outline_color": "#000A1A", "back_color": "#1A0010",
            "back_opacity": 0.40, "outline": 2.8, "shadow": 1.5, "scale_x": 100,
            "margin_l": 10, "margin_r": 10, "bold": False, "italic": False,
        },
    },
    {
        "id": "english_learner",
        "name": "英语学习主英辅中",
        "desc": "英文大字在上作为视觉重心，中文小字在下辅助理解，口语听力神器",
        "order": "en_top",
        "margin_v": 48,
        "line_gap": 4,
        "box_mode": False,
        "box_color": "#000000",
        "box_opacity": 0.5,
        "zh": {
            "font": "Microsoft YaHei",
            "size": 36,
            "color": "#CBD5E1",
            "outline_color": "#0F172A",
            "outline": 2.0,
            "shadow": 1.2,
            "bold": False,
            "italic": False,
        },
        "en": {
            "font": "Segoe UI",
            "size": 50,
            "color": "#FEF08A",
            "outline_color": "#0F172A",
            "outline": 2.8,
            "shadow": 1.8,
            "bold": True,
            "italic": False,
        },
    },
]


def read_text_auto_encoding(file_path: str | Path) -> str:
    """Read text file automatically detecting UTF-8/BOM/UTF-16/GB18030."""
    raw = Path(file_path).read_bytes()
    for enc in ("utf-8-sig", "utf-8", "utf-16", "gb18030", "big5", "latin-1"):
        try:
            return raw.decode(enc)
        except UnicodeDecodeError:
            continue
    return raw.decode("utf-8", errors="replace")


def has_cjk(text: str) -> bool:
    return bool(CJK_RE.search(text))


def is_ass_vector_drawing(text: str) -> bool:
    """Detect raw ASS vector polygon path coordinates (e.g. 'm 0 0 l 100 0 100 50')."""
    return bool(ASS_VECTOR_PATH_RE.match(text or ""))


def is_chinese_clean(text: str) -> bool:
    """Strictly contains CJK ideographs."""
    return bool(CJK_RE.search(text))


def is_english_clean(text: str) -> bool:
    """Contains Latin letters [A-Za-z], NO CJK ideographs, and is NOT an ASS vector drawing path."""
    return (
        bool(LATIN_RE.search(text))
        and not bool(CJK_RE.search(text))
        and not is_ass_vector_drawing(text)
    )


def cjk_ratio(text: str) -> float:
    clean = re.sub(r"\s+", "", text)
    if not clean:
        return 0.0
    cjk_count = len(CJK_RE.findall(clean))
    return cjk_count / len(clean)


def clean_subtitle_tags(text: str) -> str:
    """Strip ASS vector drawing spans (\\p1..\\p0), ASS override blocks {...}, and HTML tags <i>...</i>."""
    text = ASS_DRAWING_SPAN_RE.sub("", text)
    text = ASS_TAG_RE.sub("", text)
    text = HTML_TAG_RE.sub("", text)
    text = text.replace("\\N", "\n").replace("\\n", "\n").replace("\\h", " ")
    cleaned = text.strip()
    if is_ass_vector_drawing(cleaned):
        return ""
    return cleaned


_TITLE_PARTICLES = {
    "of", "the", "and", "in", "on", "at", "for", "to", "a", "an",
    "by", "with", "from", "de", "la", "von", "van", "vs",
}
_EN_CONTRACTION_RE = re.compile(
    r"\b(?:i'm|i'll|i've|i'd|you're|you'll|you've|you'd|we're|we'll|we've|we'd|"
    r"they're|they'll|they've|he's|he'll|she's|she'll|it's|that's|there's|here's|"
    r"what's|who's|where's|how's|let's|don't|doesn't|didn't|can't|couldn't|"
    r"won't|wouldn't|shouldn't|isn't|aren't|wasn't|weren't|haven't|hasn't|hadn't|"
    r"ain't|c'mon|y'all)\b",
    re.IGNORECASE,
)


def _is_substantial_en_clause(en_part: str, *, has_explicit_sep: bool = False) -> bool:
    en = en_part.strip()
    if not is_english_clean(en):
        return False
    words = re.findall(r"[A-Za-z]+(?:'[A-Za-z]+)?", en)
    if not words:
        return False
    ends_sent_punct = en.rstrip("\"'”’)]}").endswith((".", "?", "!", "…"))
    if has_explicit_sep:
        return len(words) >= 2 or (len(words) == 1 and ends_sent_punct and len(en) >= 3)

    has_contraction = bool(_EN_CONTRACTION_RE.search(en))
    if len(words) < 3 and not (len(words) == 2 and (has_contraction or ends_sent_punct)):
        return False
    non_particle_lower = [w for w in words if w.islower() and w not in _TITLE_PARTICLES]
    return has_contraction or bool(non_particle_lower) or (ends_sent_punct and any(w.islower() for w in words))


def _try_split_flattened_same_line(line: str) -> tuple[str, str] | None:
    """
    Split a single line where Chinese and English translations were flattened onto one line
    (e.g. '别怕 Don't be afraid.' or '晚上好 / Good evening'), while NEVER splitting natural
    code-switching like '你拿到 VIP 卡了吗？', '我刚去了 New York City', or '我最爱看 Lord of the Rings'.
    """
    if not (has_cjk(line) and LATIN_RE.search(line)):
        return None

    # 1) Explicit bilingual separator: ' / ', ' | ', ' || ', '\t'
    sep_parts = re.split(r"\s*(?:\|\||\|)\s*|\s+/\s+|\t+", line)
    if len(sep_parts) == 2:
        p0, p1 = sep_parts[0].strip(), sep_parts[1].strip()
        if has_cjk(p0) and not LATIN_RE.search(p0) and _is_substantial_en_clause(p1, has_explicit_sep=True):
            return p0, p1
        if has_cjk(p1) and not LATIN_RE.search(p1) and _is_substantial_en_clause(p0, has_explicit_sep=True):
            return p1, p0

    # 2) Unseparated bipartite line: all CJK must sit strictly on one side and all Latin on the other!
    cjk_matches = list(CJK_RE.finditer(line))
    lat_matches = list(LATIN_RE.finditer(line))
    if not cjk_matches or not lat_matches:
        return None
    first_cjk, last_cjk = cjk_matches[0].start(), cjk_matches[-1].end()
    first_lat, last_lat = lat_matches[0].start(), lat_matches[-1].end()

    cjk_char_count = len(cjk_matches)
    # Case A: [Chinese] + [English]
    if last_cjk < first_lat:
        # Include any trailing CJK/sentence punctuation attached to the Chinese segment
        m_tail = re.match(r"^[。？！，、；：…—”’）》】?!.\s]*", line[last_cjk:])
        cut = last_cjk + (m_tail.end() if m_tail else 0)
        # Do not swallow leading quote/bracket belonging to English
        zh_part = line[:cut].strip()
        en_part = line[cut:].strip()
        zh_valid = cjk_char_count >= 2 or (cjk_char_count == 1 and bool(re.search(r"[？?！!]", zh_part)))
        if zh_valid and not LATIN_RE.search(zh_part) and _is_substantial_en_clause(en_part):
            return zh_part, en_part

    # Case B: [English] + [Chinese]
    if last_lat < first_cjk:
        # Include any leading CJK opening punctuation/dash attached to the Chinese segment
        prefix_before_cjk = line[:first_cjk]
        m_lead_zh = re.search(r"[（《【“‘「『—\s]*$", prefix_before_cjk)
        cut = m_lead_zh.start() if m_lead_zh else first_cjk
        en_part = line[:cut].strip()
        zh_part = line[cut:].strip()
        zh_valid = cjk_char_count >= 2 or (cjk_char_count == 1 and bool(re.search(r"[？?！!]", zh_part)))
        if zh_valid and not LATIN_RE.search(zh_part) and _is_substantial_en_clause(en_part):
            return zh_part, en_part

    return None


def split_bilingual_lines(raw_text: str, lang_hint: str = "auto") -> tuple[str, str]:
    """
    Intelligently split a subtitle block into (zh, en).
    lang_hint can be 'auto', 'zh', 'en'.
    """
    # Check explicit ASS inline style reset (e.g. 中文\N{\rEng - ITC...}English) first
    if lang_hint == "auto":
        reset_match = re.split(r"\\[Nn]\s*\{\\r([^}\\]*)[^}]*\}", raw_text, maxsplit=1)
        if len(reset_match) == 3:
            first_part = clean_subtitle_tags(reset_match[0])
            reset_style_name = reset_match[1].strip().lower()
            second_part = clean_subtitle_tags(reset_match[2])
            if "eng" in reset_style_name or "en_" in reset_style_name or (has_cjk(first_part) and not has_cjk(second_part)):
                return first_part, second_part
            if "zh" in reset_style_name or "chs" in reset_style_name or (has_cjk(second_part) and not has_cjk(first_part)):
                return second_part, first_part

    cleaned = clean_subtitle_tags(raw_text)
    if not cleaned:
        return "", ""

    if lang_hint == "zh":
        return " ".join(line.strip() for line in cleaned.splitlines() if line.strip()), ""
    if lang_hint == "en":
        return "", " ".join(line.strip() for line in cleaned.splitlines() if line.strip())

    lines = [ln.strip() for ln in cleaned.splitlines() if ln.strip()]
    if len(lines) == 1:
        line = lines[0]
        same_line_pair = _try_split_flattened_same_line(line)
        if same_line_pair is not None:
            return same_line_pair
        if is_chinese_clean(line):
            return line, ""
        if is_english_clean(line):
            return "", line
        # Pure numbers/symbols (e.g. '1999', '...', '♪'): keep in primary zh slot rather than misclassifying as English
        return line, ""

    # Multi-line cue: separate lines with CJK vs strict English vs neutral symbols
    zh_lines: list[str] = []
    en_lines: list[str] = []
    neutral_lines: list[str] = []
    for ln in lines:
        if is_chinese_clean(ln):
            zh_lines.append(ln)
        elif is_english_clean(ln):
            en_lines.append(ln)
        else:
            neutral_lines.append(ln)

    def _join_lang_lines(lang_lines: list[str]) -> str:
        if (
            len(lang_lines) == 2
            and not re.match(r"^-(?![-\d])", lang_lines[0])
            and re.match(r"^-(?![-\d])\s*\S", lang_lines[1])
        ):
            return f"- {lang_lines[0]} {lang_lines[1]}"
        return " ".join(lang_lines)

    if zh_lines and en_lines:
        if neutral_lines:
            zh_lines.extend(neutral_lines)
        return _join_lang_lines(zh_lines), _join_lang_lines(en_lines)

    # All lines same language: keep together
    joined = _join_lang_lines(lines)
    if is_english_clean(joined):
        return "", joined
    return joined, ""


def parse_srt_timestamp(ts: str) -> int:
    """Parse SRT/VTT timestamp like 00:01:23,456 or 01:23.456 to milliseconds."""
    ts = ts.strip().replace(",", ".")
    parts = ts.split(":")
    if len(parts) == 3:
        h, m, s = int(parts[0]), int(parts[1]), float(parts[2])
    elif len(parts) == 2:
        h, m, s = 0, int(parts[0]), float(parts[1])
    else:
        return 0
    return max(0, int(round((h * 3600 + m * 60 + s) * 1000)))


def parse_ass_timestamp(ts: str) -> int:
    """Parse ASS timestamp like 0:01:23.45 to milliseconds."""
    ts = ts.strip()
    parts = ts.split(":")
    if len(parts) != 3:
        return 0
    h, m, s = int(parts[0]), int(parts[1]), float(parts[2])
    return max(0, int(round((h * 3600 + m * 60 + s) * 1000)))


def format_srt_timestamp(ms: int) -> str:
    ms = max(0, int(round(ms)))
    h, rem = divmod(ms, 3_600_000)
    m, rem = divmod(rem, 60_000)
    s, millis = divmod(rem, 1000)
    return f"{h:02d}:{m:02d}:{s:02d},{millis:03d}"


def format_ass_timestamp(ms: int) -> str:
    ms = max(0, int(round(ms)))
    # ASS uses centiseconds (1/100s)
    total_cs = int(round(ms / 10.0))
    h, rem = divmod(total_cs, 360_000)
    m, rem = divmod(rem, 6_000)
    s, cs = divmod(rem, 100)
    return f"{h}:{m:02d}:{s:02d}.{cs:02d}"


def parse_srt_or_vtt(content: str, lang_hint: str = "auto") -> list[dict[str, Any]]:
    content = content.replace("\r\n", "\n").replace("\r", "\n")
    # Remove WEBVTT header if present
    content = re.sub(r"^WEBVTT[^\n]*\n+", "", content, flags=re.IGNORECASE)

    blocks = re.split(r"\n\s*\n", content.strip())
    items: list[dict[str, Any]] = []
    time_re = re.compile(
        r"(\d{1,2}:\d{2}(?::\d{2})?[,.]\d{1,3})\s*-->\s*(\d{1,2}:\d{2}(?::\d{2})?[,.]\d{1,3})"
    )

    for block in blocks:
        lines = [ln.strip() for ln in block.split("\n") if ln.strip()]
        if not lines:
            continue
        time_line_idx = -1
        match = None
        for i, ln in enumerate(lines[:3]):
            m = time_re.search(ln)
            if m:
                time_line_idx = i
                match = m
                break
        if match is None:
            continue

        start_ms = parse_srt_timestamp(match.group(1))
        end_ms = parse_srt_timestamp(match.group(2))
        if end_ms <= start_ms:
            end_ms = start_ms + 1500

        text_body = "\n".join(lines[time_line_idx + 1 :])
        zh, en = split_bilingual_lines(text_body, lang_hint=lang_hint)
        ev_item: dict[str, Any] = {
            "id": len(items) + 1,
            "start_ms": start_ms,
            "end_ms": end_ms,
            "zh": zh,
            "en": en,
        }
        if (bool(zh) ^ bool(en)) and is_credits_or_watermark(zh or en):
            ev_item["credit"] = True
        items.append(ev_item)

    # Automatically merge dual-track SRTs where CN and EN are separate blocks at matching/overlapping timestamps
    if lang_hint == "auto" and len(items) >= 2:
        auto_res = merge_internal_bilingual_lines(
            items, tolerance_ms=250, time_base="union", match_mode="smart", preview_only=False
        )
        if auto_res["matched_count"] > 0:
            return auto_res["subtitles"]
    return items


_ASS_POS_Y_RE = re.compile(r"\\(?:pos|move)\(\s*-?\d+(?:\.\d+)?\s*,\s*(-?\d+(?:\.\d+)?)")
_ASS_LYRIC_STYLE_RE = re.compile(
    r"(?:lyric|song|music|karaoke|insert|(?:^|[\s_\-])(?:op|ed)(?:$|[\s_\-0-9])|歌词|插曲|片头曲|片尾曲|主题曲|唱词)",
    re.IGNORECASE,
)
_ASS_CREDIT_STYLE_RE = re.compile(
    r"(?:credit|staff|watermark|制作|署名|职员|字幕组|压制)",
    re.IGNORECASE,
)


def _collapse_ass_duplicate_events(
    events: list[dict[str, Any]], max_gap_ms: int = 50
) -> list[dict[str, Any]]:
    """
    Collapse multi-layer shadow/glow clones and frame-by-frame (e.g. 24/60fps) animation slices
    in ASS files that share identical (pos_is_top, zh, en) and overlap or touch within <= max_gap_ms.
    """
    if len(events) < 2:
        return events

    groups: dict[tuple[bool, str, str], list[dict[str, Any]]] = {}
    for ev in events:
        key = (ev.get("pos") == "top", ev.get("zh", ""), ev.get("en", ""))
        groups.setdefault(key, []).append(ev)

    collapsed: list[dict[str, Any]] = []
    for grp in groups.values():
        grp.sort(key=lambda x: (x["start_ms"], x["end_ms"]))
        cur = dict(grp[0])
        for nxt in grp[1:]:
            if int(nxt["start_ms"]) <= int(cur["end_ms"]) + max_gap_ms:
                cur["end_ms"] = max(int(cur["end_ms"]), int(nxt["end_ms"]))
                if nxt.get("lyric"):
                    cur["lyric"] = True
                if nxt.get("credit"):
                    cur["credit"] = True
            else:
                collapsed.append(cur)
                cur = dict(nxt)
        collapsed.append(cur)

    collapsed.sort(key=lambda x: (x["start_ms"], x["end_ms"]))
    return collapsed


def parse_ass(content: str, lang_hint: str = "auto") -> list[dict[str, Any]]:
    content = content.replace("\r\n", "\n").replace("\r", "\n")
    section = ""
    play_res_x = 0.0
    play_res_y = 0.0
    style_fields: list[str] = []
    style_rows_raw: list[dict[str, str]] = []
    top_style_names: set[str] = set()
    lyric_style_names: set[str] = set()
    credit_style_names: set[str] = set()
    format_fields: list[str] = []
    raw_events: list[dict[str, Any]] = []
    styles_finalized = False

    def finalize_styles() -> None:
        nonlocal play_res_y, styles_finalized
        if styles_finalized:
            return
        styles_finalized = True
        if play_res_y <= 0:
            play_res_y = round(play_res_x * 9.0 / 16.0) if play_res_x >= 600 else 288.0
        for srow in style_rows_raw:
            sname = srow.get("name", "")
            if not sname:
                continue
            align_val = srow.get("alignment", "2").strip()
            try:
                mv_val = float(srow.get("marginv", "0") or 0)
            except ValueError:
                mv_val = 0.0
            if (
                align_val in ("7", "8", "9")
                or (align_val in ("1", "2", "3") and mv_val >= play_res_y * 0.55)
                or any(kw in sname.lower() for kw in ("注释", "top", "sign"))
            ):
                top_style_names.add(sname)
            if _ASS_LYRIC_STYLE_RE.search(sname):
                lyric_style_names.add(sname)
            if _ASS_CREDIT_STYLE_RE.search(sname):
                credit_style_names.add(sname)

    for line in content.split("\n"):
        stripped = line.strip()
        if not stripped or stripped.startswith(";"):
            continue
        if stripped.startswith("[") and stripped.endswith("]"):
            section = stripped.lower()
            if section == "[events]":
                finalize_styles()
            continue

        if section == "[script info]":
            low = stripped.lower()
            if low.startswith("playresx:"):
                try:
                    play_res_x = float(stripped.split(":", 1)[1].strip())
                except ValueError:
                    pass
            elif low.startswith("playresy:"):
                try:
                    play_res_y = float(stripped.split(":", 1)[1].strip())
                except ValueError:
                    pass
            continue

        # Collect styles (Alignment, MarginV, and semantic style names for top/lyric/credits)
        if section in ("[v4+ styles]", "[v4 styles]"):
            if stripped.lower().startswith("format:"):
                style_fields = [f.strip().lower() for f in stripped.split(":", 1)[1].split(",")]
            elif stripped.lower().startswith("style:") and style_fields:
                sparts = [p.strip() for p in stripped.split(":", 1)[1].split(",")]
                style_rows_raw.append(dict(zip(style_fields, sparts)))
            continue

        if section != "[events]":
            continue

        if stripped.lower().startswith("format:"):
            fields_str = stripped.split(":", 1)[1]
            format_fields = [f.strip().lower() for f in fields_str.split(",")]
        elif stripped.lower().startswith("dialogue:"):
            finalize_styles()
            if not format_fields:
                format_fields = [
                    "layer",
                    "start",
                    "end",
                    "style",
                    "name",
                    "marginl",
                    "marginr",
                    "marginv",
                    "effect",
                    "text",
                ]
            payload = stripped.split(":", 1)[1].lstrip()
            parts = payload.split(",", len(format_fields) - 1)
            if len(parts) < len(format_fields):
                continue
            row = dict(zip(format_fields, parts))
            start_ms = parse_ass_timestamp(row.get("start", "0:00:00.00"))
            end_ms = parse_ass_timestamp(row.get("end", "0:00:02.00"))
            style_used = (row.get("style") or "").strip()
            effect_used = (row.get("effect") or "").strip()
            text = row.get("text", "")

            # Detect upper-screen positioning via Top Style, \an7/8/9, legacy \a5/6/7, or \pos/\move in upper 42% of PlayResY
            pos_m = _ASS_POS_Y_RE.search(text)
            pos_in_upper = False
            if pos_m and play_res_y > 0:
                try:
                    py = float(pos_m.group(1))
                    pos_in_upper = 0.0 <= py <= play_res_y * 0.42
                except ValueError:
                    pos_in_upper = False

            explicit_bot_align = bool(re.search(r"\\an[123]\b", text)) and not pos_in_upper
            is_top = not explicit_bot_align and (
                style_used in top_style_names
                or bool(re.search(r"\\an[789]\b|\\a[567]\b", text))
                or pos_in_upper
            )

            zh, en = split_bilingual_lines(text, lang_hint=lang_hint)
            if not zh and not en:
                continue

            is_lyric = (
                style_used in lyric_style_names
                or bool(_ASS_LYRIC_STYLE_RE.search(effect_used))
                or bool(re.search(r"[♪♫♬♩]", f"{zh} {en}"))
            )
            is_credit = style_used in credit_style_names or (
                (bool(zh) ^ bool(en)) and is_credits_or_watermark(zh or en)
            )

            ev_obj: dict[str, Any] = {
                "id": len(raw_events) + 1,
                "start_ms": start_ms,
                "end_ms": max(end_ms, start_ms + 10),
                "zh": zh,
                "en": en,
            }
            if is_top:
                ev_obj["pos"] = "top"
            if is_lyric and not is_credit:
                ev_obj["lyric"] = True
            if is_credit:
                ev_obj["credit"] = True
            raw_events.append(ev_obj)

    raw_events = _collapse_ass_duplicate_events(raw_events, max_gap_ms=50)
    for ev in raw_events:
        ev["end_ms"] = max(int(ev["end_ms"]), int(ev["start_ms"]) + 500)
    raw_events.sort(key=lambda x: (x["start_ms"], x["end_ms"]))
    reindex_subtitles(raw_events)
    if lang_hint == "auto" and len(raw_events) >= 2:
        auto_res = merge_internal_bilingual_lines(
            raw_events, tolerance_ms=250, time_base="union", match_mode="smart", preview_only=False
        )
        if auto_res["matched_count"] > 0:
            return auto_res["subtitles"]
    return raw_events


def parse_plain_text(
    content: str, mode: str = "auto_pair", default_duration_ms: int = 2800
) -> list[dict[str, Any]]:
    """
    Parse plain text lines into subtitle cues.
    mode:
      - 'auto_pair': automatically pairs alternating ZH/EN lines if detected, otherwise 1 line = 1 cue
      - 'zh_only': every line is Chinese
      - 'en_only': every line is English
      - 'alternating': strict odd/even pairing
    """
    lines = [ln.strip() for ln in content.replace("\r\n", "\n").split("\n") if ln.strip()]
    items: list[dict[str, Any]] = []
    cursor_ms = 0

    if mode == "zh_only":
        for ln in lines:
            items.append(
                {
                    "id": len(items) + 1,
                    "start_ms": cursor_ms,
                    "end_ms": cursor_ms + default_duration_ms,
                    "zh": ln,
                    "en": "",
                }
            )
            cursor_ms += default_duration_ms + 200
        return items

    if mode == "en_only":
        for ln in lines:
            items.append(
                {
                    "id": len(items) + 1,
                    "start_ms": cursor_ms,
                    "end_ms": cursor_ms + default_duration_ms,
                    "zh": "",
                    "en": ln,
                }
            )
            cursor_ms += default_duration_ms + 200
        return items

    # Auto pair adjacent ZH + EN lines
    i = 0
    while i < len(lines):
        cur = lines[i]
        cur_cjk = has_cjk(cur)
        if i + 1 < len(lines):
            nxt = lines[i + 1]
            nxt_cjk = has_cjk(nxt)
            if mode == "alternating" or (cur_cjk != nxt_cjk):
                zh = cur if cur_cjk else nxt
                en = nxt if cur_cjk else cur
                if mode == "alternating" and cur_cjk == nxt_cjk:
                    zh, en = cur, nxt
                items.append(
                    {
                        "id": len(items) + 1,
                        "start_ms": cursor_ms,
                        "end_ms": cursor_ms + default_duration_ms,
                        "zh": zh,
                        "en": en,
                    }
                )
                cursor_ms += default_duration_ms + 200
                i += 2
                continue

        zh, en = (cur, "") if cur_cjk else ("", cur)
        items.append(
            {
                "id": len(items) + 1,
                "start_ms": cursor_ms,
                "end_ms": cursor_ms + default_duration_ms,
                "zh": zh,
                "en": en,
            }
        )
        cursor_ms += default_duration_ms + 200
        i += 1

    return items


def load_subtitle_file(file_path: str | Path, lang_hint: str = "auto") -> list[dict[str, Any]]:
    path = Path(file_path)
    ext = path.suffix.lower()
    content = read_text_auto_encoding(path)

    if ext in (".ebsub", ".json"):
        data = json.loads(content)
        if isinstance(data, dict) and "subtitles" in data:
            return data["subtitles"]
        if isinstance(data, list):
            return data
    if ext in (".ass", ".ssa"):
        return parse_ass(content, lang_hint=lang_hint)
    if ext in (".srt", ".vtt"):
        return parse_srt_or_vtt(content, lang_hint=lang_hint)
    # Fallback: check if content looks like SRT anyway
    if "-->" in content:
        return parse_srt_or_vtt(content, lang_hint=lang_hint)
    mode = "zh_only" if lang_hint == "zh" else ("en_only" if lang_hint == "en" else "auto_pair")
    return parse_plain_text(content, mode=mode)


def _resolve_merged_times(
    cn_start: int,
    cn_end: int,
    en_start: int,
    en_end: int,
    time_base: str,
    pri_start: int,
    pri_end: int,
) -> tuple[int, int]:
    """
    Compute merged (start_ms, end_ms) based on user-selected time_base:
      - 'union': min(start), max(end) (covers longest span, prevents clipping)
      - 'zh': Chinese line timing
      - 'en': English line timing
      - 'primary': Primary subtitle timing
    """
    if time_base == "zh":
        return cn_start, max(cn_end, cn_start + 200)
    if time_base == "en":
        return en_start, max(en_end, en_start + 200)
    if time_base == "primary":
        return pri_start, max(pri_end, pri_start + 200)
    # Default: 'union'
    s = min(cn_start, en_start)
    e = max(cn_end, en_end, s + 200)
    return s, e


_SDH_FULL_LINE_RE = re.compile(
    r"^[\s♪♫♬\-\–\—]*(?:[\(\[（【][^)\]）】]*[\)\]）】][\s♪♫♬\-\–\—]*)+$"
)
_SDH_INLINE_TAG_RE = re.compile(r"[\(\[][^)\]]{1,70}[\)\]]")
_FOREIGN_LANG_PREFIX_RE = re.compile(r"^[（\(【\[].{1,8}语[）\)】\]]")

_SDH_ACOUSTIC_EN_RE = re.compile(
    r"\b(?:sigh\w*|grunt\w*|groan\w*|gasp\w*|pant\w*|laugh\w*|chuckl\w*|giggl\w*|snicker\w*|"
    r"sob\w*|cry|cries|crying|weep\w*|sniff\w*|snort\w*|cough\w*|throat|scream\w*|shriek\w*|"
    r"shout\w*|yell\w*|roar\w*|howl\w*|whisper\w*|murmur\w*|mutter\w*|stammer\w*|stutter\w*|"
    r"breath\w*|exhal\w*|inhal\w*|wheez\w*|yawn\w*|hiccup\w*|slurp\w*|gulp\w*|chew\w*|smack\w*|"
    r"clap\w*|applau\w*|cheer\w*|boo\w*|hiss\w*|whistl\w*|hum|hums|humming|sing|sings|singing|"
    r"music|song|melody|tune|lyric\w*|instrument\w*|piano|guitar|drum\w*|violin|playing|beat|"
    r"footstep\w*|door\w*|knock\w*|slam\w*|creak\w*|squeak\w*|click\w*|clack\w*|clatter\w*|"
    r"rattl\w*|jingl\w*|beep\w*|buzz\w*|ring\w*|bell\w*|chim\w*|siren\w*|alarm\w*|horn\w*|honk\w*|"
    r"engine\w*|tire\w*|screech\w*|brak\w*|gun\w*|shot\w*|explosi\w*|boom\w*|blast\w*|crash\w*|"
    r"smash\w*|shatter\w*|thud\w*|thump\w*|bang\w*|pop\w*|snap\w*|crack\w*|rumbl\w*|thunder\w*|"
    r"wind|rain\w*|storm\w*|water|splash\w*|drip\w*|rustl\w*|bark\w*|growl\w*|meow\w*|chirp\w*|"
    r"chatter\w*|commotion|inaudible|indistinct|unintelligible|muffled|faint|distant|"
    r"over\s+radio|over\s+pa|over\s+phone|narrat\w*|announc\w*|speaks?\s+in|speaking|"
    r"silence|pauses?|pausing|static|feedback|bleep\w*)\b",
    re.IGNORECASE,
)
_SDH_ACOUSTIC_ZH_RE = re.compile(
    r"(?:音效|音乐|伴奏|歌声|掌声|笑声|哭声|叹气|叹息|喘息|咳嗽|清嗓|尖叫|欢呼|"
    r"脚步声|敲门声|开门声|关门声|铃声|电话铃|警笛|枪声|爆炸声|雷声|雨声|风声|嘈杂声|低语|耳语)"
)
_CREDITS_ZH_RE = re.compile(
    r"(?:字幕组|压制组|译制组|翻译组|特效组|仅供[^。！？\n]{0,14}(?:交流|学习|试看)|"
    r"严禁(?:商用|转载|用于商业)|禁止(?:商用|用于商业)|商业用途|本字幕由|原创翻译|双语字幕制作|"
    r"关注(?:微信|公众号|微博)|(?:时间轴|压制|后期|校对|总监|监制|统筹|听译|片源|美工|特效)\s*[:：]\s*\S|"
    r"^\s*(?:翻译|译制|听译|轴|鸣谢)\s*[:：]\s*[^。！？?!\n]{1,36}$|"
    r"翻译\s*[:：].*(?:校对|时间轴|后期|压制|监制|总监|@))"
)
_CREDITS_EN_RE = re.compile(
    r"(?:\bsubtitles?\s+by\b|\bsynced\s+and\s+corrected\s+by\b|\bsync\s*(?:&|and)\s*corrections?\b|"
    r"\bresync(?:ed)?\s+by\b|\btranscript(?:ion)?\s+by\b|\bcaptions?\s+by\b|"
    r"\bopensubtitles\.org\b|\baddic7ed\.com\b|\bsubscene\.com\b|\bpodnapisi\.net\b|\bwww\.ydy\.com\b|\bzimuzu\b)",
    re.IGNORECASE,
)


def is_pure_sdh_noise(text: str) -> bool:
    t = (text or "").strip()
    if not t:
        return False
    if re.fullmatch(r"[\s♪♫♬\-\–\—]+", t):
        return True
    return bool(_SDH_FULL_LINE_RE.match(t))


def is_sdh_sound_cue(text: str) -> bool:
    """
    Identify acoustic/hearing-impaired SDH cues like '(sighs)', '[door slams]', '[music playing]', '♪'
    that have NO spoken translation, while returning False for genuine on-screen title/location cards
    like '[Three Years Later]' or '（三年后）' so those can still pair across languages!
    """
    t = (text or "").strip()
    if not t:
        return False
    if re.fullmatch(r"[\s♪♫♬\-\–\—]+", t):
        return True
    if not _SDH_FULL_LINE_RE.match(t):
        return False

    inner = re.sub(r"[\s♪♫♬\-\–\—\(\)\[\]（）【】]+", " ", t).strip()
    if not inner:
        return True
    if has_cjk(inner):
        return bool(_SDH_ACOUSTIC_ZH_RE.search(inner))
    if _SDH_ACOUSTIC_EN_RE.search(inner):
        return True
    # Lowercase-only English parentheticals like '(softly)', '[hesitates]' are stage directions,
    # whereas capitalized cards like '[Three Years Later]' or '[London, 1940]' are on-screen signs!
    if re.search(r"\d", inner):
        return False
    return inner == inner.lower()


def is_credits_or_watermark(text: str) -> bool:
    """Detect fansub credits, watermarks, or non-dialogue disclaimers without false positives on dialogue."""
    t = (text or "").strip()
    if not t:
        return False
    return bool(_CREDITS_ZH_RE.search(t) or _CREDITS_EN_RE.search(t))


def is_foreign_lang_annotated(zh_text: str) -> bool:
    return bool(_FOREIGN_LANG_PREFIX_RE.search((zh_text or "").strip()))


def _join_merged_slice_texts(texts: list[str]) -> str:
    parts = [t.strip() for t in texts if t and t.strip()]
    if not parts:
        return ""
    if len(parts) == 1:
        return parts[0]
    joined = " ".join(parts)
    # Collapse stitched continuation ellipses like 'Wait... ...for me' -> 'Wait for me'
    joined = re.sub(r"(?:\.{2,}|…+)\s+(?:\.{2,}|…+)\s*", " ", joined)
    return re.sub(r"\s+", " ", joined).strip()


def _score_pair_slice(
    cn_slice: list[dict[str, Any]],
    en_slice: list[dict[str, Any]],
    align_mode: str,
    tol: int,
) -> int:
    """
    Symmetric integer affinity score (> 0 iff valid match, 0 iff disallowed) for pairing
    `cn_slice` (1..3 cues) with `en_slice` (1..3 cues) using frozen original timestamps.
    100% invariant under swapping CN <-> EN!
    """
    c_s, c_e = int(cn_slice[0]["start_ms"]), int(cn_slice[-1]["end_ms"])
    e_s, e_e = int(en_slice[0]["start_ms"]), int(en_slice[-1]["end_ms"])
    start_diff = abs(c_s - e_s)
    end_diff = abs(c_e - e_e)
    overlap = min(c_e, e_e) - max(c_s, e_s)
    dur_c = max(1, c_e - c_s)
    dur_e = max(1, e_e - e_s)

    if len(cn_slice) == 1 and len(en_slice) == 1:
        if align_mode in ("tolerance", "strict_time"):
            if start_diff <= tol and end_diff <= tol:
                return max(1, 100_000 - (start_diff + end_diff) * 10)
            return 0
        if align_mode == "smart":
            tol_ok = start_diff <= tol and end_diff <= max(tol, 350)
            ov_ok = (
                overlap > 0
                and (overlap / min(dur_c, dur_e)) >= 0.65
                and start_diff <= 500
                and end_diff <= 800
            )
            if tol_ok or ov_ok:
                return max(1, 100_000 + max(0, overlap) * 5 - (start_diff + end_diff) * 20)
            return 0
        if align_mode == "overlap":
            if overlap > 0:
                return max(1, 50_000 + overlap * 20 - (start_diff + end_diff) * 3)
            if start_diff <= tol and end_diff <= tol:
                return max(1, 20_000 - (start_diff + end_diff) * 5)
            return 0

        # align_mode == 'time' (1:1)
        mid_dist = abs((c_s + c_e) * 0.5 - (e_s + e_e) * 0.5)
        if overlap > 0:
            span = max(1, max(c_e, e_e) - min(c_s, e_s))
            iou_bonus = int(round((overlap / span) * 4_000))
            base = 10_000 + overlap * 2 + iou_bonus - int(round((start_diff + end_diff) * 0.8))
        elif mid_dist <= tol:
            base = int(round(4_500 * (1.0 - mid_dist / max(1.0, tol + 1.0)) - (start_diff + end_diff) * 0.3))
        else:
            return 0
    else:
        # Multi-cue group (1:2, 2:1, 1:3, 3:1), allowed only in align_mode == 'time'
        if align_mode != "time" or (len(cn_slice) > 1 and len(en_slice) > 1):
            return 0
        big = cn_slice[0] if len(cn_slice) == 1 else en_slice[0]
        subs = en_slice if len(cn_slice) == 1 else cn_slice
        b_s, b_e = int(big["start_ms"]), int(big["end_ms"])

        # 1) Consecutive fragments must be temporally close
        for r in range(len(subs) - 1):
            if int(subs[r + 1]["start_ms"]) - int(subs[r]["end_ms"]) > max(800, tol):
                return 0
        # 2) Every fragment must genuinely overlap `big`
        for s in subs:
            s_s, s_e = int(s["start_ms"]), int(s["end_ms"])
            sub_ov = min(b_e, s_e) - max(b_s, s_s)
            req_ov = min(200, int(0.35 * max(1, s_e - s_s)))
            if sub_ov < max(100, req_ov):
                return 0
        # 3) Combined span must fit `big` meaningfully better than any single fragment alone
        comb_err = abs(b_s - int(subs[0]["start_ms"])) + abs(b_e - int(subs[-1]["end_ms"]))
        best_single_err = min(abs(b_s - int(s["start_ms"])) + abs(b_e - int(s["end_ms"])) for s in subs)
        if comb_err > best_single_err - 150:
            return 0

        span = max(1, max(c_e, e_e) - min(c_s, e_s))
        iou_bonus = int(round((max(0, overlap) / span) * 4_000))
        base = (
            10_000
            + max(0, overlap) * 2
            + iou_bonus
            - int(round((start_diff + end_diff) * 0.8))
            + 3_500 * (len(subs) - 1)
        )

    # Zero-AI cross-lingual structural tie-breakers (strictly symmetric!)
    zh_txt = _join_merged_slice_texts([x.get("zh", "") for x in cn_slice])
    en_txt = _join_merged_slice_texts([x.get("en", "") for x in en_slice])
    zh_q = zh_txt.rstrip("\"'”’)]}").endswith(("?", "？"))
    en_q = en_txt.rstrip("\"'”’)]}").endswith(("?", "？"))
    if zh_q and en_q:
        base += 800
    elif zh_q != en_q:
        base -= 300

    zh_ex = zh_txt.rstrip("\"'”’)]}").endswith(("!", "！"))
    en_ex = en_txt.rstrip("\"'”’)]}").endswith(("!", "！"))
    if zh_ex and en_ex:
        base += 500

    if ("♪" in zh_txt or "♫" in zh_txt) and ("♪" in en_txt or "♫" in en_txt):
        base += 1_200

    zh_nums = set(re.findall(r"\d+", zh_txt))
    en_nums = set(re.findall(r"\d+", en_txt))
    if zh_nums and (zh_nums & en_nums):
        base += 1_200

    return max(1, base) if base > 0 else 0


def _align_cn_en_monotonic(
    cn_cues: list[dict[str, Any]],
    en_cues: list[dict[str, Any]],
    align_mode: str,
    tol: int,
) -> list[tuple[int, int, int, int]]:
    """
    Find the globally optimal monotonic non-crossing sequence of matched blocks
    (ci_start, ci_end, ej_start, ej_end) maximizing total affinity via O(|B| log N)
    Sweep-Line + Prefix-Max Fenwick Tree DP.
    """
    m, n = len(cn_cues), len(en_cues)
    if m == 0 or n == 0:
        return []

    cn_starts = [int(c["start_ms"]) for c in cn_cues]
    cn_ends = [int(c["end_ms"]) for c in cn_cues]
    en_starts = [int(e["start_ms"]) for e in en_cues]
    en_ends = [int(e["end_ms"]) for e in en_cues]
    reach = max(tol + 3_500, 6_000)
    allow_multi = align_mode == "time"
    max_k = 3 if allow_multi else 1
    two_tol = tol * 2

    # Generate sparse candidate blocks: (i_start, i_end, j_start, j_end, score)
    blocks: list[tuple[int, int, int, int, int]] = []
    blocks_by_i: list[list[int]] = [[] for _ in range(m)]

    for i in range(m):
        c_s = cn_starts[i]
        c_e = cn_ends[i]
        c_e_max = cn_ends[min(m - 1, i + max_k - 1)]
        j_lo = max(0, bisect.bisect_left(en_starts, c_s - reach) - 3)
        j_hi = bisect.bisect_right(en_starts, c_e_max + reach)

        for j in range(j_lo, j_hi):
            e_s = en_starts[j]
            e_e = en_ends[j]
            ov = (c_e if c_e < e_e else e_e) - (c_s if c_s > e_s else e_s)

            # (1, 1): fast reject before allocating slices
            if ov > 0 or abs((c_s + c_e) - (e_s + e_e)) <= two_tol:
                sc11 = _score_pair_slice(cn_cues[i : i + 1], en_cues[j : j + 1], align_mode, tol)
                if sc11 > 0:
                    bid = len(blocks)
                    blocks.append((i, i + 1, j, j + 1, sc11))
                    blocks_by_i[i].append(bid)

            # Multi-cue groups require the first fragment (i, j) itself to overlap >= 100ms
            if allow_multi and ov >= 100:
                for k in (2, 3):
                    if j + k <= n:
                        sc1k = _score_pair_slice(cn_cues[i : i + 1], en_cues[j : j + k], align_mode, tol)
                        if sc1k > 0:
                            bid = len(blocks)
                            blocks.append((i, i + 1, j, j + k, sc1k))
                            blocks_by_i[i].append(bid)
                for k in (2, 3):
                    if i + k <= m:
                        sck1 = _score_pair_slice(cn_cues[i : i + k], en_cues[j : j + 1], align_mode, tol)
                        if sck1 > 0:
                            bid = len(blocks)
                            blocks.append((i, i + k, j, j + 1, sck1))
                            blocks_by_i[i].append(bid)

    if not blocks:
        return []

    # 1-based Fenwick Tree over j_end in 0..n storing (score, matched_items_count, block_id)
    size = n + 1
    bit_val: list[tuple[int, int, int]] = [(0, 0, -1)] * (size + 1)
    prev_block = [-1] * len(blocks)
    commits_at_i: list[list[tuple[int, tuple[int, int, int]]]] = [[] for _ in range(m + 1)]

    def bit_update(j_pos: int, cand: tuple[int, int, int]) -> None:
        idx = j_pos + 1
        while idx <= size:
            if cand[:2] > bit_val[idx][:2]:
                bit_val[idx] = cand
            idx += idx & -idx

    def bit_query(j_limit: int) -> tuple[int, int, int]:
        idx = j_limit + 1
        best = (0, 0, -1)
        while idx > 0:
            if bit_val[idx][:2] > best[:2]:
                best = bit_val[idx]
            idx -= idx & -idx
        return best

    for i in range(m + 1):
        for j_end, cand in commits_at_i[i]:
            bit_update(j_end, cand)
        if i == m:
            break
        for bid in blocks_by_i[i]:
            i1, i2, j1, j2, w = blocks[bid]
            prior_sc, prior_cnt, prior_id = bit_query(j1)
            prev_block[bid] = prior_id
            cand = (prior_sc + w, prior_cnt + (i2 - i1) + (j2 - j1), bid)
            commits_at_i[i2].append((j2, cand))

    _, _, best_last = bit_query(n)
    chosen: list[tuple[int, int, int, int]] = []
    cur_id = best_last
    while cur_id >= 0:
        i1, i2, j1, j2, _ = blocks[cur_id]
        chosen.append((i1, i2, j1, j2))
        cur_id = prev_block[cur_id]
    chosen.reverse()
    return chosen


def merge_internal_bilingual_lines(
    subtitles: list[dict[str, Any]],
    tolerance_ms: int = 200,
    time_base: str = "union",
    match_mode: str = "tolerance",
    preview_only: bool = False,
) -> dict[str, Any]:
    """
    Smartly merge separate single-language Chinese & English rows within a single subtitle list!
    Uses frozen original timestamps and globally optimal monotonic matching, while isolating
    top-screen annotations, acoustic SDH noise cues, and fansub credit/watermark rows.

    match_mode:
      - 'tolerance': abs(start1 - start2) <= tolerance_ms and abs(end1 - end2) <= tolerance_ms
      - 'overlap': time overlap > 0 or start/end within tolerance_ms
      - 'smart': dual-track auto-import mode (tight tolerance OR >=65% temporal containment)
    """
    tol = max(0, int(tolerance_ms))
    cn_candidates: list[int] = []
    en_candidates: list[int] = []

    for i, item in enumerate(subtitles):
        if item.get("pos") == "top" or item.get("motion"):
            continue
        zh = (item.get("zh") or "").strip()
        en = (item.get("en") or "").strip()
        if zh and not en and is_chinese_clean(zh):
            if not is_sdh_sound_cue(zh) and not is_credits_or_watermark(zh):
                cn_candidates.append(i)
        elif en and not zh and is_english_clean(en):
            if not is_sdh_sound_cue(en) and not is_credits_or_watermark(en):
                en_candidates.append(i)

    cn_sorted = sorted(cn_candidates, key=lambda idx: (int(subtitles[idx]["start_ms"]), int(subtitles[idx]["end_ms"]), idx))
    en_sorted = sorted(en_candidates, key=lambda idx: (int(subtitles[idx]["start_ms"]), int(subtitles[idx]["end_ms"]), idx))
    cn_cues = [subtitles[idx] for idx in cn_sorted]
    en_cues = [subtitles[idx] for idx in en_sorted]

    dp_mode = match_mode if match_mode in ("tolerance", "overlap", "smart") else "overlap"
    blocks = _align_cn_en_monotonic(cn_cues, en_cues, align_mode=dp_mode, tol=tol)
    pairs: list[tuple[int, int]] = [
        (cn_sorted[i1], en_sorted[j1]) for (i1, i2, j1, j2) in blocks if (i2 - i1 == 1 and j2 - j1 == 1)
    ]

    paired_cn = {p[0] for p in pairs}
    used_en = {p[1] for p in pairs}
    unmatched_cn = [i for i in cn_candidates if i not in paired_cn]
    unmatched_en = [i for i in en_candidates if i not in used_en]

    report_lines: list[str] = [
        f"扫描完成：检测到有效单语中文行 {len(cn_candidates)} 条，有效单语英文行 {len(en_candidates)} 条（允许误差: ±{tol}ms）"
    ]

    for k, (ci, ei) in enumerate(pairs[:80], start=1):
        cr = subtitles[ci]
        er = subtitles[ei]
        ns, ne = _resolve_merged_times(
            cr["start_ms"], cr["end_ms"], er["start_ms"], er["end_ms"],
            time_base, cr["start_ms"], cr["end_ms"]
        )
        zh_short = (cr.get("zh") or "")[:18]
        en_short = (er.get("en") or "")[:22]
        report_lines.append(
            f"✓ 配对 #{k}: 行{ci + 1}[中] + 行{ei + 1}[英] ➔ {format_ass_timestamp(ns)}~{format_ass_timestamp(ne)} | {zh_short} / {en_short}"
        )
    if len(pairs) > 80:
        report_lines.append(f"…（其余 {len(pairs) - 80} 组成功配对已省略展示）")

    for ui in (unmatched_cn + unmatched_en)[:25]:
        ur = subtitles[ui]
        tag = "中" if ui in unmatched_cn else "英"
        txt = ((ur.get("zh") or ur.get("en")) or "")[:22]
        report_lines.append(
            f"⚠ 未配对: 行{ui + 1}[{tag}] ({format_ass_timestamp(ur['start_ms'])}) 时间误差超出阈值 | {txt}"
        )

    time_base_label = {
        "union": "取两者并集 (覆盖最长)",
        "zh": "以中文行时间为准",
        "en": "以英文行时间为准",
    }.get(time_base, time_base)
    report_lines.append(
        f"\n汇总：成功配对 {len(pairs)} 组 | 未配对单语行 {len(unmatched_cn) + len(unmatched_en)} 条 | 时间基准：{time_base_label}"
    )

    if preview_only or not pairs:
        return {
            "ok": True,
            "matched_count": len(pairs),
            "unmatched_count": len(unmatched_cn) + len(unmatched_en),
            "report": "\n".join(report_lines),
            "subtitles": subtitles,
        }

    cn_to_en = dict(pairs)
    en_to_cn = {ei: ci for ci, ei in pairs}
    deleted_indices: set[int] = set()
    new_list: list[dict[str, Any]] = []

    for idx, item in enumerate(subtitles):
        if idx in deleted_indices:
            continue
        if idx in cn_to_en:
            en_idx = cn_to_en[idx]
            en_item = subtitles[en_idx]
            deleted_indices.add(en_idx)
            ns, ne = _resolve_merged_times(
                item["start_ms"], item["end_ms"],
                en_item["start_ms"], en_item["end_ms"],
                time_base, item["start_ms"], item["end_ms"],
            )
            merged_row = dict(item)
            merged_row["start_ms"] = ns
            merged_row["end_ms"] = ne
            merged_row["zh"] = (item.get("zh") or "").strip()
            merged_row["en"] = (en_item.get("en") or "").strip()
            new_list.append(merged_row)
        elif idx in en_to_cn and en_to_cn[idx] > idx:
            cn_idx = en_to_cn[idx]
            cn_item = subtitles[cn_idx]
            deleted_indices.add(cn_idx)
            ns, ne = _resolve_merged_times(
                cn_item["start_ms"], cn_item["end_ms"],
                item["start_ms"], item["end_ms"],
                time_base, item["start_ms"], item["end_ms"],
            )
            merged_row = dict(item)
            merged_row["start_ms"] = ns
            merged_row["end_ms"] = ne
            merged_row["zh"] = (cn_item.get("zh") or "").strip()
            merged_row["en"] = (item.get("en") or "").strip()
            new_list.append(merged_row)
        else:
            new_list.append(dict(item))

    new_list.sort(key=lambda x: (x["start_ms"], x["end_ms"]))
    reindex_subtitles(new_list)

    return {
        "ok": True,
        "matched_count": len(pairs),
        "unmatched_count": len(unmatched_cn) + len(unmatched_en),
        "report": "\n".join(report_lines),
        "subtitles": new_list,
    }


def merge_two_subtitles(
    primary_subs: list[dict[str, Any]],
    secondary_subs: list[dict[str, Any]],
    secondary_lang: str = "auto",
    align_mode: str = "time",
    time_base: str = "union",
    tolerance_ms: int = 1200,
    return_stats: bool = False,
) -> Any:
    """
    Merge two subtitle lists into one clean bilingual subtitle list!
    - Symmetric, order-independent monotonic DP alignment (supports 1:1, 1:2, 2:1, 1:3, 3:1)
    - Frozen original timestamps during matching (no snowballing window drift)
    - Strict plane isolation between `pos == 'top'` annotations and bottom dialogue
    - Isolates acoustic SDH cues and fansub watermarks/credits so they never steal dialogue pairs
    """
    motion_rows = [dict(item) for item in (*primary_subs, *secondary_subs) if item.get("motion")]
    pri_non_motion = [dict(item) for item in primary_subs if not item.get("motion")]
    sec_non_motion = [dict(item) for item in secondary_subs if not item.get("motion")]
    tol = max(0, int(tolerance_ms))

    def extract_sec_text(sec_item: dict[str, Any]) -> tuple[str, str]:
        """Return ('zh'|'en', text) from secondary item."""
        if secondary_lang == "zh":
            txt = sec_item.get("zh") or sec_item.get("en") or ""
            return "zh", txt
        if secondary_lang == "en":
            txt = sec_item.get("en") or sec_item.get("zh") or ""
            return "en", txt
        if sec_item.get("zh") and not sec_item.get("en"):
            return "zh", sec_item["zh"]
        if sec_item.get("en") and not sec_item.get("zh"):
            return "en", sec_item["en"]
        combined = f"{sec_item.get('zh', '')} {sec_item.get('en', '')}".strip()
        if is_english_clean(combined):
            return "en", combined
        return "zh", combined

    if align_mode == "index":
        result = [dict(x) for x in pri_non_motion]
        matched_count = 0
        for idx, sec in enumerate(sec_non_motion):
            lang_key, txt = extract_sec_text(sec)
            txt = txt.strip()
            if not txt:
                continue
            if idx < len(result):
                matched_count += 1
                existing = (result[idx].get(lang_key) or "").strip()
                if existing and existing != txt:
                    result[idx][lang_key] = f"{existing} {txt}".strip()
                else:
                    result[idx][lang_key] = txt
            else:
                new_item: dict[str, Any] = {
                    "id": len(result) + 1,
                    "start_ms": sec.get("start_ms", 0),
                    "end_ms": sec.get("end_ms", 2500),
                    "zh": txt if lang_key == "zh" else "",
                    "en": txt if lang_key == "en" else "",
                }
                if sec.get("pos") == "top":
                    new_item["pos"] = "top"
                result.append(new_item)
        if motion_rows:
            result.extend(motion_rows)
            result.sort(key=lambda item: (item["start_ms"], item["end_ms"]))
        final_list = reindex_subtitles(result)
        if return_stats:
            return final_list, {
                "matched_count": matched_count,
                "unmatched_secondary": max(0, len(sec_non_motion) - matched_count),
            }
        return final_list

    # Normalize secondary items into explicit {'zh', 'en', '_origin': 'sec'} records
    norm_pri: list[dict[str, Any]] = []
    for item in pri_non_motion:
        r = dict(item)
        r["zh"] = (r.get("zh") or "").strip()
        r["en"] = (r.get("en") or "").strip()
        r["_origin"] = "pri"
        norm_pri.append(r)

    norm_sec: list[dict[str, Any]] = []
    for item in sec_non_motion:
        r = dict(item)
        zh_s = (r.get("zh") or "").strip()
        en_s = (r.get("en") or "").strip()
        if secondary_lang in ("zh", "en") or not (zh_s and en_s):
            lk, txt = extract_sec_text(r)
            txt = txt.strip()
            if not txt:
                continue
            r["zh"] = txt if lk == "zh" else ""
            r["en"] = txt if lk == "en" else ""
        r["_origin"] = "sec"
        norm_sec.append(r)

    def merge_plane(plane_items: list[dict[str, Any]], is_top_plane: bool) -> tuple[list[dict[str, Any]], int, int]:
        bilingual_fixed: list[dict[str, Any]] = []
        isolated_rows: list[dict[str, Any]] = []
        cn_pool: list[dict[str, Any]] = []
        en_pool: list[dict[str, Any]] = []

        for r in plane_items:
            zh, en = r["zh"], r["en"]
            if zh and en:
                bilingual_fixed.append(r)
                continue
            txt = zh or en
            if not txt:
                continue
            if is_sdh_sound_cue(txt) or is_credits_or_watermark(txt):
                isolated_rows.append(r)
                continue
            if zh:
                cn_pool.append(r)
            else:
                en_pool.append(r)

        cn_pool.sort(key=lambda x: (int(x["start_ms"]), int(x["end_ms"])))
        en_pool.sort(key=lambda x: (int(x["start_ms"]), int(x["end_ms"])))

        dp_mode = "strict_time" if align_mode == "strict_time" else "time"
        blocks = _align_cn_en_monotonic(cn_pool, en_pool, align_mode=dp_mode, tol=tol)

        used_cn: set[int] = set()
        used_en: set[int] = set()
        plane_out: list[dict[str, Any]] = []
        matched_groups = 0

        for i1, i2, j1, j2 in blocks:
            cn_slice = cn_pool[i1:i2]
            en_slice = en_pool[j1:j2]
            used_cn.update(range(i1, i2))
            used_en.update(range(j1, j2))
            matched_groups += 1

            cn_s, cn_e = int(cn_slice[0]["start_ms"]), int(cn_slice[-1]["end_ms"])
            en_s, en_e = int(en_slice[0]["start_ms"]), int(en_slice[-1]["end_ms"])
            pri_slice = cn_slice if cn_slice[0]["_origin"] == "pri" else en_slice
            pri_s, pri_e = int(pri_slice[0]["start_ms"]), int(pri_slice[-1]["end_ms"])
            ns, ne = _resolve_merged_times(cn_s, cn_e, en_s, en_e, time_base, pri_s, pri_e)

            base_template = dict(pri_slice[0])
            base_template.pop("_origin", None)
            base_template["start_ms"] = ns
            base_template["end_ms"] = ne
            base_template["zh"] = _join_merged_slice_texts([x["zh"] for x in cn_slice])
            base_template["en"] = _join_merged_slice_texts([x["en"] for x in en_slice])
            if is_top_plane:
                base_template["pos"] = "top"
            plane_out.append(base_template)

        def covered_by_existing_bilingual(cand: dict[str, Any]) -> bool:
            if not bilingual_fixed:
                return False
            c_s, c_e = int(cand["start_ms"]), int(cand["end_ms"])
            c_dur = max(1, c_e - c_s)
            lang = "zh" if cand["zh"] else "en"
            for bi in bilingual_fixed:
                if not bi.get(lang):
                    continue
                b_s, b_e = int(bi["start_ms"]), int(bi["end_ms"])
                ov = min(c_e, b_e) - max(c_s, b_s)
                if (ov > 0 and ov / c_dur >= 0.6) or (abs(c_s - b_s) <= tol and abs(c_e - b_e) <= tol):
                    return True
            return False

        unmatched_sec_count = 0
        for r in bilingual_fixed:
            clean_r = dict(r)
            clean_r.pop("_origin", None)
            plane_out.append(clean_r)

        leftovers = (
            [cn_pool[i] for i in range(len(cn_pool)) if i not in used_cn]
            + [en_pool[j] for j in range(len(en_pool)) if j not in used_en]
            + isolated_rows
        )
        for r in leftovers:
            if r["_origin"] == "sec" and covered_by_existing_bilingual(r):
                matched_groups += 1
                continue
            if r["_origin"] == "sec":
                unmatched_sec_count += 1
            clean_r = dict(r)
            clean_r.pop("_origin", None)
            if is_top_plane:
                clean_r["pos"] = "top"
            plane_out.append(clean_r)

        return plane_out, matched_groups, unmatched_sec_count

    all_items = norm_pri + norm_sec
    top_items = [x for x in all_items if x.get("pos") == "top"]
    bot_items = [x for x in all_items if x.get("pos") != "top"]

    bot_out, bot_matched, bot_unmatched_sec = merge_plane(bot_items, is_top_plane=False)
    top_out, top_matched, top_unmatched_sec = merge_plane(top_items, is_top_plane=True)

    # Absorb any remaining 1-to-N split-sentence orphans on the bottom plane when align_mode == 'time'
    if align_mode == "time" and bot_out:
        bot_out.sort(key=lambda x: (int(x["start_ms"]), int(x["end_ms"])))
        bot_out, _ = fix_split_orphan_lines(bot_out, mode="merge")

    combined_out = bot_out + top_out + motion_rows
    combined_out.sort(key=lambda x: (int(x["start_ms"]), int(x["end_ms"])))
    final_list = reindex_subtitles(combined_out)

    if return_stats:
        return final_list, {
            "matched_count": bot_matched + top_matched,
            "unmatched_secondary": bot_unmatched_sec + top_unmatched_sec,
        }
    return final_list


def _find_best_orphan_neighbor(
    subs: list[dict[str, Any]], idx: int
) -> tuple[int, int]:
    """
    If subs[idx] is a non-top single-language row whose timestamp overlaps (or touches <= 60ms)
    an adjacent row (idx-1 or idx+1) that possesses the OTHER language, return (neighbor_idx, overlap_ms).
    Otherwise return (-1, -999999).
    """
    cur = subs[idx]
    if cur.get("pos") == "top" or cur.get("motion"):
        return -1, -999999
    zh = (cur.get("zh") or "").strip()
    en = (cur.get("en") or "").strip()
    if not (bool(zh) ^ bool(en)):
        return -1, -999999
    single_txt = zh or en
    if is_pure_sdh_noise(single_txt) or is_sdh_sound_cue(single_txt) or is_credits_or_watermark(single_txt):
        return -1, -999999

    c_s, c_e = int(cur["start_ms"]), int(cur["end_ms"])
    best_nb = -1
    best_ov = -999999
    for nb in (idx - 1, idx + 1):
        if nb < 0 or nb >= len(subs):
            continue
        other = subs[nb]
        if other.get("pos") == "top" or other.get("motion"):
            continue
        o_zh = (other.get("zh") or "").strip()
        o_en = (other.get("en") or "").strip()
        if is_credits_or_watermark(o_zh) or is_credits_or_watermark(o_en):
            continue
        # Neighbor must have the language that cur is missing, AND also have cur's language
        # (classic 1-to-2 split where neighbor got paired and cur was left orphaned!)
        if zh and not (o_en and o_zh and not is_pure_sdh_noise(o_en)):
            continue
        if en and not (o_zh and o_en):
            continue

        ov = min(c_e, int(other["end_ms"])) - max(c_s, int(other["start_ms"]))
        # Overlap >= 0 means overlapping in time
        if ov >= 0 and ov > best_ov:
            best_ov = ov
            best_nb = nb
    return best_nb, best_ov


def diagnose_bilingual_issues(subtitles: list[dict[str, Any]]) -> dict[str, Any]:
    """
    Scan subtitle list and return exact counts of auto-fixable bilingual issues:
      - split_orphan_count: 1-to-2 split-sentence orphans (like #19 '因为我知道' + #20 '...for, I know...')
      - pure_sdh_row_count: pure SDH sound-effect rows like '(grunts)', '(breathes deeply)', '♪'
      - inline_sdh_count: dialogue rows containing inline SDH tags like '(Paul) Sister...' or '... (chuckles)'
      - foreign_note_count: foreign-language annotated ZH-only rows like '(哈克南语)...'
      - missing_trans_count: genuine untranslated single-language dialogue rows
      - time_overlap_count: adjacent bottom dialogue rows with overlapping timestamps
    """
    split_orphan_count = 0
    pure_sdh_row_count = 0
    inline_sdh_count = 0
    foreign_note_count = 0
    credit_row_count = 0
    dual_speaker_count = 0
    orphan_dash_count = 0
    missing_trans_count = 0
    time_overlap_count = 0

    prev_bot_end = -1
    for i, s in enumerate(subtitles):
        zh = (s.get("zh") or "").strip()
        en = (s.get("en") or "").strip()
        is_top = s.get("pos") == "top"
        st = int(s.get("start_ms", 0))
        ed = int(s.get("end_ms", 0))

        if not is_top:
            if prev_bot_end > st + 10:
                time_overlap_count += 1
            prev_bot_end = max(prev_bot_end, ed)

        if s.get("credit") or ((bool(zh) ^ bool(en)) and is_credits_or_watermark(zh or en)):
            credit_row_count += 1
            continue

        if en and not zh and is_pure_sdh_noise(en):
            pure_sdh_row_count += 1
            continue

        if not is_top and not s.get("motion"):
            zt = _extract_dual_speaker_turns(zh) if zh else None
            et = _extract_dual_speaker_turns(en) if en else None
            if (zt and len(zt) == 2) or (et and len(et) == 2):
                if ed - st >= 1400:
                    dual_speaker_count += 1
            elif re.match(r"^-(?![-\d])\s*\S", zh) or re.match(r"^-(?![-\d])\s*\S", en):
                orphan_dash_count += 1

        if en and (_SDH_INLINE_TAG_RE.search(en) or "♪" in en):
            inline_sdh_count += 1

        nb, _ = _find_best_orphan_neighbor(subtitles, i)
        if nb >= 0:
            split_orphan_count += 1
            continue

        if bool(zh) ^ bool(en):
            if zh and is_foreign_lang_annotated(zh):
                foreign_note_count += 1
            elif not is_top:
                missing_trans_count += 1

    return {
        "ok": True,
        "total": len(subtitles),
        "split_orphan_count": split_orphan_count,
        "pure_sdh_row_count": pure_sdh_row_count,
        "inline_sdh_count": inline_sdh_count,
        "foreign_note_count": foreign_note_count,
        "credit_row_count": credit_row_count,
        "dual_speaker_count": dual_speaker_count,
        "orphan_dash_count": orphan_dash_count,
        "missing_trans_count": missing_trans_count,
        "time_overlap_count": time_overlap_count,
    }


def clean_credits_and_watermarks(
    subtitles: list[dict[str, Any]],
) -> tuple[list[dict[str, Any]], int]:
    """Remove standalone fansub staff credit / watermark / disclaimer rows."""
    kept: list[dict[str, Any]] = []
    removed = 0
    for item in subtitles:
        zh = (item.get("zh") or "").strip()
        en = (item.get("en") or "").strip()
        is_credit = bool(item.get("credit")) or (
            (bool(zh) ^ bool(en)) and is_credits_or_watermark(zh or en)
        )
        if is_credit:
            removed += 1
            continue
        kept.append(dict(item))
    return reindex_subtitles(kept), removed


def clean_sdh_and_hearing_tags(
    subtitles: list[dict[str, Any]],
    remove_empty_rows: bool = True,
    clean_inline: bool = True,
) -> tuple[list[dict[str, Any]], dict[str, int]]:
    """
    Strip English SDH hearing-impaired sound effects / speaker tags like '(grunts)', '[sighs]', '♪',
    and optionally remove rows that become completely empty afterwards.
    """
    cleaned_list: list[dict[str, Any]] = []
    removed_rows = 0
    cleaned_inline = 0

    for item in subtitles:
        row = dict(item)
        zh = (row.get("zh") or "").strip()
        en = (row.get("en") or "").strip()

        if en:
            if is_pure_sdh_noise(en):
                en = ""
            elif clean_inline:
                new_en = _SDH_INLINE_TAG_RE.sub(" ", en)
                new_en = re.sub(r"[♪♫♬]+", " ", new_en)
                new_en = re.sub(r"\s+", " ", new_en).strip()
                # Clean orphan speaker hyphen if one half was an SDH tag like '- (gasps) - Run!' -> 'Run!'
                if new_en.startswith("-") and " - " not in new_en[1:]:
                    new_en = re.sub(r"^-\s*", "", new_en).strip()
                if is_pure_sdh_noise(new_en):
                    new_en = ""
                if new_en != en:
                    cleaned_inline += 1
                    en = new_en

        row["zh"] = zh
        row["en"] = en
        if not zh and not en and remove_empty_rows:
            removed_rows += 1
            continue
        cleaned_list.append(row)

    return reindex_subtitles(cleaned_list), {
        "removed_rows": removed_rows,
        "cleaned_inline": cleaned_inline,
    }


def _smart_split_long_sentence_by_hint(
    long_text: str,
    hint_first: str,
    ratio_first: float,
    is_english_long: bool = True,
) -> tuple[str, str]:
    """
    Split `long_text` into (part1, part2) guided by semantic token overlap with `hint_first`
    (e.g. neural translation of the first short fragment) + clause punctuation + length ratio!
    """
    txt = long_text.strip()
    if not txt:
        return "", ""

    # Priority 0: explicit dual-speaker dialogue '- Speaker A - Speaker B'
    dash_m = list(re.finditer(r"\s+-\s+", txt))
    if len(dash_m) == 1:
        idx = dash_m[0].start()
        p1, p2 = txt[:idx].strip(), txt[idx:].strip()
        if p1 and p2:
            return p1, p2

    ratio_first = max(0.12, min(0.88, ratio_first))
    if not is_english_long:
        # CJK splitting guided by punctuation + ratio
        n = len(txt)
        target = n * ratio_first
        best_cut = max(1, min(n - 1, int(round(target))))
        best_score = -1e9
        for m in re.finditer(r"([，,。？！?!；;、\s]+)", txt):
            cut = m.end()
            if 1 <= cut <= n - 1:
                sc = 4.0 - abs(cut - target) / max(1.0, n) * 12.0
                if sc > best_score:
                    best_score = sc
                    best_cut = cut
        return txt[:best_cut].strip(), txt[best_cut:].strip()

    # English word-boundary splitting with semantic token matching against hint_first!
    words = txt.split()
    if len(words) < 2:
        return txt, ""

    stop_words = {"the", "a", "an", "to", "of", "in", "on", "at", "is", "are", "was", "were"}
    hint_tokens = {
        w
        for w in re.findall(r"[a-z0-9']+", (hint_first or "").lower())
        if len(w) >= 2 or w in {"i"}
    }

    total_chars = len(txt)
    best_k = max(1, min(len(words) - 1, int(round(len(words) * ratio_first))))
    best_score = -1e9

    for k in range(1, len(words)):
        left_str = " ".join(words[:k])
        right_str = " ".join(words[k:])
        char_ratio = len(left_str) / max(1, total_chars)

        # 1) Distance from expected length ratio
        score = -abs(char_ratio - ratio_first) * 9.0

        # 2) Semantic overlap with hint_first (words in hint_first should land in left_str, NOT right_str!)
        if hint_tokens:
            left_toks = set(re.findall(r"[a-z0-9']+", left_str.lower()))
            right_toks = set(re.findall(r"[a-z0-9']+", right_str.lower()))
            for ht in hint_tokens:
                weight = 1.2 if ht in stop_words else 3.2
                if ht in left_toks:
                    score += weight
                if ht in right_toks:
                    score -= weight * 0.7
            extra_left = left_toks - hint_tokens - stop_words - {"for", "so", "but", "and", "or", "yet", "nor"}
            score -= len(extra_left) * 1.1

        # 3) Natural clause boundary bonus right at words[k-1]
        prev_w = words[k - 1]
        if prev_w.endswith((",", ";", ":", "—", "--", "?", "!", ".")):
            # Avoid splitting right after an introductory 'for,' if hint has more words after it
            if k == 1 and prev_w.lower() in {"for,", "so,", "but,", "and,", "well,", "oh,", "no,", "yes,"} and len(hint_tokens) >= 2:
                score -= 1.0
            else:
                score += 2.6

        if score > best_score:
            best_score = score
            best_k = k

    return " ".join(words[:best_k]).strip(), " ".join(words[best_k:]).strip()


def fix_split_orphan_lines(
    subtitles: list[dict[str, Any]],
    mode: str = "merge",
    translator_fn: Any = None,
) -> tuple[list[dict[str, Any]], int]:
    """
    Automatically fix 1-to-2 split-sentence orphans (like #19 '因为我知道' + #20 '...for, I know...').
      - mode='merge': Merge the short orphan fragment into its overlapping bilingual neighbor as 1 clean cue.
      - mode='ai_split': Keep 2 short cues and semantically split the neighbor's long text across both cues!
    """
    work = [dict(x) for x in subtitles]
    fixed_count = 0

    if mode == "merge":
        # Iterative pass so even 3-part splits merge cleanly
        for _ in range(2):
            i = 0
            next_work: list[dict[str, Any]] = []
            merged_in_pass = 0
            used_skip: set[int] = set()
            while i < len(work):
                if i in used_skip:
                    i += 1
                    continue
                nb, _ = _find_best_orphan_neighbor(work, i)
                if nb == i + 1 and (i + 1) not in used_skip:
                    # Orphan i precedes bilingual row i+1
                    cur = work[i]
                    nxt = dict(work[i + 1])
                    nxt["start_ms"] = min(int(cur["start_ms"]), int(nxt["start_ms"]))
                    nxt["end_ms"] = max(int(cur["end_ms"]), int(nxt["end_ms"]))
                    if (cur.get("zh") or "").strip():
                        nxt["zh"] = f"{cur['zh'].strip()} {nxt.get('zh', '').strip()}".strip()
                    if (cur.get("en") or "").strip():
                        nxt["en"] = f"{cur['en'].strip()} {nxt.get('en', '').strip()}".strip()
                    next_work.append(nxt)
                    used_skip.add(i + 1)
                    fixed_count += 1
                    merged_in_pass += 1
                elif nb == i - 1 and next_work:
                    # Orphan i follows bilingual row in next_work[-1]
                    cur = work[i]
                    prev = next_work[-1]
                    prev["start_ms"] = min(int(prev["start_ms"]), int(cur["start_ms"]))
                    prev["end_ms"] = max(int(prev["end_ms"]), int(cur["end_ms"]))
                    if (cur.get("zh") or "").strip():
                        prev["zh"] = f"{prev.get('zh', '').strip()} {cur['zh'].strip()}".strip()
                    if (cur.get("en") or "").strip():
                        prev["en"] = f"{prev.get('en', '').strip()} {cur['en'].strip()}".strip()
                    fixed_count += 1
                    merged_in_pass += 1
                else:
                    next_work.append(work[i])
                i += 1
            work = next_work
            if merged_in_pass == 0:
                break
        return reindex_subtitles(work), fixed_count

    # mode == 'ai_split': Keep both short cues and split the neighbor's long sentence!
    pairs: list[tuple[int, int]] = []  # (first_idx, second_idx)
    claimed: set[int] = set()
    for i in range(len(work)):
        if i in claimed:
            continue
        nb, _ = _find_best_orphan_neighbor(work, i)
        if nb >= 0 and nb not in claimed:
            first_i, second_i = (i, nb) if i < nb else (nb, i)
            pairs.append((first_i, second_i))
            claimed.add(first_i)
            claimed.add(second_i)

    if not pairs:
        return reindex_subtitles(work), 0

    # Collect first-part hints for translation if translator_fn is provided
    zh_hints_needed: list[tuple[int, str]] = []
    en_hints_needed: list[tuple[int, str]] = []
    for p_idx, (fi, si) in enumerate(pairs):
        r1, r2 = work[fi], work[si]
        # Determine which language is missing on one of (r1, r2)
        missing_en = not (r1.get("en") or "").strip() or not (r2.get("en") or "").strip()
        if missing_en:
            zh_hints_needed.append((p_idx, (r1.get("zh") or "").strip()))
        else:
            en_hints_needed.append((p_idx, (r1.get("en") or "").strip()))

    hint_map: dict[int, str] = {}
    if translator_fn is not None:
        try:
            if zh_hints_needed:
                txts = [t for _, t in zh_hints_needed]
                trans_list = translator_fn(txts, "zh_to_en")
                for (p_idx, _), tr in zip(zh_hints_needed, trans_list):
                    hint_map[p_idx] = tr
            if en_hints_needed:
                txts = [t for _, t in en_hints_needed]
                trans_list = translator_fn(txts, "en_to_zh")
                for (p_idx, _), tr in zip(en_hints_needed, trans_list):
                    hint_map[p_idx] = tr
        except Exception:
            pass

    for p_idx, (fi, si) in enumerate(pairs):
        r1, r2 = work[fi], work[si]
        missing_en = not (r1.get("en") or "").strip() or not (r2.get("en") or "").strip()
        hint_first = hint_map.get(p_idx, "")

        if missing_en:
            long_en = (r1.get("en") or r2.get("en") or "").strip()
            len1 = max(1, len((r1.get("zh") or "").strip()))
            len2 = max(1, len((r2.get("zh") or "").strip()))
            part1, part2 = _smart_split_long_sentence_by_hint(
                long_en, hint_first, len1 / (len1 + len2), is_english_long=True
            )
            if part1 and part2:
                r1["en"] = part1
                r2["en"] = part2
                fixed_count += 1
        else:
            long_zh = (r1.get("zh") or r2.get("zh") or "").strip()
            len1 = max(1, len((r1.get("en") or "").strip()))
            len2 = max(1, len((r2.get("en") or "").strip()))
            part1, part2 = _smart_split_long_sentence_by_hint(
                long_zh, hint_first, len1 / (len1 + len2), is_english_long=False
            )
            if part1 and part2:
                r1["zh"] = part1
                r2["zh"] = part2
                fixed_count += 1

        # Also clean up overlapping boundary timestamp between r1 and r2!
        s1, e1 = int(r1["start_ms"]), int(r1["end_ms"])
        s2, e2 = int(r2["start_ms"]), int(r2["end_ms"])
        if e1 > s2:
            # Split cleanly right at orphan's end (if r1 was the short orphan) or orphan's start!
            if e1 < e2 - 250 and e1 > s1 + 250:
                r2["start_ms"] = e1 + 20
            elif s2 > s1 + 250 and s2 < e2 - 250:
                r1["end_ms"] = s2 - 20
            else:
                mid = (max(s1, s2) + min(e1, e2)) // 2
                r1["end_ms"] = max(s1 + 250, mid - 10)
                r2["start_ms"] = min(e2 - 250, mid + 10)

    return reindex_subtitles(work), fixed_count


def fix_overlapping_timestamps(subtitles: list[dict[str, Any]]) -> tuple[list[dict[str, Any]], int]:
    """Ensure chronological non-top subtitle rows do not overlap in time."""
    out = [dict(x) for x in subtitles]
    fixed = 0
    prev_idx = -1
    for i, row in enumerate(out):
        if row.get("pos") == "top":
            continue
        if prev_idx >= 0:
            prev = out[prev_idx]
            if int(prev["end_ms"]) > int(row["start_ms"]):
                new_prev_end = max(int(prev["start_ms"]) + 250, int(row["start_ms"]) - 20)
                if new_prev_end < int(row["end_ms"]):
                    prev["end_ms"] = new_prev_end
                    fixed += 1
        prev_idx = i
    return out, fixed


_COMMON_SUBTITLE_TYPOS: tuple[tuple[str, str], ...] = (
    ("说的算", "说了算"),
    ("莫明其妙", "莫名其妙"),
    ("走头无路", "走投无路"),
    ("迫不急待", "迫不及待"),
    ("按步就班", "按部就班"),
    ("挺而走险", "铤而走险"),
    ("记忆尤新", "记忆犹新"),
    ("不记其数", "不计其数"),
    ("再接再励", "再接再厉"),
    ("一如继往", "一如既往"),
    ("直接了当", "直截了当"),
    ("不可思义", "不可思议"),
    ("无可耐何", "无可奈何"),
    ("穿流不息", "川流不息"),
    ("相辅相承", "相辅相成"),
    ("出奇不意", "出其不意"),
)

_ABBREV_DOT_RE = re.compile(
    r"\b(?:mr|mrs|ms|dr|prof|st|capt|lt|gen|col|sgt|jr|sr|vs|etc)\.$",
    re.IGNORECASE,
)
_LEADING_SPEAKER_DASH_RE = re.compile(r"^\s*-(?![-\d])\s*")
_SPEAKER_TURN_SPLIT_RE = re.compile(
    r"(?:\s+|(?<=[!！?？。.;；”\"'』」])\s*)-(?![-\d])\s*(?=\S)"
)
_UNPREFIXED_SECOND_SPEAKER_RE = re.compile(
    r"(?<=[!！?？。.”\"'』」])\s+-(?![-\d])\s*(?=[A-Z\u4e00-\u9fff\"“‘'])"
)


def _strip_leading_speaker_dash(text: str) -> str:
    return _LEADING_SPEAKER_DASH_RE.sub("", (text or "").strip()).strip()


def _extract_dual_speaker_turns(text: str) -> list[str] | None:
    """
    If `text` represents multi-speaker dialogue on one cue (e.g. '- 你差点把我点着! -但我没有'
    or 'You almost set me on fire! - But I didn't.'), return clean stripped speaker turns ['...', '...'].
    Never misclassifies hyphenated words ('well-known'), em-dashes ('--'), or negative numbers ('-5').
    """
    t = (text or "").strip()
    if not t:
        return None
    if _LEADING_SPEAKER_DASH_RE.match(t):
        rest = _LEADING_SPEAKER_DASH_RE.sub("", t, count=1)
        parts = [p.strip() for p in _SPEAKER_TURN_SPLIT_RE.split(rest) if p.strip()]
        return parts if len(parts) >= 2 else None

    parts2 = [p.strip() for p in _UNPREFIXED_SECOND_SPEAKER_RE.split(t) if p.strip()]
    return parts2 if len(parts2) >= 2 else None


def _fix_common_zh_subtitle_typos(zh: str) -> str:
    for wrong, right in _COMMON_SUBTITLE_TYPOS:
        if wrong in zh:
            zh = zh.replace(wrong, right)
    return zh


def _normalize_zh_single_turn_punct(zh_raw: str) -> str:
    zh = zh_raw.strip()
    if not zh:
        return ""
    zh = _fix_common_zh_subtitle_typos(zh)
    if has_cjk(zh):
        # Convert ASCII '...' to Chinese ellipsis '……'
        zh = re.sub(r"\.{3,}", "……", zh)
        # Convert half-width ? / ! to authentic full-width Chinese ？ / ！
        zh = zh.replace("?", "？").replace("!", "！")
    # Strip trailing periods/commas/semicolons right before optional closing quotes or end of turn
    zh = re.sub(r"[。，、；;]+([\"”』」]?)$", r"\1", zh)
    zh = re.sub(r"(?<!\.)\.(?!\.)([\"”』」]?)$", r"\1", zh)
    # Replace internal Chinese commas/enumeration commas/semicolons/periods with space
    zh = re.sub(r"[，、；]", " ", zh)
    zh = re.sub(r"(?<=[\u4e00-\u9fff])\s*,\s*|\s*,\s*(?=[\u4e00-\u9fff])", " ", zh)
    zh = re.sub(r"。+", " ", zh)
    zh = re.sub(r"\s+", " ", zh).strip()
    if has_cjk(zh):
        # Full-width ！ and ？ already include right-side glyph padding; drop redundant trailing space
        zh = re.sub(r"([！？])\s+(?!-(?![-\d]))", r"\1", zh)
    return zh


def _normalize_en_single_turn_punct(en_raw: str) -> str:
    en = re.sub(r"\s+", " ", en_raw or "").strip()
    if en and not has_cjk(en):
        en = en.replace("？", "?").replace("！", "!").replace("；", "; ")
        en = re.sub(r"\s*，\s*", ", ", en)
        en = re.sub(r"\s+", " ", en).strip()
    return en


def _project_en_emotion_single_turn(zh_seg: str, en_seg: str) -> str:
    zh_s = zh_seg.strip()
    en_s = en_seg.strip()
    if not zh_s or not en_s or not has_cjk(zh_s) or is_credits_or_watermark(zh_s):
        return zh_s

    en_core = re.sub(r"[\"'”’)\]}♪♫♬\s]+$", "", en_s)
    if not en_core:
        return zh_s

    if en_core.endswith(("?!", "!?")):
        end_p = "？！"
    elif en_core.endswith("!"):
        end_p = "！"
    elif en_core.endswith("?"):
        end_p = "？"
    else:
        end_p = ""

    # Project internal strong sentence breaks ('!' / '?') onto space-only Chinese clauses
    # e.g. zh='我说了算 跳 斯温' + en='I do! Jump, Sven!' -> '我说了算！跳 斯温！'
    en_body = en_core[:-2] if end_p == "？！" else (en_core[:-1] if end_p or en_core.endswith(".") else en_core)
    if len(en_body) >= 3 and len(zh_s) >= 3 and not re.search(r"[?!？！]", zh_s[:-1]):
        zh_spaces = list(re.finditer(r" +", zh_s))
        if zh_spaces:
            en_breaks: list[tuple[str, float]] = []
            for bm in re.finditer(r"([!?]+|(?:[,;:]|--|—))\s+(?=\S)", en_body):
                tok = bm.group(1)
                rel = bm.start() / max(1.0, float(len(en_body)))
                if "!" in tok or "?" in tok:
                    p_ch = "？！" if ("!" in tok and "?" in tok) else ("！" if "!" in tok else "？")
                    en_breaks.append((p_ch, rel))
                else:
                    en_breaks.append(("", rel))

            strong_breaks = [(idx, p_ch, rel) for idx, (p_ch, rel) in enumerate(en_breaks) if p_ch]
            if strong_breaks:
                replace_map: dict[int, str] = {}
                if len(en_breaks) == len(zh_spaces):
                    for sp_i, (p_ch, _) in enumerate(en_breaks):
                        if p_ch:
                            replace_map[sp_i] = p_ch
                elif len(strong_breaks) == 1:
                    _, p_ch, target_rel = strong_breaks[0]
                    best_sp = min(
                        range(len(zh_spaces)),
                        key=lambda k: abs((zh_spaces[k].start() / max(1.0, float(len(zh_s)))) - target_rel),
                    )
                    if zh_spaces[best_sp].start() >= 2 or target_rel <= 0.28:
                        replace_map[best_sp] = p_ch

                if replace_map:
                    rebuilt: list[str] = []
                    last_pos = 0
                    for sp_i, sp_m in enumerate(zh_spaces):
                        rebuilt.append(zh_s[last_pos : sp_m.start()])
                        rebuilt.append(replace_map.get(sp_i, " "))
                        last_pos = sp_m.end()
                    rebuilt.append(zh_s[last_pos:])
                    zh_s = "".join(rebuilt).strip()

    # Project trailing '！' / '？' if Chinese currently lacks any terminal emotion/ellipsis mark
    if end_p and not re.search(r"[?!？！.…~～][\"'”’』」）】\s]*$", zh_s):
        q_tail = re.search(r"([\"”』」]+)$", zh_s)
        if q_tail:
            zh_s = zh_s[: q_tail.start()] + end_p + q_tail.group(1)
        else:
            zh_s = zh_s + end_p

    return zh_s


def _slice_waveform_for_cue(
    full_waveform: dict[str, Any] | None, start_ms: int, end_ms: int
) -> dict[str, Any] | None:
    if not isinstance(full_waveform, dict):
        return None
    if "slice_start_ms" in full_waveform:
        return full_waveform
    peaks = full_waveform.get("peaks")
    pps = float(full_waveform.get("peaks_per_sec") or 0)
    if not peaks or pps <= 0:
        return None
    pad_ms = 500
    i0 = max(0, int(math.floor(((start_ms - pad_ms) / 1000.0) * pps)))
    i1 = min(len(peaks), int(math.ceil(((end_ms + pad_ms) / 1000.0) * pps)))
    if i1 - i0 < 5:
        return None
    return {
        "peaks_per_sec": pps,
        "slice_start_ms": (i0 / pps) * 1000.0,
        "peaks": peaks[i0:i1],
    }


def split_dual_speaker_and_clean_dashes(
    subtitles: list[dict[str, Any]],
    *,
    split_dual: bool = True,
    min_split_dur_ms: int = 1400,
    waveform: dict[str, Any] | None = None,
) -> tuple[list[dict[str, Any]], dict[str, int]]:
    """
    Scheme A for dialogue hyphens ('-'):
      1) Single-speaker orphan leading '-' (e.g. '- 快跑！', '- Run!') -> stripped unconditionally.
      2) Dual-speaker cues ('- 甲 - 乙', e.g. '- 你差点把我点着! -但我没有'):
         - If `split_dual` is True and cue duration >= `min_split_dur_ms` (default 1.4s):
           split into 2 sequential single-speaker cues with '-' cleanly removed!
         - Otherwise (< 1.4s rapid simultaneous overlap): keep on 1 cue with clean '- 甲 - 乙' spacing.
    """
    out: list[dict[str, Any]] = []
    split_count = 0
    orphan_dash_cleaned = 0

    for item in subtitles:
        row = dict(item)
        if row.get("motion") or row.get("credit"):
            out.append(row)
            continue

        zh = (row.get("zh") or "").strip()
        en = (row.get("en") or "").strip()
        zh_turns = _extract_dual_speaker_turns(zh) if zh else None
        en_turns = _extract_dual_speaker_turns(en) if en else None

        is_dual = False
        if zh and en:
            is_dual = bool(zh_turns and en_turns and len(zh_turns) == 2 and len(en_turns) == 2)
        elif zh:
            is_dual = bool(zh_turns and len(zh_turns) == 2)
        elif en:
            is_dual = bool(en_turns and len(en_turns) == 2)

        if is_dual:
            start_ms = int(row.get("start_ms", 0))
            end_ms = int(row.get("end_ms", start_ms + 1500))
            dur = end_ms - start_ms
            if split_dual and row.get("pos") != "top" and dur >= min_split_dur_ms:
                zt1, zt2 = zh_turns if zh_turns else ("", "")
                et1, et2 = en_turns if en_turns else ("", "")
                w1 = max(1, len(zt1) * 2 + len(et1))
                w2 = max(1, len(zt2) * 2 + len(et2))
                ratio = max(0.22, min(0.78, w1 / (w1 + w2)))
                est_mid = start_ms + int(round(dur * ratio))
                wf_slice = _slice_waveform_for_cue(waveform, start_ms, end_ms)
                e1, s2 = _snap_split_ms_to_waveform_valley(start_ms, end_ms, est_mid, wf_slice)

                c1 = dict(row)
                c1["start_ms"], c1["end_ms"] = start_ms, e1
                c1["zh"], c1["en"] = zt1, et1

                c2 = dict(row)
                c2["start_ms"], c2["end_ms"] = s2, max(s2 + 250, end_ms)
                c2["zh"], c2["en"] = zt2, et2

                out.extend([c1, c2])
                split_count += 1
                continue
            else:
                # Rapid overlap (< min_split_dur_ms) or top cue: normalize clean '- Turn 1 - Turn 2' spacing
                if zh_turns:
                    row["zh"] = "- " + " - ".join(zh_turns)
                if en_turns:
                    row["en"] = "- " + " - ".join(en_turns)
                out.append(row)
                continue

        # Not a consistent bilingual dual-speaker cue: check if ONLY one side had dual turns
        if (zh_turns and len(zh_turns) >= 2) or (en_turns and len(en_turns) >= 2):
            if zh_turns and len(zh_turns) >= 2:
                row["zh"] = "- " + " - ".join(zh_turns)
            if en_turns and len(en_turns) >= 2:
                row["en"] = "- " + " - ".join(en_turns)
            out.append(row)
            continue

        # Single-speaker cue: strip any orphan leading '-'!
        new_zh = _strip_leading_speaker_dash(zh) if zh else ""
        new_en = _strip_leading_speaker_dash(en) if en else ""
        if new_zh != zh or new_en != en:
            orphan_dash_cleaned += 1
            row["zh"] = new_zh
            row["en"] = new_en
        out.append(row)

    return reindex_subtitles(out), {
        "split_count": split_count,
        "orphan_dash_cleaned": orphan_dash_cleaned,
    }


def format_us_drama_punctuation(
    subtitles: list[dict[str, Any]],
    *,
    split_dual_speaker: bool = True,
    min_split_dur_ms: int = 1400,
    waveform: dict[str, Any] | None = None,
) -> dict[str, Any]:
    """
    Clean and normalize subtitle punctuation & dialogue dashes:
      - Full-width Chinese ！ / ？ / …… on Chinese lines; half-width ! / ? on English lines
      - Chinese internal commas/enumeration commas/semicolons -> single space (no space after full-width ！/？)
      - Strip trailing periods/commas/semicolons on Chinese lines
      - Project missing ！ / ？ pause hierarchy from paired English lines (e.g. '我说了算！跳 斯温！')
      - Fix unambiguous homophone typos (e.g. '我说的算' -> '我说了算')
      - Scheme A for '-': delete single-speaker orphan '-', auto-split >=1.4s dual-speaker '- A - B' cues
        into 2 dash-free single-speaker cues (and normalize spacing on <1.4s rapid overlaps)
    """
    work, dash_stats = split_dual_speaker_and_clean_dashes(
        subtitles,
        split_dual=split_dual_speaker,
        min_split_dur_ms=min_split_dur_ms,
        waveform=waveform,
    )
    updated: list[dict[str, Any]] = []
    changed_count = dash_stats["split_count"] + dash_stats["orphan_dash_cleaned"]

    for item in work:
        row = dict(item)
        orig_zh = row.get("zh") or ""
        orig_en = row.get("en") or ""

        zh_turns = _extract_dual_speaker_turns(orig_zh) if orig_zh else None
        en_turns = _extract_dual_speaker_turns(orig_en) if orig_en else None

        if zh_turns and len(zh_turns) >= 2:
            norm_zt = [_normalize_zh_single_turn_punct(t) for t in zh_turns]
            if en_turns and len(en_turns) == len(norm_zt):
                norm_et = [_normalize_en_single_turn_punct(t) for t in en_turns]
                norm_zt = [_project_en_emotion_single_turn(zt, et) for zt, et in zip(norm_zt, norm_et)]
                en = "- " + " - ".join(norm_et)
            else:
                en = _normalize_en_single_turn_punct(orig_en)
            zh = "- " + " - ".join(norm_zt)
        else:
            en = _normalize_en_single_turn_punct(orig_en)
            if orig_zh.strip() and not row.get("credit") and not is_credits_or_watermark(orig_zh):
                zh = _normalize_zh_single_turn_punct(orig_zh)
                if en:
                    zh = _project_en_emotion_single_turn(zh, en)
            else:
                zh = re.sub(r"\s+", " ", orig_zh).strip()

        if zh != orig_zh or en != orig_en:
            changed_count += 1
        row["zh"] = zh
        row["en"] = en
        updated.append(row)

    return {
        "ok": True,
        "subtitles": reindex_subtitles(updated),
        "changed_count": changed_count,
        "split_count": dash_stats["split_count"],
    }


def _find_tiered_split_point(
    text: str, target_ratio: float = 0.5
) -> tuple[str, str, int, float]:
    """
    Split `text` into (left, right, boundary_tier, actual_ratio) respecting syntactic hierarchy:
      Tier 3: Dual-speaker dash ('- A - B' or '-A -B'), stripping leading '-' on both output turns!
      Tier 2: Strong sentence end ('!', '?', '！', '？', '。', '.')
      Tier 1: Clause comma / semicolon / em-dash (',', '，', ';', '；', '—')
      Tier 0: Plain whitespace or CJK character cut
    """
    text = text.strip()
    if not text:
        return "", "", 0, 0.5
    n = len(text)
    if n <= 2:
        return text, "", 0, 1.0

    target_ratio = max(0.15, min(0.85, target_ratio))
    target_pos = n * target_ratio

    # Tier 3: Dual-speaker turns (handles both '- A - B' and tight '- A -B', stripping '-' cleanly!)
    turns = _extract_dual_speaker_turns(text)
    if turns and len(turns) >= 2:
        if len(turns) == 2:
            left, right = turns[0], turns[1]
        else:
            best_k = 1
            best_diff = 1e9
            total_t = sum(len(t) for t in turns)
            acc = 0
            for k in range(1, len(turns)):
                acc += len(turns[k - 1])
                diff = abs((acc / max(1.0, float(total_t))) - target_ratio)
                if diff < best_diff:
                    best_diff = diff
                    best_k = k
            left = "- " + " - ".join(turns[:best_k]) if best_k > 1 else turns[0]
            right = "- " + " - ".join(turns[best_k:]) if len(turns) - best_k > 1 else turns[best_k]
        if left and right:
            return left, right, 3, len(left) / max(1.0, float(len(left) + len(right)))

    lo = max(1, int(n * 0.12))
    hi = min(n - 1, max(lo + 1, int(math.ceil(n * 0.88))))
    candidates: list[tuple[float, int, int]] = []

    for m in re.finditer(r"([?!？！。.]+\s*|[，、；,;:]+\s*|\s*(?:--|—)\s*|\s+)", text):
        tok = m.group(0)
        split_at = m.end()
        if not (lo <= split_at <= hi):
            continue

        char_ratio = split_at / float(n)
        dist = abs(char_ratio - target_ratio)

        if re.search(r"[?!？！。.]", tok):
            # Ignore abbreviations like 'Mr. ' or 'Dr. ' and internal '...' unless followed by sentence start
            prefix = text[: m.end()].rstrip()
            if tok.lstrip().startswith(".") and (
                _ABBREV_DOT_RE.search(prefix) or ("..." in tok and len(tok.strip()) >= 3 and dist > 0.28)
            ):
                tier = 0
                score = 18.0 - dist * 35.0
            else:
                tier = 2
                score = 100.0 - dist * 25.0
        elif re.search(r"[，、；,;:]|--|—", tok):
            tier = 1
            score = 55.0 - dist * 30.0
        else:
            tier = 0
            score = 20.0 - dist * 35.0

        candidates.append((score, tier, split_at))

    if candidates:
        candidates.sort(key=lambda x: x[0], reverse=True)
        _, best_tier, split_at = candidates[0]
        left, right = text[:split_at].strip(), text[split_at:].strip()
        if left and right:
            return left, right, best_tier, len(left) / float(n)

    all_spaces = [m.start() for m in re.finditer(r"\s+", text)]
    if all_spaces:
        sp = min(all_spaces, key=lambda idx: abs(idx - target_pos))
        left, right = text[:sp].strip(), text[sp:].strip()
        if left and right:
            return left, right, 0, len(left) / float(n)

    cut = max(1, min(n - 1, int(round(target_pos))))
    return text[:cut].strip(), text[cut:].strip(), 0, cut / float(n)


def _snap_split_ms_to_waveform_valley(
    start_ms: int,
    end_ms: int,
    est_mid_ms: int,
    waveform_hint: dict[str, Any] | None,
) -> tuple[int, int]:
    """
    Search within ±min(380ms, 28% duration) around `est_mid_ms` for the lowest acoustic energy dip
    (speaker's breath pause) in the extracted audio waveform, returning `(first_end_ms, second_start_ms)`.
    """
    total_dur = end_ms - start_ms
    default_gap = 30 if total_dur >= 900 else 0
    fallback = (max(start_ms + 250, est_mid_ms - default_gap), est_mid_ms)
    if not isinstance(waveform_hint, dict) or total_dur < 700:
        return fallback

    try:
        pps = float(waveform_hint.get("peaks_per_sec") or 0)
        slice_start_ms = float(waveform_hint.get("slice_start_ms") or 0)
        peaks = [float(x) for x in (waveform_hint.get("peaks") or [])]
    except (TypeError, ValueError):
        return fallback

    if pps <= 0 or len(peaks) < 5:
        return fallback

    step_ms = 1000.0 / pps
    window_ms = min(380, int(total_dur * 0.28))
    lo_ms = max(start_ms + 260, est_mid_ms - window_ms)
    hi_ms = min(end_ms - 260, est_mid_ms + window_ms)
    if hi_ms <= lo_ms:
        return fallback

    cue_i0 = max(0, int((start_ms - slice_start_ms) / step_ms))
    cue_i1 = min(len(peaks), int(math.ceil((end_ms - slice_start_ms) / step_ms)) + 1)
    cue_slice = peaks[cue_i0:cue_i1]
    if not cue_slice or max(cue_slice) < 15.0:
        return fallback

    mean_energy = sum(cue_slice) / len(cue_slice)
    k_lo = max(0, int(math.floor((lo_ms - slice_start_ms) / step_ms)))
    k_hi = min(len(peaks) - 1, int(math.ceil((hi_ms - slice_start_ms) / step_ms)))
    if k_hi < k_lo:
        return fallback

    best_k = -1
    best_cost = 1e12
    best_smoothed = 1e12
    for k in range(k_lo, k_hi + 1):
        t_ms = slice_start_ms + (k + 0.5) * step_ms
        if not (lo_ms <= t_ms <= hi_ms):
            continue
        p_prev = peaks[k - 1] if k > 0 else peaks[k]
        p_cur = peaks[k]
        p_next = peaks[k + 1] if k + 1 < len(peaks) else peaks[k]
        smoothed = 0.25 * p_prev + 0.50 * p_cur + 0.25 * p_next
        dist_pen = (abs(t_ms - est_mid_ms) / max(1.0, float(window_ms))) * 12.0
        cost = smoothed + dist_pen
        if cost < best_cost:
            best_cost = cost
            best_k = k
            best_smoothed = smoothed

    if best_k < 0 or (best_smoothed > mean_energy * 0.78 and best_smoothed > 22.0):
        return fallback

    valley_ms = int(round(slice_start_ms + (best_k + 0.5) * step_ms))
    valley_ms = max(start_ms + 260, min(end_ms - 260, valley_ms))
    # Expand slightly across contiguous silence bins (<= 18% of mean energy) for a crisp pause gap
    left_k = right_k = best_k
    silence_thresh = max(8.0, min(18.0, mean_energy * 0.32))
    while left_k > k_lo and peaks[left_k - 1] <= silence_thresh:
        left_k -= 1
    while right_k < k_hi and peaks[right_k + 1] <= silence_thresh:
        right_k += 1

    e1 = max(start_ms + 250, int(round(slice_start_ms + left_k * step_ms)))
    s2 = min(end_ms - 250, int(round(slice_start_ms + (right_k + 1) * step_ms)))
    if s2 < e1 + 20:
        e1 = max(start_ms + 250, valley_ms - default_gap)
        s2 = max(e1 + 10, valley_ms)
    elif s2 - e1 > 260:
        # Avoid eating an overly wide silence gap; hug the pause boundaries cleanly
        e1 = max(start_ms + 250, valley_ms - 60)
        s2 = min(end_ms - 250, valley_ms + 60)
    return e1, s2


def _split_single_sentence_near_mid(text: str) -> tuple[str, str]:
    left, right, _, _ = _find_tiered_split_point(text, 0.5)
    return left, right


def split_subtitle_cue_in_two(
    cue: dict[str, Any],
    waveform_hint: dict[str, Any] | None = None,
) -> list[dict[str, Any]]:
    """
    Intelligently split one composite subtitle cue into two sequential cues:
      1) Prioritizes strong sentence punctuation (! ? .) > clause commas > spaces
      2) Synchronizes split ratio across CN & EN when one side has stronger punctuation (e.g. 'I do! Jump, Sven!')
      3) Snaps split timestamp to the actual audio waveform breath pause when waveform data is available!
    """
    raw_zh = cue.get("zh") or ""
    raw_en = cue.get("en") or ""
    zh1, zh2, zh_tier, zh_ratio = _find_tiered_split_point(raw_zh, 0.5)
    en1, en2, en_tier, en_ratio = _find_tiered_split_point(raw_en, 0.5)

    # Guide the less-punctuated language using the stronger-punctuated language's split ratio!
    if en_tier > zh_tier and raw_zh.strip():
        zh1, zh2, _, zh_ratio = _find_tiered_split_point(raw_zh, en_ratio)
    elif zh_tier > en_tier and raw_en.strip():
        en1, en2, _, en_ratio = _find_tiered_split_point(raw_en, zh_ratio)

    start_ms = int(cue.get("start_ms", 0))
    end_ms = max(start_ms + 600, int(cue.get("end_ms", start_ms + 2000)))
    total_dur = end_ms - start_ms

    len1 = max(1, len(zh1) * 2 + len(en1))
    len2 = max(1, len(zh2) * 2 + len(en2))
    ratio = max(0.20, min(0.80, len1 / (len1 + len2)))

    est_mid_ms = start_ms + int(round(total_dur * ratio))
    first_end_ms, second_start_ms = _snap_split_ms_to_waveform_valley(
        start_ms, end_ms, est_mid_ms, waveform_hint
    )

    first = dict(cue)
    first["start_ms"] = start_ms
    first["end_ms"] = first_end_ms
    first["zh"] = zh1
    first["en"] = en1

    second = dict(cue)
    second["start_ms"] = second_start_ms
    second["end_ms"] = max(second_start_ms + 250, end_ms)
    second["zh"] = zh2
    second["en"] = en2

    return [first, second]


def reindex_subtitles(subs: list[dict[str, Any]]) -> list[dict[str, Any]]:
    for idx, item in enumerate(subs, start=1):
        item["id"] = idx
    return subs


def hex_to_ass_color(hex_color: str, opacity: float = 1.0) -> str:
    """
    Convert CSS #RRGGBB + opacity (1.0=opaque, 0.0=transparent)
    to ASS color format &HAABBGGRR (where AA=00 is opaque, FF is transparent!).
    """
    c = hex_color.strip().lstrip("#")
    if len(c) == 3:
        c = "".join(ch * 2 for ch in c)
    if len(c) != 6:
        c = "FFFFFF"
    r = int(c[0:2], 16)
    g = int(c[2:4], 16)
    b = int(c[4:6], 16)
    alpha = int(round((1.0 - max(0.0, min(1.0, opacity))) * 255))
    return f"&H{alpha:02X}{b:02X}{g:02X}{r:02X}"


def _cue_style_override(item: dict[str, Any]) -> dict[str, Any]:
    source = item.get("style_override")
    if not isinstance(source, dict):
        return {}
    patch: dict[str, Any] = {}
    if source.get("order") in ("zh_top", "en_top"):
        patch["order"] = source["order"]
    if isinstance(source.get("box_mode"), bool):
        patch["box_mode"] = source["box_mode"]
    if isinstance(source.get("sub_anim"), bool):
        patch["sub_anim"] = source["sub_anim"]
    if isinstance(source.get("anim"), str) and source["anim"] in VALID_ANIM_IDS:
        patch["anim"] = source["anim"]
    if type(source.get("anim_mult")) in (int, float) and math.isfinite(source["anim_mult"]) and source["anim_mult"] > 0:
        patch["anim_mult"] = float(source["anim_mult"])
    if isinstance(source.get("box_color"), str) and re.fullmatch(r"#[0-9a-fA-F]{6}", source["box_color"]):
        patch["box_color"] = source["box_color"]
    for key in ("fade_in_ms", "fade_out_ms"):
        if type(source.get(key)) is int and source[key] >= 0:
            patch[key] = source[key]
    for key in ("margin_v", "line_gap", "blur", "box_opacity"):
        value = source.get(key)
        if type(value) in (int, float) and math.isfinite(value):
            patch[key] = value
    if source.get("line_gap_mode") in ("ink", "ass_margin"):
        patch["line_gap_mode"] = source["line_gap_mode"]
    elif "line_gap" in patch:
        patch["line_gap_mode"] = "ink"
    for lang in ("zh", "en"):
        cfg = source.get(lang)
        if not isinstance(cfg, dict):
            continue
        fields: dict[str, Any] = {
            key: cfg[key] for key in ("size", "scale_x", "outline", "shadow", "margin_l", "margin_r", "back_opacity")
            if type(cfg.get(key)) in (int, float) and math.isfinite(cfg[key])
        }
        fields.update({key: cfg[key] for key in ("bold", "italic") if isinstance(cfg.get(key), bool)})
        fields.update({
            key: cfg[key] for key in ("color", "outline_color", "secondary_color", "back_color")
            if isinstance(cfg.get(key), str) and re.fullmatch(r"#[0-9a-fA-F]{6}", cfg[key])
        })
        if "gradient" in cfg and cfg["gradient"] is None:
            fields["gradient"] = None
        elif is_valid_gradient(cfg.get("gradient")):
            fields["gradient"] = list(cfg["gradient"])
        font = cfg.get("font")
        if isinstance(font, str) and font.strip() and "\r" not in font and "\n" not in font:
            fields["font"] = font
        if fields:
            patch[lang] = fields
    return patch


def export_srt(
    subtitles: list[dict[str, Any]],
    order: str = "zh_top",
    lang_mode: str = "bilingual",
) -> str:
    """
    Export standard SRT string.
    lang_mode: 'bilingual' | 'zh_only' | 'en_only'
    order: 'zh_top' | 'en_top'
    """
    blocks: list[str] = []
    idx_counter = 1
    for item in subtitles:
        zh = (item.get("zh") or "").strip()
        en = (item.get("en") or "").strip()

        if lang_mode == "zh_only":
            lines = [zh] if zh else []
        elif lang_mode == "en_only":
            lines = [en] if en else []
        else:
            override = item.get("style_override")
            local_order = override.get("order") if isinstance(override, dict) else None
            item_order = local_order if local_order in ("zh_top", "en_top") else order
            ordered = [zh, en] if item_order == "zh_top" else [en, zh]
            lines = [ln for ln in ordered if ln]

        if not lines:
            continue

        start_str = format_srt_timestamp(item["start_ms"])
        end_str = format_srt_timestamp(item["end_ms"])
        blocks.append(f"{idx_counter}\n{start_str} --> {end_str}\n" + "\n".join(lines))
        idx_counter += 1

    return "\n\n".join(blocks) + "\n"


def _motion_segments(item: dict[str, Any]):
    """Yield timed ASS positions, clipping segments to the cue's current in/out points."""
    points = item.get("motion")
    if not isinstance(points, list):
        return
    prev = None
    for point in points:
        if not isinstance(point, list) or len(point) != 3 or not all(
            isinstance(v, (float, int)) and math.isfinite(v) for v in point
        ):
            continue
        if prev is None:
            prev = point
            continue
        t1, x1, y1 = prev
        t2, x2, y2 = point
        if t2 <= t1:
            continue
        prev = point
        start = max(t1, item["start_ms"])
        end = min(t2, item["end_ms"])
        if start >= end:
            continue

        def position(ms):
            mix = (ms - t1) / (t2 - t1)
            x = max(0, min(1, x1 + mix * (x2 - x1)))
            y = max(0, min(1, y1 + mix * (y2 - y1)))
            return f"{round(x * 1920)},{round(y * 1080)}"

        yield start, end, position(start), position(end)


def _ass_fade(
    layout: dict[str, Any],
    item: dict[str, Any],
    segment: tuple[float, float] | None = None,
) -> str:
    def fade_ms(key: str) -> int:
        value = layout.get(key, 0)
        return value if type(value) is int and value > 0 else 0

    fade_in, fade_out = fade_ms("fade_in_ms"), fade_ms("fade_out_ms")
    if not (fade_in or fade_out):
        return ""
    cue_start = round(item["start_ms"] / 10) * 10
    cue_end = round(item["end_ms"] / 10) * 10
    duration = cue_end - cue_start
    if duration <= 0:
        return ""
    scale = min(1, duration / (fade_in + fade_out))
    fade_in, fade_out = int(fade_in * scale), int(fade_out * scale)
    if segment is None:
        return f"\\fad({fade_in},{fade_out})"

    # Sample the cue's fade at each motion segment boundary. A segment must
    # continue the existing ramp instead of starting a new fade.
    start, end = (round(ms / 10) * 10 - cue_start for ms in segment)
    if start == 0 and end == duration:
        return f"\\fad({fade_in},{fade_out})"
    hold_start = max(start, min(end, fade_in))
    hold_end = max(start, min(end, duration - fade_out))

    def alpha(t: int) -> int:
        opacity = min(1, t / fade_in if fade_in else 1, (duration - t) / fade_out if fade_out else 1)
        return round(255 * (1 - max(0, opacity)))

    a1, a2, a3 = alpha(start), alpha(hold_start), alpha(end)
    if a1 == a2 == a3 == 0:
        return ""
    return f"\\fade({a1},{a2},{a3},0,{hold_start - start},{hold_end - start},{end - start})"


def export_ass(
    subtitles: list[dict[str, Any]],
    style: dict[str, Any],
    lang_mode: str = "bilingual",
    title: str = "Default Aegisub file",
    *,
    include_fades: bool = True,
    ink: list[Any] | None = None,
) -> str:
    """
    Compile subtitles, per-cue styles and tracked positions into a 1920x1080 ASS file.

    `ink` optionally carries, per cue, the `[lowerTop, upperBottom]` ink padding measured
    by the preview for the fonts it actually draws with. The two-line layout uses it to
    keep `line_gap` a real visible distance; without it the exporter falls back to a
    font-ratio approximation.
    """
    ycbcr_matrix = str(style.get("ycbcr_matrix", "None"))
    base_zh = style.get("zh", {})
    base_en = style.get("en", {})
    base_zh_name = str(base_zh.get("style_name") or "默认文泉").replace(",", " ")
    base_en_name = str(base_en.get("style_name") or "Eng - ITC").replace(",", " ")
    base_note_name = "注释-雅黑"
    base_note = {
        "font": "微软雅黑", "size": 75, "color": base_zh.get("color", "#B7B7B7"),
        "outline": 1, "shadow": 1, "scale_x": 90, "margin_l": 10, "margin_r": 10,
    }
    note_layout = {**style, "margin_v": 40, "box_mode": False, "blur": 0 if style.get("box_mode") else style.get("blur", 2.0)}

    def fmt_num(val: float) -> str:
        rounded = round(val, 2)
        return str(int(rounded)) if rounded == int(rounded) else f"{rounded:g}"

    def estimate_wrapped_lines(txt: str, fsize: float, sx: float, margin_lr: int) -> int:
        avail_w = max(600.0, 1920.0 - margin_lr)
        width_est = 0.0
        sx_factor = max(0.5, sx / 100.0)
        for ch in txt:
            if ord(ch) > 0x2E7F:
                width_est += fsize * sx_factor
            else:
                width_est += fsize * 0.52 * sx_factor
        return max(1, int(math.ceil(width_est / avail_w)))

    def box_outline(cfg: dict[str, Any]) -> float:
        """BorderStyle 3 draws the box padding-sized border around each text line."""
        return max(6.0, float(cfg.get("outline", 2.0)) * 3.0)

    def text_margin_v(layout: dict[str, Any], lang: str | None = None) -> int:
        lower_margin = max(0, int(layout.get("margin_v", 15)))
        upper_lang = "en" if layout.get("order") == "en_top" else "zh"
        if layout.get("line_gap_mode") == "ass_margin" and lang == upper_lang:
            return max(0, lower_margin + round(float(layout.get("line_gap", 4))))
        return lower_margin

    def style_fields(
        cfg: dict[str, Any], layout: dict[str, Any], alignment: int = 2, *, lang: str | None = None
    ) -> str:
        font = str(cfg.get("font", "WenQuanYi Micro Hei")).replace(",", " ")
        size = int(round(float(cfg.get("size", 70))))
        pri_color = hex_to_ass_color(cfg.get("color", "#B7B7B7"), 1.0)
        sec_color = hex_to_ass_color(cfg.get("secondary_color", "#000000"), 1.0)
        box_mode = bool(layout.get("box_mode", False))
        if box_mode:
            box_color = layout.get("box_color", "#000000")
            box_opacity = float(layout.get("box_opacity", 0.6))
            out_color = hex_to_ass_color(box_color, box_opacity)
            back_color = hex_to_ass_color(box_color, box_opacity)
            outline = box_outline(cfg)
            shadow = 0.0
        else:
            out_color = hex_to_ass_color(cfg.get("outline_color", "#000000"), 1.0)
            back_hex = cfg.get("back_color", "#000000")
            back_op = float(cfg.get("back_opacity", 1.0))
            back_color = hex_to_ass_color(back_hex, back_op)
            outline = float(cfg.get("outline", 0.8))
            shadow = float(cfg.get("shadow", 0.7))

        bold = -1 if cfg.get("bold", True) else 0
        italic = -1 if cfg.get("italic", False) else 0
        scale_x = int(round(float(cfg.get("scale_x", 100))))
        margin_l = int(cfg.get("margin_l", 10))
        margin_r = int(cfg.get("margin_r", 11))
        mv = text_margin_v(layout, lang)
        return (
            f"{font},{size},{pri_color},{sec_color},{out_color},{back_color},"
            f"{bold},{italic},0,0,{scale_x},100,0,0,{3 if box_mode else 1},{fmt_num(outline)},{fmt_num(shadow)},"
            f"{alignment},{margin_l},{margin_r},{mv},1"
        )

    defaults = [
        (base_zh_name, style_fields(base_zh, style, lang="zh")),
        (base_en_name, style_fields(base_en, style, lang="en")),
        (base_note_name, style_fields(base_note, note_layout, alignment=8)),
    ]
    style_lines = [f"Style: {name},{fields}" for name, fields in defaults]
    names_by_fields = {fields: name for name, fields in defaults}
    used_names = {name.casefold() for name, _ in defaults}
    next_style_id = 1

    def style_name(
        cfg: dict[str, Any], layout: dict[str, Any], alignment: int = 2, *, lang: str | None = None
    ) -> str:
        nonlocal next_style_id
        fields = style_fields(cfg, layout, alignment, lang=lang)
        if fields in names_by_fields:
            return names_by_fields[fields]
        while True:
            name = f"EasySub-Line-{next_style_id}"
            next_style_id += 1
            if name.casefold() not in used_names:
                break
        used_names.add(name.casefold())
        names_by_fields[fields] = name
        style_lines.append(f"Style: {name},{fields}")
        return name

    def esc_ass(txt: str) -> str:
        return txt.replace("\r\n", " ").replace("\n", " ").strip()

    events: list[str] = []
    for idx, item in enumerate(subtitles):
        zh = esc_ass(item.get("zh") or "")
        en = esc_ass(item.get("en") or "")
        tracked = bool(item.get("motion"))
        is_top_note = item.get("pos") == "top" and not tracked
        override = _cue_style_override(item)
        layout = note_layout if is_top_note else style
        if override:
            layout = {**layout, **override}
        order = layout.get("order", "zh_top")
        bot_mv = max(0, int(layout.get("margin_v", 15)))
        line_gap = int(round(float(layout.get("line_gap", 4))))
        box_mode = bool(layout.get("box_mode"))
        blur_val = float(layout.get("blur", 2.0))
        blur_tag = f"\\blur{fmt_num(blur_val)}" if not box_mode and blur_val > 0 else ""

        def wrap_tags(*tags: str) -> str:
            joined = "".join(t for t in tags if t)
            return f"{{{joined}}}" if joined else ""

        if tracked:
            if zh and lang_mode != "en_only":
                tr_cfg = {**base_zh, **override.get("zh", {})} if override else base_zh
                name = style_name(tr_cfg, layout) if override else base_zh_name
                tr_grad = "" if box_mode else build_ass_gradient_tag(tr_cfg.get("gradient"))
                for t1, t2, p1, p2 in _motion_segments(item):
                    start, end = format_ass_timestamp(t1), format_ass_timestamp(t2)
                    if start == end:
                        continue
                    tag = f"\\pos({p1})" if p1 == p2 else f"\\move({p1},{p2})"
                    fade_tag = _ass_fade(layout, item, (t1, t2)) if include_fades else ""
                    events.append(f"Dialogue: 3,{start},{end},{name},,0,0,0,,{{\\an2{tag}{blur_tag}{fade_tag}{tr_grad}}}{zh}")
            continue

        fade_tag = _ass_fade(layout, item) if include_fades else ""
        anim_id = layout.get("anim", "none") if (include_fades and not box_mode) else "none"
        main_anim_tag = build_ass_anim_tag(anim_id, layout.get("anim_mult", 1.0))
        sub_anim_tag = main_anim_tag if layout.get("sub_anim", True) is not False else ""
        start_str = format_ass_timestamp(item["start_ms"])
        end_str = format_ass_timestamp(item["end_ms"])

        if is_top_note:
            # Top-screen annotation / sign row (Layer 2, Alignment 8 at top center)
            parts_top = [p for p in ([zh, en] if order == "zh_top" else [en, zh]) if p]
            if lang_mode == "zh_only":
                parts_top = [zh] if zh else []
            elif lang_mode == "en_only":
                parts_top = [en] if en else []
            if parts_top:
                note_cfg = {**base_note, **override.get("zh", {})} if override else base_note
                name = style_name(note_cfg, layout, alignment=8) if override else base_note_name
                note_grad = "" if box_mode else build_ass_gradient_tag(note_cfg.get("gradient"))
                top_prefix = wrap_tags(fade_tag, blur_tag, main_anim_tag, note_grad)
                joined_top = "\\N".join(parts_top)
                events.append(
                    f"Dialogue: 2,{start_str},{end_str},{name},,0,0,0,,{top_prefix}{joined_top}"
                )
            continue

        zh_cfg = {**base_zh, **override.get("zh", {})} if override else base_zh
        en_cfg = {**base_en, **override.get("en", {})} if override else base_en
        zh_style_name = style_name(zh_cfg, layout, lang="zh") if override else base_zh_name
        en_style_name = style_name(en_cfg, layout, lang="en") if override else base_en_name
        zh_mv, en_mv = text_margin_v(layout, "zh"), text_margin_v(layout, "en")
        zh_grad_tag = "" if box_mode else build_ass_gradient_tag(zh_cfg.get("gradient"))
        en_grad_tag = "" if box_mode else build_ass_gradient_tag(en_cfg.get("gradient"))

        if lang_mode == "zh_only":
            if not zh:
                continue
            zh_prefix = wrap_tags(fade_tag, blur_tag, main_anim_tag, zh_grad_tag)
            events.append(f"Dialogue: 0,{start_str},{end_str},{zh_style_name},,0,0,{zh_mv},,{zh_prefix}{zh}")
        elif lang_mode == "en_only":
            if not en:
                continue
            en_prefix = wrap_tags(fade_tag, blur_tag, main_anim_tag, en_grad_tag)
            events.append(f"Dialogue: 0,{start_str},{end_str},{en_style_name},,0,0,{en_mv},,{en_prefix}{en}")
        else:
            if zh and en:
                zh_size_val = float(zh_cfg.get("size", 70))
                en_size_val = float(en_cfg.get("size", 47))
                zh_scale_x = float(zh_cfg.get("scale_x", 93))
                en_scale_x = float(en_cfg.get("scale_x", 95))
                zh_margin_lr = int(zh_cfg.get("margin_l", 10)) + int(zh_cfg.get("margin_r", 11))
                en_margin_lr = int(en_cfg.get("margin_l", 15)) + int(en_cfg.get("margin_r", 15))
                # Aegisub has no vertical line-spacing parameter (its “Spacing” is
                # horizontal letter spacing), so `line_gap` is the visible gap between the
                # two lines' ink.  The preview measures each line's ink padding for the
                # fonts it draws with and passes it in; without that hint fall back to the
                # old 0.75/0.86 font-ratio approximation, which targets the same distance.
                if order == "zh_top":
                    upper_text, lower_body = zh, en
                    upper_cfg, lower_cfg = zh_cfg, en_cfg
                    upper_grad, lower_grad = zh_grad_tag, en_grad_tag
                    upper_name, lower_name = zh_style_name, en_style_name
                    lower_size, lower_scale_x, lower_margin_lr = en_size_val, en_scale_x, en_margin_lr
                else:
                    upper_text, lower_body = en, zh
                    upper_cfg, lower_cfg = en_cfg, zh_cfg
                    upper_grad, lower_grad = en_grad_tag, zh_grad_tag
                    upper_name, lower_name = en_style_name, zh_style_name
                    lower_size, lower_scale_x, lower_margin_lr = zh_size_val, zh_scale_x, zh_margin_lr
                lower_lines = estimate_wrapped_lines(lower_body, lower_size, lower_scale_x, lower_margin_lr)
                if layout.get("line_gap_mode") == "ass_margin":
                    top_mv = zh_mv if order == "zh_top" else en_mv
                elif box_mode:
                    # Measure between the drawn boxes, whose borders add to the padding.
                    top_mv = (
                        bot_mv
                        + lower_lines * lower_size
                        + line_gap
                        + box_outline(upper_cfg)
                        + box_outline(lower_cfg)
                    )
                else:
                    hint = ink[idx] if ink is not None and idx < len(ink) else None
                    if isinstance(hint, (list, tuple)) and len(hint) == 2:
                        top_mv = bot_mv + lower_lines * lower_size - float(hint[0]) - float(hint[1]) + line_gap + 1
                    elif order == "zh_top":
                        upper_size_val = float(zh_cfg.get("size", 70))
                        top_mv = bot_mv + lower_lines * lower_size - 0.25 * lower_size - 0.10 * upper_size_val + line_gap
                    else:
                        upper_size_val = float(en_cfg.get("size", 47))
                        top_mv = bot_mv + lower_lines * lower_size - 0.14 * lower_size - 0.02 * upper_size_val + line_gap
                top_mv = max(0, int(round(top_mv)))
                upper_prefix = wrap_tags(fade_tag, blur_tag, main_anim_tag, upper_grad)
                lower_prefix = wrap_tags(fade_tag, blur_tag, sub_anim_tag, lower_grad)
                events.append(
                    f"Dialogue: 1,{start_str},{end_str},{upper_name},,0,0,{top_mv},,{upper_prefix}{upper_text}"
                )
                events.append(
                    f"Dialogue: 0,{start_str},{end_str},{lower_name},,0,0,{bot_mv},,{lower_prefix}{lower_body}"
                )
            elif zh:
                zh_prefix = wrap_tags(fade_tag, blur_tag, main_anim_tag, zh_grad_tag)
                events.append(f"Dialogue: 0,{start_str},{end_str},{zh_style_name},,0,0,{zh_mv},,{zh_prefix}{zh}")
            elif en:
                en_prefix = wrap_tags(fade_tag, blur_tag, main_anim_tag, en_grad_tag)
                events.append(f"Dialogue: 0,{start_str},{end_str},{en_style_name},,0,0,{en_mv},,{en_prefix}{en}")

    styles_text = "\n".join(style_lines)
    header = f"""[Script Info]
; Script generated by EasySub Studio (傻瓜双语字幕工坊)
Title: {title}
ScriptType: v4.00+
WrapStyle: 0
ScaledBorderAndShadow: yes
YCbCr Matrix: {ycbcr_matrix}
PlayResX: 1920
PlayResY: 1080

[V4+ Styles]
Format: Name, Fontname, Fontsize, PrimaryColour, SecondaryColour, OutlineColour, BackColour, Bold, Italic, Underline, StrikeOut, ScaleX, ScaleY, Spacing, Angle, BorderStyle, Outline, Shadow, Alignment, MarginL, MarginR, MarginV, Encoding
{styles_text}

[Events]
Format: Layer, Start, End, Style, Name, MarginL, MarginR, MarginV, Effect, Text
"""
    return header + "\n".join(events) + "\n"
