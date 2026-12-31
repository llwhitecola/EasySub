"""
Subtitle parsing, bilingual auto-splitting, merging/alignment,
style presets, and ASS v4+ / SRT export engine.
"""

from __future__ import annotations

import bisect
import html
import json
import math
import re
from collections import Counter
from pathlib import Path
from typing import Any
from core.subtitle_timing import fit_dialogue_clock
from core.lyrics_fx import (
    VALID_ANIM_IDS,
    build_ass_anim_tag,
    build_ass_gradient_tag,
    is_valid_gradient,
)

# Regex to detect CJK Han ideographs, Japanese Kana, Korean Hangul, and world alphabetic scripts
CJK_RE = re.compile(r"[\u4e00-\u9fff\u3400-\u4dbf\uf900-\ufaff]")
JP_KANA_RE = re.compile(r"[\u3040-\u309f\u30a0-\u30ff\u31f0-\u31ff\uff66-\uff9f]")
KO_HANGUL_RE = re.compile(r"[\uac00-\ud7af\u1100-\u11ff\u3130-\u318f\ua960-\ua97f\ud7b0-\ud7ff]")
LATIN_RE = re.compile(r"[A-Za-z\u00c0-\u024f\u1e00-\u1eff]")
FOREIGN_ALPHA_RE = re.compile(
    r"[A-Za-z\u00c0-\u024f\u1e00-\u1eff\u0370-\u03ff\u0400-\u052f\u0590-\u05ff\u0600-\u06ff\u0900-\u097f\u0e00-\u0e7f]"
)
FULLWIDTH_CHAR_RE = re.compile(
    r"[\u3040-\u30ff\u31f0-\u31ff\u3400-\u4dbf\u4e00-\u9fff\uf900-\ufaff\uac00-\ud7af\uff01-\uff60]"
)
ASS_TAG_RE = re.compile(r"(?<!\\)\{[^}]*\}")
ASS_DRAWING_SPAN_RE = re.compile(
    r"(?<!\\)\{[^}]*\\p[1-9]\d*(?![a-zA-Z])[^}]*\}.*?(?:\{[^}]*\\p0(?![a-zA-Z0-9])[^}]*\}|(?=\{[^}]*\\r[^}]*\})|$)",
    re.DOTALL,
)
ASS_VECTOR_PATH_RE = re.compile(
    r"^\s*m\s+-?\d+(?:\.\d+)?\s+-?\d+(?:\.\d+)?(?:\s+(?:[mnlbspc]|-?\d+(?:\.\d+)?))+\s*$",
    re.IGNORECASE,
)
HTML_TAG_RE = re.compile(r"</?[A-Za-z][^>]*>|<\d{1,2}:\d{2}(?::\d{2})?\.\d{1,3}>")
_VTT_RUBY_ANNOT_RE = re.compile(r"<(?:rt|rp)\b[^>]*>.*?</(?:rt|rp)>", re.IGNORECASE | re.DOTALL)
_BIDI_CONTROL_RE = re.compile(r"[\u200e\u200f\u202a-\u202e\u2066-\u2069\ufeff]")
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
        "id": "yyets_classic_blue",
        "name": "人人影视 · 经典蓝边",
        "desc": "方正黑体纯白中文配标志性深海蓝描边 + Cronos Pro 暖亮黄英文，黄金年代美剧情怀",
        "order": "zh_top",
        "margin_v": 18,
        "line_gap": DEFAULT_LINE_GAP,
        "blur": 0.8,
        "ycbcr_matrix": "None",
        "box_mode": False,
        "box_color": "#000000",
        "box_opacity": 0.55,
        "zh": {
            "style_name": "YYeTs-Chs",
            "font": "方正黑体简体",
            "size": 66,
            "color": "#FFFFFF",
            "secondary_color": "#000000",
            "outline_color": "#00336C",
            "back_color": "#000000",
            "back_opacity": 0.65,
            "outline": 2.2,
            "shadow": 1.2,
            "scale_x": 100,
            "margin_l": 12,
            "margin_r": 12,
            "bold": True,
            "italic": False,
        },
        "en": {
            "style_name": "YYeTs-Eng",
            "font": "Cronos Pro",
            "size": 44,
            "color": "#FFE84D",
            "secondary_color": "#000000",
            "outline_color": "#00244D",
            "back_color": "#000000",
            "back_opacity": 0.65,
            "outline": 1.8,
            "shadow": 1.0,
            "scale_x": 100,
            "margin_l": 12,
            "margin_r": 12,
            "bold": True,
            "italic": False,
        },
    },
    {
        "id": "cmct_bluray_movie",
        "name": "CMCT · 蓝光电影",
        "desc": "华文楷体柔灰白中文 + Cronos Pro 柠檬黄英文，极细暗边与柔光羽化(\\blur3)",
        "order": "zh_top",
        "margin_v": 60,
        "line_gap": DEFAULT_LINE_GAP,
        "blur": 3.0,
        "ycbcr_matrix": "None",
        "box_mode": False,
        "box_color": "#000000",
        "box_opacity": 0.55,
        "zh": {
            "style_name": "CMCT-Chs",
            "font": "华文楷体",
            "size": 75,
            "color": "#E0E0E0",
            "secondary_color": "#000000",
            "outline_color": "#00050D",
            "back_color": "#000000",
            "back_opacity": 1.0,
            "outline": 1.1,
            "shadow": 1.1,
            "scale_x": 100,
            "margin_l": 10,
            "margin_r": 10,
            "bold": False,
            "italic": False,
        },
        "en": {
            "style_name": "CMCT-Eng",
            "font": "Cronos Pro",
            "size": 52,
            "color": "#F3F13C",
            "secondary_color": "#000000",
            "outline_color": "#00050D",
            "back_color": "#000000",
            "back_opacity": 1.0,
            "outline": 1.1,
            "shadow": 1.1,
            "scale_x": 100,
            "margin_l": 10,
            "margin_r": 10,
            "bold": False,
            "italic": False,
        },
    },
    {
        "id": "ragbear_round",
        "name": "破烂熊 · 柔圆英美剧",
        "desc": "准圆柔白中文 + Trebuchet MS 浅灰英文，细黑描边克制温和，不抢画面质感",
        "order": "zh_top",
        "margin_v": 20,
        "line_gap": DEFAULT_LINE_GAP,
        "blur": 1.0,
        "ycbcr_matrix": "None",
        "box_mode": False,
        "box_color": "#000000",
        "box_opacity": 0.55,
        "zh": {
            "style_name": "Ragbear-Chs",
            "font": "ZhunYuan",
            "size": 66,
            "color": "#F2F2F2",
            "secondary_color": "#000000",
            "outline_color": "#111111",
            "back_color": "#000000",
            "back_opacity": 0.55,
            "outline": 1.6,
            "shadow": 1.0,
            "scale_x": 98,
            "margin_l": 12,
            "margin_r": 12,
            "bold": False,
            "italic": False,
        },
        "en": {
            "style_name": "Ragbear-Eng",
            "font": "Trebuchet MS",
            "size": 42,
            "color": "#D8D8D8",
            "secondary_color": "#000000",
            "outline_color": "#111111",
            "back_color": "#000000",
            "back_opacity": 0.55,
            "outline": 1.4,
            "shadow": 0.8,
            "scale_x": 98,
            "margin_l": 12,
            "margin_r": 12,
            "bold": False,
            "italic": False,
        },
    },
    {
        "id": "fix_hd_clean",
        "name": "FIX 字幕侠 · 锐利高清",
        "desc": "思源黑体高纯白中文 + Segoe UI 浅灰白英文，利落细黑边低阴影，现代高清压制风",
        "order": "zh_top",
        "margin_v": 20,
        "line_gap": DEFAULT_LINE_GAP,
        "blur": 0.4,
        "ycbcr_matrix": "None",
        "box_mode": False,
        "box_color": "#000000",
        "box_opacity": 0.55,
        "zh": {
            "style_name": "FIX-Chs",
            "font": "Source Han Sans CN",
            "size": 64,
            "color": "#FFFFFF",
            "secondary_color": "#000000",
            "outline_color": "#000000",
            "back_color": "#000000",
            "back_opacity": 0.45,
            "outline": 1.8,
            "shadow": 0.6,
            "scale_x": 100,
            "margin_l": 12,
            "margin_r": 12,
            "bold": True,
            "italic": False,
        },
        "en": {
            "style_name": "FIX-Eng",
            "font": "Segoe UI",
            "size": 42,
            "color": "#E0E0E0",
            "secondary_color": "#000000",
            "outline_color": "#000000",
            "back_color": "#000000",
            "back_opacity": 0.45,
            "outline": 1.4,
            "shadow": 0.5,
            "scale_x": 100,
            "margin_l": 12,
            "margin_r": 12,
            "bold": False,
            "italic": False,
        },
    },
    {
        "id": "scg_blue_song",
        "name": "圣城 SCG · 蓝边宋体",
        "desc": "粗体宋体柔白中文配湛蓝描边与蓝影 + Arial 粗体柔白英文，经典圣城家园美剧风",
        "order": "zh_top",
        "margin_v": 14,
        "line_gap": DEFAULT_LINE_GAP,
        "blur": 0,
        "ycbcr_matrix": "None",
        "box_mode": False,
        "box_color": "#000000",
        "box_opacity": 0.55,
        "zh": {
            "style_name": "SCG-Chs",
            "font": "SimSun",
            "size": 66,
            "color": "#EFEFEF",
            "secondary_color": "#000000",
            "outline_color": "#0080FF",
            "back_color": "#0080FF",
            "back_opacity": 0.69,
            "outline": 1.5,
            "shadow": 2.5,
            "scale_x": 100,
            "margin_l": 30,
            "margin_r": 30,
            "bold": True,
            "italic": False,
        },
        "en": {
            "style_name": "SCG-Eng",
            "font": "Arial",
            "size": 51,
            "color": "#EFEFEF",
            "secondary_color": "#000000",
            "outline_color": "#000000",
            "back_color": "#0F0F0F",
            "back_opacity": 1.0,
            "outline": 1.2,
            "shadow": 0.0,
            "scale_x": 100,
            "margin_l": 30,
            "margin_r": 30,
            "bold": True,
            "italic": False,
        },
    },
]


def _score_legacy_decoded_text(text: str, enc: str) -> float:
    """Heuristic quality score for disambiguating legacy 8-bit subtitle encodings (GB18030/Big5/CP932/CP949/CP1251)."""
    sample = text[:6000]
    if not sample:
        return 0.0
    score = 0.0
    # Penalize replacement chars, control chars, and Private Use Area mojibake
    bad_chars = len(re.findall(r"[\ufffd\ue000-\uf8ff\x00-\x08\x0b\x0c\x0e-\x1f]", sample))
    score -= bad_chars * 40.0
    fw_kana_n = len(re.findall(r"[\u3040-\u309f\u30a0-\u30ff]", sample))
    hw_kana_n = len(re.findall(r"[\uff66-\uff9f]", sample))
    hangul_n = len(re.findall(r"[\uac00-\ud7a3]", sample))
    cjk_n = len(CJK_RE.findall(sample))
    cyr_n = len(re.findall(r"[\u0410-\u044f\u0401\u0451]", sample))
    zh_common_n = len(re.findall(r"[的了是在不有和人这中大为上个国我以要他时来用们生到作地于出就分对成会可主发年动同工也能下过子说产种面而方后多定行学法所民得经十三之进着等部度家电力里如水化高自二理起小物现实加量都两体制机当使点从业本去把性好应开它合还因由其些然前外天政四日那社义事平形相全表间样与关各重新线内数正心反你明看原又么利比或但质气第向道命此变条只没结解问意建月公无系军很情者最立代想已通并提直题党程展五果料象员革位入常文总次品式活设及管特件长求老头基资边流路级少图山统接知较将组见计别她手角期根论运农指几九区强放决西被干做必战先回则任取据处队南给色光门即保治北造百规热领七海口东导器压志世金增争济阶油思术极交受联什认六共权收证改清己美再采转更单风切打白教速花带安场身车例真务具万每目至达走积示议声报斗完类八离华名确才科张信马节话米整空元况今集温传土许步群广石记需段研界拉林律叫且究观越织装影算低持音众书布复容儿须际商非验连断深难近矿千周委素技备半办青省列习响约支般史感劳便团往酸历市克何除消构府称太准精值号率族维划选标写存候毛亲快效斯院查江型眼王按格养易置派层片始却专状育厂京识适属圆包火住调满县局照参红细引听该铁价严這們會來個說過發後時經對開還學點現應關問實長見間樣體機當與動進種兩從無開裡話準備隨發]", sample))
    if enc == "cp932":
        score += fw_kana_n * 5.2 + cjk_n * 1.4 - hw_kana_n * 3.5
    elif enc == "cp949":
        ko_common_n = len(re.findall(r"[이가은는을를에도의와과로만고하다요니서지나어아기리시주보그저내우안못잘더거게네데면스드트프크츠브즈르므느녕세반갑습선배님정말오늘]", sample))
        ko_spaces = len(re.findall(r"[\uac00-\ud7a3]\s+[\uac00-\ud7a3]", sample))
        score += ko_common_n * 6.5 + ko_spaces * 4.0 + (hangul_n - ko_common_n) * 0.4 + cjk_n * 0.4
    elif enc in ("gb18030", "big5"):
        score += zh_common_n * 4.8 + (cjk_n - zh_common_n) * 0.4 + fw_kana_n * 0.8
        # Rare CJK Extension A / uncommon Hanzi burst is classic Shift-JIS/CP949 decoded as GB18030 mojibake
        ext_a_n = len(re.findall(r"[\u3400-\u4dbf]", sample))
        score -= ext_a_n * 6.0
    elif enc == "cp1251":
        cyr_lower_n = len(re.findall(r"[а-яё]", sample))
        weird_case_n = len(re.findall(r"[а-яё][А-ЯЁ]|[А-ЯЁ]{3,}[а-яё]", sample))
        long_nonspace_runs = len(re.findall(r"[^\x00-\x7f\s]{18,}", sample))
        rare_sym_n = len(re.findall(r"[\u0080-\u00bf\u2018-\u203a\u0402-\u040f\u0452-\u045f]", sample))
        score += cyr_lower_n * 2.2 + (cyr_n - cyr_lower_n) * 0.8 - weird_case_n * 10.0 - long_nonspace_runs * 25.0 - rare_sym_n * 6.0
    return score


def read_text_auto_encoding(file_path: str | Path) -> str:
    """Read text file automatically detecting UTF-8/BOM/UTF-16/GB18030/Big5/Shift-JIS(CP932)/EUC-KR(CP949)/CP1251."""
    raw = Path(file_path).read_bytes()
    if raw.startswith(b"\xef\xbb\xbf"):
        try:
            return raw.decode("utf-8-sig")
        except UnicodeDecodeError:
            pass
    elif raw.startswith((b"\xff\xfe\x00\x00", b"\x00\x00\xfe\xff")):
        try:
            return raw.decode("utf-32")
        except UnicodeDecodeError:
            pass
    elif raw.startswith((b"\xff\xfe", b"\xfe\xff")):
        try:
            return raw.decode("utf-16")
        except UnicodeDecodeError:
            pass
    elif len(raw) >= 4 and len(raw) % 2 == 0 and b"\x00" in raw:
        sample = raw[:4096]
        even_nulls = sample[0::2].count(0)
        odd_nulls = sample[1::2].count(0)
        threshold = max(2, len(sample) // 8)
        utf16_enc = None
        if odd_nulls >= threshold and even_nulls * 4 <= odd_nulls:
            utf16_enc = "utf-16-le"
        elif even_nulls >= threshold and odd_nulls * 4 <= even_nulls:
            utf16_enc = "utf-16-be"
        if utf16_enc:
            try:
                return raw.decode(utf16_enc)
            except UnicodeDecodeError:
                pass

    try:
        return raw.decode("utf-8")
    except UnicodeDecodeError:
        pass

    best_text: str | None = None
    best_score = -1e18
    for enc in ("gb18030", "big5", "cp932", "cp949", "cp1251"):
        try:
            decoded = raw.decode(enc)
        except UnicodeDecodeError:
            continue
        sc = _score_legacy_decoded_text(decoded, enc)
        if sc > best_score:
            best_score = sc
            best_text = decoded
    if best_text is not None:
        return best_text

    try:
        return raw.decode("latin-1")
    except UnicodeDecodeError:
        return raw.decode("utf-8", errors="replace")


_MUSIC_SYMBOL_RE = re.compile(r"[♪♫♬♩]")


def _has_music_symbol(text: str) -> bool:
    return bool(_MUSIC_SYMBOL_RE.search(text or ""))


def _is_top_pos(item: dict[str, Any]) -> bool:
    return item.get("pos") in ("top", "top_right")


def has_cjk(text: str) -> bool:
    return bool(CJK_RE.search(text or ""))


def has_jp_kana(text: str) -> bool:
    return bool(JP_KANA_RE.search(text or ""))


def has_hangul(text: str) -> bool:
    return bool(KO_HANGUL_RE.search(text or ""))


def _is_japanese_line(text: str) -> bool:
    """
    True when `text` is Japanese (contains Hiragana/Katakana grammar or vocabulary),
    while excluding Chinese sentences that merely quote a short Japanese title in 《...》.
    """
    t = text or ""
    if not JP_KANA_RE.search(t):
        return False
    outside_book_quotes = re.sub(r"[《〈][^》〉]{1,24}[》〉]", "", t)
    if not JP_KANA_RE.search(outside_book_quotes) and len(CJK_RE.findall(outside_book_quotes)) >= 3:
        return False
    return True


def is_ass_vector_drawing(text: str) -> bool:
    """Detect raw ASS vector polygon path coordinates (e.g. 'm 0 0 l 100 0 100 50')."""
    return bool(ASS_VECTOR_PATH_RE.match(text or ""))


def is_chinese_clean(text: str) -> bool:
    """Contains Chinese Han ideographs and is NOT Japanese (Kana) or Korean (Hangul)."""
    t = text or ""
    return bool(CJK_RE.search(t)) and not _is_japanese_line(t) and not has_hangul(t)


def is_foreign_clean(text: str) -> bool:
    """
    True for any non-Chinese foreign subtitle text:
    - Japanese (Hiragana / Katakana, with or without Kanji)
    - Korean (Hangul, with or without Hanja)
    - Alphabetic world scripts (English, French, German, Spanish, Russian, Thai, Arabic, etc.) without Chinese Hanzi.
    Excludes ASS vector drawing paths.
    """
    t = text or ""
    if not t or is_ass_vector_drawing(t):
        return False
    if _is_japanese_line(t) or has_hangul(t):
        return True
    return bool(FOREIGN_ALPHA_RE.search(t)) and not bool(CJK_RE.search(t))


def is_english_clean(text: str) -> bool:
    """Backward-compatible foreign-track text detector (supports English, Japanese, Korean, and world scripts)."""
    return is_foreign_clean(text)


def detect_foreign_track_lang(texts_or_subs: list[Any]) -> str:
    """
    Fast local language identification for the foreign (`en`) subtitle track.
    Returns an ISO language code, or '' when the sample is inconclusive.
    """
    samples: list[str] = []
    for item in texts_or_subs:
        s = ((item.get("en") if isinstance(item, dict) else item) or "").strip()
        if s:
            samples.append(s)
            if len(samples) >= 80:
                break
    if not samples:
        return ""
    blob = "\n".join(samples)

    kana_n = len(JP_KANA_RE.findall(blob))
    hangul_n = len(KO_HANGUL_RE.findall(blob))
    if kana_n >= 2 and kana_n >= hangul_n:
        return "ja"
    if hangul_n >= 2:
        return "ko"

    cyr_n = len(re.findall(r"[\u0400-\u052f]", blob))
    thai_n = len(re.findall(r"[\u0e00-\u0e7f]", blob))
    arab_n = len(re.findall(r"[\u0600-\u06ff]", blob))
    deva_n = len(re.findall(r"[\u0900-\u097f]", blob))
    greek_n = len(re.findall(r"[\u0370-\u03ff]", blob))
    hebr_n = len(re.findall(r"[\u0590-\u05ff]", blob))
    script_counts = [
        (cyr_n, "ru"),
        (thai_n, "th"),
        (arab_n, "ar"),
        (deva_n, "hi"),
        (greek_n, "el"),
        (hebr_n, "he"),
    ]
    top_n, top_code = max(script_counts, key=lambda x: x[0])
    if top_n >= 3:
        return top_code

    if kana_n >= 1:
        return "ja"
    if hangul_n >= 1:
        return "ko"
    if not LATIN_RE.search(blob):
        return ""

    low = blob.lower()
    if re.search(r"[\u0103\u0111\u01a1\u01b0\u1ea0-\u1ef9]", low):
        return "vi"
    if re.search(r"[\u011f\u0131\u015f]", low):
        return "tr"

    words = re.findall(r"[a-z\u00c0-\u024f\u1e00-\u1eff']+", low)
    lang_stopwords: dict[str, set[str]] = {
        "en": {"the", "you", "and", "that", "this", "what", "with", "have", "for", "not", "are", "was", "but", "from", "they", "don't", "i'm", "it's"},
        "fr": {"les", "des", "est", "une", "dans", "pour", "pas", "que", "qui", "sur", "avec", "mais", "nous", "vous", "c'est", "qu'il", "je", "suis"},
        "de": {"der", "die", "das", "und", "nicht", "ich", "ist", "sie", "wir", "mit", "auf", "ein", "eine", "dem", "den", "sich", "auch", "noch"},
        "es": {"que", "los", "las", "por", "para", "con", "una", "pero", "como", "está", "qué", "todo", "más", "esto", "eso", "nos", "muy", "hay"},
        "pt": {"não", "uma", "com", "para", "está", "você", "isso", "mais", "como", "mas", "dos", "das", "seu", "sua", "muito", "tem", "foi"},
        "it": {"che", "non", "per", "una", "con", "sono", "della", "questo", "questa", "anche", "come", "più", "mio", "mia", "tutto", "bene"},
        "id": {"apa", "yang", "kamu", "saya", "kita", "kami", "sedang", "sudah", "belum", "tidak", "bukan", "bisa", "harus", "pergi", "sekarang", "kenapa", "bagaimana", "mereka", "dengan", "sini", "sana", "untuk"},
    }
    scores = {code: sum(1 for w in words if w in sw) for code, sw in lang_stopwords.items()}
    if "ß" in low or any(ch in low for ch in "äöü"):
        scores["de"] += 2
    if "¿" in low or "¡" in low or "ñ" in low:
        scores["es"] += 3
    if "ã" in low or "õ" in low:
        scores["pt"] += 3
    if "œ" in low or "ç" in low:
        scores["fr"] += 2

    ranked = sorted(scores, key=scores.get, reverse=True)
    best, runner_up = ranked[:2]
    return best if scores[best] >= 2 and scores[best] > scores[runner_up] else ""


def foreign_visual_units(text: str) -> int:
    """Visual width units for the secondary/foreign track (fullwidth JP/KR/CJK chars count as 2 ASCII units)."""
    t = (text or "").strip()
    if not t:
        return 0
    fw = len(FULLWIDTH_CHAR_RE.findall(t))
    return len(t) + fw


def cjk_ratio(text: str) -> float:
    clean = re.sub(r"\s+", "", text)
    if not clean:
        return 0.0
    cjk_count = len(CJK_RE.findall(clean))
    return cjk_count / len(clean)


def clean_subtitle_tags(text: str) -> str:
    """Strip ASS vector drawing spans (\\p1..\\p0), ASS override blocks {...}, WebVTT ruby/HTML tags, and entities."""
    text = ASS_DRAWING_SPAN_RE.sub("", text)
    text = ASS_TAG_RE.sub("", text)
    if "<" in text:
        text = _VTT_RUBY_ANNOT_RE.sub("", text)
        text = HTML_TAG_RE.sub("", text)
    if "&" in text:
        text = html.unescape(text)
    text = _BIDI_CONTROL_RE.sub("", text).replace("\u00a0", " ")
    text = text.replace("\\N", "\n").replace("\\n", "\n").replace("\\h", " ")
    text = text.replace(r"\{", "{").replace(r"\}", "}").replace("\\\u2060", "\\")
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
    if not is_foreign_clean(en):
        return False
    # Japanese clause (Kana-bearing)
    if _is_japanese_line(en):
        clean_jp = re.sub(r"[\s\W_]+", "", en)
        return len(clean_jp) >= (2 if has_explicit_sep else 3)
    # Korean clause (Hangul-bearing)
    if has_hangul(en):
        clean_ko = re.sub(r"[\s\W_]+", "", en)
        return len(clean_ko) >= (2 if has_explicit_sep else 3)
    # Non-Latin alphabetic script (Cyrillic, Thai, Arabic, Greek, Devanagari, etc.)
    if not LATIN_RE.search(en):
        alpha_tokens = re.findall(r"[^\W\d_]+", en, flags=re.UNICODE)
        if "\u0e00" <= max(en) <= "\u0e7f" or any("\u0e00" <= ch <= "\u0e7f" for ch in en):
            return len(re.sub(r"\s+", "", en)) >= 4
        return len(alpha_tokens) >= (1 if has_explicit_sep else 2) and len(en) >= 3

    words = re.findall(r"[A-Za-z\u00c0-\u024f\u1e00-\u1eff]+(?:'[A-Za-z\u00c0-\u024f\u1e00-\u1eff]+)?", en)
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


_NON_CJK_FOREIGN_SPAN_RE = re.compile(
    r"[A-Za-z\u00c0-\u024f\u1e00-\u1eff\u0370-\u03ff\u0400-\u052f\u0590-\u05ff\u0600-\u06ff\u0900-\u097f\u0e00-\u0e7f\uac00-\ud7af]"
)


def _try_split_flattened_same_line(line: str) -> tuple[str, str] | None:
    """
    Split a single line where Chinese and Foreign translations were flattened onto one line
    (e.g. '别怕 Don't be afraid.', '晚上好 / Good evening', '你好 / おはようございます', '谢谢 사랑해'),
    while NEVER splitting natural code-switching like '你拿到 VIP 卡了吗？',
    '我刚去了 New York City', '我最爱看 Lord of the Rings', or '你看过《ぼっち・ざ・ろっく》吗？'.
    """
    if not has_cjk(line):
        return None
    if not (_NON_CJK_FOREIGN_SPAN_RE.search(line) or has_jp_kana(line)):
        return None

    # 1) Explicit bilingual separator: ' / ', ' | ', ' || ', '\t'
    sep_parts = re.split(r"\s*(?:\|\||\|)\s*|\s+/\s+|\t+", line)
    if len(sep_parts) == 2:
        p0, p1 = sep_parts[0].strip(), sep_parts[1].strip()
        if (
            is_chinese_clean(p0)
            and not _NON_CJK_FOREIGN_SPAN_RE.search(p0)
            and _is_substantial_en_clause(p1, has_explicit_sep=True)
        ):
            return p0, p1
        if (
            is_chinese_clean(p1)
            and not _NON_CJK_FOREIGN_SPAN_RE.search(p1)
            and _is_substantial_en_clause(p0, has_explicit_sep=True)
        ):
            return p1, p0

    # 1b) Space-separated Chinese + Japanese (Kana-bearing) on one line (e.g. '早上好　おはようございます')
    if has_jp_kana(line):
        ws_parts = re.split(r"(?:\u3000+|\s{2,})", line, maxsplit=1)
        if len(ws_parts) == 2:
            a, b = ws_parts[0].strip(), ws_parts[1].strip()
            if is_chinese_clean(a) and _is_substantial_en_clause(b, has_explicit_sep=True):
                return a, b
            if is_chinese_clean(b) and _is_substantial_en_clause(a, has_explicit_sep=True):
                return b, a
        return None

    # 2) Unseparated bipartite line: all CJK must sit strictly on one side and all foreign script on the other!
    cjk_matches = list(CJK_RE.finditer(line))
    for_matches = list(_NON_CJK_FOREIGN_SPAN_RE.finditer(line))
    if not cjk_matches or not for_matches:
        return None
    first_cjk, last_cjk = cjk_matches[0].start(), cjk_matches[-1].end()
    first_for, last_for = for_matches[0].start(), for_matches[-1].end()

    cjk_char_count = len(cjk_matches)
    # Case A: [Chinese] + [Foreign]
    if last_cjk < first_for:
        m_tail = re.match(r"^[。？！，、；：…—”’）》】?!.\s]*", line[last_cjk:])
        cut = last_cjk + (m_tail.end() if m_tail else 0)
        zh_part = line[:cut].strip()
        en_part = line[cut:].strip()
        zh_valid = cjk_char_count >= 2 or (cjk_char_count == 1 and bool(re.search(r"[？?！!]", zh_part)))
        if zh_valid and not _NON_CJK_FOREIGN_SPAN_RE.search(zh_part) and _is_substantial_en_clause(en_part):
            return zh_part, en_part

    # Case B: [Foreign] + [Chinese]
    if last_for < first_cjk:
        prefix_before_cjk = line[:first_cjk]
        m_lead_zh = re.search(r"[（《【“‘「『—\s]*$", prefix_before_cjk)
        cut = m_lead_zh.start() if m_lead_zh else first_cjk
        en_part = line[:cut].strip()
        zh_part = line[cut:].strip()
        zh_valid = cjk_char_count >= 2 or (cjk_char_count == 1 and bool(re.search(r"[？?！!]", zh_part)))
        if zh_valid and not _NON_CJK_FOREIGN_SPAN_RE.search(zh_part) and _is_substantial_en_clause(en_part):
            return zh_part, en_part

    return None


_ASS_FOREIGN_STYLE_HINT_RE = re.compile(
    r"(?:^|[\s_\-])(?:eng|en|jpn|jp|ja|jap|kor|kr|ko|fra|fr|deu|ger|de|spa|esp|es|rus|ru|ita|it|por|pt|tha|th|vie|vi|ara|ar|orig|foreign|sub)(?:$|[\s_\-])",
    re.IGNORECASE,
)
_ASS_ZH_STYLE_HINT_RE = re.compile(
    r"(?:^|[\s_\-])(?:zh|chs|cht|chi|cn|zho|sc|tc)(?:$|[\s_\-])|中文|简|繁",
    re.IGNORECASE,
)
_ASS_JP_OR_EN_TRACK_RE = re.compile(r"(?:^|[\s_-])(?:ja|jp|jpn|eng|en)(?:$|[\s_-])|日本語", re.I)


def _clean_srt_text(text: str) -> str:
    # Strip actual styling without treating paths and literal control codes as ASS text.
    text = ASS_DRAWING_SPAN_RE.sub("", text)
    text = re.sub(r"\{\\[a-zA-Z0-9][^{}]*\}", "", text)
    text = re.sub(r"\{([ibus])\}(.*?)\{/\1\}", r"\2", text, flags=re.I | re.S)
    if "<" in text:
        text = _VTT_RUBY_ANNOT_RE.sub("", text)
        text = HTML_TAG_RE.sub("", text)
    if "&" in text:
        text = html.unescape(text)
    return _BIDI_CONTROL_RE.sub("", text).replace("\u00a0", " ").strip()


def split_bilingual_lines(raw_text: str, lang_hint: str = "auto", *, srt: bool = False) -> tuple[str, str]:
    """
    Intelligently split a subtitle block into (zh, en) where `zh` is Chinese and `en` is any foreign language.
    lang_hint can be 'auto', 'zh' ('zh-CN'/'zh-TW'), or 'en'/'foreign'/any foreign ISO code ('ja', 'ko', 'fr', etc.).
    """
    # Check explicit ASS inline style reset (e.g. 中文\N{\rEng - ITC...}English or 中文\N{\rJP}日本語) first
    if lang_hint == "auto":
        reset_match = re.split(r"\\[Nn]\s*\{\\r([^}\\]*)[^}]*\}", raw_text, maxsplit=1)
        if len(reset_match) == 3:
            first_part = clean_subtitle_tags(reset_match[0])
            reset_style_name = reset_match[1].strip().lower()
            second_part = clean_subtitle_tags(reset_match[2])
            if (
                "eng" in reset_style_name
                or "en_" in reset_style_name
                or _ASS_FOREIGN_STYLE_HINT_RE.search(reset_style_name)
                or (is_chinese_clean(first_part) and is_foreign_clean(second_part))
            ):
                return first_part, second_part
            if (
                "zh" in reset_style_name
                or "chs" in reset_style_name
                or _ASS_ZH_STYLE_HINT_RE.search(reset_style_name)
                or (is_chinese_clean(second_part) and is_foreign_clean(first_part))
            ):
                return second_part, first_part

    cleaned = _clean_srt_text(raw_text) if srt else clean_subtitle_tags(raw_text)
    if not cleaned:
        return "", ""

    norm_hint = (lang_hint or "auto").strip().lower()
    if norm_hint in ("zh", "zh-cn", "zh-tw", "chs", "cht"):
        return " ".join(line.strip() for line in cleaned.splitlines() if line.strip()), ""
    if norm_hint != "auto":
        return "", " ".join(line.strip() for line in cleaned.splitlines() if line.strip())

    lines = [ln.strip() for ln in cleaned.splitlines() if ln.strip()]
    if len(lines) == 1:
        line = lines[0]
        same_line_pair = _try_split_flattened_same_line(line)
        if same_line_pair is not None:
            return same_line_pair
        if is_chinese_clean(line):
            return line, ""
        if is_foreign_clean(line):
            return "", line
        # Pure numbers/symbols (e.g. '1999', '...', '♪'): keep in primary zh slot rather than misclassifying as foreign
        return line, ""

    # Multi-line cue: separate Chinese lines vs Foreign lines (English / Japanese / Korean / European / etc.)
    zh_lines: list[str] = []
    en_lines: list[str] = []
    neutral_lines: list[str] = []
    for ln in lines:
        if is_chinese_clean(ln):
            zh_lines.append(ln)
        elif is_foreign_clean(ln):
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
    if is_foreign_clean(joined):
        return "", joined
    return joined, ""


_ZH_EXCLUSIVE_GRAMMAR_RE = re.compile(r"[的了吗呢吧这那们着没还说对把被给让在很哪谁怎为什么因为所以虽然但是已经]")


def _reconcile_kanji_only_lines_in_japanese_track(items: list[dict[str, Any]]) -> None:
    """
    In a pure single-language Japanese subtitle file (where most cues sit in `en` with Kana,
    and there is no parallel Chinese track), short all-Kanji Japanese utterances like
    '先生！', '本当？', '了解', '東京駅', '約束' lack Kana and initially land in `zh`.
    Reassign those non-overlapping Kanji-only utterances to `en` so the entire Japanese track stays unified!
    """
    if len(items) < 3:
        return
    jp_kana_cues = 0
    zh_only_indices: list[int] = []
    bi_cues = 0
    for idx, it in enumerate(items):
        if it.get("credit"):
            continue
        zh = (it.get("zh") or "").strip()
        en = (it.get("en") or "").strip()
        if zh and en:
            bi_cues += 1
        elif en and not zh and has_jp_kana(en):
            jp_kana_cues += 1
        elif zh and not en and has_cjk(zh):
            zh_only_indices.append(idx)

    if bi_cues > 0 or jp_kana_cues < 2 or not zh_only_indices:
        return
    zh_grammar_cues = sum(
        1 for i in zh_only_indices if _ZH_EXCLUSIVE_GRAMMAR_RE.search(items[i].get("zh") or "")
    )
    if jp_kana_cues < len(zh_only_indices) or zh_grammar_cues * 3 > jp_kana_cues:
        return

    for idx in zh_only_indices:
        row = items[idx]
        zh = (row.get("zh") or "").strip()
        if _ZH_EXCLUSIVE_GRAMMAR_RE.search(zh) or len(CJK_RE.findall(zh)) > 12:
            continue
        # Ensure it does NOT overlap any adjacent foreign cue (which would indicate a dual-track file)
        s_ms, e_ms = int(row["start_ms"]), int(row["end_ms"])
        overlaps_foreign = False
        for nb in range(max(0, idx - 3), min(len(items), idx + 4)):
            if nb == idx or not (items[nb].get("en") or "").strip():
                continue
            ov = min(e_ms, int(items[nb]["end_ms"])) - max(s_ms, int(items[nb]["start_ms"]))
            if ov > -200:
                overlaps_foreign = True
                break
        if not overlaps_foreign:
            row["en"] = zh
            row["zh"] = ""


def _looks_like_japanese_srt(items: list[dict[str, Any]]) -> bool:
    """Distinguish a Japanese track from a file containing genuinely parallel tracks."""
    dialogue = [r for r in items if not r.get("credit") and not r.get("lyric")]
    japanese = [r for r in dialogue if _is_japanese_line(r["en"])]
    if len(japanese) < 2 or len(japanese) * 4 < len(dialogue) * 3:
        return False
    mixed = sum(
        bool(r["zh"] and r["en"]) and not (is_sdh_sound_cue(r["zh"]) or is_sdh_sound_cue(r["en"]))
        for r in dialogue
    )
    if mixed * 20 > len(dialogue):
        return False
    foreign_end = -1
    other_end = -1
    for r in sorted(dialogue, key=lambda cue: cue["start_ms"]):
        if r["zh"] and _ZH_EXCLUSIVE_GRAMMAR_RE.search(r["zh"]):
            return False
        if r["en"]:
            if other_end > r["start_ms"] + 30:
                return False
            foreign_end = max(foreign_end, r["end_ms"])
        elif r["zh"]:
            if foreign_end > r["start_ms"] + 30:
                return False
            other_end = max(other_end, r["end_ms"])
    return True


def _restore_kanji_only_bilingual_srt(items: list[dict[str, Any]], original_texts: list[str]) -> None:
    """Use consistently ordered Chinese/Japanese cue pairs to resolve ambiguous Han lines."""
    if not any(row["zh"] and _is_japanese_line(row["en"]) for row in items):
        return

    zh_indices: set[int] = set()
    candidates: list[tuple[dict[str, Any], list[str]]] = []
    for row, text in zip(items, original_texts):
        if row.get("credit") or row.get("lyric"):
            continue
        lines = [line.strip() for line in _clean_srt_text(text).splitlines() if line.strip()]
        if len(lines) != 2:
            continue
        if row["zh"] and row["en"]:
            if not _is_japanese_line(row["en"]) or set(lines) != {row["zh"], row["en"]}:
                return
            zh_indices.add(lines.index(row["zh"]))
        elif not row["en"] and all(is_chinese_clean(line) for line in lines):
            if not any(line.startswith(("-", "－", "–", "—")) for line in lines):
                candidates.append((row, lines))

    if len(zh_indices) == 1:
        zh_idx = zh_indices.pop()
        for row, lines in candidates:
            japanese = lines[1 - zh_idx]
            if not _ZH_EXCLUSIVE_GRAMMAR_RE.search(japanese):
                row["zh"], row["en"] = lines[zh_idx], japanese


def parse_srt_timestamp(ts: str) -> int:
    """Parse SRT/VTT timestamp like 00:01:23,456 or 01:23.456 to milliseconds."""
    ts = str(ts or "").strip().replace(",", ".")
    parts = ts.split(":")
    try:
        if len(parts) == 3:
            h, m, s = int(parts[0]), int(parts[1]), float(parts[2])
        elif len(parts) == 2:
            h, m, s = 0, int(parts[0]), float(parts[1])
        else:
            return 0
    except ValueError:
        return 0
    return max(0, int(round((h * 3600 + m * 60 + s) * 1000)))


def parse_ass_timestamp(ts: str) -> int:
    """Parse ASS timestamp like 0:01:23.45 to milliseconds."""
    ts = str(ts or "").strip().replace(",", ".")
    parts = ts.split(":")
    if len(parts) != 3:
        return 0
    try:
        h, m, s = int(parts[0]), int(parts[1]), float(parts[2])
    except ValueError:
        return 0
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
    content = content.lstrip("\ufeff")
    webvtt = content[:6].upper() == "WEBVTT"
    # Remove WEBVTT header if present
    content = re.sub(r"^WEBVTT[^\n]*\n+", "", content, flags=re.IGNORECASE)

    blocks = re.split(r"\n\s*\n", content.strip())
    items: list[dict[str, Any]] = []
    original_texts: list[str] = []
    time_re = re.compile(
        r"(\d{1,2}:\d{2}(?::\d{2})?[,.]\d{1,3})\s*-->\s*(\d{1,2}:\d{2}(?::\d{2})?[,.]\d{1,3})"
    )

    # Keep the existing tolerance for a prefixed first timestamp. Inside a
    # caption, only a complete timing line (plus cue settings) starts a new cue.
    next_time_re = re.compile(time_re.pattern + r"(?:\s+[A-Za-z][\w-]*:\S+)*")

    def iter_cues():
        for block in blocks:
            lines = [ln.strip() for ln in block.splitlines() if ln.strip()]
            if not lines or (webvtt and re.match(r"^(?:NOTE|STYLE|REGION)(?:\s|$)", lines[0])):
                continue
            current = None
            body = []
            number = int(lines[0]) if re.fullmatch(r"[0-9]{1,12}", lines[0]) else None
            for ln in lines:
                match = next_time_re.fullmatch(ln) if current else time_re.search(ln)
                if match is None:
                    if current:
                        body.append(ln)
                    continue
                if current:
                    # A lone numeric caption is dialogue. Strip only a consecutive cue ID.
                    if len(body) > 1 and number is not None and body[-1].lstrip("0") == str(number + 1):
                        body.pop()
                        number += 1
                    else:
                        number = None
                    yield current, "\n".join(body)
                    body = []
                current = match
            if current:
                yield current, "\n".join(body)

    for match, text_body in iter_cues():
        start_ms = parse_srt_timestamp(match.group(1))
        end_ms = parse_srt_timestamp(match.group(2))
        if end_ms <= start_ms:
            end_ms = start_ms + 1500

        zh, en = split_bilingual_lines(text_body, lang_hint=lang_hint, srt=True)
        if not zh and not en:
            continue
        original_texts.append(text_body)
        ev_item: dict[str, Any] = {
            "id": len(items) + 1,
            "start_ms": start_ms,
            "end_ms": end_ms,
            "zh": zh,
            "en": en,
        }
        if (bool(zh) ^ bool(en)) and is_credits_or_watermark(zh or en):
            ev_item["credit"] = True
        elif _has_music_symbol(zh) or _has_music_symbol(en):
            ev_item["lyric"] = True
            ev_item["pos"] = "top_right"
        items.append(ev_item)

    # Collapse consecutive identical WebVTT cues (common in streaming / MKV S_TEXT/WEBVTT)
    if webvtt and len(items) >= 2:
        collapsed: list[dict[str, Any]] = []
        collapsed_raw: list[str] = []
        for item, raw in zip(items, original_texts):
            if (
                collapsed
                and collapsed[-1]["zh"] == item["zh"]
                and collapsed[-1]["en"] == item["en"]
                and item["start_ms"] - collapsed[-1]["end_ms"] <= 50
            ):
                collapsed[-1]["end_ms"] = max(collapsed[-1]["end_ms"], item["end_ms"])
                continue
            item["id"] = len(collapsed) + 1
            collapsed.append(item)
            collapsed_raw.append(raw)
        items = collapsed
        original_texts = collapsed_raw

    # Automatically merge dual-track SRTs where CN and Foreign are separate blocks at matching/overlapping timestamps
    if lang_hint == "auto" and len(items) >= 2:
        if _looks_like_japanese_srt(items):
            for item, text_body in zip(items, original_texts):
                item["zh"], item["en"] = split_bilingual_lines(text_body, lang_hint="ja", srt=True)
            return items
        _restore_kanji_only_bilingual_srt(items, original_texts)
        _reconcile_kanji_only_lines_in_japanese_track(items)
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
    in ASS files that share identical (pos, zh, en). Overlapping clones always merge; touching
    slices within `max_gap_ms` merge only when at least one slice is frame-length (<= 180ms),
    preserving consecutive repeated spoken cues like 'Twinsies.' / '好' / '怎么了' separated by 20ms.
    """
    if len(events) < 2:
        return events

    groups: dict[tuple[str, str, str], list[dict[str, Any]]] = {}
    for ev in events:
        key = (str(ev.get("pos") or "bottom"), ev.get("zh", ""), ev.get("en", ""))
        groups.setdefault(key, []).append(ev)

    collapsed: list[dict[str, Any]] = []
    for grp in groups.values():
        grp.sort(key=lambda x: (x["start_ms"], x["end_ms"]))
        cur = dict(grp[0])
        cur_frame_anim = (int(cur["end_ms"]) - int(cur["start_ms"])) <= 180
        for nxt in grp[1:]:
            nxt_s, nxt_e = int(nxt["start_ms"]), int(nxt["end_ms"])
            cur_e = int(cur["end_ms"])
            overlaps = nxt_s < cur_e
            nxt_frame_anim = (nxt_e - nxt_s) <= 180
            if overlaps or (nxt_s <= cur_e + max_gap_ms and (cur_frame_anim or nxt_frame_anim)):
                cur["end_ms"] = max(cur_e, nxt_e)
                if nxt_frame_anim:
                    cur_frame_anim = True
                if nxt.get("lyric"):
                    cur["lyric"] = True
                if nxt.get("credit"):
                    cur["credit"] = True
            else:
                collapsed.append(cur)
                cur = dict(nxt)
                cur_frame_anim = nxt_frame_anim
        collapsed.append(cur)

    collapsed.sort(key=lambda x: (x["start_ms"], x["end_ms"]))
    return collapsed


def _ass_number(value: object, default: float) -> float:
    try:
        number = float(value)
    except (TypeError, ValueError):
        return default
    return number if abs(number) <= 1_000_000 else default


def _ass_style_color(value: str, default: str) -> tuple[str, float]:
    value = value.strip()
    hex_value = re.fullmatch(r"&H([0-9A-F]{1,8})&?", value, re.I)
    if hex_value:
        abgr = int(hex_value[1], 16)
    elif re.fullmatch(r"[+-]?[0-9]{1,10}", value):
        abgr = int(value)
    else:
        return default, 1.0
    red, green, blue, alpha = ((abgr >> shift) & 255 for shift in (0, 8, 16, 24))
    return f"#{red:02X}{green:02X}{blue:02X}", (255 - alpha) / 255


def _original_ass_style(
    styles: dict[str, dict[str, str]],
    samples: dict[str, Counter],
    order_counts: Counter,
    play_res_x: float,
    play_res_y: float,
    matrix: str,
) -> dict[str, Any]:
    if not styles:
        return {}
    height = play_res_y if play_res_y > 0 and math.isfinite(play_res_y) else 288
    width = play_res_x if play_res_x > 0 and math.isfinite(play_res_x) else height * 4 / 3
    scale_y = 1080 / max(1, height)
    scale_x = 1920 / max(1, width)
    default = styles.get("default") or next(iter(styles.values()))

    def convert(sample: tuple | None) -> tuple[dict[str, Any], float, dict[str, Any]]:
        name, event_ml, event_mr, event_mv, blur = sample or (default["name"], 0, 0, 0, None)
        row = styles[name.casefold()]
        primary, _ = _ass_style_color(row.get("primarycolour", ""), "#FFFFFF")
        secondary, _ = _ass_style_color(row.get("secondarycolour", ""), "#000000")
        outline, outline_opacity = _ass_style_color(row.get("outlinecolour", row.get("tertiarycolour", "")), "#000000")
        back, back_opacity = _ass_style_color(row.get("backcolour", ""), "#000000")
        mv = round((event_mv or _ass_number(row.get("marginv"), 10)) * scale_y)
        box = row.get("borderstyle") == "3"
        padding = max(0, _ass_number(row.get("outline"), 0)) * scale_y
        text = {
            "style_name": name,
            "font": row["fontname"],
            "size": round(max(1, _ass_number(row.get("fontsize"), 20) * scale_y), 2),
            "scale_x": round(max(1, _ass_number(row.get("scalex"), 100) * scale_x / scale_y), 2),
            "color": primary,
            "secondary_color": secondary,
            "outline_color": outline,
            "outline": round(padding / 3 if box else padding, 2),
            "shadow": round(max(0, _ass_number(row.get("shadow"), 0)) * scale_y, 2),
            "back_color": back,
            "back_opacity": back_opacity,
            "margin_l": round(max(0, event_ml or _ass_number(row.get("marginl"), 10)) * scale_x),
            "margin_r": round(max(0, event_mr or _ass_number(row.get("marginr"), 10)) * scale_x),
            "bold": bool(_ass_number(row.get("bold"), 0)),
            "italic": bool(_ass_number(row.get("italic"), 0)),
        }
        return text, max(0, mv), {
            "box_mode": box, "box_color": outline, "box_opacity": outline_opacity,
            "blur": round(max(0, blur or 0) * scale_y, 2),
        }

    selected = {}
    for lang, counts in samples.items():
        totals = Counter()
        for sample, count in counts.items():
            totals[sample[0]] += count
        if totals:
            name = totals.most_common(1)[0][0]
            selected[lang] = max((sample for sample in counts if sample[0] == name), key=counts.__getitem__)
    zh, zh_mv, zh_layout = convert(selected.get("zh") or selected.get("en"))
    en, en_mv, en_layout = convert(selected.get("en") or selected.get("zh"))
    if zh["style_name"].casefold() == en["style_name"].casefold():
        if "en" in selected and "zh" not in selected:
            zh["style_name"] += " - 中文"
        else:
            en["style_name"] += " - 外语"
    order = "en_top" if en_mv > zh_mv else "zh_top"
    if en_mv == zh_mv and order_counts:
        order = order_counts.most_common(1)[0][0]
    lower = en_layout if order == "zh_top" else zh_layout
    gap = abs(zh_mv - en_mv)
    return {
        **lower, "order": order, "margin_v": min(zh_mv, en_mv),
        "line_gap": gap, "line_gap_mode": "ass_margin" if gap else "ink",
        "ycbcr_matrix": matrix, "zh": zh, "en": en,
    }


def parse_ass(
    content: str, lang_hint: str = "auto", *, original_style: dict[str, Any] | None = None,
    warnings: list[str] | None = None,
) -> list[dict[str, Any]]:
    content = content.replace("\r\n", "\n").replace("\r", "\n")
    section = ""
    play_res_x = 0.0
    play_res_y = 0.0
    style_fields: list[str] = []
    style_rows_raw: list[dict[str, str]] = []
    style_lookup: dict[str, dict[str, str]] = {}
    samples = {"zh": Counter(), "en": Counter()}
    order_counts: Counter = Counter()
    matrix = "None"
    top_style_names: set[str] = set()
    top_right_style_names: set[str] = set()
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
            if align_val == "9":
                top_right_style_names.add(sname)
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

    for line_no, line in enumerate(content.split("\n"), 1):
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
            elif low.startswith("ycbcr matrix:"):
                matrix = stripped.split(":", 1)[1].strip() or "None"
            continue

        # Collect styles (Alignment, MarginV, and semantic style names for top/lyric/credits)
        if section in ("[v4+ styles]", "[v4 styles]", "[v4++ styles]"):
            if stripped.lower().startswith("format:"):
                style_fields = [f.strip().lower() for f in stripped.split(":", 1)[1].split(",")]
            elif stripped.lower().startswith("style:") and style_fields:
                sparts = [p.strip() for p in stripped.split(":", 1)[1].split(",")]
                style_row = dict(zip(style_fields, sparts))
                style_rows_raw.append(style_row)
                if original_style is not None and style_row.get("name") and style_row.get("fontname"):
                    style_lookup[style_row["name"].casefold()] = style_row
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
                warning = f"ASS 第 {line_no} 行缺少字段，无法可靠识别正文，请检查源文件。"
                if warnings is None:
                    raise ValueError(warning)
                warnings.append(warning)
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
            is_top_right = not explicit_bot_align and (
                style_used in top_right_style_names or bool(re.search(r"\\an9\b", text))
            )
            is_top = not explicit_bot_align and (
                is_top_right
                or style_used in top_style_names
                or bool(re.search(r"\\an[789]\b|\\a[567]\b", text))
                or pos_in_upper
            )

            zh, en = split_bilingual_lines(text, lang_hint=lang_hint)
            if lang_hint == "auto" and not (zh and en) and _ASS_JP_OR_EN_TRACK_RE.search(style_used):
                zh, en = "", en or zh
            if not zh and not en:
                continue

            is_lyric = (
                style_used in lyric_style_names
                or bool(_ASS_LYRIC_STYLE_RE.search(effect_used))
                or _has_music_symbol(zh)
                or _has_music_symbol(en)
            )
            is_credit = style_used in credit_style_names or (
                (bool(zh) ^ bool(en)) and is_credits_or_watermark(zh or en)
            )

            if original_style is not None and style_lookup and not (is_top or is_lyric or is_credit):
                leading = re.match(r"(?:\{[^}]*\})+", text.lstrip())
                tags = leading[0] if leading else ""
                reset = re.search(r"\\r([^\\}]+)", tags)
                main_style = reset[1].strip() if reset else style_used
                blur_tag = re.search(r"\\blur([0-9]+(?:\.[0-9]+)?)", tags) if r"\t(" not in tags else None
                blur = _ass_number(blur_tag[1], 0) if blur_tag else None
                margins = tuple(max(0, _ass_number(row.get(key), 0)) for key in ("marginl", "marginr", "marginv"))
                names = {"zh": main_style, "en": main_style}
                if zh and en:
                    first_line = clean_subtitle_tags(text).split("\n", 1)[0].strip()
                    foreign_first = first_line == en or (bool(first_line) and en.startswith(first_line + " "))
                    upper = "en" if foreign_first else "zh"
                    order_counts[f"{upper}_top"] += 1
                    inline_reset = re.search(r"\\[Nn]\s*\{\\r([^}\\]+)", text)
                    if inline_reset:
                        names["zh" if foreign_first else "en"] = inline_reset[1].strip()
                for lang, body in (("zh", zh), ("en", en)):
                    original = style_lookup.get(names[lang].casefold()) or style_lookup.get(style_used.casefold())
                    if body and original:
                        samples[lang][(original["name"], *margins, blur)] += 1

            ev_obj: dict[str, Any] = {
                "id": len(raw_events) + 1,
                "start_ms": start_ms,
                "end_ms": max(end_ms, start_ms + 10),
                "zh": zh,
                "en": en,
            }
            if is_top_right:
                ev_obj["pos"] = "top_right"
            elif is_top:
                ev_obj["pos"] = "top"
            if is_lyric and not is_credit:
                ev_obj["lyric"] = True
                if not is_top:
                    ev_obj["pos"] = "top_right"
            if is_credit:
                ev_obj["credit"] = True
            raw_events.append(ev_obj)

    if original_style is not None:
        original_style.update(_original_ass_style(style_lookup, samples, order_counts, play_res_x, play_res_y, matrix))
    raw_events = _collapse_ass_duplicate_events(raw_events, max_gap_ms=50)
    for ev in raw_events:
        ev["end_ms"] = max(int(ev["end_ms"]), int(ev["start_ms"]) + 500)
    raw_events.sort(key=lambda x: (x["start_ms"], x["end_ms"]))
    reindex_subtitles(raw_events)
    if lang_hint == "auto" and len(raw_events) >= 2:
        _reconcile_kanji_only_lines_in_japanese_track(raw_events)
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

    # Auto pair adjacent ZH + Foreign lines (English / Japanese / Korean / European / etc.)
    i = 0
    while i < len(lines):
        cur = lines[i]
        cur_zh = is_chinese_clean(cur)
        cur_for = is_foreign_clean(cur)
        if i + 1 < len(lines):
            nxt = lines[i + 1]
            nxt_zh = is_chinese_clean(nxt)
            nxt_for = is_foreign_clean(nxt)
            if mode == "alternating" or (cur_zh and nxt_for) or (cur_for and nxt_zh):
                zh = cur if cur_zh else nxt
                en = nxt if cur_zh else cur
                if mode == "alternating" and cur_zh == nxt_zh:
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

        zh, en = ("", cur) if (cur_for and not cur_zh) else (cur, "")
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
    if ext in (".srt", ".vtt", ".webvtt"):
        if lang_hint == "auto" and re.search(r"(?:^|[. _-])(?:ja|jp|jpn|japanese)$", path.stem, re.I):
            lang_hint = "ja"
        return parse_srt_or_vtt(content, lang_hint=lang_hint)
    # Fallback: check if content looks like SRT anyway
    if "-->" in content:
        return parse_srt_or_vtt(content, lang_hint=lang_hint)
    norm_hint = (lang_hint or "auto").strip().lower()
    mode = "zh_only" if norm_hint in ("zh", "zh-cn", "zh-tw") else ("en_only" if norm_hint != "auto" else "auto_pair")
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
_SDH_INLINE_TAG_COLON_RE = re.compile(
    r"((?:^|(?<=[.!?…\"'”’])\s+|(?:^|\s)-\s*))[\(\[][^)\]]{1,70}[\)\]]\s*:\s+",
    re.MULTILINE,
)
_SDH_SPEAKER_TOKEN = r"[A-Z][A-Z0-9.'\-]{0,18}"
_SDH_SPEAKER_TAIL_TOKEN = r"[A-Z0-9][A-Z0-9.'\-]{0,18}"
_SDH_SPEAKER_NAME = (
    r"(?=[A-Z0-9 .'\-&]*[A-Z]{2})"
    rf"(?:{_SDH_SPEAKER_TOKEN}(?:\s+(?:(?:and|&)\s+)?{_SDH_SPEAKER_TAIL_TOKEN}){{0,4}})"
    r"(?<!\.)"
)
# English CC/SDH ALLCAPS speaker prefixes like "TOSCA: ...", "BUCK : ...", "SWAT LEADER: ...",
# "GREG and SAMANTHA: ...", "- PAM: You okay?", or mid-line "Mama! GIRL: Fireworks!"
_SDH_SPEAKER_LEAD_RE = re.compile(
    rf"^\s*((?:-\s*)?){_SDH_SPEAKER_NAME}\s*:\s+",
    re.MULTILINE,
)
_SDH_SPEAKER_DASH_RE = re.compile(
    rf"((?:^|\s|(?<=[.!?…\"'”’\)\]]))\s*-\s*){_SDH_SPEAKER_NAME}\s*:\s+"
)
_SDH_SPEAKER_INLINE_RE = re.compile(
    rf"(?<=[.!?…\"'”’])\s+{_SDH_SPEAKER_NAME}\s*:\s+"
)
_SDH_DANGLING_COLON_LEAD_RE = re.compile(r"^(\s*(?:-\s*)?):\s+", re.MULTILINE)
_SDH_DANGLING_COLON_DASH_RE = re.compile(r"(\s-\s*):\s+")
_SDH_DANGLING_COLON_INLINE_RE = re.compile(r"(?<=[.!?…\"'”’])\s+:\s+")
_FOREIGN_LANG_PREFIX_RE = re.compile(r"^[（\(【\[].{1,8}语[）\)】\]]")
_ZH_SCENE_NOTE_RE = re.compile(r"^(?:[\(（【\[][^\)）】\]]{2,40}[\)）】\]]|《[^《》\n]{2,40}》)$")

_SDH_ACOUSTIC_EN_RE = re.compile(
    r"(?:^\s*[\"“][^\"”]+[\"”]\s+by\s+|\b(?:sigh\w*|grunt\w*|groan\w*|gasp\w*|pant\w*|laugh\w*|chuckl\w*|giggl\w*|snicker\w*|"
    r"sob\w*|cry|cries|crying|weep\w*|sniff\w*|snuffl\w*|snort\w*|cough\w*|throat|scream\w*|shriek\w*|"
    r"shout\w*|yell\w*|roar\w*|howl\w*|whisper\w*|murmur\w*|mutter\w*|mumbl\w*|stammer\w*|stutter\w*|"
    r"grumbl\w*|snarl\w*|mouthing|whimper\w*|whin\w*|snor\w*|sneez\w*|belch\w*|burp\w*|retch\w*|gagg\w*|chok\w*|"
    r"breath\w*|exhal\w*|inhal\w*|wheez\w*|yawn\w*|hiccup\w*|slurp\w*|gulp\w*|chew\w*|munch\w*|smack\w*|"
    r"clap\w*|applau\w*|cheer\w*|boo\w*|hiss\w*|whistl\w*|hum|hums|humming|sing|sings|singing|"
    r"music|song|melody|tune|lyric\w*|instrument\w*|piano|guitar|drum\w*|violin|playing|beat|"
    r"footstep\w*|door\w*|knock\w*|slam\w*|creak\w*|squeak\w*|click\w*|clack\w*|clatter\w*|"
    r"clink\w*|clank\w*|clang\w*|rattl\w*|jingl\w*|beep\w*|buzz\w*|ring\w*|bell\w*|chim\w*|siren\w*|alarm\w*|horn\w*|honk\w*|"
    r"engine\w*|tire\w*|screech\w*|skidd\w*|sputter\w*|brak\w*|gun\w*|shot\w*|explosi\w*|boom\w*|blast\w*|crash\w*|"
    r"smash\w*|shatter\w*|thud\w*|thump\w*|bang\w*|pop\w*|snap\w*|crack\w*|crackl\w*|crunch\w*|rumbl\w*|thunder\w*|"
    r"wind|rain\w*|storm\w*|water|splash\w*|drip\w*|rustl\w*|bark\w*|growl\w*|yelp\w*|yapp\w*|woof\w*|meow\w*|purr\w*|chirp\w*|squawk\w*|caw\w*|"
    r"chatter\w*|babbl\w*|bicker\w*|whoop\w*|holler\w*|bellow\w*|guffaw\w*|cackl\w*|titter\w*|snigger\w*|scoff\w*|huff\w*|puff\w*|"
    r"commotion|inaudible|indistinct|unintelligible|muffled|faint|distant|"
    r"ticking|tapping|typing|vibrat\w*|sizzl\w*|bubbl\w*|gurgl\w*|flush\w*|scuffl\w*|shuffl\w*|zipp\w*|unzip\w*|whoosh\w*|swish\w*|whirr\w*|"
    r"over\s+radio|over\s+pa|over\s+phone|narrat\w*|announc\w*|speaks?\s+in|speaking|"
    r"speaks?\s+(?:german|french|spanish|italian|russian|japanese|korean|chinese|mandarin|cantonese|arabic|hebrew|latin|yiddish|polish|dutch|swedish|portuguese|hindi|greek|turkish|vietnamese|thai|foreign)|"
    r"silence|pauses?|pausing|static|feedback|bleep\w*)\b)",
    re.IGNORECASE,
)
_SDH_ACOUSTIC_ZH_RE = re.compile(
    r"(?:音效|音乐|伴奏|歌声|掌声|笑声|轻笑|窃笑|嗤笑|咯咯笑|大笑|苦笑|冷笑|干笑|傻笑|"
    r"哭声|抽泣|啜泣|呜咽|哽咽|呻吟|哀鸣|哀嚎|惨叫|尖叫|大喊|喊叫|喊声|怒吼|低吼|咆哮|嘶吼|犬吠|狗叫|鸦叫|鸟叫|猪哼|"
    r"叹气|叹息|喘息|喘气|呼气|吸气|抽气|倒吸气|咳嗽|清嗓|喷嚏|打嗝|呵欠|啜饮|吞咽|"
    r"欢呼|鼓掌|口哨|嘀咕|嘟囔|低语|耳语|低声|闷哼|哼声|嘘声|语塞|结巴|躁动|发抖|"
    r"脚步声|敲门声|开门声|关门声|门把手|铃声|电话铃|警笛|喇叭|汽笛|枪声|上膛|爆炸声|雷声|雨声|风声|水声|嘈杂声|"
    r"卷片声|摔倒声|殴打声|鼓声|铃音|振动声|讲课声|交谈声|嬉闹声|谈话声|抓住.{1,8}的声音|"
    r"鼻歌|呼吸颤抖|颤抖的呼吸|切菜声|洗手声|擦萝卜声|手拍手|打拍子|众人安静下来|"
    r"倒地声|碰撞声|撞击声|碎裂声|吱呀|咔嗒|轰鸣|滴答|嗡嗡|沙沙|"
    r"(?:^|[\s、，])(?:笑|哭|嘘|喊|画外音|旁白)(?:$|[\s、，]))"
)


def _is_zh_inline_sdh_tag(tag_text: str) -> bool:
    """Return True if a bracketed tag inside a Chinese subtitle is an SDH sound/speaker tag."""
    if _has_music_symbol(tag_text) or _FOREIGN_LANG_PREFIX_RE.match(tag_text):
        return False
    inner = tag_text[1:-1].strip()
    if not inner:
        return True
    if _SDH_ACOUSTIC_ZH_RE.search(inner):
        return True
    if re.search(r"(?:旁白|画外音|电话|广播|对讲机|无线电|声)$", inner):
        return True
    # Netflix/CC-style Chinese speaker or stage-direction tags in square brackets: [女人], [普鲁], [罗杰]
    if (
        tag_text.startswith("[")
        and tag_text.endswith("]")
        and has_cjk(inner)
        and len(inner) <= 12
        and not re.search(r"[\d。？！?!，,]", inner)
    ):
        return True
    return False
_CREDITS_ZH_RE = re.compile(
    r"(?:字幕组|压制组|译制组|翻译组|特效组|仅供[^。！？\n]{0,14}(?:交流|学习|试看)|"
    r"严禁(?:商用|转载|用于商业)|禁止(?:商用|用于商业)|商业用途|本字幕由|原创翻译|双语字幕制作|"
    r"关注(?:微信|公众号|微博)|(?:时间轴|压制|后期|校对|总监|监制|统筹|听译|片源|美工|特效)\s*[:：]\s*\S|"
    r"^\s*(?:字幕)?(?:翻译|译制|听译|校对|制作|轴|鸣谢)\s*[:：]\s*[^。！？?!\n]{1,36}$|"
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


_SDH_ACOUSTIC_JP_KO_RE = re.compile(
    r"(?:ため息|溜め息|笑い声|はしゃぎ声|泣き笑い|拍手|手拍子|足音|物音|音楽|歌声|泣き声|すすり泣き|"
    r"せき込|咳払い|くしゃみ|歓声|悲鳴|叫び声|怒鳴り声|ざわめき|どよめき|ノック|"
    r"銃声|爆発音|雷鳴|雨音|風音|着信音|振動音|サイレン|クラクション|息切れ|吐息|呻き声|うめき声|話し声|"
    r"開閉音|チャイム|息遣い|講義の声|ぶ声$|声が続く$|の音がやむ$|"
    r"の音$|[ぁ-ゖ]音$|"
    r"^(?:せき|咳|苦笑|失笑|口々に|荒い息|震える息|静まり返る)$|"
    r"한숨|웃음|미소|박수|발소리|발자국|음악|노래|울음|흐느낌|기침|재채기|환호|비명|외침|"
    r"웅성|문\s*닫|문\s*여|노크|총성|폭발|천둥|빗소리|바람\s*소리|전화|벨\s*소리|사이렌|경적|신음|숨소리|효과음)"
)

_CJK_SDH_TAG_RE = re.compile(r"（[^（）\n]{0,70}）|\([^()\n]{0,70}\)|【[^【】\n]{0,70}】|\[[^\[\]\n]{0,70}\]")
_SDH_SOURCE_NOTE_RE = re.compile(r"^(?:電話|手机|手機|スマホ|广播|廣播|ラジオ)(?:\s*[:：]|$)")
_SDH_PERSON_VOICE_RE = re.compile(r"(?:\s*[:：]?\s*(?:小声(?:で)?|の声|的声音))$")
_SDH_PERSON_NAME_RE = re.compile(
    r"(?:[\u3400-\u9fff]{1,8}[ぁ-ゖァ-ヺー]{0,6}(?:の[父母兄姉弟妹])?|[ァ-ヺー]{2,12}|おばば)"
    r"(?:[・･·](?:[\u3400-\u9fff]{1,8}[ぁ-ゖァ-ヺー]{0,6}|[ァ-ヺー]{2,12}))*"
)
_SDH_SCENE_LABEL_RE = re.compile(
    r"(?:東京|大阪|京都|北海道|日本|回想|翌日|前日|昨夜|現[在地]|当時|今朝|放課後|"
    r"东京|现在|現場|现场|旁白|[年前天](?:後|后|前)$|[駅校港区館店室邸線市町]$)"
)
_SDH_PLACE_LABEL_RE = re.compile(r"[\u3400-\u9fffぁ-ゖァ-ヺー]{1,20}(?:駅|校|館|店|室|邸|区|市|町)")


def _is_cjk_sound_tag(inner: str) -> bool:
    if (
        _SDH_SOURCE_NOTE_RE.match(inner)
        or _FOREIGN_LANG_PREFIX_RE.match(f"（{inner}）")
        or _SDH_PLACE_LABEL_RE.fullmatch(inner)
    ):
        return False
    return bool(_SDH_ACOUSTIC_ZH_RE.search(inner) or _SDH_ACOUSTIC_JP_KO_RE.search(inner))


def _sdh_person_tag(inner: str) -> str:
    if _SDH_SOURCE_NOTE_RE.match(inner):
        return ""
    name = _SDH_PERSON_VOICE_RE.sub("", inner).strip()
    if not _SDH_PERSON_NAME_RE.fullmatch(name) or _SDH_SCENE_LABEL_RE.search(name) or _is_cjk_sound_tag(inner):
        return ""
    if _SDH_SOURCE_NOTE_RE.match(name) or name.endswith(("語", "语", "弁", "方言")):
        return ""
    if len(name) == 1 and name not in "父母兄姉弟妹男女子":
        return ""
    return name


def _sdh_speaker_prefixes(text: str) -> dict[int, str]:
    """Scan the text outside tags once, keeping original character offsets."""
    prefixes = {}
    offset = 0
    for line in text.split("\n"):
        last = 0
        tail = ""
        pending = []
        for match in _CJK_SDH_TAG_RE.finditer(line):
            gap = line[last:match.start()]
            if any(c.isalnum() for c in gap):
                prefixes.update(pending)
                pending.clear()
            if gap:
                tail = (tail + gap).rstrip()[-2:] + (" " if gap[-1].isspace() else "")
            before = tail.rstrip()
            if not before or re.search(r"[。！？!?…]$|(?:^|\s)[-－–—]$", before):
                pending.append((offset + match.start(), match[0][1:-1].strip()))
            last = match.end()
        if pending and any(c.isalnum() for c in line[last:]):
            prefixes.update(pending)
        offset += len(line) + 1
    return prefixes


def _sdh_speaker_prefix_names(text: str) -> list[str]:
    return [_sdh_person_tag(name) for name in _sdh_speaker_prefixes(text).values()]


def _japanese_sdh_speakers(subtitles: list[dict[str, Any]]) -> set[str]:
    if detect_foreign_track_lang(subtitles) != "ja":
        return set()
    speakers: set[str] = set()
    for row in subtitles:
        if _is_top_pos(row) or row.get("credit") or row.get("motion") or row.get("lyric"):
            continue
        foreign = (row.get("en") or "").strip()
        tags = _sdh_speaker_prefix_names(foreign)
        speakers.update(filter(None, tags))
        if any(tags):
            mandarin = (row.get("zh") or "").strip()
            tags_zh = _sdh_speaker_prefix_names(mandarin)
            if len(tags) == len(tags_zh):
                speakers.update(z for j, z in zip(tags, tags_zh) if j and z)
    return speakers


def is_sdh_sound_cue(text: str) -> bool:
    """
    Identify acoustic/hearing-impaired SDH cues like '(sighs)', '[door slams]', '（ため息）', '[한숨]', '♪'
    that have NO spoken translation, while returning False for genuine on-screen title/location cards
    like '[Three Years Later]', '（三年后）', '[서울역]', or '（東京）' so those can still pair across languages!
    """
    t = (text or "").strip()
    if not t:
        return False
    if re.fullmatch(r"[\s♪♫♬\-\–\—]+", t):
        return True
    if not _SDH_FULL_LINE_RE.match(t):
        return False

    if not re.fullmatch(r"[\s♪♫♬\-–—]*", _CJK_SDH_TAG_RE.sub("", t)):
        return False
    return all(_is_sdh_sound_tag(m[0][1:-1].strip()) for m in _CJK_SDH_TAG_RE.finditer(t))


def _is_sdh_sound_tag(inner: str) -> bool:
    if not inner:
        return True
    if _is_cjk_sound_tag(inner):
        return True
    if has_jp_kana(inner) or has_hangul(inner):
        return False
    if has_cjk(inner):
        return False
    if _SDH_ACOUSTIC_EN_RE.search(inner):
        return True
    # Lowercase-only bicameral parentheticals like '(softly)', '[hesitates]', '(soupir)' are stage directions,
    # whereas capitalized cards like '[Three Years Later]' or '[London, 1940]' are on-screen signs!
    if re.search(r"\d", inner):
        return False
    has_bicameral = any(ch.isalpha() and ch.upper() != ch.lower() for ch in inner)
    return has_bicameral and inner == inner.lower()


def is_credits_or_watermark(text: str) -> bool:
    """Detect fansub credits, watermarks, or non-dialogue disclaimers without false positives on dialogue."""
    t = (text or "").strip()
    if not t:
        return False
    return bool(_CREDITS_ZH_RE.search(t) or _CREDITS_EN_RE.search(t))


def is_foreign_lang_annotated(zh_text: str) -> bool:
    return bool(_FOREIGN_LANG_PREFIX_RE.search((zh_text or "").strip()))


def _is_zh_scene_note(text: str) -> bool:
    """Detect parenthesized Chinese on-screen scene/location notes like '(韦斯特蒙社区医院)'."""
    t = (text or "").strip()
    return bool(t and _ZH_SCENE_NOTE_RE.match(t) and has_cjk(t) and not _FOREIGN_LANG_PREFIX_RE.match(t))


_EN_TITLE_ABBR_END_RE = re.compile(
    r"(?:\b(?:mr|mrs|ms|dr|st|mt|jr|sr|inc|ltd|co|corp|no|ch|pt|vol|dept|ave|blvd|rd|ln|vs|etc)\.|(?:a|p)\.m\.)$",
    re.IGNORECASE,
)
_EN_INITIAL_END_RE = re.compile(r"(?<![A-Za-z])[A-Z]\.$")
_EN_TITLE_MINOR_WORDS = frozenset({
    "a", "an", "and", "as", "at", "but", "by", "for", "from",
    "in", "into", "nor", "of", "on", "or", "over", "per", "the", "to", "up", "via", "vs", "with",
})


def _is_en_spoken_dialogue_not_note(text: str) -> bool:
    """True when English text looks like normal spoken dialogue rather than a bracketed/title-case card."""
    t = (text or "").strip()
    if not t or re.fullmatch(r"[\(\[][^)\]]+[\)\]]", t):
        return False
    # Leading speaker dash (e.g. '- Good luck.') is always spoken dialogue
    if re.match(r"^\s*-\s+\S", t):
        return True
    words = re.findall(r"[A-Za-z][A-Za-z']*", t)
    if not words:
        return False
    # Quoted Title Case card (e.g. '"Take the Money and Run."', '“Pulp Fiction.”') is a title card, not spoken dialogue
    if len(t) >= 4 and ((t[0] == '"' and t[-1] == '"') or (t[0] == "“" and t[-1] == "”")):
        inner = t[1:-1].strip().rstrip(".")
        inner_words = re.findall(r"[A-Za-z][A-Za-z']*", inner)
        if len(inner_words) >= 2 and all(
            (w[0].isupper() or w.lower() in _EN_TITLE_MINOR_WORDS) for w in inner_words
        ):
            return False
    stripped_end = t.rstrip("\"'”’)]}")
    has_terminal_punct = stripped_end.endswith((".", "?", "!", "…", "--", "—")) and not (
        _EN_TITLE_ABBR_END_RE.search(stripped_end) or _EN_INITIAL_END_RE.search(stripped_end)
    )
    # Short or normal spoken utterances with terminal sentence punctuation (e.g. 'Good luck.',
    # 'Wait.', 'Thank you.', 'What?', 'Shut up!') are spoken dialogue, NOT title/location cards
    # (which are Title Case / ALL CAPS without terminal punctuation, or end in abbreviations like 'St.' / 'a.m.').
    if has_terminal_punct and any("a" <= ch <= "z" for ch in stripped_end):
        return True
    lower_words = [w for w in words if w.islower()]
    if len(words) >= 3 and len(lower_words) >= 2:
        # Exclude pure Title Case cards like 'Take the Money and Run' (where only minor
        # articles/prepositions/conjunctions are lowercase and there is no terminal punctuation).
        lower_content = [w for w in lower_words if w not in _EN_TITLE_MINOR_WORDS]
        if lower_content:
            return True
    return False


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

    # Never pair a standalone pure-SDH sound cue with normal spoken dialogue in the other language,
    # regardless of how short the spoken line is (e.g. '[低吼]' vs 'Uh... Hello.', '[急促敲门声]' vs 'Alexei,').
    if len(cn_slice) == 1 and is_sdh_sound_cue(cn_slice[0].get("zh", "")):
        en_joined = " ".join((x.get("en") or "").strip() for x in en_slice).strip()
        if en_joined and not is_pure_sdh_noise(en_joined):
            return 0
    if len(en_slice) == 1 and is_sdh_sound_cue(en_slice[0].get("en", "")):
        zh_joined = " ".join((x.get("zh") or "").strip() for x in cn_slice).strip()
        if zh_joined and not is_pure_sdh_noise(zh_joined):
            return 0

    # Never pair a standalone parenthesized Chinese scene/location card like '(警监办公室 杰西卡·科尔特斯)'
    # with normal spoken English dialogue or promoted cross-plane lyrics.
    has_cross_lyric = any(x.get("_cross_lyric") for x in cn_slice) or any(x.get("_cross_lyric") for x in en_slice)
    if len(cn_slice) == 1 and _is_zh_scene_note(cn_slice[0].get("zh", "")):
        if has_cross_lyric:
            return 0
        en_joined = " ".join((x.get("en") or "").strip() for x in en_slice).strip()
        if _is_en_spoken_dialogue_not_note(en_joined):
            return 0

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
        expanded_gap_only = False
        if overlap > 0:
            span = max(1, max(c_e, e_e) - min(c_s, e_s))
            iou_bonus = int(round((overlap / span) * 4_000))
            base = 10_000 + overlap * 2 + iou_bonus - int(round((start_diff + end_diff) * 0.8))
        elif mid_dist <= tol:
            base = int(round(4_500 * (1.0 - mid_dist / max(1.0, tol + 1.0)) - (start_diff + end_diff) * 0.3))
        elif (cn_slice[0].get("_expanded_from") or en_slice[0].get("_expanded_from")) and (-overlap) <= tol:
            expanded_gap_only = True
            base = 0
        else:
            return 0
    else:
        expanded_gap_only = False
        # Multi-cue group (1:2, 2:1, 1:3, 3:1), allowed only in align_mode == 'time'
        if align_mode != "time" or (len(cn_slice) > 1 and len(en_slice) > 1):
            return 0
        big = cn_slice[0] if len(cn_slice) == 1 else en_slice[0]
        subs = en_slice if len(cn_slice) == 1 else cn_slice
        b_s, b_e = int(big["start_ms"]), int(big["end_ms"])

        # 0) Never stitch ♪/♫ background music cues together with non-music spoken dialogue cues!
        # Cross-plane lyrics (where one track has top_right ♪ and the other has bottom lyric text
        # without ♪) may only group together with other cross-plane lyrics, never mixed with spoken cues.
        sub_cross = [bool(s.get("_cross_lyric")) for s in subs]
        big_cross = bool(big.get("_cross_lyric"))
        if any(sub_cross) and not all(sub_cross):
            return 0
        sub_music = [bool(s.get("lyric") or re.search(r"[♪♫♬]", f"{s.get('zh', '')} {s.get('en', '')}")) for s in subs]
        big_music = bool(big.get("lyric") or re.search(r"[♪♫♬]", f"{big.get('zh', '')} {big.get('en', '')}"))
        if not (all(sub_cross) or big_cross):
            if any(sub_music) and (not all(sub_music) or not big_music):
                return 0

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

        exp_ids = [s.get("_expanded_from") for s in subs]
        remerging_expanded_turns = exp_ids[0] is not None and all(eid == exp_ids[0] for eid in exp_ids)
        multi_bonus = 0 if remerging_expanded_turns else 3_500 * (len(subs) - 1)
        span = max(1, max(c_e, e_e) - min(c_s, e_s))
        iou_bonus = int(round((max(0, overlap) / span) * 4_000))
        base = (
            10_000
            + max(0, overlap) * 2
            + iou_bonus
            - int(round((start_diff + end_diff) * 0.8))
            + multi_bonus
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

    if align_mode != "time":
        zh_nums = set(re.findall(r"\d+", zh_txt))
        en_nums = set(re.findall(r"\d+", en_txt))
        if zh_nums and (zh_nums & en_nums):
            base += 1_200
    else:
        sem_delta, sem_bad = _fast_bilingual_semantic_score(zh_txt, en_txt)
        if (
            len(cn_slice) == 1
            and len(en_slice) == 1
            and overlap <= 0
            and (cn_slice[0].get("_expanded_from") or en_slice[0].get("_expanded_from"))
        ):
            gap = -overlap
            if gap <= tol and not sem_bad and sem_delta >= 950:
                base = max(base, int(round(7_500 * (1.0 - gap / max(1.0, tol + 1.0)))))
            elif expanded_gap_only:
                return 0
        base += sem_delta
        # Slight tie-breaker favoring same-plane spoken pairing over cross-plane lyric stealing
        # when both have identical timing & zero semantic preference.
        if has_cross_lyric and sem_delta <= 0:
            base -= 450

    return max(1, base) if base > 0 else 0


_FAST_EN_ZH_LEXICON: dict[str, tuple[str, ...]] = {
    "yeah": ("对", "是", "嗯", "没错", "好", "行", "耶"),
    "yes": ("对", "是", "好", "没错", "行", "嗯"),
    "yep": ("对", "是", "嗯", "没错"),
    "okay": ("好", "行", "可以", "没问题", "吧"),
    "ok": ("好", "行", "可以", "没问题"),
    "alright": ("好", "行", "没事", "可以"),
    "right": ("对", "没错", "是", "右", "好"),
    "sure": ("当然", "好", "确定", "行", "肯定"),
    "no": ("不", "没", "别", "否"),
    "nope": ("不", "没"),
    "not": ("不", "没", "别", "非"),
    "never": ("从不", "绝不", "永远不", "没", "别"),
    "nothing": ("没什么", "什么都没", "没有", "无"),
    "what": ("什么", "啥", "怎么"),
    "why": ("为什么", "干嘛", "怎么", "凭什么"),
    "how": ("怎么", "如何", "多少", "多"),
    "who": ("谁",),
    "where": ("哪",),
    "when": ("什么时候", "何时", "当"),
    "really": ("真的", "确实", "实在", "真"),
    "sorry": ("抱歉", "对不起", "不好意思"),
    "apologize": ("抱歉", "道歉"),
    "apologies": ("抱歉", "道歉"),
    "thanks": ("谢",),
    "thank": ("谢",),
    "please": ("请", "拜托", "求"),
    "hi": ("嗨", "你好", "早"),
    "hey": ("嘿", "嗨", "喂", "早"),
    "hello": ("你好", "喂", "嗨"),
    "morning": ("早", "上午"),
    "bye": ("再见", "拜拜"),
    "goodbye": ("再见", "拜拜"),
    "wait": ("等", "慢着"),
    "stop": ("停", "别", "住手"),
    "look": ("看", "瞧"),
    "see": ("看", "见", "明白"),
    "watch": ("看", "小心", "手表"),
    "listen": ("听",),
    "hear": ("听",),
    "know": ("知道", "认识", "了解", "懂"),
    "think": ("觉得", "想", "认为", "以为"),
    "thought": ("想", "以为", "觉得", "认为"),
    "want": ("想", "要"),
    "need": ("需要", "得", "必须"),
    "love": ("爱", "喜欢"),
    "like": ("喜欢", "像"),
    "hate": ("恨", "讨厌"),
    "help": ("帮", "救"),
    "believe": ("信", "相信"),
    "trust": ("信任", "相信", "信"),
    "remember": ("记得", "记住"),
    "forget": ("忘",),
    "forgot": ("忘",),
    "tell": ("告诉", "说"),
    "told": ("告诉", "说"),
    "say": ("说",),
    "said": ("说",),
    "talk": ("聊", "谈", "说"),
    "talking": ("聊", "谈", "说"),
    "liar": ("骗子", "撒谎", "说谎"),
    "lie": ("谎", "撒谎", "说谎", "骗"),
    "lying": ("撒谎", "说谎", "骗"),
    "lied": ("撒谎", "说谎", "骗"),
    "truth": ("真相", "实话", "真话"),
    "honest": ("诚实", "真诚", "老实"),
    "dad": ("爸", "老爸", "父亲"),
    "daddy": ("爸", "老爸"),
    "father": ("爸", "父亲"),
    "mom": ("妈", "老妈", "母亲"),
    "mommy": ("妈", "老妈"),
    "mother": ("妈", "母亲"),
    "grandpa": ("外公", "爷爷"),
    "grandfather": ("外公", "爷爷"),
    "son": ("儿子",),
    "daughter": ("女儿",),
    "brother": ("弟", "哥", "兄弟"),
    "sister": ("姐", "妹"),
    "family": ("家",),
    "friend": ("朋友",),
    "friends": ("朋友",),
    "girlfriend": ("女友", "女朋友"),
    "boyfriend": ("男友", "男朋友"),
    "wife": ("妻子", "老婆"),
    "husband": ("丈夫", "老公"),
    "baby": ("宝贝", "宝宝", "孩子", "亲爱的"),
    "honey": ("亲爱的", "宝贝"),
    "sweetheart": ("亲爱的", "甜心", "宝贝"),
    "party": ("派对", "聚会"),
    "birthday": ("生日", "大寿"),
    "dinner": ("晚宴", "晚餐", "晚饭"),
    "cake": ("蛋糕",),
    "flight": ("飞机", "航班"),
    "airport": ("机场",),
    "bathroom": ("浴室", "洗手间", "厕所"),
    "restroom": ("洗手间", "厕所"),
    "lavatory": ("洗手间", "厕所"),
    "wallet": ("钱包",),
    "pocket": ("口袋",),
    "pockets": ("口袋",),
    "bag": ("包",),
    "purse": ("包",),
    "phone": ("电话", "手机"),
    "call": ("打", "叫", "电话", "呼叫"),
    "car": ("车",),
    "house": ("房子", "家"),
    "home": ("家",),
    "room": ("房间", "屋"),
    "money": ("钱",),
    "free": ("免费", "空", "自由"),
    "joke": ("玩笑",),
    "kidding": ("玩笑", "逗"),
    "funny": ("好笑", "有趣", "有意思"),
    "crazy": ("疯", "离谱"),
    "weird": ("怪", "奇怪"),
    "cool": ("酷", "好", "行", "不错"),
    "great": ("太好了", "棒", "不错", "好", "很"),
    "awesome": ("棒", "厉害", "太好了"),
    "wonderful": ("精彩", "太棒", "美好", "太好了"),
    "amazing": ("厉害", "太棒", "惊人", "了不起", "太好了"),
    "perfect": ("完美", "太好了", "正好", "极好"),
    "nice": ("不错", "好", "高兴"),
    "good": ("好", "不错"),
    "bad": ("坏", "糟", "不好"),
    "fine": ("没事", "好", "行"),
    "god": ("天啊", "天呐", "上帝"),
    "jesus": ("天啊", "天呐", "耶稣"),
    "hell": ("见鬼", "地狱", "到底"),
    "damn": ("该死", "可恶"),
    "shit": ("糟了", "该死", "狗屎", "操"),
    "fuck": ("操", "他妈", "见鬼"),
    "worry": ("担心", "别急"),
    "worried": ("担心", "慌"),
    "afraid": ("怕", "害怕"),
    "scared": ("怕", "害怕"),
    "happy": ("开心", "高兴", "快乐"),
    "upset": ("难过", "生气", "不高兴"),
    "angry": ("生气", "愤怒"),
    "sorry": ("抱歉", "对不起", "不好意思"),
    "leave": ("走", "离开"),
    "stay": ("留", "待"),
    "come": ("来",),
    "go": ("去", "走"),
    "back": ("回", "后"),
    "here": ("这",),
    "there": ("那",),
    "today": ("今天",),
    "tonight": ("今晚",),
    "tomorrow": ("明天",),
    "yesterday": ("昨天",),
    "weekend": ("周末",),
    "sunday": ("周日", "星期天"),
    "now": ("现在", "立刻", "马上"),
    "please": ("请", "拜托"),
    "search": ("搜", "查"),
    "needle": ("针", "注射器"),
    "knife": ("刀",),
    "doctor": ("医生",),
    "hospital": ("医院",),
    "dog": ("狗",),
    "ring": ("戒指", "响"),
    "marry": ("结婚", "嫁", "娶"),
    "wedding": ("婚礼",),
    "proposal": ("求婚",),
    "propose": ("求婚",),
    "story": ("故事", "事"),
    "secret": ("秘密", "保密"),
    "promise": ("保证", "答应"),
    "game": ("游戏", "比赛"),
    "win": ("赢",),
    "lose": ("输", "失去"),
    "gift": ("礼物",),
    "present": ("礼物",),
    "time": ("时间", "次", "时候"),
    "work": ("工作", "用", "行"),
    "job": ("工作",),
    "name": ("名字", "叫"),
    "man": ("男", "哥们", "伙计", "老兄", "天"),
    "guy": ("家伙", "人", "男"),
    "guys": ("各位", "大家", "你们", "家伙"),
    "person": ("人",),
    "people": ("人",),
    "kid": ("孩子", "小孩"),
    "kids": ("孩子", "小孩"),
    "water": ("水",),
    "mr": ("先生",),
    "mrs": ("太太", "夫人", "女士"),
    "ms": ("女士", "小姐"),
    "sir": ("先生", "长官"),
    "ma'am": ("女士", "夫人"),
    "fire": ("火", "开火", "解雇"),
    "flame": ("火", "火焰"),
    "burn": ("烧", "烫"),
    "drug": ("毒", "药"),
    "meth": ("冰毒",),
    "birth": ("避孕", "生", "出生"),
    "control": ("控制", "避孕"),
    "smart": ("聪明", "机灵"),
    "sore": ("疼", "痛", "酸痛"),
    "hurt": ("疼", "痛", "伤"),
    "pain": ("痛", "疼"),
    "worth": ("值", "值得"),
    "drink": ("喝", "酒", "饮料"),
    "eat": ("吃",),
    "food": ("食物", "吃", "菜"),
    "dish": ("菜", "盘"),
    "cook": ("做", "煮", "厨"),
    "steak": ("牛排",),
    "choke": ("噎", "掐"),
    "choking": ("噎", "掐"),
    "die": ("死",),
    "dead": ("死",),
    "kill": ("杀", "弄死"),
    "gun": ("枪",),
    "shoot": ("开枪", "射"),
    "police": ("警察", "警"),
    "cop": ("警察",),
    "president": ("总统",),
    "bomb": ("炸弹",),
    "minute": ("分钟", "分"),
    "hour": ("小时", "点"),
    "second": ("秒", "第二"),
    "day": ("天", "日"),
    "week": ("周", "星期"),
    "month": ("月",),
    "year": ("年", "岁"),
    "dollar": ("美元", "块", "钱"),
    "credit": ("信用",),
    "card": ("卡",),
    "laundry": ("洗", "洗衣"),
    "wash": ("洗",),
    "excuse": ("借过", "不好意思", "借口"),
    "move": ("动", "挪", "搬", "进展"),
    "fast": ("快",),
    "quick": ("快",),
    "slow": ("慢",),
    "big": ("大",),
    "small": ("小",),
    "little": ("小", "一点", "简单"),
    "new": ("新",),
    "old": ("老", "旧"),
    "open": ("开", "打开"),
    "close": ("关", "近"),
    "touch": ("碰", "摸"),
    "start": ("开始",),
    "run": ("跑",),
    "walk": ("走",),
    "sit": ("坐",),
    "seat": ("座", "坐"),
    "stand": ("站",),
    "there": ("那", "这儿", "这里"),
    "here": ("这儿", "这里", "这"),
    "going": ("去", "走"),
    "shut": ("闭", "关"),
    "excited": ("激动", "兴奋"),
    "single": ("单身", "单个", "唯一"),
    "grandmother": ("奶奶", "外婆"),
    "grandma": ("奶奶", "外婆"),
    "sleep": ("睡",),
    "wake": ("醒",),
    "cry": ("哭",),
    "laugh": ("笑",),
    "smile": ("笑",),
    "sing": ("唱",),
    "enough": ("够",),
    "more": ("多", "更"),
    "less": ("少",),
    "always": ("总", "一直"),
    "still": ("还", "依然"),
    "already": ("已经",),
    "soon": ("很快", "迟早", "马上"),
    "eventually": ("迟早", "最终"),
    "maybe": ("也许", "可能", "大概"),
    "perhaps": ("也许", "可能"),
    "probably": ("大概", "可能"),
    "definitely": ("绝对", "一定", "肯定"),
    "absolutely": ("绝对", "当然", "肯定"),
    "actually": ("其实", "实际上", "真的"),
    "course": ("当然", "应该"),
    "problem": ("问题",),
    "question": ("问题", "问"),
    "answer": ("回答", "答案"),
    "idea": ("主意", "想法"),
    "plan": ("计划", "打算", "规划"),
    "deal": ("交易", "成交", "事"),
    "bet": ("赌", "打赌", "肯定"),
    "try": ("试",),
    "find": ("找", "发现"),
    "found": ("找", "发现"),
    "lost": ("丢", "输", "迷路"),
    "keep": ("留", "保", "继续"),
    "give": ("给", "送"),
    "gave": ("给", "送"),
    "take": ("拿", "带", "花"),
    "took": ("拿", "带"),
    "bring": ("带",),
    "brought": ("带",),
    "buy": ("买",),
    "bought": ("买",),
    "pay": ("付", "买单"),
    "paid": ("付",),
    "cost": ("花", "要", "代价"),
    "meet": ("见", "认识", "会面"),
    "met": ("见", "认识"),
    "ask": ("问", "请"),
    "feel": ("觉得", "感觉"),
    "felt": ("觉得", "感觉"),
    "mean": ("意思", "意思是"),
    "meant": ("意思",),
    "understand": ("明白", "懂", "理解"),
    "understood": ("明白", "懂", "理解"),
    "get": ("懂", "明白", "拿", "到", "搞"),
    "got": ("懂", "明白", "拿", "到", "有"),
    "chat": ("聊",),
    "chatted": ("聊",),
    "tour": ("参观",),
    "follow": ("跟", "来"),
    "beautiful": ("美", "漂亮", "好"),
    "beaut": ("美", "漂亮"),
    "pretty": ("漂亮", "挺", "美"),
    "sweet": ("善良", "甜", "贴心"),
    "wrong": ("错", "不对"),
    "different": ("不一样", "不同"),
    "same": ("同一", "一样", "同"),
    "together": ("一起",),
    "alone": ("独自", "一个人", "单独"),
    "everyone": ("大家", "所有人", "每个人"),
    "everybody": ("大家", "所有人", "各位"),
    "nobody": ("没人", "没有人"),
    "someone": ("有人",),
    "somebody": ("有人",),
    "everything": ("一切", "所有"),
    "anything": ("任何", "什么"),
    "something": ("东西", "事", "什么"),
    "ridiculous": ("荒唐", "离谱", "可笑"),
    "frustrating": ("崩溃", "抓狂", "郁闷"),
    "impressive": ("厉害", "了不起"),
    "luck": ("运气", "好运", "运", "找到", "幸运"),
    "lucky": ("幸运", "好运", "运气"),
    "seriously": ("认真", "真的", "严肃"),
    "crazy": ("疯", "离谱", "巧", "夸张", "不可思议"),
    "seen": ("见", "看"),
    "saw": ("见", "看"),
    "went": ("去", "走"),
    "came": ("来",),
    "made": ("做", "弄", "让"),
    "make": ("做", "弄", "让"),
    "did": ("做", "了"),
    "done": ("完", "好了", "够"),
    "sure": ("当然", "好", "确定", "行", "肯定", "没问题"),
    "i": ("我",),
    "i'm": ("我",),
    "i'll": ("我",),
    "i've": ("我",),
    "i'd": ("我",),
    "my": ("我",),
    "me": ("我",),
    "you": ("你", "您"),
    "you're": ("你", "您"),
    "you'll": ("你", "您"),
    "you've": ("你", "您"),
    "your": ("你", "您"),
    "we": ("我们", "咱们"),
    "we're": ("我们", "咱们"),
    "we'll": ("我们", "咱们"),
    "we've": ("我们", "咱们"),
    "our": ("我们", "咱们"),
    "he": ("他",),
    "he's": ("他",),
    "she": ("她",),
    "she's": ("她",),
    "they": ("他们", "她们", "它们"),
    "they're": ("他们", "她们"),
    "don't": ("不", "别", "没"),
    "doesn't": ("不", "没"),
    "didn't": ("没", "没有", "不"),
    "can't": ("不能", "无法", "不", "没法"),
    "won't": ("不会", "不"),
    "isn't": ("不是", "不"),
    "aren't": ("不是", "不"),
    "wasn't": ("没", "不是"),
    "weren't": ("没", "不是"),
}

_EN_NUM_WORDS: dict[str, int] = {
    "zero": 0, "one": 1, "two": 2, "three": 3, "four": 4, "five": 5,
    "six": 6, "seven": 7, "eight": 8, "nine": 9, "ten": 10,
    "eleven": 11, "twelve": 12, "thirteen": 13, "fourteen": 14, "fifteen": 15,
    "sixteen": 16, "seventeen": 17, "eighteen": 18, "nineteen": 19,
    "twenty": 20, "thirty": 30, "forty": 40, "fifty": 50,
    "sixty": 60, "seventy": 70, "eighty": 80, "ninety": 90,
}
_EN_SCALE_WORDS: dict[str, int] = {
    "hundred": 100, "thousand": 1_000, "million": 1_000_000, "billion": 1_000_000_000,
}
_ZH_DIGIT_MAP: dict[str, int] = {
    "零": 0, "〇": 0, "一": 1, "二": 2, "两": 2, "三": 3, "四": 4,
    "五": 5, "六": 6, "七": 7, "八": 8, "九": 9,
}
_ZH_UNIT_MAP: dict[str, int] = {"十": 10, "百": 100, "千": 1_000, "万": 10_000, "亿": 100_000_000}
_ZH_IDIOM_NUM_RE = re.compile(
    r"(?<![零〇一二两三四五六七八九十百千万亿])"
    r"(?:一下|一起|一直|一样|一定|一点|一般|一切|一些|一边|一会儿?|万一|千万|十分(?!钟)|非常|不一|唯一)"
)
_ARABIC_WITH_SCALE_RE = re.compile(
    r"(?<![A-Za-z0-9])(\d+(?:\.\d+)?)\s*(万亿|亿|万|千|百|billion|million|thousand|hundred|k\b)?",
    re.IGNORECASE,
)
_EN_UNITS = "|".join(w for w, v in _EN_NUM_WORDS.items() if 0 < v < 10)
_EN_TEENS = "|".join(w for w, v in _EN_NUM_WORDS.items() if v < 20)
_EN_TENS = "|".join(w for w, v in _EN_NUM_WORDS.items() if v >= 20)
_EN_TWO_DIGITS = rf"(?:(?:{_EN_TENS})(?:\s+(?:{_EN_UNITS}))?|{_EN_TEENS})"
_EN_HUNDREDS = rf"(?:a|{_EN_TWO_DIGITS})\s+hundred(?:\s+(?:and\s+)?{_EN_TWO_DIGITS})?"
_EN_WORD_NUM_RE = re.compile(
    rf"\b(?P<base>{_EN_HUNDREDS}|{_EN_TWO_DIGITS}|(?:half\s+)?a(?=\s+(?:thousand|million|billion)))"
    r"(?:(?P<half_before>\s+and\s+a\s+half)?\s+(?P<scale>thousand|million|billion)"
    r"(?P<half_after>\s+and\s+a\s+half)?)?\b"
)
_ZH_NUM_SEQ_RE = re.compile(r"[零〇一二两三四五六七八九十百千万亿]+")


def _parse_zh_numeral(seq: str) -> int | None:
    if not seq or all(c in "零〇" for c in seq):
        return 0 if seq else None
    # Years and codes are often read digit by digit, e.g. 二〇二六.
    if 3 <= len(seq) <= 16 and all(c in _ZH_DIGIT_MAP for c in seq):
        return int("".join(str(_ZH_DIGIT_MAP[c]) for c in seq))
    total = 0
    section = 0
    cur = 0
    for ch in seq:
        if ch in _ZH_DIGIT_MAP:
            cur = _ZH_DIGIT_MAP[ch]
        elif ch in ("十", "百", "千"):
            unit = _ZH_UNIT_MAP[ch]
            if cur == 0:
                cur = 1 if ch == "十" else 0
            section += cur * unit
            cur = 0
        elif ch in ("万", "亿"):
            unit = _ZH_UNIT_MAP[ch]
            section += cur
            if section == 0:
                section = 1
            total += section * unit
            section = 0
            cur = 0
    val = total + section + cur
    return val if val > 0 else None


_ZH_NUM_CHARS = frozenset("零〇一二两三四五六七八九十百千万亿")


def _extract_normalized_numbers(text: str, *, include_small: bool = False) -> set[int]:
    """
    Extract normalized integer quantities from Chinese or English text, unifying:
      - Arabic digits with commas & scales ('1,200' -> 1200, '1600万' & '$16 million' -> 16000000)
      - Spelled-out English number words ('ten' -> 10, 'twenty-five' -> 25, 'two million' -> 2000000)
      - Chinese numerals ('十' -> 10, '二十' -> 20, '七' -> 7) excluding idioms like '一下'/'一起'/'万一'
    """
    if not text:
        return set()
    nums: set[int] = set()
    min_val = 2 if include_small else 10

    has_digit = any("0" <= c <= "9" for c in text)
    if has_digit:
        cleaned = re.sub(r"(?<=\d),(?=\d{3}(?!\d))", "", text) if "," in text else text
        scale_mult = {
            "百": 100, "千": 1_000, "万": 10_000, "亿": 100_000_000, "万亿": 1_000_000_000_000,
            "hundred": 100, "thousand": 1_000, "million": 1_000_000, "billion": 1_000_000_000, "k": 1_000,
        }
        for m in _ARABIC_WITH_SCALE_RE.finditer(cleaned):
            raw_num, unit = m.group(1), (m.group(2) or "").strip().lower()
            try:
                fval = float(raw_num)
            except ValueError:
                continue
            mult = scale_mult.get(unit, 1)
            if not math.isfinite(fval * mult):
                continue
            val = int(round(fval * mult))
            if val >= min_val:
                nums.add(val)

    has_latin = any("A" <= c <= "Z" or "a" <= c <= "z" for c in text)
    if has_latin:
        for m in _EN_WORD_NUM_RE.finditer(text.lower().replace("-", " ")):
            val = 0
            for tok in m["base"].split():
                if tok in _EN_NUM_WORDS:
                    val += _EN_NUM_WORDS[tok]
                elif tok == "hundred":
                    val = max(1, val) * 100
            if m["scale"]:
                scale = _EN_SCALE_WORDS[m["scale"]]
                val = scale // 2 if m["base"].startswith("half") else max(1, val) * scale
                if m["half_before"] or m["half_after"]:
                    val += scale // 2
            if val >= min_val:
                nums.add(val)

    if any(c in _ZH_NUM_CHARS for c in text):
        # Units already consumed by an Arabic quantity are not extra numbers.
        remainder = _ARABIC_WITH_SCALE_RE.sub(" ", cleaned) if has_digit else text
        no_idioms = _ZH_IDIOM_NUM_RE.sub(" ", remainder)
        for m in _ZH_NUM_SEQ_RE.finditer(no_idioms):
            seq = m.group(0)
            if seq == "一":
                continue
            val = _parse_zh_numeral(seq)
            if val is not None and val >= min_val:
                nums.add(val)

    return nums


_SPOKEN_SCALE_RATIOS = frozenset({100, 1_000, 10_000, 1_000_000, 100_000_000, 1_000_000_000})


def _numbers_compatible(zh_nums: set[int], en_nums: set[int]) -> bool:
    """Return True if two non-empty normalized number sets agree (exact or spoken scale shorthand)."""
    if zh_nums & en_nums:
        return True
    for zn in zh_nums:
        for en in en_nums:
            hi, lo = (zn, en) if zn >= en else (en, zn)
            if lo > 0 and hi % lo == 0:
                q = hi // lo
                # Spoken shorthand: 'stay at 12' <-> '付1200', 'Maybe 400' <-> '也许四千亿'
                if q in _SPOKEN_SCALE_RATIOS:
                    if q != 100 or (11 <= lo <= 99):
                        return True
    return False


def _lookup_en_lexicon(word: str) -> tuple[str, ...] | None:
    """Look up `word` in `_FAST_EN_ZH_LEXICON` with lightweight English morphological stemming."""
    kws = _FAST_EN_ZH_LEXICON.get(word)
    if kws is not None or len(word) <= 3:
        return kws
    if word.endswith("ies") and len(word) > 4:
        kws = _FAST_EN_ZH_LEXICON.get(word[:-3] + "y")
        if kws is not None:
            return kws
    if word.endswith("iest") and len(word) > 5:
        kws = _FAST_EN_ZH_LEXICON.get(word[:-4] + "y")
        if kws is not None:
            return kws
    if word.endswith("ing") and len(word) > 5:
        for cand in (word[:-3], word[:-3] + "e", word[:-4] if word[-4] == word[-5] else ""):
            if cand and cand in _FAST_EN_ZH_LEXICON:
                return _FAST_EN_ZH_LEXICON[cand]
    if word.endswith("ed") and len(word) > 4:
        for cand in (word[:-2], word[:-1], word[:-3] if len(word) > 4 and word[-3] == word[-4] else ""):
            if cand and cand in _FAST_EN_ZH_LEXICON:
                return _FAST_EN_ZH_LEXICON[cand]
    if word.endswith("est") and len(word) > 5:
        for cand in (word[:-3], word[:-2]):
            if cand in _FAST_EN_ZH_LEXICON:
                return _FAST_EN_ZH_LEXICON[cand]
    if word.endswith("es") and len(word) > 4:
        kws = _FAST_EN_ZH_LEXICON.get(word[:-2])
        if kws is not None:
            return kws
    if word.endswith("s") and not word.endswith("ss"):
        kws = _FAST_EN_ZH_LEXICON.get(word[:-1])
        if kws is not None:
            return kws
    return None


_EN_WORD_RE = re.compile(r"[a-z]+(?:['-][a-z]+)*")
_BARE_AFFIRM_EN_WORDS = frozenset({
    "yeah", "yes", "yep", "ok", "okay", "right", "sure", "alright",
    "uh-huh", "mm-hmm", "of", "course",
})
_EVAL_POSITIVE_EN_WORDS = frozenset({
    "cool", "fine", "great", "good", "exact", "exactly",
    "definitely", "absolutely", "amazing", "wonderful", "awesome",
    "perfect", "fantastic", "brilliant", "incredible", "lovely",
    "terrific", "certainly", "totally", "indeed", "agreed", "deal", "glad",
})
_SHORT_AFFIRM_EN_WORDS = _BARE_AFFIRM_EN_WORDS | _EVAL_POSITIVE_EN_WORDS
_SHORT_NEG_EN_WORDS = frozenset({"no", "nope", "nah", "never"})
_SHORT_QUERY_EN_WORDS = frozenset({"what", "huh", "why", "how", "who", "where", "when", "really"})
_SHORT_GREET_EN_WORDS = frozenset({"hi", "hey", "hello"})
_SHORT_THANKS_EN_WORDS = frozenset({"thanks", "thank", "you"})
_SHORT_FILLER_EN_WORDS = frozenset({"oh", "ah", "uh", "um", "well", "so", "hey", "hi", "hmm", "mm", "aw", "ew", "whoa", "wow", "man", "all", "ooh"})
_BARE_AFFIRM_ZH_RE = re.compile(
    r"^(?:对|是的|是啊|嗯|好|好的|好吧|行|行吧|可以|没错|当然|确实|耶|好嘞|好啊|嗯嗯|是的呀|愿意)+$"
)
_SHORT_AFFIRM_ZH_RE = re.compile(
    r"^(?:对|是的|是啊|嗯|好|好的|好了|好吧|行|行了|行吧|可以|可以的|没错|当然|没问题|没事|确实|真的|耶|好嘞|好啊|嗯嗯|是的呀|够了|绝对|肯定|应该的|太好了|没关系|明白|懂了|知道了|愿意)+$"
)
_SHORT_NEG_ZH_RE = re.compile(r"^(?:不|不是|不行|没有|没|别|才不|不要|算了|不对|不是的)+$")
_SHORT_QUERY_ZH_RE = re.compile(r"^(?:什么|啥|为什么|怎么|干嘛|哪|谁|真的吗|吗|什么意思|怎么了|真的|凭什么|什么叫.*)$")
_SHORT_GREET_ZH_RE = re.compile(r"^(?:嗨|嘿|喂|你好|哈喽|早|早上好)+$")
_SHORT_THANKS_ZH_RE = re.compile(r"^(?:谢|谢谢|谢谢你|多谢|感谢|非常感谢)+$")


def _fast_bilingual_semantic_score(
    zh_txt: str,
    en_txt: str,
    zh_hint: str = "",
) -> tuple[int, bool]:
    """
    Fast cross-lingual semantic & length-balance compatibility score between a Chinese
    subtitle `zh_txt` and an English subtitle `en_txt` (optionally guided by a translated
    Chinese hint `zh_hint`). Returns `(score_delta, is_severe_mismatch)`.
    """
    zh_s = (zh_txt or "").strip()
    en_s = (en_txt or "").strip()
    if not zh_s or not en_s:
        return 0, False
    if not has_cjk(zh_s) or has_jp_kana(en_s) or has_hangul(en_s) or not LATIN_RE.search(en_s):
        return 0, False

    zh_core = re.sub(r"[\s\W_]+", "", zh_s)
    zh_len = len(zh_core)
    en_tokens = _EN_WORD_RE.findall(en_s.lower())
    en_w = len(en_tokens)
    if zh_len == 0 or en_w == 0:
        return 0, False

    # Effective lengths discount stutters & repeated refrains on BOTH sides
    # (e.g. 'Blow it up.' x4, 'no, no, no, no', '上帝保佑 上帝保佑')
    zh_unique_c = len(set(zh_core))
    zh_eff_len = min(zh_len, zh_unique_c + max(0, (zh_len - zh_unique_c) // 3))
    en_unique_w = len(set(en_tokens))
    en_eff_w = min(en_w, en_unique_w + max(0, (en_w - en_unique_w) // 3))
    has_digits = bool(re.search(r"\d", en_s))

    score = 0
    severe = False

    # 1) Fast lexical anchor overlap (computed early so confirmed semantic hits guard length heuristics)
    # Deduplicate matched Chinese anchors too so pronoun variants like 'he' + 'he's' or 'i' + 'my'
    # never double-count the same single Chinese character ('他' / '我').
    lex_hits = 0
    seen_en: set[str] = set()
    seen_zh_kw: set[str] = set()
    for w in en_tokens:
        if w in seen_en:
            continue
        seen_en.add(w)
        kws = _lookup_en_lexicon(w)
        if kws:
            hit_kw = next((kw for kw in kws if kw in zh_s and kw not in seen_zh_kw), None)
            if hit_kw is not None:
                seen_zh_kw.add(hit_kw)
                lex_hits += 1
    if lex_hits:
        score += min(3800, lex_hits * 950)

    # Shared Latin acronyms / proper tokens (e.g. 'VIP', 'FBI', 'DNA', 'GBU')
    zh_acronyms = {w.lower() for w in re.findall(r"[A-Za-z]{2,}", zh_s)}
    if zh_acronyms:
        en_acronyms = {w.lower() for w in re.findall(r"[A-Za-z]{2,}", en_s)}
        if zh_acronyms & en_acronyms:
            score += 1600
            lex_hits += 1

    # 2) Information-density / length balance (using repetition-discounted lengths)
    if (
        (zh_eff_len >= 12 and en_eff_w <= 2)
        or (en_eff_w >= 10 and zh_eff_len <= 2)
        or (zh_eff_len >= 16 and en_eff_w <= 3)
        or (en_eff_w >= 13 and zh_eff_len <= 3)
    ):
        if lex_hits == 0:
            score -= 3800
            severe = True
        else:
            score -= 1400
    elif (zh_eff_len >= 8 and en_eff_w == 1) or (en_eff_w >= 8 and zh_eff_len <= 2):
        if lex_hits == 0:
            score -= 2400
            severe = True
        else:
            score -= 900

    # 3) Short-utterance polarity check (catches 'Yeah.' <-> '什么？', 'What?' <-> '对',
    # '你才是骗子' <-> 'Yeah.', '我不知道还能丢在哪儿' <-> 'Yeah, yeah, yeah. Of course.')
    en_content = [w for w in en_tokens if w not in _SHORT_FILLER_EN_WORDS]
    en_content_uniq = set(en_content)
    en_q = en_s.rstrip("\"'”’)]}").endswith("?")
    zh_q = zh_s.rstrip("\"'”’)]}").endswith(("?", "？")) or (
        (zh_core != "真的" or "really" in en_content_uniq) and bool(_SHORT_QUERY_ZH_RE.match(zh_core))
    )

    en_is_short_affirm = (
        not has_digits
        and en_eff_w <= 4
        and bool(en_content_uniq)
        and en_content_uniq.issubset(_SHORT_AFFIRM_EN_WORDS)
        and en_content_uniq != {"of"}
        and not en_q
    )
    en_is_bare_affirm = (
        en_is_short_affirm
        and en_content_uniq.issubset(_BARE_AFFIRM_EN_WORDS)
    )
    en_is_short_neg = (
        not has_digits
        and en_eff_w <= 3
        and bool(en_content_uniq)
        and en_content_uniq.issubset(_SHORT_NEG_EN_WORDS)
        and not en_q
    )
    en_is_short_query = (
        not has_digits
        and en_eff_w <= 3
        and (en_q or (bool(en_content_uniq) and en_content_uniq.issubset(_SHORT_QUERY_EN_WORDS)))
        and any(w in _SHORT_QUERY_EN_WORDS for w in en_tokens)
    )
    en_is_short_greet = (
        not has_digits
        and en_eff_w <= 2
        and bool(en_tokens)
        and set(en_tokens).issubset(_SHORT_GREET_EN_WORDS | {"uh", "um", "oh"})
        and any(w in _SHORT_GREET_EN_WORDS for w in en_tokens)
    )
    en_is_short_thanks = (
        not has_digits
        and en_eff_w <= 3
        and bool(en_content_uniq)
        and en_content_uniq.issubset(_SHORT_THANKS_EN_WORDS | {"so", "much", "very", "okay", "ok"})
        and any(w in ("thanks", "thank") for w in en_tokens)
    )

    zh_is_short_affirm = bool(_SHORT_AFFIRM_ZH_RE.match(zh_core)) and not zh_q
    zh_is_bare_affirm = bool(_BARE_AFFIRM_ZH_RE.match(zh_core)) and not zh_q
    zh_is_short_neg = bool(_SHORT_NEG_ZH_RE.match(zh_core)) and not zh_q
    zh_is_short_query = zh_q and bool(_SHORT_QUERY_ZH_RE.match(zh_core))
    zh_is_short_greet = bool(_SHORT_GREET_ZH_RE.match(zh_core))
    zh_is_short_thanks = bool(_SHORT_THANKS_ZH_RE.match(zh_core))

    if (
        (en_is_short_affirm and zh_is_short_affirm)
        or (en_is_short_neg and zh_is_short_neg)
        or (en_is_short_query and zh_is_short_query)
        or (en_is_short_greet and zh_is_short_greet)
        or (en_is_short_thanks and zh_is_short_thanks)
    ):
        score += 2600
    elif (en_is_short_affirm and (zh_is_short_query or zh_q)) or (en_is_short_query and zh_is_short_affirm):
        score -= 4500
        severe = True
    elif (en_is_short_affirm and zh_is_short_neg) or (en_is_short_neg and zh_is_short_affirm):
        score -= 3400
        severe = True
    elif en_is_bare_affirm and zh_eff_len >= 5 and not zh_is_short_affirm and lex_hits == 0:
        score -= 3200
        severe = True
    elif en_is_bare_affirm and 3 <= zh_eff_len <= 4 and not zh_is_short_affirm and lex_hits == 0:
        score -= 1800
    elif (
        zh_is_bare_affirm
        and en_eff_w >= 5
        and not en_is_short_affirm
        and (
            (lex_hits == 0 and not any(w in _SHORT_AFFIRM_EN_WORDS for w in en_tokens))
            or (
                lex_hits <= 1
                and len([w for w in en_content if w not in _SHORT_AFFIRM_EN_WORDS]) >= 3
            )
        )
    ):
        score -= 2800
        severe = True
    elif (zh_is_short_query and en_eff_w >= 4 and not en_q and not any(w in _SHORT_QUERY_EN_WORDS for w in en_tokens)) or (
        en_is_short_query and zh_eff_len >= 5 and not zh_q and lex_hits == 0
    ):
        score -= 3000
        severe = True
    elif (zh_is_short_thanks and en_eff_w >= 4 and not en_is_short_thanks and lex_hits == 0) or (
        en_is_short_thanks and zh_eff_len >= 6 and not zh_is_short_thanks and lex_hits == 0
    ):
        score -= 2400
        severe = True
    elif zh_is_short_greet and en_eff_w >= 4 and not en_is_short_greet and lex_hits == 0:
        score -= 2200
        severe = True

    # A complete one-word translation ("Water?" / "水？") is stronger
    # evidence than the same keyword buried in a longer sentence.
    if en_w == 1 and score == 950 and len(en_tokens[0]) >= 3 and not has_digits:
        if zh_core in (_lookup_en_lexicon(en_tokens[0]) or ()):
            score += 1300

    # 4) Normalized multi-digit number consistency (handles '1600万' <-> '$16 million', '10分钟' <-> 'ten minutes', '1200' <-> '12')
    zh_nums = _extract_normalized_numbers(zh_s, include_small=False)
    en_nums = _extract_normalized_numbers(en_s, include_small=False)
    if zh_nums and en_nums:
        if _numbers_compatible(zh_nums, en_nums):
            score += 2200
        else:
            score -= 2200
            severe = True
    elif (zh_nums and not en_nums and en_eff_w <= 4) or (en_nums and not zh_nums and zh_len <= 4):
        # Double-check small numbers (e.g. '10' vs spelled word or vice versa already extracted)
        zh_all = _extract_normalized_numbers(zh_s, include_small=True)
        en_all = _extract_normalized_numbers(en_s, include_small=True)
        if not (zh_all and en_all and _numbers_compatible(zh_all, en_all)):
            score -= 2200
            severe = True

    # 5) Optional translated Chinese hint similarity (char + bigram overlap)
    hint = (zh_hint or "").strip()
    if hint:
        hint_cjk = [c for c in CJK_RE.findall(hint) if c not in _CJK_HINT_STOP_CHARS]
        zh_cjk = [c for c in CJK_RE.findall(zh_s) if c not in _CJK_HINT_STOP_CHARS]
        if hint_cjk and zh_cjk:
            h_set = set(hint_cjk)
            z_set = set(zh_cjk)
            overlap_c = len(h_set & z_set)
            char_sim = (2.0 * overlap_c) / max(1.0, float(len(h_set) + len(z_set)))
            h_bg = {hint_cjk[k] + hint_cjk[k + 1] for k in range(len(hint_cjk) - 1)}
            z_bg = {zh_cjk[k] + zh_cjk[k + 1] for k in range(len(zh_cjk) - 1)}
            bg_sim = (2.0 * len(h_bg & z_bg)) / max(1.0, float(len(h_bg) + len(z_bg))) if (h_bg and z_bg) else 0.0
            sim = char_sim * 0.65 + bg_sim * 0.35
            if sim >= 0.25:
                score += int(round(sim * 6000))
                if sim >= 0.40:
                    severe = False
            elif len(h_set) >= 3 and len(z_set) >= 3 and overlap_c == 0 and lex_hits == 0:
                score -= 3600
                severe = True

    return score, severe


def _extract_spoken_turns_for_merge(text: str) -> list[str]:
    """Return spoken dialogue turns from a cue, discarding pure SDH sound turns like '(baby crying)'."""
    turns = _extract_dual_speaker_turns(text)
    if not turns or len(turns) < 2:
        return []
    spoken = [t for t in turns if t and not is_sdh_sound_cue(t)]
    return spoken if len(spoken) >= 2 else []


def _expand_cue_to_turns(
    item: dict[str, Any],
    lang: str,
    turns: list[str],
    group_id: int | None = None,
) -> list[dict[str, Any]]:
    """Split a multi-turn cue proportionally across its `turns` while keeping `_origin` and metadata."""
    s_ms = int(item["start_ms"])
    e_ms = int(item["end_ms"])
    dur = max(200 * len(turns), e_ms - s_ms)
    weights = [max(2, len(re.sub(r"\s+", "", t))) for t in turns]
    w_sum = float(sum(weights))
    out: list[dict[str, Any]] = []
    cur_s = s_ms
    n = len(turns)
    for k, (turn, w) in enumerate(zip(turns, weights)):
        if k == n - 1:
            cur_e = max(cur_s + 180, e_ms)
        else:
            rem_min = 200 * (n - 1 - k)
            span = max(180, int(round(dur * (w / w_sum))))
            cur_e = min(e_ms - rem_min, cur_s + span)
            cur_e = max(cur_s + 180, cur_e)
        sub = dict(item)
        sub["start_ms"] = cur_s
        sub["end_ms"] = cur_e
        sub[lang] = _strip_leading_speaker_dash(turn)
        if group_id is not None:
            sub["_expanded_from"] = group_id
        out.append(sub)
        cur_s = cur_e + 20
    return out


def _turns_look_staggered(cn_turns: list[str], en_turns: list[str]) -> bool:
    """Return True if two same-turn-count cues look staggered (e.g. CN=[T3,T4] vs EN=[T2,T3])."""
    if len(cn_turns) != len(en_turns) or len(cn_turns) < 2:
        return False
    in_order_sc = 0
    in_order_bad = 0
    for zt, et in zip(cn_turns, en_turns):
        sc, bad = _fast_bilingual_semantic_score(zt, et)
        in_order_sc += sc
        if bad:
            in_order_bad += 1
    if in_order_bad == 0:
        return False
    # Check if shifting by +1 or -1 turn matches better than in-order pairing
    shift_pos = sum(_fast_bilingual_semantic_score(cn_turns[k], en_turns[k + 1])[0] for k in range(len(cn_turns) - 1))
    shift_neg = sum(_fast_bilingual_semantic_score(cn_turns[k + 1], en_turns[k])[0] for k in range(len(cn_turns) - 1))
    return max(shift_pos, shift_neg) > in_order_sc or in_order_bad >= 2


def _decompose_staggered_dual_turns(
    cn_pool: list[dict[str, Any]],
    en_pool: list[dict[str, Any]],
    time_warp: dict[str, Any] | None = None,
) -> tuple[list[dict[str, Any]], list[dict[str, Any]]]:
    """
    Symmetrically decompose staggered or mismatched-turn dual-speaker cues BEFORE DP alignment,
    so domino-shifted chains like CN=(T1,T2)+(T3,T4)+(T5,T6) vs EN=(T1)+(T2,T3)+(T4,T5)+(T6)
    align cleanly turn-by-turn instead of shifting by 1 speaker!
    """
    if not cn_pool or not en_pool:
        return cn_pool, en_pool

    cn_turns_list = [_extract_spoken_turns_for_merge(c.get("zh", "")) for c in cn_pool]
    en_turns_list = [_extract_spoken_turns_for_merge(e.get("en", "")) for e in en_pool]
    if not any(cn_turns_list) and not any(en_turns_list):
        return cn_pool, en_pool

    mapped_cn = [_warp_cue_times(c, time_warp, to_en_clock=True) for c in cn_pool] if time_warp else cn_pool
    cn_starts = [int(c["start_ms"]) for c in mapped_cn]
    cn_ends = [int(c["end_ms"]) for c in mapped_cn]
    en_starts = [int(e["start_ms"]) for e in en_pool]
    en_ends = [int(e["end_ms"]) for e in en_pool]

    def should_expand(idx: int, is_cn: bool) -> bool:
        turns = cn_turns_list[idx] if is_cn else en_turns_list[idx]
        if not turns:
            return False
        s0 = cn_starts[idx] if is_cn else en_starts[idx]
        e0 = cn_ends[idx] if is_cn else en_ends[idx]
        if e0 - s0 < 600:
            return False

        oth_starts = en_starts if is_cn else cn_starts
        oth_ends = en_ends if is_cn else cn_ends
        oth_turns_list = en_turns_list if is_cn else cn_turns_list
        oth_pool = en_pool if is_cn else cn_pool
        oth_lang = "en" if is_cn else "zh"

        lo = max(0, bisect.bisect_left(oth_starts, s0 - 3000) - 2)
        hi = bisect.bisect_right(oth_starts, e0 + 1500)
        overlaps: list[tuple[int, int]] = []
        for j in range(lo, hi):
            ov = min(e0, oth_ends[j]) - max(s0, oth_starts[j])
            if ov >= 120:
                overlaps.append((j, ov))
        if not overlaps:
            return False
        if len(overlaps) >= 2:
            # Preserve exact frame timestamps when 1 dual-speaker cue cleanly covers 2 separate
            # single-speaker cues (handled directly by 1:2 / 2:1 speaker-turn pairing in merge_plane).
            if (
                len(overlaps) == len(turns)
                and not any(oth_turns_list[j] for j, _ in overlaps)
                and abs(oth_starts[overlaps[0][0]] - s0) <= 450
                and abs(oth_ends[overlaps[-1][0]] - e0) <= 450
            ):
                return False
            return True
        best_j = max(overlaps, key=lambda pair: pair[1])[0]
        oth_turns = oth_turns_list[best_j]
        if len(oth_turns) == 0:
            # Isolated 1-vs-1 asymmetric dual-speaker cue (e.g. CN='嗨' vs EN='- You look good... - Hi.'):
            # Only pre-expand if an immediate neighbor within 1.5s is part of a staggered dual-speaker
            # chain or semantically matches the spilled boundary turn strictly better than `best_j`;
            # otherwise preserve `- A - B` intact for post-merge `split_dual_speaker_and_clean_dashes`!
            cur_oth_txt = (oth_pool[best_j].get(oth_lang) or "").strip()
            for nb, t_seg in ((best_j - 1, turns[0]), (best_j + 1, turns[-1])):
                if 0 <= nb < len(oth_pool):
                    if oth_ends[nb] >= s0 - 1500 and oth_starts[nb] <= e0 + 1500:
                        if oth_turns_list[nb]:
                            return True
                        nb_txt = (oth_pool[nb].get(oth_lang) or "").strip()
                        if nb_txt:
                            sc_nb, bad_nb = (
                                _fast_bilingual_semantic_score(t_seg, nb_txt)
                                if is_cn
                                else _fast_bilingual_semantic_score(nb_txt, t_seg)
                            )
                            if not bad_nb and sc_nb >= 1800:
                                return True
                            if not bad_nb and sc_nb >= 950:
                                sc_cur, _ = (
                                    _fast_bilingual_semantic_score(t_seg, cur_oth_txt)
                                    if is_cn
                                    else _fast_bilingual_semantic_score(cur_oth_txt, t_seg)
                                )
                                if sc_nb > sc_cur:
                                    return True
            return False
        if len(oth_turns) != len(turns):
            return True
        if is_cn:
            return _turns_look_staggered(turns, oth_turns)
        return _turns_look_staggered(oth_turns, turns)

    new_cn: list[dict[str, Any]] = []
    for i, c in enumerate(cn_pool):
        if cn_turns_list[i] and should_expand(i, is_cn=True):
            new_cn.extend(_expand_cue_to_turns(c, "zh", cn_turns_list[i], group_id=i + 1))
        else:
            new_cn.append(c)

    new_en: list[dict[str, Any]] = []
    for j, e in enumerate(en_pool):
        if en_turns_list[j] and should_expand(j, is_cn=False):
            new_en.extend(_expand_cue_to_turns(e, "en", en_turns_list[j], group_id=-(j + 1)))
        else:
            new_en.append(e)

    return new_cn, new_en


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
            if (
                ov > 0
                or abs((c_s + c_e) - (e_s + e_e)) <= two_tol
                or (
                    (-ov) <= tol
                    and (cn_cues[i].get("_expanded_from") is not None or en_cues[j].get("_expanded_from") is not None)
                )
            ):
                sc11 = _score_pair_slice(cn_cues[i : i + 1], en_cues[j : j + 1], align_mode, tol)
                if sc11 > 0:
                    bid = len(blocks)
                    blocks.append((i, i + 1, j, j + 1, sc11))
                    blocks_by_i[i].append(bid)

            # Every fragment must overlap by >= 100 ms. Bound by the last
            # start before allocating slices and running the text checks.
            if allow_multi and ov >= 100:
                for k in (2, 3):
                    if j + k <= n and en_starts[j + k - 1] <= c_e - 100:
                        sc1k = _score_pair_slice(cn_cues[i : i + 1], en_cues[j : j + k], align_mode, tol)
                        if sc1k > 0:
                            bid = len(blocks)
                            blocks.append((i, i + 1, j, j + k, sc1k))
                            blocks_by_i[i].append(bid)
                for k in (2, 3):
                    if i + k <= m and cn_starts[i + k - 1] <= e_e - 100:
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
        if _is_top_pos(item) or item.get("motion"):
            continue
        zh = (item.get("zh") or "").strip()
        en = (item.get("en") or "").strip()
        if zh and not en and is_chinese_clean(zh):
            if not is_sdh_sound_cue(zh) and not is_credits_or_watermark(zh):
                cn_candidates.append(i)
        elif en and not zh and any(ch.isalnum() for ch in en) and not is_ass_vector_drawing(en):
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
        f"扫描完成：检测到有效单语中文行 {len(cn_candidates)} 条，有效单语外语行 {len(en_candidates)} 条（允许误差: ±{tol}ms）"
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
            f"✓ 配对 #{k}: 行{ci + 1}[中] + 行{ei + 1}[外] ➔ {format_ass_timestamp(ns)}~{format_ass_timestamp(ne)} | {zh_short} / {en_short}"
        )
    if len(pairs) > 80:
        report_lines.append(f"…（其余 {len(pairs) - 80} 组成功配对已省略展示）")

    for ui in (unmatched_cn + unmatched_en)[:25]:
        ur = subtitles[ui]
        tag = "中" if ui in unmatched_cn else "外"
        txt = ((ur.get("zh") or ur.get("en")) or "")[:22]
        report_lines.append(
            f"⚠ 未配对: 行{ui + 1}[{tag}] ({format_ass_timestamp(ur['start_ms'])}) 时间误差超出阈值 | {txt}"
        )

    time_base_label = {
        "union": "取两者并集 (覆盖最长)",
        "zh": "以中文行时间为准",
        "en": "以外语行时间为准",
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


def _histogram_offset_peak(
    cn_sample: list[tuple[int, int]],
    en_starts: list[int],
    en_ends: list[int],
    *,
    center_ms: int = 0,
    radius_ms: int = 15_000,
    bin_ms: int = 50,
) -> tuple[int, float, float, float, int]:
    """
    Fast duration-weighted start-time delta consensus histogram around `center_ms ± radius_ms`.
    Returns `(refined_delta_ms, peak_score, zero_score, bg_median, inlier_count)`.
    """
    if not cn_sample or not en_starts:
        return 0, 0.0, 0.0, 0.0, 0

    half_bins = max(1, radius_ms // bin_ms)
    n_bins = half_bins * 2 + 1
    hist = [0.0] * n_bins

    for c_s, c_e in cn_sample:
        target_lo = c_s + center_ms - radius_ms
        target_hi = c_s + center_ms + radius_ms
        lo = bisect.bisect_left(en_starts, target_lo)
        hi = bisect.bisect_right(en_starts, target_hi)
        best_per_bin: dict[int, float] = {}
        for j in range(lo, hi):
            d_start = en_starts[j] - c_s
            d_end = en_ends[j] - c_e
            dur_err = abs(d_start - d_end)
            if dur_err <= 600:
                w = 2.0
            elif dur_err <= 1500:
                w = 0.6
            else:
                continue
            b = int(round((d_start - center_ms) / bin_ms)) + half_bins
            if 0 <= b < n_bins and w > best_per_bin.get(b, 0.0):
                best_per_bin[b] = w
        for b, w in best_per_bin.items():
            hist[b] += w

    kernel = (0.2, 0.5, 0.85, 1.0, 0.85, 0.5, 0.2)
    smoothed = [0.0] * n_bins
    for b in range(n_bins):
        acc = 0.0
        for k_off, kw in enumerate(kernel, start=-3):
            nb = b + k_off
            if 0 <= nb < n_bins:
                acc += hist[nb] * kw
        smoothed[b] = acc

    best_bin = max(range(n_bins), key=lambda idx: (round(smoothed[idx], 4), -abs(idx - half_bins)))
    peak_score = smoothed[best_bin]
    zero_bin = int(round((0 - center_ms) / bin_ms)) + half_bins
    if 0 <= zero_bin < n_bins:
        zero_lo = max(0, zero_bin - 4)
        zero_hi = min(n_bins - 1, zero_bin + 4)
        zero_score = max(smoothed[zero_lo : zero_hi + 1])
    else:
        zero_score = 0.0
    bg_median = sorted(smoothed)[n_bins // 2]

    approx_delta = center_ms + (best_bin - half_bins) * bin_ms
    deltas: list[int] = []
    for c_s, c_e in cn_sample:
        target = c_s + approx_delta
        lo = bisect.bisect_left(en_starts, target - 250)
        hi = bisect.bisect_right(en_starts, target + 250)
        best_d: int | None = None
        best_err = 999_999
        for j in range(lo, hi):
            d_start = en_starts[j] - c_s
            dur_err = abs(d_start - (en_ends[j] - c_e))
            if dur_err <= 900 and dur_err < best_err:
                best_err = dur_err
                best_d = d_start
        if best_d is not None:
            deltas.append(best_d)

    if not deltas:
        return approx_delta, peak_score, zero_score, bg_median, 0
    deltas.sort()
    return deltas[len(deltas) // 2], peak_score, zero_score, bg_median, len(deltas)


def _estimate_global_time_offset_ms(
    cn_cues: list[dict[str, Any]],
    en_cues: list[dict[str, Any]],
    *,
    max_shift_ms: int = 15_000,
    min_cues: int = 25,
) -> int:
    """
    Estimate constant global time offset `delta_ms = en_start - cn_start` between two subtitle
    tracks via a duration-weighted start-time delta consensus histogram (O(N log N)).
    Returns 0 unless a clear, statistically overwhelming shift (|delta| >= 350ms) is detected.
    """
    if len(cn_cues) < min_cues or len(en_cues) < min_cues:
        return 0

    step = max(1, len(cn_cues) // 320)
    cn_sample = [(int(c["start_ms"]), int(c["end_ms"])) for c in cn_cues[::step]]
    en_starts = [int(e["start_ms"]) for e in en_cues]
    en_ends = [int(e["end_ms"]) for e in en_cues]
    n_ref = min(len(cn_sample), len(en_cues))

    refined, peak_score, zero_score, bg_median, inliers = _histogram_offset_peak(
        cn_sample, en_starts, en_ends, center_ms=0, radius_ms=max_shift_ms, bin_ms=50
    )
    min_support = max(bg_median * 3, n_ref * 0.40)
    if (
        abs(refined) < 350
        or peak_score < min_support
        or peak_score < zero_score * 1.8
        or inliers < max(12, int(n_ref * 0.32))
    ):
        return 0
    return refined


def _estimate_track_time_warp(
    cn_cues: list[dict[str, Any]],
    en_cues: list[dict[str, Any]],
    *,
    max_shift_ms: int = 90_000,
    min_cues: int = 8,
) -> dict[str, Any]:
    """Estimate t_en = scale * t_cn + intercept, allowing cuts to change the intercept."""
    no_warp: dict[str, Any] = {
        "mode": "none", "offset_ms": 0, "scale": 1.0, "intercept_ms": 0.0,
        "steps": [], "drift_span_ms": 0,
    }
    if min(len(cn_cues), len(en_cues)) < min_cues:
        return no_warp
    # Common case including re-imported bilingual tracks. No need to search
    # other editions when every boundary already agrees to within a few frames.
    if len(cn_cues) == len(en_cues) and all(
        abs(int(c["start_ms"]) - int(e["start_ms"])) < 250
        and abs(int(c["end_ms"]) - int(e["end_ms"])) < 250
        for c, e in zip(cn_cues, en_cues)
    ):
        return no_warp

    model = fit_dialogue_clock(cn_cues, en_cues, max_shift_ms)
    if model is None:
        # The original whole-track histogram can still recover a common offset
        # when the tracks have very different segmentation and few local anchors.
        off = _estimate_global_time_offset_ms(cn_cues, en_cues, max_shift_ms=min(15_000, max_shift_ms))
        if not off:
            return no_warp
        return dict(no_warp, mode="constant", offset_ms=off, intercept_ms=float(off))

    scale, steps = model
    start, end = int(cn_cues[0]["start_ms"]), int(cn_cues[-1]["start_ms"])
    if len(steps) > 1:
        offsets = [off for _, off in steps]
        # Anchor inverse cuts to actual EN starts. Even a frame of negative
        # jitter can otherwise put the first cue back in the previous edit.
        en_starts = [int(e["start_ms"]) for e in en_cues]
        en_steps = [(0, offsets[0])]
        monotonic_en = True
        for cut, off in steps[1:]:
            target = round(cut * scale + off)
            j = bisect.bisect_left(en_starts, target)
            window = en_starts[max(0, j - 1):j + 1]
            nearest = min(window, key=lambda t: abs(t - target)) if window else target
            en_cut = nearest if abs(nearest - target) <= 300 else target
            if en_cut <= en_steps[-1][0]:
                monotonic_en = False
                break
            en_steps.append((en_cut, off))
        if monotonic_en:
            return dict(no_warp, mode="piecewise", scale=scale, steps=steps, en_steps=en_steps,
                        offset_ms=round((scale - 1) * (start + end) / 2) + sorted(offsets)[len(offsets) // 2],
                        drift_span_ms=max(offsets) - min(offsets))
        # Fall back to dominant constant/linear warp if cuts crossed backward in EN time
        med_off = sorted(offsets)[len(offsets) // 2]
        if scale != 1.0:
            return dict(no_warp, mode="linear", scale=scale, intercept_ms=float(med_off),
                        offset_ms=round((scale - 1) * (start + end) / 2 + med_off),
                        drift_span_ms=round(abs(scale - 1) * (end - start)))
        if abs(med_off) < 350:
            return no_warp
        return dict(no_warp, mode="constant", offset_ms=med_off, intercept_ms=float(med_off))
    off = steps[0][1]
    if scale != 1.0:
        return dict(no_warp, mode="linear", scale=scale, intercept_ms=float(off),
                    offset_ms=round((scale - 1) * (start + end) / 2 + off),
                    drift_span_ms=round(abs(scale - 1) * (end - start)))
    if abs(off) < 350:
        return no_warp
    return dict(no_warp, mode="constant", offset_ms=off, intercept_ms=float(off))


def _warp_cn_time_ms(t_ms: int, warp: dict[str, Any], *, cue_start: int | None = None) -> int:
    """Map a CN timestamp into the EN clock under `warp`."""
    mode = warp.get("mode", "none")
    if mode == "none":
        return t_ms
    if mode == "constant":
        return max(0, t_ms + int(warp.get("offset_ms", 0)))
    if mode == "linear":
        return max(0, int(round(t_ms * float(warp.get("scale", 1.0)) + float(warp.get("intercept_ms", 0.0)))))
    if mode == "piecewise":
        steps = warp.get("steps") or []
        scale = float(warp.get("scale", 1.0))
        delta = 0
        for from_t, d_ms in steps:
            if (t_ms if cue_start is None else cue_start) >= from_t:
                delta = d_ms
            else:
                break
        return max(0, round(t_ms * scale + delta))
    return t_ms


def _warp_en_time_ms(t_ms: int, warp: dict[str, Any], *, cue_start: int | None = None) -> int:
    """Inverse-map an EN timestamp into the CN clock under `warp`."""
    mode = warp.get("mode", "none")
    if mode == "none":
        return t_ms
    if mode == "constant":
        return max(0, t_ms - int(warp.get("offset_ms", 0)))
    if mode == "linear":
        sc = float(warp.get("scale", 1.0)) or 1.0
        return max(0, int(round((t_ms - float(warp.get("intercept_ms", 0.0))) / sc)))
    if mode == "piecewise":
        scale = float(warp.get("scale", 1.0))
        steps = warp.get("en_steps") or [(round(t * scale + d), d) for t, d in warp["steps"]]
        delta = 0
        for from_t, d_ms in steps:
            if (t_ms if cue_start is None else cue_start) >= from_t:
                delta = d_ms
            else:
                break
        return max(0, round((t_ms - delta) / scale))
    return t_ms


def _warp_cue_times(item: dict[str, Any], warp: dict[str, Any], *, to_en_clock: bool) -> dict[str, Any]:
    if not warp or warp.get("mode", "none") == "none":
        return item
    fn = _warp_cn_time_ms if to_en_clock else _warp_en_time_ms
    out = dict(item)
    ns = fn(int(item["start_ms"]), warp)
    # A cue ending on the cut belongs to the preceding segment at both ends.
    ne = fn(int(item["end_ms"]), warp, cue_start=int(item["start_ms"]))
    out["start_ms"] = ns
    out["end_ms"] = max(ns + 200, ne)
    return out


def _shift_cue_times(item: dict[str, Any], delta_ms: int) -> dict[str, Any]:
    if not delta_ms:
        return item
    out = dict(item)
    dur = max(200, int(item["end_ms"]) - int(item["start_ms"]))
    ns = max(0, int(item["start_ms"]) + delta_ms)
    out["start_ms"] = ns
    out["end_ms"] = max(ns + 200, int(item["end_ms"]) + delta_ms, ns + min(dur, 200))
    return out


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
    - Global offset, cinema FPS / linear drift, and piecewise step-cut auto-compensation
    - Frozen original timestamps during matching (no snowballing window drift)
    - Strict plane isolation between `pos == 'top'` annotations and bottom dialogue, while allowing
      unmatched `top_right` ♪ lyrics to compete fairly with bottom lyric translations in DP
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
                if _is_top_pos(sec):
                    new_item["pos"] = sec["pos"]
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

    def _split_plane_pools(plane_items: list[dict[str, Any]]) -> tuple[list[dict[str, Any]], list[dict[str, Any]], list[dict[str, Any]], list[dict[str, Any]]]:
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
        return bilingual_fixed, isolated_rows, cn_pool, en_pool

    def merge_plane(
        plane_items: list[dict[str, Any]],
        is_top_plane: bool,
        *,
        time_warp: dict[str, Any],
        target_clock: str,
        keep_raw_times: bool = False,
    ) -> tuple[list[dict[str, Any]], int, int]:
        bilingual_fixed, isolated_rows, cn_pool, en_pool = _split_plane_pools(plane_items)
        dp_mode = "strict_time" if align_mode == "strict_time" else "time"
        has_warp = time_warp.get("mode", "none") != "none"

        cn_pool, en_pool = (
            _decompose_staggered_dual_turns(cn_pool, en_pool, time_warp if has_warp else None)
            if (dp_mode == "time" and not is_top_plane)
            else (cn_pool, en_pool)
        )
        cn_for_align = (
            [_warp_cue_times(c, time_warp, to_en_clock=True) for c in cn_pool]
            if has_warp
            else cn_pool
        )
        blocks = _align_cn_en_monotonic(cn_for_align, en_pool, align_mode=dp_mode, tol=tol)

        # Map complete cues once, using the same edit for both boundaries.
        cn_out = cn_for_align if target_clock == "en" else cn_pool
        en_out = (
            [_warp_cue_times(e, time_warp, to_en_clock=False) for e in en_pool]
            if target_clock == "cn" else en_pool
        )

        used_cn: set[int] = set()
        used_en: set[int] = set()
        plane_out: list[dict[str, Any]] = []
        matched_groups = 0

        for i1, i2, j1, j2 in blocks:
            cn_slice = cn_out[i1:i2]
            en_slice = en_out[j1:j2]
            used_cn.update(range(i1, i2))
            used_en.update(range(j1, j2))
            matched_groups += 1

            cn_s = int(cn_slice[0]["start_ms"])
            cn_e = max(cn_s + 200, int(cn_slice[-1]["end_ms"]))
            en_s = int(en_slice[0]["start_ms"])
            en_e = max(en_s + 200, int(en_slice[-1]["end_ms"]))
            pri_slice = cn_slice if cn_slice[0]["_origin"] == "pri" else en_slice
            is_cross_lyr = any(x.get("_cross_lyric") for x in cn_slice + en_slice)

            # Direct 1:2 / 2:1 speaker-turn pairing: when 1 cue has 2 `-` turns and the other track
            # already split those exact 2 turns into 2 separate cues, pair them 1-to-1 preserving
            # the 2-cue track's exact original frame timestamps!
            if not is_top_plane and not is_cross_lyr and len(cn_slice) == 1 and len(en_slice) == 2:
                zt_pair = _extract_dual_speaker_turns(cn_slice[0]["zh"])
                if (
                    zt_pair
                    and len(zt_pair) == 2
                    and not _extract_dual_speaker_turns(en_slice[0]["en"])
                    and not _extract_dual_speaker_turns(en_slice[1]["en"])
                ):
                    e0, e1 = en_slice[0], en_slice[1]
                    e0_s = int(e0["start_ms"])
                    e0_e = max(e0_s + 200, int(e0["end_ms"]))
                    e1_s = int(e1["start_ms"])
                    e1_e = max(e1_s + 200, int(e1["end_ms"]))
                    if time_base == "union":
                        r0_s = min(cn_s, e0_s)
                        r0_e = max(e0_e, r0_s + 200)
                        r1_s = e1_s
                        r1_e = max(cn_e, e1_e, r1_s + 200)
                    elif time_base == "zh" or (time_base == "primary" and pri_slice is cn_slice):
                        r0_s = cn_s
                        r0_e = max(cn_s + 200, min(cn_e - 200, e0_e))
                        r1_s = max(r0_e + 1, e1_s)
                        r1_e = max(cn_e, r1_s + 200)
                    else:
                        r0_s, r0_e = e0_s, max(e0_e, e0_s + 200)
                        r1_s, r1_e = e1_s, max(e1_e, e1_s + 200)

                    for (rs, re_ms, z_part, e_item) in (
                        (r0_s, r0_e, zt_pair[0], e0),
                        (r1_s, r1_e, zt_pair[1], e1),
                    ):
                        row_out = dict(pri_slice[0])
                        row_out.pop("_origin", None)
                        row_out.pop("_cross_lyric", None)
                        row_out.pop("_expanded_from", None)
                        row_out["start_ms"] = rs
                        row_out["end_ms"] = re_ms
                        row_out["zh"] = z_part
                        row_out["en"] = _strip_leading_speaker_dash(e_item["en"])
                        plane_out.append(row_out)
                    continue

            if not is_top_plane and not is_cross_lyr and len(cn_slice) == 2 and len(en_slice) == 1:
                et_pair = _extract_dual_speaker_turns(en_slice[0]["en"])
                if (
                    et_pair
                    and len(et_pair) == 2
                    and not _extract_dual_speaker_turns(cn_slice[0]["zh"])
                    and not _extract_dual_speaker_turns(cn_slice[1]["zh"])
                ):
                    c0, c1 = cn_slice[0], cn_slice[1]
                    c0_s = int(c0["start_ms"])
                    c0_e = max(c0_s + 200, int(c0["end_ms"]))
                    c1_s = int(c1["start_ms"])
                    c1_e = max(c1_s + 200, int(c1["end_ms"]))
                    if time_base == "union":
                        r0_s = min(c0_s, en_s)
                        r0_e = max(c0_e, r0_s + 200)
                        r1_s = c1_s
                        r1_e = max(c1_e, en_e, r1_s + 200)
                    elif time_base == "en" or (time_base == "primary" and pri_slice is en_slice):
                        r0_s = en_s
                        r0_e = max(en_s + 200, min(en_e - 200, c0_e))
                        r1_s = max(r0_e + 1, c1_s)
                        r1_e = max(en_e, r1_s + 200)
                    else:
                        r0_s, r0_e = c0_s, max(c0_e, c0_s + 200)
                        r1_s, r1_e = c1_s, max(c1_e, c1_s + 200)

                    for (rs, re_ms, c_item, e_part) in (
                        (r0_s, r0_e, c0, et_pair[0]),
                        (r1_s, r1_e, c1, et_pair[1]),
                    ):
                        row_out = dict(pri_slice[0])
                        row_out.pop("_origin", None)
                        row_out.pop("_cross_lyric", None)
                        row_out.pop("_expanded_from", None)
                        row_out["start_ms"] = rs
                        row_out["end_ms"] = re_ms
                        row_out["zh"] = _strip_leading_speaker_dash(c_item["zh"])
                        row_out["en"] = e_part
                        plane_out.append(row_out)
                    continue

            pri_s, pri_e = (cn_s, cn_e) if pri_slice is cn_slice else (en_s, en_e)
            if (
                time_base == "union"
                and len(cn_slice) == 1
                and len(en_slice) == 1
                and (cn_slice[0].get("_expanded_from") is not None) != (en_slice[0].get("_expanded_from") is not None)
            ):
                # Prefer the exact unexpanded cue's timestamps over a proportionally estimated turn slice
                ns, ne = (en_s, en_e) if cn_slice[0].get("_expanded_from") is not None else (cn_s, cn_e)
            else:
                ns, ne = _resolve_merged_times(cn_s, cn_e, en_s, en_e, time_base, pri_s, pri_e)

            lyr_src = next((x for x in cn_slice + en_slice if x.get("_cross_lyric")), None)
            base_template = dict(lyr_src if is_cross_lyr and lyr_src else pri_slice[0])
            base_template.pop("_origin", None)
            base_template.pop("_cross_lyric", None)
            base_template.pop("_expanded_from", None)
            base_template["start_ms"] = ns
            base_template["end_ms"] = ne
            cn_remerged_turns = (
                len(cn_slice) >= 2
                and cn_slice[0].get("_expanded_from") is not None
                and all(x.get("_expanded_from") == cn_slice[0].get("_expanded_from") for x in cn_slice)
            )
            en_remerged_turns = (
                len(en_slice) >= 2
                and en_slice[0].get("_expanded_from") is not None
                and all(x.get("_expanded_from") == en_slice[0].get("_expanded_from") for x in en_slice)
            )
            base_template["zh"] = (
                " ".join(f"- {x['zh'].strip()}" for x in cn_slice if (x.get("zh") or "").strip())
                if cn_remerged_turns
                else _join_merged_slice_texts([x["zh"] for x in cn_slice])
            )
            base_template["en"] = (
                " ".join(f"- {x['en'].strip()}" for x in en_slice if (x.get("en") or "").strip())
                if en_remerged_turns
                else _join_merged_slice_texts([x["en"] for x in en_slice])
            )
            if keep_raw_times and not is_top_plane and not is_cross_lyr:
                base_template["_cn_s"] = cn_s
                base_template["_cn_e"] = cn_e
                base_template["_en_s"] = en_s
                base_template["_en_e"] = en_e
            if is_top_plane or is_cross_lyr:
                base_template["pos"] = (
                    "top_right"
                    if (
                        is_cross_lyr
                        or any(x.get("pos") == "top_right" for x in cn_slice + en_slice)
                        or base_template.get("lyric")
                    )
                    else "top"
                )
                if is_cross_lyr:
                    base_template["lyric"] = True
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
            clean_r.pop("_cross_lyric", None)
            clean_r.pop("_expanded_from", None)
            plane_out.append(clean_r)

        leftovers = (
            [cn_pool[i] for i in range(len(cn_pool)) if i not in used_cn]
            + [en_pool[j] for j in range(len(en_pool)) if j not in used_en]
            + isolated_rows
        )
        for r in leftovers:
            if has_warp:
                if r["zh"] and not r["en"] and target_clock == "en":
                    adj_r = _warp_cue_times(r, time_warp, to_en_clock=True)
                elif r["en"] and not r["zh"] and target_clock == "cn":
                    adj_r = _warp_cue_times(r, time_warp, to_en_clock=False)
                else:
                    adj_r = r
            else:
                adj_r = r
            if r["_origin"] == "sec" and covered_by_existing_bilingual(adj_r):
                matched_groups += 1
                continue
            if r["_origin"] == "sec":
                unmatched_sec_count += 1
            clean_r = dict(adj_r)
            was_cross_lyr = bool(clean_r.pop("_cross_lyric", False))
            clean_r.pop("_origin", None)
            clean_r.pop("_expanded_from", None)
            if is_top_plane and not (clean_r.get("zh") and clean_r.get("en")):
                # Preserve exact pre-warp timestamps so cross-plane lyric competition never suffers
                # lossy inverse-warp drift across piecewise cuts or t=0 clamping.
                clean_r["_raw_start_ms"] = int(r["start_ms"])
                clean_r["_raw_end_ms"] = int(r["end_ms"])
            if is_top_plane or was_cross_lyr:
                clean_r["pos"] = (
                    "top_right"
                    if (was_cross_lyr or clean_r.get("pos") == "top_right" or clean_r.get("lyric"))
                    else "top"
                )
                if was_cross_lyr:
                    clean_r["lyric"] = True
            plane_out.append(clean_r)

        return plane_out, matched_groups, unmatched_sec_count

    all_items = norm_pri + norm_sec
    top_items = [x for x in all_items if _is_top_pos(x)]
    bot_items = [x for x in all_items if not _is_top_pos(x)]

    # Estimate global offset / linear FPS drift / piecewise step offset from bottom dialogue pools
    _, _, probe_cn, probe_en = _split_plane_pools(bot_items)
    if align_mode != "strict_time":
        time_warp = _estimate_track_time_warp(probe_cn, probe_en)
    else:
        time_warp = {"mode": "none", "offset_ms": 0, "scale": 1.0, "intercept_ms": 0.0, "steps": [], "drift_span_ms": 0}
    detected_offset_ms = int(time_warp.get("offset_ms", 0))

    pri_is_cn = bool(probe_cn and probe_cn[0]["_origin"] == "pri")
    if time_warp.get("mode", "none") == "none":
        target_clock = "none"
    elif time_base == "zh":
        target_clock = "cn"
    elif time_base == "en":
        target_clock = "en"
    elif pri_is_cn:
        target_clock = "cn"
    else:
        target_clock = "en"

    # 1) Align top-plane items first (keeps `pos == 'top'` signs strictly isolated, and pairs
    #    any `top_right` lyrics that already have both languages on the top plane).
    top_out, top_matched, top_unmatched_sec = merge_plane(
        top_items, is_top_plane=True, time_warp=time_warp, target_clock=target_clock
    )

    # 2) Unified cross-plane lyric competition: pass unmatched single-language `top_right` ♪ lyrics
    #    into bottom DP tagged `_cross_lyric=True` so bottom spoken cues cannot steal lyric translations
    #    (while keeping `pos == 'top'` signs and `_is_zh_scene_note` cards strictly isolated!).
    cross_lyric_candidates: list[dict[str, Any]] = []
    remaining_top: list[dict[str, Any]] = []
    if align_mode == "time" and top_out and bot_items:
        has_bot_zh = any(r["zh"] and not r["en"] for r in bot_items)
        has_bot_en = any(r["en"] and not r["zh"] for r in bot_items)
        for r in top_out:
            zh_s = (r.get("zh") or "").strip()
            en_s = (r.get("en") or "").strip()
            is_top_right_lyr = (
                r.get("pos") == "top_right"
                and (r.get("lyric") or _has_music_symbol(zh_s) or _has_music_symbol(en_s))
            )
            if is_top_right_lyr and en_s and not zh_s and has_bot_zh and not is_sdh_sound_cue(en_s):
                cand = dict(r)
                if "_raw_start_ms" in cand and "_raw_end_ms" in cand:
                    cand["start_ms"] = int(cand.pop("_raw_start_ms"))
                    cand["end_ms"] = int(cand.pop("_raw_end_ms"))
                elif time_warp.get("mode", "none") != "none" and target_clock == "cn":
                    cand = _warp_cue_times(cand, time_warp, to_en_clock=True)
                cand["_origin"] = "pri" if not pri_is_cn else "sec"
                cand["_cross_lyric"] = True
                cross_lyric_candidates.append(cand)
            elif is_top_right_lyr and zh_s and not en_s and has_bot_en and not is_sdh_sound_cue(zh_s):
                cand = dict(r)
                if "_raw_start_ms" in cand and "_raw_end_ms" in cand:
                    cand["start_ms"] = int(cand.pop("_raw_start_ms"))
                    cand["end_ms"] = int(cand.pop("_raw_end_ms"))
                elif time_warp.get("mode", "none") != "none" and target_clock == "en":
                    cand = _warp_cue_times(cand, time_warp, to_en_clock=False)
                cand["_origin"] = "pri" if pri_is_cn else "sec"
                cand["_cross_lyric"] = True
                cross_lyric_candidates.append(cand)
            else:
                clean_top = dict(r)
                clean_top.pop("_raw_start_ms", None)
                clean_top.pop("_raw_end_ms", None)
                remaining_top.append(clean_top)
        if cross_lyric_candidates:
            # Subtract any sec-origin candidates from top_unmatched_sec since bot_items will account for them
            top_unmatched_sec = max(
                0,
                top_unmatched_sec - sum(1 for c in cross_lyric_candidates if c.get("_origin") == "sec"),
            )
            top_out = remaining_top

    bot_raw_out, bot_matched, bot_unmatched_sec = merge_plane(
        bot_items + cross_lyric_candidates,
        is_top_plane=False,
        time_warp=time_warp,
        target_clock=target_clock,
        keep_raw_times=(align_mode == "time"),
    )

    # Separate promoted/returned `top_right` lyrics back onto `top_out`
    bot_out: list[dict[str, Any]] = []
    for r in bot_raw_out:
        if _is_top_pos(r):
            top_out.append(r)
        else:
            bot_out.append(r)

    # Realign local semantic shifts FIRST (while any single-language orphans at the end of a shifted
    # chain are still separate and can realign 1-to-1!), then absorb remaining 1-to-N split orphans.
    repaired_mismatches = 0
    suspect_mismatches = 0
    if align_mode == "time" and bot_out:
        bot_out.sort(key=lambda x: (int(x["start_ms"]), int(x["end_ms"])))
        repair_base = ("zh" if pri_is_cn else "en") if time_base == "primary" else time_base
        bot_out, sem_st = repair_misaligned_bilingual_cues(bot_out, time_base=repair_base)
        repaired_mismatches = sem_st["repaired_cues"]
        bot_out, _ = fix_split_orphan_lines(bot_out, mode="merge")
        for r in bot_out:
            r.pop("_cn_s", None)
            r.pop("_cn_e", None)
            r.pop("_en_s", None)
            r.pop("_en_e", None)
        suspect_mismatches = (
            len(detect_misaligned_bilingual_cues(bot_out))
            if (repaired_mismatches > 0 or sem_st["remaining_suspect_count"] > 0)
            else 0
        )

    for r in top_out:
        r.pop("_raw_start_ms", None)
        r.pop("_raw_end_ms", None)

    combined_out = bot_out + top_out + motion_rows
    combined_out.sort(key=lambda x: (int(x["start_ms"]), int(x["end_ms"])))
    final_list = reindex_subtitles(combined_out)

    if return_stats:
        return final_list, {
            "matched_count": bot_matched + top_matched,
            "unmatched_secondary": max(0, bot_unmatched_sec + top_unmatched_sec),
            "detected_offset_ms": detected_offset_ms,
            "detected_warp_mode": time_warp.get("mode", "none"),
            "detected_drift_ms": int(time_warp.get("drift_span_ms", 0)),
            "detected_fps_ratio": round(float(time_warp.get("scale", 1.0)), 6),
            "repaired_mismatch_count": repaired_mismatches,
            "suspect_mismatch_count": suspect_mismatches,
        }
    return final_list


def _is_dialogue_row(row: dict[str, Any]) -> bool:
    if _is_top_pos(row) or row.get("motion") or row.get("credit") or row.get("lyric"):
        return False
    zh = (row.get("zh") or "").strip()
    en = (row.get("en") or "").strip()
    if zh and (_is_zh_scene_note(zh) or is_credits_or_watermark(zh) or is_sdh_sound_cue(zh)):
        return False
    if en and (is_credits_or_watermark(en) or is_sdh_sound_cue(en)):
        return False
    return bool(zh or en)


def detect_misaligned_bilingual_cues(
    subtitles: list[dict[str, Any]],
) -> list[int]:
    """Return suspect dialogue indices without changing the rows."""
    return _scan_bilingual_alignment(subtitles)[0]


def _scan_bilingual_alignment(
    subtitles: list[dict[str, Any]],
) -> tuple[list[int], list[int]]:
    """
    Scan bottom bilingual dialogue rows and return indices of cues whose CN/EN pairing
    looks semantically or structurally misaligned:
      1) Severe cross-lingual mismatch (length ratio, polarity conflict, number conflict)
      2) Immediate ±1 neighbor swap proof (against bilingual OR single-language orphan neighbors)
      3) 2-row local shift-by-1 proof across tightly adjacent dialogue cues
      4) Asymmetric dual-speaker turn spill onto an immediate neighbor
    """
    flagged_set: set[int] = set()
    n = len(subtitles)

    def _eligible_bi(row: dict[str, Any]) -> bool:
        if not _is_dialogue_row(row):
            return False
        zh = (row.get("zh") or "").strip()
        en = (row.get("en") or "").strip()
        if not (zh and en):
            return False
        return has_cjk(zh) and bool(LATIN_RE.search(en)) and not (has_jp_kana(en) or has_hangul(en))

    bi_scores: dict[int, tuple[int, bool]] = {}
    for i, row in enumerate(subtitles):
        if _eligible_bi(row):
            zh = (row.get("zh") or "").strip()
            en = (row.get("en") or "").strip()
            sc, severe = _fast_bilingual_semantic_score(zh, en)
            bi_scores[i] = (sc, severe)
            if severe:
                flagged_set.add(i)

    # Protect clean 2-cue human clause inversions (ONE multi-clause sentence split across 2 cues,
    # e.g. EN 'Shut down a billion-dollar platform' + 'over something that's ten times...' vs
    # ZH '为了比它大十倍的东西' + '关掉一座十亿美元的钻油平台'). Never applies to two separate
    # terminal-punctuated sentences (like shifted 'What?' + 'Yeah.')!
    inverted_protected: set[int] = set()
    for i in sorted(bi_scores):
        if i in inverted_protected or (i + 1) not in bi_scores:
            continue
        r0, r1 = subtitles[i], subtitles[i + 1]
        if abs(int(r1["start_ms"]) - int(r0["end_ms"])) > 600:
            continue
        if not (bi_scores[i][1] or bi_scores[i + 1][1]):
            continue
        z0, e0 = (r0.get("zh") or "").strip(), (r0.get("en") or "").strip()
        z1, e1 = (r1.get("zh") or "").strip(), (r1.get("en") or "").strip()
        # Must be a continuation of ONE sentence (first EN cue has no terminal . ? ! and both halves are substantial)
        if e0.rstrip("\"'”’)]}").endswith((".", "?", "!")):
            continue
        if len(CJK_RE.findall(z0)) < 4 or len(CJK_RE.findall(z1)) < 4:
            continue
        if len(_EN_WORD_RE.findall(e0.lower())) < 3 or len(_EN_WORD_RE.findall(e1.lower())) < 3:
            continue
        c01, b01 = _fast_bilingual_semantic_score(z0, e1)
        c10, b10 = _fast_bilingual_semantic_score(z1, e0)
        if not b01 and not b10 and (c01 + c10) >= (bi_scores[i][0] + bi_scores[i + 1][0]) + 1800:
            comb_sc, comb_bad = _fast_bilingual_semantic_score(f"{z0} {z1}", f"{e0} {e1}")
            if not comb_bad and comb_sc >= 1800:
                inverted_protected.add(i)
                inverted_protected.add(i + 1)
                flagged_set.discard(i)
                flagged_set.discard(i + 1)

    for i, (sc, severe) in bi_scores.items():
        if severe or i in inverted_protected:
            continue
        row = subtitles[i]
        zh = (row.get("zh") or "").strip()
        en = (row.get("en") or "").strip()

        # 1) Check immediate ±1 neighbors (both bilingual AND single-language orphan rows!)
        for nb in (i - 1, i + 1):
            if not (0 <= nb < n) or (nb not in bi_scores and not _is_dialogue_row(subtitles[nb])):
                continue
            gap = abs(int(subtitles[nb]["start_ms"]) - int(row["start_ms"]))
            if gap > 3200:
                continue
            nb_row = subtitles[nb]
            nb_zh = (nb_row.get("zh") or "").strip()
            nb_en = (nb_row.get("en") or "").strip()

            if nb in bi_scores:
                if sc <= 0 and nb not in inverted_protected:
                    alt_sc, alt_bad = _fast_bilingual_semantic_score(zh, nb_en)
                    # Don't flag if neighbor is already strongly matched with its own ZH unless our gain is overwhelming
                    nb_sc = bi_scores[nb][0]
                    if not alt_bad and alt_sc >= sc + 2400 and (nb_sc <= 950 or alt_sc >= nb_sc + 1400):
                        flagged_set.add(i)
                        break
            elif nb_en and not nb_zh and LATIN_RE.search(nb_en):
                # Adjacent EN-only orphan: does our ZH strongly belong to that orphan EN?
                alt_sc, alt_bad = _fast_bilingual_semantic_score(zh, nb_en)
                if not alt_bad and (alt_sc >= max(950, sc + 950) or (sc < 0 and alt_sc >= 0)):
                    flagged_set.add(i)
                    break
            elif nb_zh and not nb_en and has_cjk(nb_zh):
                # Adjacent ZH-only orphan: does our EN strongly belong to that orphan ZH?
                alt_sc, alt_bad = _fast_bilingual_semantic_score(nb_zh, en)
                if not alt_bad and (alt_sc >= max(950, sc + 950) or (sc < 0 and alt_sc >= 0)):
                    flagged_set.add(i)
                    break

        if i in flagged_set:
            continue

        # 2) 2-row local shift-by-1 proof (catches rapid-fire shifted chains like #797-#803 where
        #    individual cues have sc <= 950, while shifting EN by ±1 strictly improves BOTH rows
        #    without stealing from an already strongly-matched donor row!)
        if sc <= 950 and (i + 1) in bi_scores and (i + 1) not in inverted_protected:
            nxt = subtitles[i + 1]
            if abs(int(nxt["start_ms"]) - int(row["end_ms"])) <= 1800:
                n_sc, _ = bi_scores[i + 1]
                cur_pair_sum = sc + n_sc
                n_zh = (nxt.get("zh") or "").strip()
                n_en = (nxt.get("en") or "").strip()
                # Test shift EN backward: (zh[i], en[i+1]) + (zh[i+1], en[i+2])
                if (i + 2) in bi_scores and (i + 2) not in inverted_protected and abs(int(subtitles[i + 2]["start_ms"]) - int(nxt["end_ms"])) <= 1800:
                    donor_sc = bi_scores[i + 2][0]
                    s1, b1 = _fast_bilingual_semantic_score(zh, n_en)
                    s2, b2 = _fast_bilingual_semantic_score(n_zh, (subtitles[i + 2].get("en") or "").strip())
                    if (
                        not b1 and not b2
                        and s1 > sc and s2 > n_sc
                        and (s1 + s2) >= cur_pair_sum + max(2600, donor_sc + 1400 if donor_sc > 950 else 0)
                    ):
                        flagged_set.add(i)
                        flagged_set.add(i + 1)
                        continue
                # Test shift EN forward: (zh[i], en[i-1]) + (zh[i+1], en[i])
                if (i - 1) in bi_scores and (i - 1) not in inverted_protected and abs(int(row["start_ms"]) - int(subtitles[i - 1]["end_ms"])) <= 1800:
                    donor_sc = bi_scores[i - 1][0]
                    s1, b1 = _fast_bilingual_semantic_score(zh, (subtitles[i - 1].get("en") or "").strip())
                    s2, b2 = _fast_bilingual_semantic_score(n_zh, en)
                    if (
                        not b1 and not b2
                        and s1 > sc and s2 > n_sc
                        and (s1 + s2) >= cur_pair_sum + max(2600, donor_sc + 1400 if donor_sc > 950 else 0)
                    ):
                        flagged_set.add(i)
                        flagged_set.add(i + 1)
                        continue

        # 3) Asymmetric dual-speaker turn spill onto immediate dialogue neighbor (stepping over any
        #    standalone scene-note card like '《拿钱就跑》' sitting at the same timestamp!)
        if "-" in en or "-" in zh:
            en_t = _extract_spoken_turns_for_merge(en) if "-" in en else []
            zh_t = _extract_spoken_turns_for_merge(zh) if "-" in zh else []
            if (en_t and not zh_t) or (zh_t and not en_t):
                for step_dir, is_next in ((1, True), (-1, False)):
                    nb_idx = i + step_dir
                    # Skip up to 2 adjacent standalone scene-note rows sitting at the boundary
                    skipped_notes = 0
                    while (
                        0 <= nb_idx < n
                        and skipped_notes < 2
                        and not _is_dialogue_row(subtitles[nb_idx])
                        and _is_zh_scene_note((subtitles[nb_idx].get("zh") or "").strip())
                        and not (subtitles[nb_idx].get("en") or "").strip()
                    ):
                        nb_idx += step_dir
                        skipped_notes += 1
                    if not (0 <= nb_idx < n) or not _is_dialogue_row(subtitles[nb_idx]):
                        continue
                    gap_n = (
                        int(subtitles[nb_idx]["start_ms"]) - int(row["end_ms"])
                        if is_next
                        else int(row["start_ms"]) - int(subtitles[nb_idx]["end_ms"])
                    )
                    if not (-500 <= gap_n <= 1200):
                        continue
                    nb_zh = (subtitles[nb_idx].get("zh") or "").strip()
                    nb_en = (subtitles[nb_idx].get("en") or "").strip()
                    nb_sc = bi_scores[nb_idx][0] if nb_idx in bi_scores else -900
                    if en_t and not zh_t and nb_zh:
                        spill_seg = en_t[-1] if is_next else en_t[0]
                        spill_sc, spill_bad = _fast_bilingual_semantic_score(nb_zh, spill_seg)
                        if not spill_bad and spill_sc >= max(1800, nb_sc + 1400):
                            flagged_set.add(i)
                            if nb_idx in bi_scores:
                                flagged_set.add(nb_idx)
                        else:
                            # Also check leading/trailing clause of neighbor ZH (e.g. EN='- Pryce? - Yes.' + next ZH='对 安珀琳恩...')
                            nb_parts = nb_zh.split()
                            if len(nb_parts) >= 2:
                                edge_zh = nb_parts[0] if is_next else nb_parts[-1]
                                e_sc, e_bad = _fast_bilingual_semantic_score(edge_zh, spill_seg)
                                if not e_bad and e_sc >= 2400:
                                    flagged_set.add(i)
                                    flagged_set.add(nb_idx)
                    elif zh_t and not en_t and nb_en:
                        spill_seg = zh_t[-1] if is_next else zh_t[0]
                        spill_sc, spill_bad = _fast_bilingual_semantic_score(spill_seg, nb_en)
                        if not spill_bad and spill_sc >= max(1800, nb_sc + 1400):
                            flagged_set.add(i)
                            if nb_idx in bi_scores:
                                flagged_set.add(nb_idx)

        if i in flagged_set:
            continue

        # 4) Complete-sentence tail/head straddle across adjacent cues
        #    (e.g. #301 EN='...go ahead. I'm not going.' + #302 ZH='我不去',
        #     #513 EN='I shared my location with you. Why?' + #514 ZH='为什么 我要回萝瑞尔家')
        if (i + 1) in bi_scores and (i + 1) not in inverted_protected:
            nxt_r = subtitles[i + 1]
            gap_s = int(nxt_r["start_ms"]) - int(row["end_ms"])
            if -500 <= gap_s <= 600:
                nxt_zh = (nxt_r.get("zh") or "").strip()
                nxt_en = (nxt_r.get("en") or "").strip()
                nxt_sc = bi_scores[i + 1][0]
                en_sent_splits = _candidate_clause_splits(en, is_en=True, sentence_only=True)
                if nxt_sc <= 950:
                    for h_e, t_e in en_sent_splits:
                        t_w = len(_EN_WORD_RE.findall(t_e.lower()))
                        if t_w < 2 and not t_e.rstrip("\"'”’)]}").endswith("?"):
                            continue
                        dst_sc, dst_bad = _fast_bilingual_semantic_score(nxt_zh, t_e)
                        if not dst_bad and dst_sc >= 1900:
                            src_sc, _ = _fast_bilingual_semantic_score(zh, t_e)
                            if dst_sc >= src_sc + 1400:
                                flagged_set.add(i)
                                flagged_set.add(i + 1)
                                break
                if i not in flagged_set and " " in nxt_zh and en_sent_splits:
                    head_z = nxt_zh.split()[0]
                    # Only flag if the leading Chinese clause in row i+1 is NOT already translated in row i+1's EN
                    head_in_nxt, _ = _fast_bilingual_semantic_score(head_z, nxt_en)
                    if head_in_nxt <= 0:
                        for h_e, t_e in en_sent_splits:
                            t_w = len(_EN_WORD_RE.findall(t_e.lower()))
                            if t_w < 2 and not t_e.rstrip("\"'”’)]}").endswith("?"):
                                continue
                            dst_sc, dst_bad = _fast_bilingual_semantic_score(head_z, t_e)
                            if not dst_bad and dst_sc >= 2400:
                                src_sc, _ = _fast_bilingual_semantic_score(zh, t_e)
                                src_head_sc, _ = (
                                    _fast_bilingual_semantic_score(zh.split()[-1], t_e)
                                    if " " in zh
                                    else (src_sc, False)
                                )
                                if src_sc <= 0 and src_head_sc <= 0:
                                    flagged_set.add(i)
                                    flagged_set.add(i + 1)
                                    break

    # A monotonic alignment cannot express a genuine adjacent transposition.
    # Require independent, complete utterances and strong evidence in BOTH
    # directions. Leave longer shifts and translated clause inversions alone.
    swaps = []
    candidates = {i for idx in flagged_set for i in (idx - 1, idx)}
    for i in sorted(candidates):
        if i not in bi_scores or i + 1 not in bi_scores:
            continue
        if i in inverted_protected or i + 1 in inverted_protected:
            continue
        if i - 1 in flagged_set or i + 2 in flagged_set or (swaps and swaps[-1] + 1 == i):
            continue
        a, b = subtitles[i], subtitles[i + 1]
        if abs(int(b["start_ms"]) - int(a["end_ms"])) > 900:
            continue
        if max(bi_scores[i][0], bi_scores[i + 1][0]) > 950:
            continue
        if any(not re.search(r"(?<!\.)[.!?][\"'”’)]*$", r["en"].strip()) for r in (a, b)):
            continue
        if any(_extract_spoken_turns_for_merge(r[key]) for r in (a, b) for key in ("zh", "en")):
            continue
        ab, bad_ab = _fast_bilingual_semantic_score(a["zh"], b["en"])
        ba, bad_ba = _fast_bilingual_semantic_score(b["zh"], a["en"])
        if not (bad_ab or bad_ba) and min(ab, ba) >= 1900 and (
            min(ab - bi_scores[i][0], ba - bi_scores[i + 1][0]) >= 1500
        ):
            swaps.append(i)
    for i in swaps:
        flagged_set.update((i, i + 1))
    return sorted(flagged_set), swaps


_EN_CLAUSE_SPLIT_RE = re.compile(r"(?:(?<=[.?!…])|(?<=,))\s+(?=[A-Za-z\"'])")
_ZH_CLAUSE_SPLIT_RE = re.compile(r"(?:(?<=[。？！?!，,；;…])|\s+)")


def _candidate_clause_splits(
    text: str,
    *,
    is_en: bool,
    sentence_only: bool = False,
    allow_short_zh_head: bool = False,
) -> list[tuple[str, str]]:
    """Return clean `(head, tail)` sentence/clause splits of `text` for boundary rebalancing."""
    s = (text or "").strip()
    if not s:
        return []
    out: list[tuple[str, str]] = []
    seen: set[tuple[str, str]] = set()
    if is_en:
        # Prefer strong sentence breaks (. ? !) and clean comma clause breaks
        for m in _EN_CLAUSE_SPLIT_RE.finditer(s):
            head = s[: m.start()].strip()
            tail = s[m.end() :].strip()
            if not head or not tail:
                continue
            is_comma = head.endswith(",")
            if sentence_only and is_comma:
                continue
            h_w = len(_EN_WORD_RE.findall(head.lower()))
            t_w = len(_EN_WORD_RE.findall(tail.lower()))
            tail_is_short_sentence = t_w == 1 and tail.rstrip("\"'”’)]}").endswith(("?", "!", "."))
            if h_w < 1 or (t_w < 2 and not tail_is_short_sentence):
                continue
            # For comma splits, require substantial clause (>= 3 words on both sides) unless
            # tail is a question tag like ', right?' / ', huh?'
            if is_comma:
                is_q_tag = t_w <= 2 and tail.rstrip("\"'”’)]}").endswith("?") and h_w >= 3
                if not is_q_tag and (h_w < 3 or t_w < 3):
                    continue
            pair = (head, tail)
            if pair not in seen:
                seen.add(pair)
                out.append(pair)
    else:
        for m in _ZH_CLAUSE_SPLIT_RE.finditer(s):
            head = s[: m.start()].strip()
            tail = s[m.end() :].strip()
            h_c = len(CJK_RE.findall(head))
            t_c = len(CJK_RE.findall(tail))
            short_ok = allow_short_zh_head and h_c == 1 and head in ("对", "是", "好", "不", "嗯", "嗨", "嘿", "行")
            if (h_c >= 2 or short_ok) and t_c >= 2:
                pair = (head, tail)
                if pair not in seen:
                    seen.add(pair)
                    out.append(pair)
    return out


def _rebalance_cross_cue_boundaries(
    subtitles: list[dict[str, Any]],
    hint_map: dict[str, str] | None = None,
    *,
    skip_severe: bool = False,
) -> tuple[list[dict[str, Any]], int]:
    """
    Rebalance adjacent bilingual cues where a sentence or clause straddled the cue cut in one
    track only (e.g. r1='不是吧' / 'Oh, no. What are you talking about?' +
    r2='你们在说什么 这就是避孕药' / 'It's birth control.').
    Strict guardrails require:
      1) Opposing length imbalance before, strictly reduced on BOTH cues after
      2) Clean sentence/clause boundary
      3) Strong semantic proof that the moved clause belongs to its destination cue.
    """
    n = len(subtitles)
    if n < 2:
        return subtitles, 0

    work = [dict(r) for r in subtitles]
    rebalanced = 0

    def _eligible(row: dict[str, Any]) -> bool:
        if _is_top_pos(row) or row.get("motion") or row.get("credit") or row.get("lyric"):
            return False
        zh = (row.get("zh") or "").strip()
        en = (row.get("en") or "").strip()
        if not (zh and en):
            return False
        if _extract_spoken_turns_for_merge(zh) or _extract_spoken_turns_for_merge(en):
            return False
        if _is_zh_scene_note(zh) or is_credits_or_watermark(zh) or is_credits_or_watermark(en):
            return False
        return has_cjk(zh) and bool(LATIN_RE.search(en)) and not (has_jp_kana(en) or has_hangul(en))

    def _pair_imbalance(z1: str, e1: str, z2: str, e2: str) -> float:
        u1z, u1e = _visual_lang_units(z1, e1)
        u2z, u2e = _visual_lang_units(z2, e2)
        return abs(u1z - u1e) + abs(u2z - u2e)

    i = 0
    while i + 1 < n:
        r1, r2 = work[i], work[i + 1]
        gap = int(r2["start_ms"]) - int(r1["end_ms"])
        if gap > 600 or gap < -800:
            i += 1
            continue
        z1, e1 = (r1.get("zh") or "").strip(), (r1.get("en") or "").strip()
        z2, e2 = (r2.get("zh") or "").strip(), (r2.get("en") or "").strip()
        if not (z1 and e1 and z2 and e2):
            i += 1
            continue
        # Fast pre-filter before regex eligibility checks
        d1_approx = len(z1) * 3 - len(e1)
        d2_approx = len(z2) * 3 - len(e2)
        if not ((d1_approx >= 6 and d2_approx <= -6) or (d1_approx <= -6 and d2_approx >= 6)):
            i += 1
            continue
        if not (_eligible(r1) and _eligible(r2)):
            i += 1
            continue

        u1z, u1e = _visual_lang_units(z1, e1)
        u2z, u2e = _visual_lang_units(z2, e2)
        d1 = u1z - u1e
        d2 = u2z - u2e
        # Require opposing length imbalances (one cue is ZH-heavy and the neighbor is EN-heavy)
        if not ((d1 >= 10 and d2 <= -10) or (d1 <= -10 and d2 >= 10)):
            i += 1
            continue

        before_imb = abs(d1) + abs(d2)
        h_e1 = (hint_map or {}).get(e1, "")
        h_e2 = (hint_map or {}).get(e2, "")
        old_s1, old_b1 = _fast_bilingual_semantic_score(z1, e1, h_e1)
        old_s2, old_b2 = _fast_bilingual_semantic_score(z2, e2, h_e2)
        if skip_severe and (old_b1 or old_b2 or (old_s1 <= 0 and old_s2 <= 0)):
            i += 1
            continue
        old_sem = old_s1 + old_s2
        old_bad = int(old_b1) + int(old_b2)

        best_move: tuple[float, str, str, str, str] | None = None

        def _try_candidate(
            nz1: str, ne1: str, nz2: str, ne2: str,
            moved_seg: str, src_other: str, dst_other: str, moved_is_en: bool,
        ) -> None:
            nonlocal best_move
            after_imb = _pair_imbalance(nz1, ne1, nz2, ne2)
            if after_imb > before_imb * 0.80:
                return
            # Moved segment must semantically match destination strictly better than source!
            seg_h = (hint_map or {}).get(moved_seg, "") if moved_is_en else ""
            dst_sc, dst_bad = (
                _fast_bilingual_semantic_score(dst_other, moved_seg, seg_h)
                if moved_is_en
                else _fast_bilingual_semantic_score(moved_seg, dst_other, (hint_map or {}).get(dst_other, ""))
            )
            src_sc, _ = (
                _fast_bilingual_semantic_score(src_other, moved_seg, seg_h)
                if moved_is_en
                else _fast_bilingual_semantic_score(moved_seg, src_other, (hint_map or {}).get(src_other, ""))
            )
            if dst_bad or dst_sc < 1400 or dst_sc < src_sc + 950:
                return
            ns1, nb1 = _fast_bilingual_semantic_score(nz1, ne1, (hint_map or {}).get(ne1, ""))
            ns2, nb2 = _fast_bilingual_semantic_score(nz2, ne2, (hint_map or {}).get(ne2, ""))
            new_sem = ns1 + ns2
            new_bad = int(nb1) + int(nb2)
            if new_bad > old_bad:
                return
            sem_gain = new_sem - old_sem
            if sem_gain < 1400 and not (new_bad < old_bad and sem_gain >= 600):
                return
            # Prefer larger semantic gain + larger imbalance reduction
            rank = sem_gain + (before_imb - after_imb) * 40.0 + (dst_sc - src_sc) * 0.5
            if best_move is None or rank > best_move[0]:
                best_move = (rank, nz1, ne1, nz2, ne2)

        if d1 <= -10 and d2 >= 10:
            # r1 is EN-heavy, r2 is ZH-heavy -> move trailing EN from r1->r2 OR leading ZH from r2->r1
            for e_head, e_tail in _candidate_clause_splits(e1, is_en=True):
                _try_candidate(z1, e_head, z2, f"{e_tail} {e2}", e_tail, z1, z2, True)
            for z_head, z_tail in _candidate_clause_splits(z2, is_en=False):
                _try_candidate(f"{z1} {z_head}", e1, z_tail, e2, z_head, e2, e1, False)
        else:
            # r1 is ZH-heavy, r2 is EN-heavy -> move leading EN from r2->r1 OR trailing ZH from r1->r2
            for e_head, e_tail in _candidate_clause_splits(e2, is_en=True):
                _try_candidate(z1, f"{e1} {e_head}", z2, e_tail, e_head, z2, z1, True)
            for z_head, z_tail in _candidate_clause_splits(z1, is_en=False):
                _try_candidate(z_head, e1, f"{z_tail} {z2}", e2, z_tail, e1, e2, False)

        if best_move is not None:
            _, nz1, ne1, nz2, ne2 = best_move
            r1["zh"], r1["en"] = nz1, ne1
            r2["zh"], r2["en"] = nz2, ne2
            rebalanced += 1
            i += 2
            continue
        i += 1

    return work, rebalanced


def repair_misaligned_bilingual_cues(
    subtitles: list[dict[str, Any]],
    *,
    use_translation_hints: bool = False,
    translator_fn: Any = None,
    time_base: str = "en",
) -> tuple[list[dict[str, Any]], dict[str, int]]:
    """
    Detect local misaligned bilingual clusters and realign them via semantic + length +
    time monotonic DP (optionally boosted by translating ONLY the English lines inside
    flagged suspect windows), followed by cross-cue clause boundary rebalancing.
    Never mutates cleanly aligned sections.
    """
    # Pre-pass 1: in-place cross-cue clause boundary rebalancing for clean 2-cue straddles
    # (e.g. 'Nah. No, thanks. Hey, have you seen that bag' + 'that Kevin gave us...').
    # Running this before local DP keeps continuous sentences together in 2 clean cues instead
    # of splitting them into 3 fragments.
    subtitles, rebalanced_pre = _rebalance_cross_cue_boundaries(subtitles, None, skip_severe=True)

    # Pre-pass 2: detach already-merged Chinese scene/title cards (e.g. '《拿钱就跑》') that were
    # erroneously paired with unrelated spoken English dialogue (e.g. 'Good luck.'), placing the
    # freed spoken English cue adjacent to its dialogue neighbor so local DP can immediately reunite it.
    detached_scene_notes = 0
    if any(
        not _is_top_pos(r)
        and not r.get("motion")
        and not r.get("credit")
        and not r.get("lyric")
        and _is_zh_scene_note((r.get("zh") or "").strip())
        and _is_en_spoken_dialogue_not_note((r.get("en") or "").strip())
        for r in subtitles
    ):
        detached_list: list[dict[str, Any]] = []
        total_orig = len(subtitles)
        for idx_r, r in enumerate(subtitles):
            zh_s = (r.get("zh") or "").strip()
            en_s = (r.get("en") or "").strip()
            if (
                not _is_top_pos(r)
                and not r.get("motion")
                and not r.get("credit")
                and not r.get("lyric")
                and _is_zh_scene_note(zh_s)
                and _is_en_spoken_dialogue_not_note(en_s)
                and _fast_bilingual_semantic_score(zh_s, en_s)[0] <= 0
            ):
                note_row = dict(r)
                note_row["zh"] = zh_s
                note_row["en"] = ""
                en_row = dict(r)
                en_row["zh"] = ""
                en_row["en"] = en_s
                # Place the freed spoken EN row next to the closer/asymmetric dialogue neighbor
                prev_has_zh_turns = idx_r > 0 and bool(_extract_spoken_turns_for_merge((subtitles[idx_r - 1].get("zh") or "").strip()))
                next_has_zh_turns = idx_r + 1 < total_orig and bool(_extract_spoken_turns_for_merge((subtitles[idx_r + 1].get("zh") or "").strip()))
                if next_has_zh_turns and not prev_has_zh_turns:
                    detached_list.append(note_row)
                    detached_list.append(en_row)
                else:
                    detached_list.append(en_row)
                    detached_list.append(note_row)
                detached_scene_notes += 1
            else:
                detached_list.append(r)
        if detached_scene_notes:
            subtitles = detached_list

    flagged, swaps = _scan_bilingual_alignment(subtitles)
    flagged_count = len(flagged) + detached_scene_notes
    swapped = {k for i in swaps for k in (i, i + 1)}
    if swaps:
        subtitles = [dict(r) for r in subtitles]
        moving = "en" if time_base == "zh" else "zh"
        for i in swaps:
            a, b = subtitles[i], subtitles[i + 1]
            a[moving], b[moving] = b[moving], a[moving]
            if "_cn_s" in a and "_cn_s" in b and "_en_s" in a and "_en_s" in b:
                if moving == "zh":
                    a["_cn_s"], b["_cn_s"] = b["_cn_s"], a["_cn_s"]
                    a["_cn_e"], b["_cn_e"] = b["_cn_e"], a["_cn_e"]
                else:
                    a["_en_s"], b["_en_s"] = b["_en_s"], a["_en_s"]
                    a["_en_e"], b["_en_e"] = b["_en_e"], a["_en_e"]
                if time_base == "union":
                    for row in (a, b):
                        row["start_ms"], row["end_ms"] = _resolve_merged_times(
                            int(row["_cn_s"]), int(row["_cn_e"]),
                            int(row["_en_s"]), int(row["_en_e"]),
                            "union", int(row["_en_s"]), int(row["_en_e"]),
                        )
        flagged = [i for i in flagged if i not in swapped]
    n = len(subtitles)

    def window_edge(idx: int, direction: int) -> int:
        # Grow from the flagged row, stopping at the first gap, annotation or
        # newly resolved pair (stepping over standalone scene-note cards at the same timestamp).
        edge = idx
        steps = 0
        k = idx
        while steps < 3:
            k += direction
            if not 0 <= k < n or k in swapped:
                break
            row_k = subtitles[k]
            if not _is_dialogue_row(row_k):
                # Allow stepping over a standalone Chinese scene/title note card (e.g. '《拿钱就跑》')
                # sitting right between a dual-speaker row and its spilled English turn!
                if _is_zh_scene_note((row_k.get("zh") or "").strip()) and not (row_k.get("en") or "").strip():
                    left, right = sorted((edge, k))
                    if int(subtitles[right]["start_ms"]) - int(subtitles[left]["end_ms"]) <= 1200:
                        continue
                break
            left, right = sorted((edge, k))
            gap = int(subtitles[right]["start_ms"]) - int(subtitles[left]["end_ms"])
            if gap > 3500:
                break
            steps += 1
            if steps == 3:
                if gap > 2000 or (row_k.get("zh") and row_k.get("en") and not (
                    _extract_spoken_turns_for_merge(row_k["zh"]) or _extract_spoken_turns_for_merge(row_k["en"])
                )):
                    break
            edge = k
        return edge

    windows: list[tuple[int, int]] = []
    for idx in flagged:
        lo, hi = window_edge(idx, -1), window_edge(idx, 1)
        if windows:
            prev_lo, prev_hi = windows[-1]
            if lo <= prev_hi + 1 and hi - prev_lo < 20:
                gap = int(subtitles[lo]["start_ms"]) - int(subtitles[prev_hi]["end_ms"])
                if gap <= 3500:
                    windows[-1] = (prev_lo, max(hi, prev_hi))
                    continue
            lo = max(lo, prev_hi + 1)
        if lo < hi:
            windows.append((lo, hi))

    # Optionally translate ONLY the English cues in the flagged windows!
    hint_map: dict[str, str] = {}
    if windows and (use_translation_hints or translator_fn is not None):
        en_to_translate: list[str] = []
        seen_en: set[str] = set()
        for lo, hi in windows:
            for k in range(lo, hi + 1):
                en_s = (subtitles[k].get("en") or "").strip()
                if not en_s:
                    continue
                turns = _extract_spoken_turns_for_merge(en_s)
                pieces = turns if turns else [en_s]
                for p in pieces:
                    p_clean = _strip_leading_speaker_dash(p)
                    if p_clean and p_clean not in seen_en:
                        seen_en.add(p_clean)
                        en_to_translate.append(p_clean)
        if en_to_translate:
            try:
                hints = (
                    translator_fn(en_to_translate, "en_to_zh")
                    if translator_fn is not None
                    else _fetch_fast_zh_anchor_hints(en_to_translate)
                )
                for src_en, zh_h in zip(en_to_translate, hints):
                    if zh_h and zh_h.strip():
                        hint_map[src_en] = zh_h.strip()
            except Exception:
                pass

    def _get_hint(en_s: str) -> str:
        if en_s in hint_map:
            return hint_map[en_s]
        parts = [hint_map.get(p.strip(), "") for p in en_s.split("  ") if p.strip()]
        return " ".join(p for p in parts if p)

    out_rows: list[dict[str, Any]] = []
    repaired_windows = len(swaps) + detached_scene_notes
    repaired_cues = len(swapped) + detached_scene_notes
    cursor = 0

    for lo, hi in windows:
        if lo < cursor:
            continue
        out_rows.extend(dict(subtitles[k]) for k in range(cursor, lo))
        win = subtitles[lo : hi + 1]

        # Extract CN and EN atoms (expanding dual-speaker turns AND straddling sentence/clause
        # boundaries inside suspect windows), keeping standalone scene-note cards untouched.
        has_raw_times = any("_cn_s" in r and "_en_s" in r for r in win)
        preserved_notes: list[dict[str, Any]] = []
        dlg_win: list[dict[str, Any]] = []
        for r in win:
            zh_s = (r.get("zh") or "").strip()
            en_s = (r.get("en") or "").strip()
            is_standalone_zh_note = not _is_dialogue_row(r) and _is_zh_scene_note(zh_s) and not en_s
            is_standalone_en_card = (
                not zh_s
                and bool(en_s)
                and not is_sdh_sound_cue(en_s)
                and not _is_en_spoken_dialogue_not_note(en_s)
            )
            if is_standalone_zh_note or is_standalone_en_card:
                preserved_notes.append(dict(r))
            else:
                dlg_win.append(r)

        def _best_window_clause_split(idx_w: int, is_en: bool) -> list[str] | None:
            r_cur = dlg_win[idx_w]
            src_txt = (r_cur.get("en" if is_en else "zh") or "").strip()
            cur_oth = (r_cur.get("zh" if is_en else "en") or "").strip()
            cands = _candidate_clause_splits(src_txt, is_en=is_en, allow_short_zh_head=(not is_en))
            if not cands:
                return None
            best_rank: tuple[int, int, int, int, int] = (0, -999_999, -999_999, -999_999, -999_999)
            best_pair: list[str] | None = None
            prev_oth = (dlg_win[idx_w - 1].get("zh" if is_en else "en") or "").strip() if idx_w > 0 else ""
            next_oth = (dlg_win[idx_w + 1].get("zh" if is_en else "en") or "").strip() if idx_w + 1 < len(dlg_win) else ""
            # Also extract the edge clause of neighbor rows so a short spilled sentence (e.g. 'Why?'
            # matching '为什么' at the start of '为什么 我要回萝瑞尔家') isn't penalized for neighbor length!
            next_edge = ""
            if next_oth:
                if is_en and " " in next_oth:
                    next_edge = next_oth.split()[0]
                elif not is_en:
                    n_sp = _candidate_clause_splits(next_oth, is_en=True)
                    if n_sp:
                        next_edge = n_sp[0][0]
            prev_edge = ""
            if prev_oth:
                if is_en and " " in prev_oth:
                    prev_edge = prev_oth.split()[-1]
                elif not is_en:
                    p_sp = _candidate_clause_splits(prev_oth, is_en=True)
                    if p_sp:
                        prev_edge = p_sp[-1][1]

            for head, tail in cands:
                is_strong_break = 1 if (not is_en or not head.endswith(",")) else 0
                # Forward spill: tail belongs to next row's other language (or its leading clause)
                if next_oth:
                    s_dst, b_dst = (
                        _fast_bilingual_semantic_score(next_oth, tail, _get_hint(tail))
                        if is_en
                        else _fast_bilingual_semantic_score(tail, next_oth, _get_hint(next_oth))
                    )
                    if next_edge:
                        s_e, b_e = (
                            _fast_bilingual_semantic_score(next_edge, tail, _get_hint(tail))
                            if is_en
                            else _fast_bilingual_semantic_score(tail, next_edge, _get_hint(next_edge))
                        )
                        if not b_e and (b_dst or s_e > s_dst):
                            s_dst, b_dst = s_e, b_e
                    s_src, _ = (
                        _fast_bilingual_semantic_score(cur_oth, tail, _get_hint(tail))
                        if is_en
                        else _fast_bilingual_semantic_score(tail, cur_oth, _get_hint(cur_oth))
                    )
                    if not b_dst and s_dst >= 950 and s_dst >= s_src + 950:
                        s_rem, b_rem = (
                            _fast_bilingual_semantic_score(cur_oth, head, _get_hint(head))
                            if is_en
                            else _fast_bilingual_semantic_score(head, cur_oth, _get_hint(cur_oth))
                        )
                        s_rem_nb, _ = (
                            _fast_bilingual_semantic_score(next_oth, head, _get_hint(head))
                            if is_en
                            else _fast_bilingual_semantic_score(head, next_oth, _get_hint(next_oth))
                        )
                        # Never rip a whole-cue shift in half: remaining half must stay with cur_oth, not next_oth!
                        if not b_rem and s_rem >= 0 and s_rem_nb <= s_rem + 950:
                            rank = (is_strong_break, s_dst - s_src + max(0, s_rem), s_dst, -s_src, -len(tail))
                            if rank > best_rank:
                                best_rank = rank
                                best_pair = [head, tail]
                # Backward spill: head belongs to previous row's other language (or its trailing clause)
                if prev_oth:
                    s_dst, b_dst = (
                        _fast_bilingual_semantic_score(prev_oth, head, _get_hint(head))
                        if is_en
                        else _fast_bilingual_semantic_score(head, prev_oth, _get_hint(prev_oth))
                    )
                    if prev_edge:
                        s_e, b_e = (
                            _fast_bilingual_semantic_score(prev_edge, head, _get_hint(head))
                            if is_en
                            else _fast_bilingual_semantic_score(head, prev_edge, _get_hint(prev_edge))
                        )
                        if not b_e and (b_dst or s_e > s_dst):
                            s_dst, b_dst = s_e, b_e
                    s_src, _ = (
                        _fast_bilingual_semantic_score(cur_oth, head, _get_hint(head))
                        if is_en
                        else _fast_bilingual_semantic_score(head, cur_oth, _get_hint(cur_oth))
                    )
                    if not b_dst and s_dst >= 950 and s_dst >= s_src + 950:
                        s_rem, b_rem = (
                            _fast_bilingual_semantic_score(cur_oth, tail, _get_hint(tail))
                            if is_en
                            else _fast_bilingual_semantic_score(tail, cur_oth, _get_hint(cur_oth))
                        )
                        s_rem_nb, _ = (
                            _fast_bilingual_semantic_score(prev_oth, tail, _get_hint(tail))
                            if is_en
                            else _fast_bilingual_semantic_score(tail, prev_oth, _get_hint(prev_oth))
                        )
                        if not b_rem and s_rem >= 0 and s_rem_nb <= s_rem + 950:
                            rank = (is_strong_break, s_dst - s_src + max(0, s_rem), s_dst, -s_src, -len(head))
                            if rank > best_rank:
                                best_rank = rank
                                best_pair = [head, tail]
            return best_pair

        cn_atoms: list[dict[str, Any]] = []
        en_atoms: list[dict[str, Any]] = []
        window_had_split = False
        for idx_w, r in enumerate(dlg_win):
            zh_s = (r.get("zh") or "").strip()
            en_s = (r.get("en") or "").strip()
            zt = _extract_spoken_turns_for_merge(zh_s) if zh_s else []
            et = _extract_spoken_turns_for_merge(en_s) if en_s else []
            # Keep an already-matched, non-staggered symmetric dual-speaker row intact so we don't
            # break apart clean edge rows when repairing an adjacent shifted cluster.
            keep_sym_intact = bool(zt and et and len(zt) == len(et) and not _turns_look_staggered(zt, et))
            if zh_s:
                c_base = dict(r, zh=zh_s, en="")
                if "_cn_s" in r and "_cn_e" in r:
                    c_base["start_ms"] = int(r["_cn_s"])
                    c_base["end_ms"] = int(r["_cn_e"])
                if zt and not keep_sym_intact:
                    cn_atoms.extend(_expand_cue_to_turns(c_base, "zh", zt, group_id=idx_w + 1))
                    window_had_split = True
                elif not zt and not keep_sym_intact:
                    z_split = _best_window_clause_split(idx_w, is_en=False)
                    if z_split:
                        cn_atoms.extend(_expand_cue_to_turns(c_base, "zh", z_split))
                        window_had_split = True
                    else:
                        cn_atoms.append(c_base)
                else:
                    cn_atoms.append(c_base)
            if en_s:
                e_base = dict(r, zh="", en=en_s)
                if "_en_s" in r and "_en_e" in r:
                    e_base["start_ms"] = int(r["_en_s"])
                    e_base["end_ms"] = int(r["_en_e"])
                if et and not keep_sym_intact:
                    en_atoms.extend(_expand_cue_to_turns(e_base, "en", et, group_id=-(idx_w + 1)))
                    window_had_split = True
                elif not et and not keep_sym_intact:
                    e_split = _best_window_clause_split(idx_w, is_en=True)
                    if e_split:
                        en_atoms.extend(_expand_cue_to_turns(e_base, "en", e_split))
                        window_had_split = True
                    else:
                        en_atoms.append(e_base)
                else:
                    en_atoms.append(e_base)

        m, k_en = len(cn_atoms), len(en_atoms)
        if m == 0 or k_en == 0 or m > 24 or k_en > 24:
            out_rows.extend(dict(r) for r in win)
            cursor = hi + 1
            continue

        # Baseline score & substantial orphan count of original dialogue rows in window
        old_sem = 0
        old_bad = 0
        old_heavy_orphans = 0
        for r in dlg_win:
            zh_s = (r.get("zh") or "").strip()
            en_s = (r.get("en") or "").strip()
            if zh_s and en_s:
                sc, bad = _fast_bilingual_semantic_score(zh_s, en_s, _get_hint(en_s))
                old_sem += sc
                if bad:
                    old_bad += 1
            else:
                old_sem -= 900
                if (zh_s and len(re.sub(r"[\s\W_]+", "", zh_s)) >= 5) or (
                    en_s and len(_EN_WORD_RE.findall(en_s.lower())) >= 4
                ):
                    old_heavy_orphans += 1

        # Exact monotonic 2D DP inside the small local window
        NEG_INF = -10**12
        dp = [[NEG_INF] * (k_en + 1) for _ in range(m + 1)]
        parent: list[list[tuple[int, int, str] | None]] = [[None] * (k_en + 1) for _ in range(m + 1)]
        dp[0][0] = 0

        def pair_score(ci1: int, ci2: int, ej1: int, ej2: int) -> int:
            c_s, c_e = int(cn_atoms[ci1]["start_ms"]), int(cn_atoms[ci2 - 1]["end_ms"])
            e_s, e_e = int(en_atoms[ej1]["start_ms"]), int(en_atoms[ej2 - 1]["end_ms"])
            mid_dist = abs((c_s + c_e) * 0.5 - (e_s + e_e) * 0.5)
            if mid_dist > 5500:
                return NEG_INF
            if not has_raw_times and abs(ci1 - ej1) > 4:
                return NEG_INF
            zh_j = _join_merged_slice_texts([cn_atoms[x]["zh"] for x in range(ci1, ci2)])
            en_j = _join_merged_slice_texts([en_atoms[x]["en"] for x in range(ej1, ej2)])
            zh_h = " ".join(hint_map.get(en_atoms[x]["en"], "") for x in range(ej1, ej2)).strip()
            sem_sc, _ = _fast_bilingual_semantic_score(zh_j, en_j, zh_h)
            if has_raw_times:
                # True unmerged track timestamps: meaningful proximity weight
                time_sc = 1200 - int(round(mid_dist * 0.45))
            else:
                # Already-merged rows share identical timestamps by construction; keep proximity
                # as a gentle tie-breaker so fixing a 1-line shift isn't penalized -1000/row!
                time_sc = 400 - int(round(mid_dist * 0.12))
            multi_pen = -1100 if (ci2 - ci1 > 1 or ej2 - ej1 > 1) else 0
            # Guard against dumping an unrelated full sentence onto an already-matched neighbor
            # in (1, 2) or (2, 1) just to dodge a mismatch penalty elsewhere!
            if ej2 - ej1 == 2 and ci2 - ci1 == 1:
                u_z, u_e = _visual_lang_units(zh_j, en_j)
                if u_e > u_z * 1.75 + 16:
                    s_a, _ = _fast_bilingual_semantic_score(zh_j, en_atoms[ej1]["en"], hint_map.get(en_atoms[ej1]["en"], ""))
                    s_b, _ = _fast_bilingual_semantic_score(zh_j, en_atoms[ej1 + 1]["en"], hint_map.get(en_atoms[ej1 + 1]["en"], ""))
                    if s_a <= 0 or s_b <= 0:
                        multi_pen -= 2400
            elif ci2 - ci1 == 2 and ej2 - ej1 == 1:
                u_z, u_e = _visual_lang_units(zh_j, en_j)
                if u_z > u_e * 1.75 + 16:
                    s_a, _ = _fast_bilingual_semantic_score(cn_atoms[ci1]["zh"], en_j, zh_h)
                    s_b, _ = _fast_bilingual_semantic_score(cn_atoms[ci1 + 1]["zh"], en_j, zh_h)
                    if s_a <= 0 or s_b <= 0:
                        multi_pen -= 2400
            return sem_sc + time_sc + multi_pen

        for i in range(m + 1):
            for j in range(k_en + 1):
                cur_v = dp[i][j]
                if cur_v <= NEG_INF // 2:
                    continue
                # Skip CN cue
                if i < m:
                    zh_skip_len = len(re.sub(r"[\s\W_]+", "", cn_atoms[i]["zh"]))
                    skip_pen = -900 if zh_skip_len <= 4 else -2400
                    if cur_v + skip_pen > dp[i + 1][j]:
                        dp[i + 1][j] = cur_v + skip_pen
                        parent[i + 1][j] = (i, j, "skip_c")
                # Skip EN cue (cheap for 1-2 word interjections like 'Ah.', 'Oh.', 'Yeah.')
                if j < k_en:
                    en_skip_w = len(_EN_WORD_RE.findall(en_atoms[j]["en"].lower()))
                    skip_pen = -800 if en_skip_w <= 2 else -2400
                    if cur_v + skip_pen > dp[i][j + 1]:
                        dp[i][j + 1] = cur_v + skip_pen
                        parent[i][j + 1] = (i, j, "skip_e")
                # Match (1,1), (1,2), (2,1)
                for dc, de in ((1, 1), (1, 2), (2, 1)):
                    if i + dc <= m and j + de <= k_en:
                        ps = pair_score(i, i + dc, j, j + de)
                        if ps > NEG_INF // 2 and cur_v + ps > dp[i + dc][j + de]:
                            dp[i + dc][j + de] = cur_v + ps
                            parent[i + dc][j + de] = (i, j, f"match_{dc}_{de}")

        # Reconstruct path
        ops: list[tuple[int, int, int, int, str]] = []
        ci, ej = m, k_en
        while ci > 0 or ej > 0:
            step = parent[ci][ej]
            if step is None:
                break
            pi, pj, kind = step
            ops.append((pi, ci, pj, ej, kind))
            ci, ej = pi, pj
        ops.reverse()

        rebuilt: list[dict[str, Any]] = []
        new_sem = 0
        new_bad = 0
        new_heavy_orphans = 0
        for ci1, ci2, ej1, ej2, kind in ops:
            if kind == "skip_c":
                row_c = dict(cn_atoms[ci1])
                row_c.pop("_expanded_from", None)
                row_c["en"] = ""
                rebuilt.append(row_c)
                new_sem -= 900
                if len(re.sub(r"[\s\W_]+", "", row_c["zh"])) >= 5:
                    new_heavy_orphans += 1
            elif kind == "skip_e":
                row_e = dict(en_atoms[ej1])
                row_e.pop("_expanded_from", None)
                row_e["zh"] = ""
                rebuilt.append(row_e)
                new_sem -= 900
                if len(_EN_WORD_RE.findall(row_e["en"].lower())) >= 4:
                    new_heavy_orphans += 1
            else:
                cn_sl = cn_atoms[ci1:ci2]
                en_sl = en_atoms[ej1:ej2]
                cn_remerged = (
                    len(cn_sl) >= 2
                    and cn_sl[0].get("_expanded_from") is not None
                    and all(x.get("_expanded_from") == cn_sl[0].get("_expanded_from") for x in cn_sl)
                )
                en_remerged = (
                    len(en_sl) >= 2
                    and en_sl[0].get("_expanded_from") is not None
                    and all(x.get("_expanded_from") == en_sl[0].get("_expanded_from") for x in en_sl)
                )
                zh_j = (
                    " ".join(f"- {x['zh'].strip()}" for x in cn_sl if (x.get("zh") or "").strip())
                    if cn_remerged
                    else _join_merged_slice_texts([x["zh"] for x in cn_sl])
                )
                en_j = (
                    " ".join(f"- {x['en'].strip()}" for x in en_sl if (x.get("en") or "").strip())
                    if en_remerged
                    else _join_merged_slice_texts([x["en"] for x in en_sl])
                )
                zh_h = " ".join(hint_map.get(en_atoms[x]["en"], "") for x in range(ej1, ej2)).strip()
                sc, bad = _fast_bilingual_semantic_score(zh_j, en_j, zh_h)
                new_sem += sc
                if bad:
                    new_bad += 1
                # Respect the chosen master track even when the local path changes.
                # On already-merged subtitles without raw track times, never union two different
                # row slots (which would double cue durations and create 100% overlaps).
                cs, ce = int(cn_atoms[ci1]["start_ms"]), int(cn_atoms[ci2 - 1]["end_ms"])
                es, ee = int(en_atoms[ej1]["start_ms"]), int(en_atoms[ej2 - 1]["end_ms"])
                base_r = dict(cn_atoms[ci1] if time_base == "zh" else en_atoms[ej1])
                base_r.pop("_expanded_from", None)
                eff_base = time_base if (has_raw_times and not window_had_split) or time_base != "union" else "en"
                base_r["start_ms"], base_r["end_ms"] = _resolve_merged_times(
                    cs, ce, es, ee, eff_base, es, ee
                )
                if has_raw_times:
                    base_r.update(_cn_s=cs, _cn_e=ce, _en_s=es, _en_e=ee)
                base_r["zh"] = zh_j
                base_r["en"] = en_j
                rebuilt.append(base_r)

        heavy_ok = (new_heavy_orphans <= old_heavy_orphans) or (
            new_bad < old_bad and new_sem >= old_sem + 2500
        )
        if heavy_ok and (
            (new_bad < old_bad and new_sem >= old_sem + 900)
            or (new_bad <= old_bad and new_sem >= old_sem + 1800)
        ):
            rebuilt.extend(preserved_notes)
            rebuilt.sort(key=lambda r: (int(r["start_ms"]), int(r["end_ms"])))
            out_rows.extend(rebuilt)
            repaired_windows += 1
            repaired_cues += max(1, abs(old_bad - new_bad) + sum(
                1 for a, b in zip(dlg_win, rebuilt)
                if (a.get("zh"), a.get("en")) != (b.get("zh"), b.get("en"))
            ))
        else:
            out_rows.extend(dict(r) for r in win)
        cursor = hi + 1

    out_rows.extend(dict(subtitles[k]) for k in range(cursor, n))

    # Pair adjacent overlapping standalone Chinese title/scene cards (e.g. '《拿钱就跑》') with
    # standalone English Title-Case cards (e.g. '"Take the Money and Run."') when both were orphaned.
    paired_cards = 0
    if len(out_rows) >= 2:
        merged_cards: list[dict[str, Any]] = []
        skip_card: set[int] = set()
        for ci, cr in enumerate(out_rows):
            if ci in skip_card:
                continue
            cz = (cr.get("zh") or "").strip()
            ce = (cr.get("en") or "").strip()
            if (
                not _is_top_pos(cr)
                and not cr.get("motion")
                and not cr.get("credit")
                and cz
                and not ce
                and _is_zh_scene_note(cz)
            ):
                cs, cend = int(cr["start_ms"]), int(cr["end_ms"])
                best_ej = -1
                best_ov = 99
                for ej in range(max(0, ci - 2), min(len(out_rows), ci + 3)):
                    if ej == ci or ej in skip_card:
                        continue
                    er = out_rows[ej]
                    ez = (er.get("zh") or "").strip()
                    ee = (er.get("en") or "").strip()
                    if (
                        not ez
                        and ee
                        and not _is_top_pos(er)
                        and not is_sdh_sound_cue(ee)
                        and not _is_en_spoken_dialogue_not_note(ee)
                    ):
                        ov = min(cend, int(er["end_ms"])) - max(cs, int(er["start_ms"]))
                        if ov > best_ov:
                            best_ov = ov
                            best_ej = ej
                if best_ej >= 0:
                    er = out_rows[best_ej]
                    skip_card.add(best_ej)
                    comb = dict(cr)
                    comb["en"] = (er.get("en") or "").strip()
                    comb["start_ms"], comb["end_ms"] = _resolve_merged_times(
                        cs, cend, int(er["start_ms"]), int(er["end_ms"]),
                        time_base, cs, cend,
                    )
                    merged_cards.append(comb)
                    paired_cards += 1
                    continue
            merged_cards.append(cr)
        if paired_cards:
            out_rows = merged_cards
            repaired_cues += paired_cards
            repaired_windows += paired_cards

    # Cross-cue clause boundary rebalancing for any straddling sentences/clauses remaining after DP
    out_rows, rebalanced_post = _rebalance_cross_cue_boundaries(out_rows, hint_map)
    rebalanced_cnt = rebalanced_pre + rebalanced_post
    if rebalanced_cnt > 0:
        repaired_cues += rebalanced_cnt

    if repaired_windows > 0 or rebalanced_cnt > 0:
        reindex_subtitles(out_rows)
        rem_suspect = len(detect_misaligned_bilingual_cues(out_rows))
    else:
        rem_suspect = len(flagged)
    return out_rows, {
        "flagged_count": flagged_count,
        "repaired_windows": repaired_windows,
        "repaired_cues": repaired_cues,
        "rebalanced_boundaries": rebalanced_cnt,
        "remaining_suspect_count": rem_suspect,
    }


def _find_best_orphan_neighbor(
    subs: list[dict[str, Any]], idx: int
) -> tuple[int, int]:
    """
    If subs[idx] is a non-top single-language row whose timestamp overlaps (or touches <= 60ms)
    an adjacent row (idx-1 or idx+1) that possesses the OTHER language, return (neighbor_idx, overlap_ms).
    Otherwise return (-1, -999999).
    """
    cur = subs[idx]
    if _is_top_pos(cur) or cur.get("motion") or cur.get("credit"):
        return -1, -999999
    zh = (cur.get("zh") or "").strip()
    en = (cur.get("en") or "").strip()
    if not (bool(zh) ^ bool(en)):
        return -1, -999999
    single_txt = zh or en
    if (zh and _is_zh_scene_note(zh)) or is_pure_sdh_noise(single_txt) or is_sdh_sound_cue(single_txt) or is_credits_or_watermark(single_txt):
        return -1, -999999

    c_s, c_e = int(cur["start_ms"]), int(cur["end_ms"])
    best_nb = -1
    best_ov = -999999
    for nb in (idx - 1, idx + 1):
        if nb < 0 or nb >= len(subs):
            continue
        other = subs[nb]
        if _is_top_pos(other) or other.get("motion") or other.get("credit"):
            continue
        o_zh = (other.get("zh") or "").strip()
        o_en = (other.get("en") or "").strip()
        if _is_zh_scene_note(o_zh) or is_credits_or_watermark(o_zh) or is_credits_or_watermark(o_en):
            continue
        # Neighbor must have the language that cur is missing, AND also have cur's language
        # (classic 1-to-2 split where neighbor got paired and cur was left orphaned!)
        if zh and not (o_en and o_zh and not is_pure_sdh_noise(o_en)):
            continue
        if en and not (o_zh and o_en):
            continue
        # Never merge a ♪ music lyric row into an adjacent non-music spoken dialogue row
        cur_music = bool(cur.get("lyric") or re.search(r"[♪♫♬]", single_txt))
        oth_music = bool(other.get("lyric") or re.search(r"[♪♫♬]", f"{o_zh} {o_en}"))
        if cur_music != oth_music:
            continue

        ov = min(c_e, int(other["end_ms"])) - max(c_s, int(other["start_ms"]))
        min_ov = 0
        # When `other` carries dual-speaker turns on the language `cur` is missing while lacking
        # dual turns on `cur`'s language (e.g. EN '- A - B' paired 1:1 with ZH 'B', leaving ZH 'A'
        # right before it with a small timestamp gap), allow up to 700ms gap!
        if zh and _extract_dual_speaker_turns(o_en) and not _extract_dual_speaker_turns(o_zh):
            min_ov = -700
        elif en and _extract_dual_speaker_turns(o_zh) and not _extract_dual_speaker_turns(o_en):
            min_ov = -700
        elif "_cn_s" in other and "_en_s" in other:
            # With two source tracks, only overlap with the *opposite* line
            # supports a split. A few frames of jitter or a wider output union
            # should not attach an untranslated sentence to a complete pair.
            src = "_en" if zh else "_cn"
            ov = min(c_e, other[src + "_e"]) - max(c_s, other[src + "_s"])
            min_ov = min(250, max(100, (c_e - c_s) // 4))
        if ov >= min_ov and ov > best_ov:
            best_ov = ov
            best_nb = nb
    return best_nb, best_ov


LONG_ZH_MAX_CHARS = 28
LONG_EN_MAX_CHARS = 84


def is_overlong_cue(
    cue: dict[str, Any],
    zh_max: int = LONG_ZH_MAX_CHARS,
    en_max: int = LONG_EN_MAX_CHARS,
) -> bool:
    """Return True if a bottom dialogue cue exceeds comfortable single-line character limits."""
    if _is_top_pos(cue) or cue.get("motion") or cue.get("credit"):
        return False
    zh = (cue.get("zh") or "").strip()
    en = (cue.get("en") or "").strip()
    if (bool(zh) ^ bool(en)) and is_credits_or_watermark(zh or en):
        return False
    zh_len = len(re.sub(r"\s+", "", zh))
    en_len = foreign_visual_units(en)
    return zh_len > zh_max or en_len > en_max


def diagnose_bilingual_issues(subtitles: list[dict[str, Any]]) -> dict[str, Any]:
    """
    Scan subtitle list and return exact counts of auto-fixable bilingual issues:
      - split_orphan_count: 1-to-2 split-sentence orphans (like #19 '因为我知道' + #20 '...for, I know...')
      - pure_sdh_row_count: pure SDH sound-effect rows like '(grunts)', '(breathes deeply)', '♪'
      - inline_sdh_count: dialogue rows containing inline SDH tags like '(Paul) Sister...' or '... (chuckles)'
      - foreign_note_count: foreign-language annotated ZH-only rows like '(哈克南语)...'
      - missing_trans_count: genuine untranslated single-language dialogue rows
      - time_overlap_count: adjacent bottom dialogue rows with overlapping timestamps
      - long_cue_count: overlong bottom dialogue rows (>28 ZH chars or >84 EN chars)
    """
    split_orphan_count = 0
    pure_sdh_row_count = 0
    inline_sdh_count = 0
    foreign_note_count = 0
    credit_row_count = 0
    dual_speaker_count = 0
    orphan_dash_count = 0
    missing_trans_count = 0
    time_overlap_count = remaining_overlaps(subtitles)
    long_cue_count = 0
    speakers = _japanese_sdh_speakers(subtitles)

    for i, s in enumerate(subtitles):
        zh = (s.get("zh") or "").strip()
        en = (s.get("en") or "").strip()
        is_top = _is_top_pos(s)
        st = int(s.get("start_ms", 0))
        ed = int(s.get("end_ms", 0))

        if s.get("credit") or ((bool(zh) ^ bool(en)) and is_credits_or_watermark(zh or en)):
            credit_row_count += 1
            continue

        clean_zh, clean_en = _clean_sdh_fields(s, speakers, clean_inline=True)
        if (zh or en) and not (clean_zh or clean_en):
            pure_sdh_row_count += 1
            continue

        if not is_top and not s.get("motion"):
            if is_overlong_cue(s):
                long_cue_count += 1
            zt = _extract_dual_speaker_turns(zh) if zh else None
            et = _extract_dual_speaker_turns(en) if en else None
            if (zt and len(zt) == 2) or (et and len(et) == 2):
                if ed - st >= 1400:
                    dual_speaker_count += 1
            elif re.match(r"^-(?![-\d])\s*\S", zh) or re.match(r"^-(?![-\d])\s*\S", en):
                orphan_dash_count += 1

        if (clean_zh, clean_en) != (zh, en):
            inline_sdh_count += 1

        nb, _ = _find_best_orphan_neighbor(subtitles, i)
        if nb >= 0:
            split_orphan_count += 1
            continue

        if bool(clean_zh) ^ bool(clean_en):
            if clean_zh and is_foreign_lang_annotated(clean_zh):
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
        "long_cue_count": long_cue_count,
        "misaligned_count": len(detect_misaligned_bilingual_cues(subtitles)),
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


def _clean_sdh_fields(
    row: dict[str, Any], speakers: set[str], clean_inline: bool
) -> tuple[str, str]:
    zh = (row.get("zh") or "").strip()
    en = (row.get("en") or "").strip()
    if row.get("motion") or row.get("credit"):
        return zh, en
    known_speakers = set() if _is_top_pos(row) else speakers

    def clean_text(text: str, *, foreign: bool) -> str:
        if not text:
            return text
        if is_sdh_sound_cue(text):
            return ""
        has_music = _has_music_symbol(text)
        if has_music and (
            not clean_inline
            or not foreign
            or known_speakers
            or has_jp_kana(text)
            or has_hangul(text)
        ):
            return text
        if not clean_inline:
            return text

        standalone_tags = bool(_SDH_FULL_LINE_RE.fullmatch(text))
        prefixes = _sdh_speaker_prefixes(text) if known_speakers and not standalone_tags else {}
        replaced = False

        def strip_cjk_tag(match: re.Match[str]) -> str:
            nonlocal replaced
            inner = match[0][1:-1].strip()
            name = _sdh_person_tag(inner)
            if name in known_speakers and (standalone_tags or match.start() in prefixes):
                replaced = True
                return "\n"
            if _is_cjk_sound_tag(inner) or (
                not foreign
                and not (_SDH_SOURCE_NOTE_RE.match(inner) or _SDH_SCENE_LABEL_RE.search(inner))
                and _is_zh_inline_sdh_tag(match[0])
            ):
                replaced = True
                return " "
            return match[0]

        result = text if has_music else _CJK_SDH_TAG_RE.sub(strip_cjk_tag, text)
        if foreign and not (known_speakers or has_jp_kana(text) or has_hangul(text)):
            if not standalone_tags:
                result = _SDH_INLINE_TAG_COLON_RE.sub(
                    lambda m: m[0] if has_cjk(m[0]) else m.group(1), result
                )
                result = _SDH_INLINE_TAG_RE.sub(
                    lambda m: m[0] if has_cjk(m[0]) else " ", result
                )
            result = _SDH_SPEAKER_LEAD_RE.sub(r"\1", result)
            result = _SDH_SPEAKER_DASH_RE.sub(r"\1", result)
            result = _SDH_SPEAKER_INLINE_RE.sub(" ", result)
            result = _SDH_DANGLING_COLON_LEAD_RE.sub(r"\1", result)
            result = _SDH_DANGLING_COLON_DASH_RE.sub(r"\1", result)
            result = _SDH_DANGLING_COLON_INLINE_RE.sub(" ", result)
        if not replaced and result == text:
            return text

        if "\n" in result and known_speakers:
            turns = []
            for line in result.splitlines():
                line = re.sub(r"^[-－](?![-－\d])\s*|(?:^|\s)[-－]$", "", line.strip()).strip()
                if line:
                    turns.append(line)
            if len(turns) > 1:
                return " ".join(f"- {turn}" for turn in turns)
            result = " ".join(turns)

        result = re.sub(r"[ \t]+", " ", result).strip()
        result = re.sub(r"^(?:[-－](?![-－\d])\s*){2,}", "", result).strip()
        result = re.sub(r"(?:^|\s)[-－]\s*$", "", result).strip()
        if not foreign:
            result = re.sub(r"([！？])\s*\1+", r"\1", result)
        if not _extract_dual_speaker_turns(result):
            result = re.sub(r"^[-－](?![-－\d])\s*", "", result).strip()
        if re.fullmatch(r"[\s♪♫♬\-－？！?!。，,、；;…:：]+", result) or is_sdh_sound_cue(result):
            return ""
        return result

    return clean_text(zh, foreign=False), clean_text(en, foreign=True)


def clean_sdh_and_hearing_tags(
    subtitles: list[dict[str, Any]],
    remove_empty_rows: bool = True,
    clean_inline: bool = True,
) -> tuple[list[dict[str, Any]], dict[str, int]]:
    """
    Strip SDH sound effects and speaker tags,
    and optionally remove rows that become completely empty afterwards.
    """
    cleaned_list: list[dict[str, Any]] = []
    removed_rows = 0
    cleaned_inline = 0
    speakers = _japanese_sdh_speakers(subtitles) if clean_inline else set()

    for item in subtitles:
        row = dict(item)
        old_zh = (row.get("zh") or "").strip()
        old_en = (row.get("en") or "").strip()
        zh, en = _clean_sdh_fields(row, speakers, clean_inline)
        if (zh or en) and (zh, en) != (old_zh, old_en):
            cleaned_inline += 1

        if (zh or en) and (_has_music_symbol(zh) or _has_music_symbol(en) or row.get("lyric")) and not row.get("credit"):
            row["lyric"] = True
            if not row.get("motion") and row.get("pos") != "top_right":
                row["pos"] = "top_right"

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

    # Priority 0: explicit dual-speaker dialogue ('- Speaker A - Speaker B'), stripping '-' cleanly
    turns = _extract_dual_speaker_turns(txt)
    if turns and len(turns) == 2:
        return turns[0], turns[1]
    dash_m = list(re.finditer(r"\s+-\s+", txt))
    if len(dash_m) == 1:
        idx = dash_m[0].start()
        p1 = _strip_leading_speaker_dash(txt[:idx])
        p2 = _strip_leading_speaker_dash(txt[idx:])
        if p1 and p2:
            return p1, p2

    ratio_first = max(0.12, min(0.88, ratio_first))
    is_space_free_script = (not is_english_long) or _is_japanese_line(txt) or (has_cjk(txt) and txt.count(" ") <= 1)
    if is_space_free_script:
        # CJK / Japanese splitting guided by punctuation + clause particles + ratio
        n = len(txt)
        target = n * ratio_first
        best_cut = max(1, min(n - 1, int(round(target))))
        best_score = -1e9
        for m in re.finditer(r"([，,。？！?!；;、…\s　]+|(?:けれど|けど|から|ので|のに)(?=[^\s]))", txt):
            cut = m.end()
            if 1 <= cut <= n - 1:
                sc = 4.0 - abs(cut - target) / max(1.0, n) * 12.0
                if sc > best_score:
                    best_score = sc
                    best_cut = cut
        return txt[:best_cut].strip(), txt[best_cut:].strip()

    # Alphabetic / Korean word-boundary splitting with semantic token matching against hint_first!
    words = txt.split()
    if len(words) < 2:
        return txt, ""

    stop_words = {"the", "a", "an", "to", "of", "in", "on", "at", "is", "are", "was", "were"}
    hint_tokens = {
        w
        for w in re.findall(r"[\w']+", (hint_first or "").lower(), flags=re.UNICODE)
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
            left_toks = set(re.findall(r"[\w']+", left_str.lower(), flags=re.UNICODE))
            right_toks = set(re.findall(r"[\w']+", right_str.lower(), flags=re.UNICODE))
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


_EN_SENTENCE_BREAK_RE = re.compile(r'[.!?]["”’\')\]]*\s+(?=[A-Z0-9"“‘\'(\[])')


def _visual_lang_units(zh: str, en: str) -> tuple[float, float]:
    zh_clean = re.sub(r"[\s\W_]+", "", zh or "")
    en_clean = re.sub(r"\s+", " ", (en or "").strip())
    return float(len(zh_clean)) * 3.0, float(len(en_clean))


def _heal_shifted_orphan_chains(
    work: list[dict[str, Any]],
) -> tuple[list[dict[str, Any]], int]:
    """
    Recover 3-cue rapid-crosstalk slips ending in a single-language orphan:
      c0: [short ZH | EN_part1. EN_part2.]
      c1: [ZH_part2 | EN_part3]
      c2: [ZH_part3 | '']   (ZH-only orphan)
    (and the symmetric mirror with an EN-only orphan at c2).
    Only fires when all 3 cues are tightly contiguous (<= 350ms), c0 has a clean
    sentence boundary, and shifting strictly reduces bilingual length imbalance.
    """
    n = len(work)
    if n < 3:
        return work, 0

    def _eligible(row: dict[str, Any]) -> bool:
        return (
            not _is_top_pos(row)
            and not row.get("motion")
            and not row.get("credit")
            and not row.get("lyric")
        )

    out = [dict(x) for x in work]
    healed = 0
    i = 0
    while i + 2 < n:
        c0, c1, c2 = out[i], out[i + 1], out[i + 2]
        if not (_eligible(c0) and _eligible(c1) and _eligible(c2)):
            i += 1
            continue
        gap01 = int(c1.get("start_ms", 0)) - int(c0.get("end_ms", 0))
        gap12 = int(c2.get("start_ms", 0)) - int(c1.get("end_ms", 0))
        if gap01 > 350 or gap12 > 350 or gap01 < -500 or gap12 < -500:
            i += 1
            continue

        z0, e0 = (c0.get("zh") or "").strip(), (c0.get("en") or "").strip()
        z1, e1 = (c1.get("zh") or "").strip(), (c1.get("en") or "").strip()
        z2, e2 = (c2.get("zh") or "").strip(), (c2.get("en") or "").strip()

        # Case 1: c0 & c1 bilingual, c2 is a clean ZH-only orphan, c0.en holds 2+ sentences
        if (
            z0 and e0 and z1 and e1 and z2 and not e2
            and not is_credits_or_watermark(z2)
            and not is_sdh_sound_cue(z2)
            and not _is_zh_scene_note(z2)
            and _has_multiple_en_utterances(e0)
        ):
            splits = [m.end() for m in _EN_SENTENCE_BREAK_RE.finditer(e0)]
            u0z, u0e = _visual_lang_units(z0, e0)
            u1z, u1e = _visual_lang_units(z1, e1)
            u2z, _ = _visual_lang_units(z2, "")
            before_c1 = abs(u1z - u1e)
            before_total = abs(u0z - u0e) + before_c1 + u2z
            best: tuple[float, str, str] | None = None
            for pos in splits:
                e_head = e0[:pos].strip()
                e_tail = e0[pos:].strip()
                if len(re.findall(r"[A-Za-z0-9']+", e_head)) < 2 or len(re.findall(r"[A-Za-z0-9']+", e_tail)) < 2:
                    continue
                _, uh = _visual_lang_units("", e_head)
                _, ut = _visual_lang_units("", e_tail)
                after_c1 = abs(u1z - ut)
                after_total = abs(u0z - uh) + after_c1 + abs(u2z - u1e)
                if after_c1 < before_c1 and after_total <= before_total * 0.65:
                    if best is None or after_total < best[0]:
                        best = (after_total, e_head, e_tail)
            if best is not None:
                _, e_head, e_tail = best
                c0["en"] = e_head
                c1["en"] = e_tail
                c2["en"] = e1
                healed += 1
                i += 3
                continue

        # Case 2: symmetric mirror — c0 & c1 bilingual, c2 is a clean EN-only orphan, c0.zh holds 2+ clauses
        if (
            z0 and e0 and z1 and e1 and e2 and not z2
            and not is_credits_or_watermark(e2)
            and not is_pure_sdh_noise(e2)
            and _has_multiple_zh_clauses(z0)
        ):
            u0z, u0e = _visual_lang_units(z0, e0)
            u1z, u1e = _visual_lang_units(z1, e1)
            _, u2e = _visual_lang_units("", e2)
            before_c1 = abs(u1z - u1e)
            before_total = abs(u0z - u0e) + before_c1 + u2e
            ratio = max(0.2, min(0.8, u0e / max(1.0, u0e + u1e)))
            z_head, z_tail, z_tier, _ = _find_tiered_split_point(z0, ratio)
            if z_tier >= 1 and len(z_head) >= 2 and len(z_tail) >= 2:
                uh, _ = _visual_lang_units(z_head, "")
                ut, _ = _visual_lang_units(z_tail, "")
                after_c1 = abs(ut - u1e)
                after_total = abs(uh - u0e) + after_c1 + abs(u1z - u2e)
                if after_c1 < before_c1 and after_total <= before_total * 0.65:
                    c0["zh"] = z_head
                    c1["zh"] = z_tail
                    c2["zh"] = z1
                    healed += 1
                    i += 3
                    continue

        i += 1
    return out, healed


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

    # First, recover 3-cue rapid-crosstalk slips ending in a single-language orphan
    # before orphan-merging would otherwise glue the orphan onto the wrong cue.
    work, chain_healed = _heal_shifted_orphan_chains(work)
    fixed_count += chain_healed

    # First, pair any touching/overlapping complementary single-language neighbors
    # (e.g., ZH-only '趴下！' [4:25-4:28] immediately touching EN-only 'Get down!' [4:28-4:29]).
    comp_merged: list[dict[str, Any]] = []
    ci = 0
    while ci < len(work):
        if ci + 1 < len(work):
            a, b = work[ci], work[ci + 1]
            az, ae = (a.get("zh") or "").strip(), (a.get("en") or "").strip()
            bz, be = (b.get("zh") or "").strip(), (b.get("en") or "").strip()
            complementary = (bool(az) and not ae and bool(be) and not bz) or (
                bool(ae) and not az and bool(bz) and not be
            )
            if (
                complementary
                and not _is_top_pos(a)
                and not _is_top_pos(b)
                and not a.get("motion")
                and not b.get("motion")
                and not a.get("lyric")
                and not b.get("lyric")
            ):
                zh_txt, en_txt = (az, be) if az else (bz, ae)
                ov = min(int(a["end_ms"]), int(b["end_ms"])) - max(int(a["start_ms"]), int(b["start_ms"]))
                if (
                    ov >= 0
                    and not is_credits_or_watermark(zh_txt)
                    and not is_credits_or_watermark(en_txt)
                    and not is_sdh_sound_cue(zh_txt)
                    and not is_pure_sdh_noise(en_txt)
                    and not (_is_zh_scene_note(zh_txt) and _is_en_spoken_dialogue_not_note(en_txt))
                ):
                    merged_row = dict(a)
                    merged_row["start_ms"] = min(int(a["start_ms"]), int(b["start_ms"]))
                    merged_row["end_ms"] = max(int(a["end_ms"]), int(b["end_ms"]))
                    merged_row["zh"] = zh_txt
                    merged_row["en"] = en_txt
                    comp_merged.append(merged_row)
                    fixed_count += 1
                    ci += 2
                    continue
        comp_merged.append(work[ci])
        ci += 1
    work = comp_merged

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

        _repair_adjacent_cue_boundary(r1, r2)

    return reindex_subtitles(work), fixed_count


def _ordered_dialogue(subtitles: list[dict[str, Any]]) -> list[dict[str, Any]]:
    return sorted((r for r in subtitles if not _is_top_pos(r) and not r.get("motion")),
                  key=lambda r: int(r.get("start_ms", 0)))


def remaining_overlaps(subtitles: list[dict[str, Any]]) -> int:
    last_end = -1
    count = 0
    for row in _ordered_dialogue(subtitles):
        if int(row.get("start_ms", 0)) < last_end:
            count += 1
        last_end = max(last_end, int(row.get("end_ms", 0)))
    return count


def fix_overlapping_timestamps(subtitles: list[dict[str, Any]]) -> tuple[list[dict[str, Any]], int]:
    """Trim chronological dialogue while preserving table order and avoiding flash-cue clipping."""
    out = [dict(x) for x in subtitles]
    orig_idx = {id(row): idx for idx, row in enumerate(out)}
    fixed = 0
    for _pass in range(3):
        ordered = _ordered_dialogue(out)
        pass_fixed = 0
        for prev, row in zip(ordered, ordered[1:]):
            p_start, p_end = int(prev["start_ms"]), int(prev["end_ms"])
            r_start, r_end = int(row["start_ms"]), int(row["end_ms"])
            if p_end <= r_start:
                continue
            # If `prev` actually appeared AFTER `row` in table order and wraps a short interjection
            # near its start while continuing far past `row`, move `prev`'s start after `row`
            # instead of crushing `prev` into a ~0.3s flash cue!
            if (
                orig_idx[id(prev)] > orig_idx[id(row)]
                and r_end + 20 + 250 <= p_end
                and (p_end - r_end) > (r_start - p_start)
            ):
                prev["start_ms"] = r_end + 20
                pass_fixed += 1
            elif r_start - p_start >= 270:
                prev["end_ms"] = r_start - 20
                pass_fixed += 1
            elif _repair_adjacent_cue_boundary(prev, row):
                pass_fixed += 1
        fixed += pass_fixed
        if pass_fixed == 0:
            break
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
    r"(?<=[!！?？。.”\"'』」])\s+-(?![-\d])\s*(?=[A-Z\u00c0-\u024f\u0400-\u04ff\u3040-\u30ff\u4e00-\u9fff\uac00-\ud7af\"“‘'「『])"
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
        # Convert ASCII '...' and single '…' to standard Chinese double ellipsis '……'
        zh = re.sub(r"\.{3,}", "……", zh)
        zh = re.sub(r"…+", "……", zh)
        # Convert paired ASCII straight double quotes inside CJK text to Chinese curly quotes
        if '"' in zh and zh.count('"') % 2 == 0:
            zh = re.sub(r'"([^"]+)"', r"“\1”", zh)
    # Strip stray trailing slash or single dash artifacts (e.g. '他总得出门吧 /', '那上学呢 /？', '火车！-！', '哎哟…-')
    zh = re.sub(r"\s*/\s*([？！?!。，,]*)$", r"\1", zh)
    zh = re.sub(r"([！？?!])\s*[-－]\s*[！？?!]+$", r"\1", zh)
    zh = re.sub(r"(?<![\-－])[-－]\s*$", "", zh).strip()
    # Clear Chinese ! / ！ / ? / ？ tightly inside quotes/brackets without leaving inner spaces
    zh = re.sub(r"([“‘『「（\(])\s*[!！?？]+", r"\1", zh)
    zh = re.sub(r"\s*[!！?？]+([”’』」）》\)]+)", r"\1", zh)
    zh = re.sub(r"\s*[!！?？]+([\"'])(?=\s|$)", r"\1", zh)
    # Strip trailing periods/commas/semicolons/exclamations/questions right before optional closing quotes/brackets or end of turn
    zh = re.sub(r"[。，、；;!！?？]+([\"”’'』」）》\)]*)$", r"\1", zh)
    zh = re.sub(r"(?<!\.)\.(?!\.)([\"”’'』」）》\)]*)$", r"\1", zh)
    # Replace internal Chinese commas/enumeration commas/semicolons/periods/exclamations/questions with space
    zh = re.sub(r"[，、；!！?？]+", " ", zh)
    zh = re.sub(r"(?<=[\u4e00-\u9fff])\s*,\s*|\s*,\s*(?=[\u4e00-\u9fff])", " ", zh)
    zh = re.sub(r"。+", " ", zh)
    zh = re.sub(r"\s+", " ", zh).strip()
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


_OFFLINE_EN_ZH_ANCHORS: tuple[tuple[re.Pattern[str], tuple[str, ...], float], ...] = tuple(
    (re.compile(pat, re.IGNORECASE), zh_kws, w)
    for pat, zh_kws, w in (
        (r"\b(?:yeah|yep|yes|uh-huh|sure|alright|right|exactly)\b", ("对", "是", "没错", "嗯", "好", "行", "当然"), 2.4),
        (r"\b(?:we|us|our|ours|ourselves|let's|we're|we've|we'll|we'd)\b", ("我们", "咱们"), 2.2),
        (r"\b(?:she|her|hers|herself|she's|she'll|she'd)\b", ("她",), 2.6),
        (r"\b(?:he|him|his|himself|he's|he'll|he'd)\b", ("他",), 2.2),
        (r"\b(?:they|them|their|theirs|themselves|they're|they've|they'll)\b", ("他们", "她们", "它们"), 2.4),
        (r"\b(?:i|me|my|mine|myself|i'm|i'll|i've|i'd)\b", ("我",), 1.6),
        (r"\b(?:you|your|yours|yourself|you're|you'll|you've|you'd)\b", ("你", "您", "你们"), 1.6),
        (
            r"\b(?:not|never|no|nothing|nobody|nowhere|neither|without|none|"
            r"can't|cannot|won't|don't|doesn't|didn't|isn't|aren't|wasn't|weren't|"
            r"haven't|hasn't|hadn't|couldn't|wouldn't|shouldn't)\b",
            ("不", "没", "别", "未", "无", "非", "莫", "勿"),
            2.2,
        ),
        (r"\b(?:if|unless|whether|suppose|assuming)\b", ("如果", "要是", "假如", "倘若", "除非", "是否", "万一", "若"), 2.8),
        (r"\b(?:because|since|'cause)\b", ("因为", "由于", "既然"), 2.8),
        (r"\b(?:although|though|even\s+though|despite)\b", ("虽然", "尽管", "哪怕", "就算", "即使"), 2.8),
        (r"\b(?:but|however|yet)\b", ("但", "不过", "可是", "然而", "却"), 2.3),
        (r"\b(?:so|therefore|thus)\b", ("所以", "因此", "于是"), 2.2),
        (r"\b(?:before|until|till)\b", ("之前", "以前", "先", "直到", "才"), 2.4),
        (r"\b(?:after|once)\b", ("之后", "以后", "一旦"), 2.2),
        (r"next\s+week", ("下周", "下星期", "下礼拜"), 3.2),
        (r"last\s+week", ("上周", "上星期", "上礼拜"), 3.2),
        (r"next\s+(?:month|year)", ("下个月", "明年", "下年"), 3.0),
        (r"last\s+night", ("昨晚", "昨天晚上"), 3.0),
        (r"\btomorrow\b", ("明天", "明日"), 2.8),
        (r"\byesterday\b", ("昨天", "昨日"), 2.8),
        (r"\btonight\b", ("今晚", "今夜"), 2.8),
        (r"\btoday\b", ("今天", "今日"), 2.6),
        (r"\bnow\b", ("现在", "如今", "立刻", "马上"), 2.0),
        (r"\bagain\b", ("又", "再", "重新"), 2.0),
        (r"\balready\b", ("已经", "已", "早"), 2.2),
        (r"\bstill\b", ("还", "仍然", "依然"), 2.0),
        (r"\bwhy\b", ("为什么", "干嘛", "凭什么", "怎么"), 2.8),
        (r"\b(?:who|whom|whose)\b", ("谁",), 2.6),
        (r"\bwhere\b", ("哪", "何处"), 2.4),
        (r"\b(?:sorry|apolog\w*)\b", ("对不起", "抱歉", "不好意思"), 2.8),
        (r"\b(?:thank\w*|appreciate)\b", ("谢", "感激"), 2.8),
        (r"\bplease\b", ("请", "求", "拜托"), 2.4),
        (r"\b(?:wait|hold\s+on)\b", ("等", "慢着"), 2.4),
        (r"\b(?:lose|lost|losing)\b", ("失去", "丢", "输"), 2.8),
        (r"\b(?:meet|meeting|appointment)\b", ("见", "会面", "开会", "约", "会议"), 2.8),
        (r"\b(?:know|knew|known)\b", ("知道", "认识", "了解", "清楚"), 2.2),
        (r"\b(?:think|thought)\b", ("觉得", "认为", "想", "以为"), 2.0),
        (r"\b(?:want\w*|wanna)\b", ("想", "要", "希望"), 1.8),
        (r"\b(?:need\w*|gotta|must)\b", ("需要", "必须", "得", "非得"), 2.0),
        (r"\blove\w*\b", ("爱", "喜欢"), 2.6),
        (r"\b(?:kill\w*|murder\w*|dead|die\w*|dying)\b", ("杀", "死", "命"), 2.6),
        (r"\bhelp\w*\b", ("帮", "救"), 2.4),
        (r"\b(?:believe|trust)\b", ("相信", "信"), 2.6),
        (r"\b(?:remember|forget|forgot)\b", ("记得", "记住", "忘"), 2.6),
        (r"\b(?:tell|told|say|said|talk\w*|speak\w*)\b", ("说", "告诉", "讲", "谈"), 2.0),
        (r"\b(?:worry|worried|afraid|scared)\b", ("担心", "怕", "害怕", "恐惧"), 2.6),
    )
)

_CJK_HINT_STOP_CHARS = set("的了在是和有这那着个之与及而也都就把被让给向往从到对去来上下里外")

_EN_DISCOURSE_OPENERS = {
    "yeah", "yes", "yep", "no", "nope", "nah", "well", "oh", "ah", "uh", "um",
    "er", "hm", "hmm", "hey", "hi", "okay", "ok", "alright", "right", "sure",
    "look", "listen", "wait", "boy", "man", "god", "gosh", "jeez", "please",
}
_EN_HESITATION_FILLERS = {"uh", "um", "er", "ah", "hm", "hmm", "eh"}
_EN_TIGHT_LEFT_WORDS = {
    # Determiners / articles / possessives
    "a", "an", "the", "this", "that", "these", "those", "my", "your", "his",
    "her", "its", "our", "their", "some", "any", "every", "each", "another", "such",
    # Prepositions (never leave trailing at end of line 1)
    "of", "in", "on", "at", "to", "for", "with", "from", "by", "about", "into",
    "onto", "through", "between", "among", "without", "within", "during", "before",
    "after", "under", "over", "against", "toward", "towards", "upon", "across",
    "behind", "beyond", "despite", "via", "per",
    # Auxiliaries / modals / copulas / negations
    "am", "is", "are", "was", "were", "be", "been", "being", "have", "has", "had",
    "having", "do", "does", "did", "can", "could", "will", "would", "shall", "should",
    "may", "might", "must", "cannot", "can't", "won't", "don't", "doesn't", "didn't",
    "isn't", "aren't", "wasn't", "weren't", "haven't", "hasn't", "hadn't", "couldn't",
    "wouldn't", "shouldn't", "let's", "not", "never",
    # Nominative subject pronouns & tight modifiers ('you'/'it' excluded as they frequently end object VPs!)
    "i", "he", "she", "we", "they", "there",
    "i'm", "you're", "we're", "they're", "he's", "she's", "it's", "that's",
    "i've", "we've", "you've", "they've", "i'll", "we'll", "you'll", "he'll", "she'll",
    "i'd", "we'd", "you'd", "very", "too", "quite", "rather", "really", "just",
    "still", "even", "almost", "only", "next", "last",
}
_EN_CLAUSE_CONJ = {
    "because", "although", "though", "while", "whereas", "since", "unless",
    "until", "till", "before", "after", "when", "whenever", "where", "wherever",
    "if", "whether", "which", "who", "whom", "whose", "and", "but", "or", "so", "yet", "nor",
}
# After an acronym, capitals alone cannot distinguish "U.S. Embassy" from
# "U.S. The next day ...". Prefer a clear sentence starter or a later clause.
_EN_SENTENCE_STARTERS = _EN_CLAUSE_CONJ | _EN_DISCOURSE_OPENERS | {
    "a", "an", "the", "i", "you", "he", "she", "it", "we", "they", "there", "that",
    "this", "these", "those", "then", "now", "what", "how", "why", "do", "did", "can",
}
_EN_PREP_BREAK = {
    "with", "without", "for", "from", "in", "on", "at", "by", "about", "into",
    "through", "during", "despite", "to", "between", "against", "under", "over",
    "across", "toward", "towards",
}
_EN_VERB_PREP_TIGHT = {
    ("look", "at"), ("looked", "at"), ("looking", "at"),
    ("listen", "to"), ("listened", "to"), ("listening", "to"),
    ("wait", "for"), ("waited", "for"), ("waiting", "for"),
    ("talk", "to"), ("talked", "to"), ("talking", "to"),
    ("depend", "on"), ("depends", "on"), ("deal", "with"),
    ("belong", "to"), ("care", "about"), ("rely", "on"),
}

_ZH_OPENER_INTERJ_RE = re.compile(
    r"^(?:对|是|好|嗯|哦|噢|喂|嘿|嗨|行|没错|是的|好的|你看|听着|等等|等一下|其实|不过|但是|所以|那么|反正)[，,。！!？?\s]*$"
)
_ZH_CONNECTIVES = (
    "但是", "不过", "可是", "然而", "所以", "因此", "于是", "因为", "由于", "既然",
    "如果", "要是", "假如", "倘若", "除非", "虽然", "尽管", "哪怕", "就算", "即使",
    "而且", "并且", "或者", "还是", "然后", "接着", "结果", "毕竟", "其实", "否则",
    "不然", "只要", "只有", "无论", "不管", "还有", "与此同时",
)
_ZH_ATTACHED_RIGHT_CHARS = set("的了着过地得吗呢吧啊呀哇哦嘛啦呗们”）》】」』\"')]}.,，。？！?!；;、：:")
_EN_POSTPOSED_SUBORD_RE = re.compile(
    r"^(?:if|unless|because|since|although|though|even\s+though|before|after|until|till)\b",
    re.IGNORECASE,
)
_ZH_PREPOSED_SUBORD_RE = re.compile(
    r"^(?:如果|要是|假如|倘若|万一|除非|因为|由于|既然|虽然|尽管|哪怕|就算|即使|直到|在.{1,14}(?:之前|以前|之后|以后))"
)


def _bilingual_clause_affinity(
    zh_seg: str,
    en_seg: str,
    zh_hint_for_en: str = "",
) -> tuple[float, float]:
    """
    Compute `(matched_weight, expected_en_weight)` measuring semantic anchor overlap
    between `zh_seg` and `en_seg` using both our instant offline lexicon and optional
    neural projection hint `zh_hint_for_en`.
    """
    zh_s = (zh_seg or "").strip()
    en_s = (en_seg or "").strip()
    if not zh_s or not en_s:
        return 0.0, 0.0

    matched = 0.0
    possible = 0.0
    for pat, zh_kws, w in _OFFLINE_EN_ZH_ANCHORS:
        if pat.search(en_s):
            possible += w
            if any(kw in zh_s for kw in zh_kws):
                matched += w

    zh_nums = set(re.findall(r"\d+", zh_s))
    en_nums = set(re.findall(r"\d+", en_s))
    for num_tok in en_nums:
        possible += 3.0
        if num_tok in zh_nums:
            matched += 3.0

    zh_lats = {w.lower() for w in re.findall(r"[A-Za-z]{2,}", zh_s)}
    if zh_lats:
        en_lats = {w.lower() for w in re.findall(r"[A-Za-z]{2,}", en_s)}
        for common_lat in zh_lats & en_lats:
            if len(common_lat) >= 2:
                possible += 3.0
                matched += 3.0

    if "?" in en_s:
        possible += 2.0
        if re.search(r"[？?吗呢吧谁哪怎何几]", zh_s):
            matched += 2.0
    if "!" in en_s:
        possible += 1.4
        if re.search(r"[！!]", zh_s):
            matched += 1.4

    hint = (zh_hint_for_en or "").strip()
    if hint:
        hint_cjk = [c for c in CJK_RE.findall(hint) if c not in _CJK_HINT_STOP_CHARS]
        zh_cjk_set = set(CJK_RE.findall(zh_s))
        seen_chars: set[str] = set()
        for ch in hint_cjk:
            if ch in seen_chars:
                continue
            seen_chars.add(ch)
            possible += 1.1
            if ch in zh_cjk_set:
                matched += 1.1
        hint_clean = "".join(CJK_RE.findall(hint))
        zh_clean = "".join(CJK_RE.findall(zh_s))
        seen_bg: set[str] = set()
        for i in range(len(hint_clean) - 1):
            bg = hint_clean[i : i + 2]
            if bg in seen_bg or (bg[0] in _CJK_HINT_STOP_CHARS and bg[1] in _CJK_HINT_STOP_CHARS):
                continue
            seen_bg.add(bg)
            possible += 1.7
            if bg in zh_clean:
                matched += 1.7

    return matched, possible


def _fetch_fast_zh_anchor_hints(en_segments: list[str]) -> list[str]:
    """
    Lightweight zero-config batch projection of English candidate clauses into Chinese
    for cross-lingual anchor alignment & inversion detection. Gracefully returns empty
    strings on offline/timeout without raising errors.
    """
    if not en_segments:
        return []
    unique_non_empty: list[str] = []
    idx_map: dict[str, int] = {}
    for seg in en_segments:
        s = (seg or "").strip()
        if s and s not in idx_map:
            idx_map[s] = len(unique_non_empty)
            unique_non_empty.append(s)
    if not unique_non_empty:
        return [""] * len(en_segments)

    try:
        import httpx

        headers = {
            "User-Agent": (
                "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
                "(KHTML, like Gecko) Chrome/126.0.0.0 Safari/537.36"
            )
        }
        timeout = httpx.Timeout(connect=2.0, read=3.2, write=2.5, pool=2.0)
        translated: list[str] = []
        with httpx.Client(timeout=timeout, headers=headers) as client:
            chunk_size = 25
            for i in range(0, len(unique_non_empty), chunk_size):
                chunk = unique_non_empty[i : i + chunk_size]
                params = {"client": "dict-chrome-ex", "sl": "en", "tl": "zh-CN", "q": chunk}
                resp = client.post("https://clients5.google.com/translate_a/t", data=params)
                resp.raise_for_status()
                data = resp.json()
                if len(chunk) == 1:
                    if isinstance(data, list) and data:
                        first = data[0]
                        translated.append((first[0] if isinstance(first, list) else str(first)).strip())
                    else:
                        translated.append("")
                else:
                    for item in data:
                        if isinstance(item, list) and item:
                            translated.append(str(item[0]).strip())
                        else:
                            translated.append(str(item).strip())
        if len(translated) != len(unique_non_empty):
            return [""] * len(en_segments)
        return [translated[idx_map[seg.strip()]] if (seg or "").strip() in idx_map else "" for seg in en_segments]
    except Exception:
        return [""] * len(en_segments)


def _extract_waveform_pause_valleys(
    start_ms: int,
    end_ms: int,
    waveform_hint: dict[str, Any] | None,
) -> list[tuple[float, float]]:
    """
    Scan `waveform_hint` within [18%, 82%] of `(start_ms, end_ms)` and return up to 3
    prominent speaker breath pauses as `(relative_ratio_0_to_1, strength_0_to_1)`.
    """
    total_dur = end_ms - start_ms
    if total_dur < 1100 or not isinstance(waveform_hint, dict):
        return []
    wf_slice = _slice_waveform_for_cue(waveform_hint, start_ms, end_ms)
    if not wf_slice:
        return []
    try:
        pps = float(wf_slice.get("peaks_per_sec") or 0)
        slice_start_ms = float(wf_slice.get("slice_start_ms") or 0)
        peaks = [float(x) for x in (wf_slice.get("peaks") or [])]
    except (TypeError, ValueError):
        return []
    if pps <= 0 or len(peaks) < 6:
        return []

    step_ms = 1000.0 / pps
    cue_i0 = max(0, int((start_ms - slice_start_ms) / step_ms))
    cue_i1 = min(len(peaks), int(math.ceil((end_ms - slice_start_ms) / step_ms)) + 1)
    cue_peaks = peaks[cue_i0:cue_i1]
    if len(cue_peaks) < 6 or max(cue_peaks) < 15.0:
        return []

    mean_energy = sum(cue_peaks) / len(cue_peaks)
    lo_ms = start_ms + max(260, int(total_dur * 0.18))
    hi_ms = end_ms - max(260, int(total_dur * 0.18))
    if hi_ms <= lo_ms:
        return []

    k_lo = max(1, int(math.floor((lo_ms - slice_start_ms) / step_ms)))
    k_hi = min(len(peaks) - 2, int(math.ceil((hi_ms - slice_start_ms) / step_ms)))
    if k_hi <= k_lo:
        return []

    smoothed = [
        0.25 * (peaks[k - 1] if k > 0 else peaks[k])
        + 0.50 * peaks[k]
        + 0.25 * (peaks[k + 1] if k + 1 < len(peaks) else peaks[k])
        for k in range(len(peaks))
    ]
    thresh = max(12.0, mean_energy * 0.62)
    raw_valleys: list[tuple[float, float]] = []
    for k in range(k_lo, k_hi + 1):
        val = smoothed[k]
        if val <= thresh and val <= smoothed[k - 1] and val <= smoothed[k + 1]:
            t_ms = slice_start_ms + (k + 0.5) * step_ms
            if lo_ms <= t_ms <= hi_ms:
                rel = (t_ms - start_ms) / float(total_dur)
                strength = max(0.05, min(1.0, 1.0 - val / max(15.0, mean_energy * 0.75)))
                raw_valleys.append((strength, rel))

    raw_valleys.sort(key=lambda x: x[0], reverse=True)
    chosen: list[tuple[float, float]] = []
    for strength, rel in raw_valleys:
        if all(abs(rel - prev_rel) >= 0.12 for prev_rel, _ in chosen):
            chosen.append((rel, strength))
            if len(chosen) >= 3:
                break
    return chosen


def _clean_en_word_token(word: str) -> str:
    return re.sub(r"^[^\w']+|[^\w']+$", "", word, flags=re.UNICODE).lower()


_JP_ATTACHED_RIGHT_CHARS = set("はがをにでへとものやねよなわぞぜかさっんーぁぃぅぇぉゃゅょァィゥェォャュョッー、。！？?!…」』）)]}")
_KO_CLAUSE_ENDINGS = ("는데", "지만", "니까", "어서", "아서", "해서", "면서", "거든", "잖아", "더라도", "다면", "라면")


def _numeric_cuts(text: str) -> set[int]:
    """Punctuation inside times, dates and grouped numbers isn't a clause break."""
    return {
        cut
        for number in re.finditer(r"\d+(?:[.,，:：/-]\d+)*[%％]?", text)
        for cut in range(number.start() + 1, number.end())
    }


def _rank_jp_split_points(
    text: str,
    target_ratio: float = 0.5,
    pause_valleys: list[tuple[float, float]] | None = None,
    top_k: int = 5,
) -> list[tuple[float, int, str, str, float]]:
    """Rank natural clause/bunsetsu split points for space-free Japanese subtitle lines."""
    n = len(text)
    punct_cuts: dict[int, tuple[int, float]] = {}
    for m in re.finditer(
        r"([?!？！。…]+[\"'”’』」）】]*\s*|[，、,;:]+\s*|[\s　]+|(?:けれど|けど|から|ので|のに|たら|なら|ても)(?![はがをにでへと]))",
        text,
    ):
        tok = m.group(0)
        cut = m.end()
        if not (2 <= cut <= n - 2):
            continue
        if re.search(r"[?!？！。…]", tok):
            punct_cuts[cut] = (2, 92.0)
        elif re.search(r"[，、,;:\s　]", tok):
            punct_cuts[cut] = (1, 56.0)
        else:
            punct_cuts[cut] = (1, 46.0)

    scored: list[tuple[float, int, str, str, float]] = []
    numeric = _numeric_cuts(text)
    for cut in range(2, n - 1):
        if cut in numeric:
            continue
        if cut in punct_cuts:
            tier, base = punct_cuts[cut]
        else:
            if text[cut - 1].isspace() or text[cut].isspace():
                continue
            if text[cut] in _JP_ATTACHED_RIGHT_CHARS or text[cut - 1] in "（《【「『“‘\"'([{":
                continue
            # Prefer breaking at Kana -> Kanji / Katakana bunsetsu transition rather than inside Kanji compounds
            prev_c, next_c = text[cut - 1], text[cut]
            if "\u3040" <= prev_c <= "\u309f" and (CJK_RE.match(next_c) or "\u30a0" <= next_c <= "\u30ff"):
                tier, base = 0, 26.0
            elif CJK_RE.match(prev_c) and CJK_RE.match(next_c):
                continue
            else:
                tier, base = 0, 14.0
        left = text[:cut].strip()
        right = text[cut:].strip()
        if len(left) < 3 or len(right) < 3:
            continue
        char_ratio = len(left) / float(n)
        score = base - abs(char_ratio - target_ratio) * 32.0
        if char_ratio < 0.14 or char_ratio > 0.86:
            score -= 26.0
        if pause_valleys:
            best_v = max(
                (s * (1.0 - abs(char_ratio - vr) / 0.16) for vr, s in pause_valleys if abs(char_ratio - vr) <= 0.16),
                default=0.0,
            )
            score += best_v * 16.0
        scored.append((score, tier, left, right, char_ratio))

    if not scored:
        return [(0.0, 0, text, "", 1.0)]
    scored.sort(key=lambda x: x[0], reverse=True)
    return scored[: max(1, top_k)]


def _rank_en_split_points(
    text: str,
    target_ratio: float = 0.5,
    pause_valleys: list[tuple[float, float]] | None = None,
    top_k: int = 5,
) -> list[tuple[float, int, str, str, float]]:
    """
    Rank top syntactic split candidates `(score, tier, left, right, char_ratio)` for English text.
    Protects discourse openers ('Yeah.'), mid-clause hesitation fillers ('We, uh, we...'),
    and tight determiner/preposition/auxiliary bonds while rewarding genuine clause boundaries
    and acoustic breath pauses.
    """
    text = text.strip()
    if not text:
        return [(0.0, 0, "", "", 0.5)]
    n = len(text)
    if n <= 2:
        return [(0.0, 0, text, "", 1.0)]

    target_ratio = max(0.14, min(0.86, target_ratio))

    turns = _extract_dual_speaker_turns(text)
    if turns and len(turns) >= 2:
        if len(turns) == 2:
            left, right = turns[0], turns[1]
        else:
            best_idx = 1
            best_diff = 1e9
            total_t = sum(len(t) for t in turns)
            acc = 0
            for idx in range(1, len(turns)):
                acc += len(turns[idx - 1])
                diff = abs((acc / max(1.0, float(total_t))) - target_ratio)
                if diff < best_diff:
                    best_diff = diff
                    best_idx = idx
            left = "- " + " - ".join(turns[:best_idx]) if best_idx > 1 else turns[0]
            right = "- " + " - ".join(turns[best_idx:]) if len(turns) - best_idx > 1 else turns[best_idx]
        if left and right:
            r = len(left) / max(1.0, float(len(left) + len(right)))
            return [(200.0, 3, left, right, r)]

    if _is_japanese_line(text) or (has_cjk(text) and text.count(" ") <= 1):
        return _rank_jp_split_points(text, target_ratio=target_ratio, pause_valleys=pause_valleys, top_k=top_k)

    words = text.split()
    if len(words) < 2:
        return [(0.0, 0, text, "", 1.0)]

    clean_words = [_clean_en_word_token(w) for w in words]
    real_flags = [bool(cw and cw not in _EN_HESITATION_FILLERS) for cw in clean_words]
    total_real = sum(real_flags)

    scored: list[tuple[float, int, str, str, float]] = []
    for k in range(1, len(words)):
        left = " ".join(words[:k]).strip()
        right = " ".join(words[k:]).strip()
        if not left or not right:
            continue
        char_ratio = len(left) / float(n)
        dist = abs(char_ratio - target_ratio)

        prev_raw = words[k - 1]
        prev_stripped = prev_raw.rstrip("\"'”’)]}")
        w_prev = clean_words[k - 1]
        w_next = clean_words[k]
        real_left = sum(real_flags[:k])
        real_right = total_real - real_left

        # Guard 1: Single-word discourse opener ('Yeah.', 'Well,', 'Look,')
        is_opener_interj = (
            real_left <= 1
            and w_prev in _EN_DISCOURSE_OPENERS
            and total_real >= 5
        )
        # Guard 2: Hesitation filler or stammer restart ('We, | uh, we' or 'We, uh, | we')
        is_stammer_or_filler = (
            w_prev in _EN_HESITATION_FILLERS
            or (w_next in _EN_HESITATION_FILLERS and real_left <= 2)
            or (real_left <= 2 and w_prev and w_prev == w_next)
            or (
                k >= 2
                and w_prev in _EN_HESITATION_FILLERS
                and clean_words[k - 2]
                and clean_words[k - 2] == w_next
            )
        )
        # Guard 3: Short trailing vocative or tag question (', Eric.', ', right?')
        is_trailing_tag = (
            real_right <= 1
            and total_real >= 5
            and prev_stripped.endswith((",", ";", "—", "--"))
        )

        ends_strong = prev_stripped.endswith((".", "!", "?", "…"))
        ends_clause = prev_stripped.endswith((",", ";", ":", "—", "--"))

        if ends_strong:
            # Keep titles and initials with the name. A dotted abbreviation
            # can still end a sentence ("the U.S. The next day ...").
            if _ABBREV_DOT_RE.search(prev_stripped) or (
                re.fullmatch(r"[A-Z]\.", prev_stripped) and words[k][:1].isupper()
            ):
                continue
            if re.fullmatch(r"(?:[A-Za-z]\.){2,}", prev_stripped):
                if words[k][:1].isupper() and w_next in _EN_SENTENCE_STARTERS:
                    tier, base = 2, 92.0
                elif w_next in _EN_CLAUSE_CONJ:
                    tier, base = 1, 46.0
                else:
                    continue
            elif prev_stripped.endswith("...") and words[k][:1].islower() and dist > 0.28:
                tier, base = 0, 16.0
            elif total_real >= 8 and min(real_left, real_right) <= 1 and (char_ratio < 0.14 or char_ratio > 0.86):
                # Don't let a lone "Stop!" outrank every usable break in a long line.
                tier, base = 0, -14.0
            elif is_opener_interj or is_stammer_or_filler or is_trailing_tag:
                tier = 0
                base = -14.0
            else:
                tier = 2
                base = 92.0
        elif ends_clause:
            if is_opener_interj or is_stammer_or_filler or is_trailing_tag:
                tier = 0
                base = -16.0
            elif w_next in _EN_CLAUSE_CONJ:
                tier = 1
                base = 64.0
            else:
                tier = 1
                base = 52.0
        else:
            tier = 0
            base = 22.0
            if has_hangul(prev_stripped) and prev_stripped.endswith(_KO_CLAUSE_ENDINGS) and real_left >= 2 and real_right >= 2:
                tier = 1
                base = 48.0
            elif is_stammer_or_filler:
                base -= 26.0
            elif w_prev in _EN_TIGHT_LEFT_WORDS or (w_prev in {"you", "it"} and real_left <= 1):
                base -= 32.0
            elif w_next == "that" and real_left >= 3 and real_right >= 2:
                base += 21.0
            elif w_next in _EN_CLAUSE_CONJ and real_left >= 2 and real_right >= 2:
                base += 24.0
            elif (
                w_next in _EN_PREP_BREAK
                and real_left >= 3
                and real_right >= 2
                and (w_prev, w_next) not in _EN_VERB_PREP_TIGHT
            ):
                base += 12.0

        score = base - dist * 32.0
        if total_real >= 6 and (real_left < 2 or real_right < 2) and tier < 2:
            score -= 26.0
        if char_ratio < 0.12 or char_ratio > 0.88:
            score -= 28.0

        if pause_valleys:
            best_v = max(
                (s * (1.0 - abs(char_ratio - vr) / 0.16) for vr, s in pause_valleys if abs(char_ratio - vr) <= 0.16),
                default=0.0,
            )
            score += best_v * 16.0

        scored.append((score, tier, left, right, char_ratio))

    if not scored:
        return [(0.0, 0, text, "", 1.0)]

    scored.sort(key=lambda x: x[0], reverse=True)
    return scored[: max(1, top_k)]


def _starts_zh_subject(left: str, right: str) -> bool:
    return (
        right.startswith(("我", "你", "他", "她"))
        and left[-1] not in "和与跟同对把被给让向往在的"
        and not left.endswith(("告诉", "告诉过", "问过", "看见"))
        and left[-1] + right[0] not in {"其他", "自我", "忘我", "无我", "利他", "排他", "吉他", "迷你"}
    )


def _rank_zh_split_points(
    text: str,
    target_ratio: float = 0.5,
    pause_valleys: list[tuple[float, float]] | None = None,
    top_k: int = 5,
) -> list[tuple[float, int, str, str, float]]:
    """
    Rank top syntactic split candidates `(score, tier, left, right, char_ratio)` for Chinese text.
    Handles punctuated, space-separated (US-drama cleaned), and unpunctuated CJK sentences,
    while guarding against short interjection cuts like '对, | 我们约好...'.
    """
    text = text.strip()
    if not text:
        return [(0.0, 0, "", "", 0.5)]
    n = len(text)
    if n <= 2:
        return [(0.0, 0, text, "", 1.0)]

    target_ratio = max(0.14, min(0.86, target_ratio))

    turns = _extract_dual_speaker_turns(text)
    if turns and len(turns) >= 2:
        if len(turns) == 2:
            left, right = turns[0], turns[1]
        else:
            best_idx = 1
            best_diff = 1e9
            total_t = sum(len(t) for t in turns)
            acc = 0
            for idx in range(1, len(turns)):
                acc += len(turns[idx - 1])
                diff = abs((acc / max(1.0, float(total_t))) - target_ratio)
                if diff < best_diff:
                    best_diff = diff
                    best_idx = idx
            left = "- " + " - ".join(turns[:best_idx]) if best_idx > 1 else turns[0]
            right = "- " + " - ".join(turns[best_idx:]) if len(turns) - best_idx > 1 else turns[best_idx]
        if left and right:
            r = len(left) / max(1.0, float(len(left) + len(right)))
            return [(200.0, 3, left, right, r)]

    total_cjk = len(CJK_RE.findall(text))
    punct_cuts: dict[int, tuple[int, float]] = {}

    for m in re.finditer(r"([?!？！。…]+[\"'”’』」）】]*\s*|[，、；,;:：]+\s*|\s*(?:--|—)\s*|\s+)", text):
        tok = m.group(0)
        cut = m.end()
        if not (1 <= cut <= n - 1):
            continue
        left_s = text[:cut].strip()
        right_s = text[cut:].strip()
        if not left_s or not right_s:
            continue
        cjk_l = len(CJK_RE.findall(left_s))
        cjk_r = len(CJK_RE.findall(right_s))

        is_opener = bool(_ZH_OPENER_INTERJ_RE.match(left_s)) and total_cjk >= 7
        is_tiny_tail = cjk_r <= 1 and total_cjk >= 6

        if re.search(r"[?!？！。]|……|\.{3,}", tok):
            if is_opener or is_tiny_tail:
                punct_cuts[cut] = (0, -14.0)
            else:
                punct_cuts[cut] = (2, 92.0)
        elif re.search(r"[，、；,;:：]|--|—", tok):
            if is_opener or is_tiny_tail:
                punct_cuts[cut] = (0, -16.0)
            else:
                bonus = 12.0 if right_s.startswith(_ZH_CONNECTIVES) else 0.0
                punct_cuts[cut] = (1, 54.0 + bonus)
        else:
            # Space separator (standard clause break after US-drama punctuation cleaning)
            if is_opener or is_tiny_tail:
                punct_cuts[cut] = (0, -14.0)
            elif (
                left_s[-1].isascii()
                and left_s[-1].isalnum()
                and right_s[0].isascii()
                and right_s[0].isalnum()
            ):
                # Space between embedded English words like 'New York' inside Chinese line
                punct_cuts[cut] = (0, 12.0)
            else:
                bonus = 12.0 if right_s.startswith(_ZH_CONNECTIVES) else 0.0
                punct_cuts[cut] = (1, 46.0 + bonus)

    scored: list[tuple[float, int, str, str, float]] = []
    seen_pairs: set[tuple[str, str]] = set()

    numeric = _numeric_cuts(text)
    for cut in range(1, n):
        if cut in numeric:
            continue
        if cut in punct_cuts:
            tier, base = punct_cuts[cut]
        else:
            # Avoid splitting right before punctuation/whitespace that already has a clean cut at m.end()
            if text[cut - 1].isspace() or text[cut].isspace():
                continue
            if text[cut] in _ZH_ATTACHED_RIGHT_CHARS or text[cut - 1] in "（《【「『“‘\"'([{":
                continue
            if text[cut - 1].isascii() and text[cut - 1].isalnum() and text[cut].isascii() and text[cut].isalnum():
                continue
            right_raw = text[cut:].lstrip()
            left_raw = text[:cut].rstrip()
            tier = 0
            base = 18.0
            if right_raw.startswith(_ZH_CONNECTIVES):
                base += 20.0
            elif _starts_zh_subject(left_raw, right_raw) or (
                right_raw.startswith(("这", "那")) and left_raw[-1] not in "和与跟同对把被给让向往在"
            ):
                base += 7.0
            elif left_raw[-1:] in "了的着过":
                base += 4.0

        left_s = text[:cut].strip()
        right_s = text[cut:].strip()
        if not left_s or not right_s or (left_s, right_s) in seen_pairs:
            continue
        seen_pairs.add((left_s, right_s))

        char_ratio = len(left_s) / float(n)
        dist = abs(char_ratio - target_ratio)
        cjk_l = len(CJK_RE.findall(left_s))
        cjk_r = len(CJK_RE.findall(right_s))

        score = base - dist * 32.0
        if total_cjk >= 8 and (cjk_l < 3 or cjk_r < 3) and tier < 2:
            score -= 26.0
        if char_ratio < 0.12 or char_ratio > 0.88:
            score -= 28.0

        if pause_valleys:
            best_v = max(
                (s * (1.0 - abs(char_ratio - vr) / 0.16) for vr, s in pause_valleys if abs(char_ratio - vr) <= 0.16),
                default=0.0,
            )
            score += best_v * 16.0

        scored.append((score, tier, left_s, right_s, char_ratio))

    if not scored:
        return [(0.0, 0, text, "", 1.0)]

    scored.sort(key=lambda x: x[0], reverse=True)
    return scored[: max(1, top_k)]


def _find_tiered_split_point(
    text: str,
    target_ratio: float = 0.5,
    pause_valleys: list[tuple[float, float]] | None = None,
) -> tuple[str, str, int, float]:
    """
    Split `text` into `(left, right, boundary_tier, actual_ratio)` using our linguistic
    chunker + optional acoustic pause valleys.
    """
    t = (text or "").strip()
    if not t:
        return "", "", 0, 0.5
    ranked = (
        _rank_zh_split_points(t, target_ratio=target_ratio, pause_valleys=pause_valleys, top_k=1)
        if is_chinese_clean(t)
        else _rank_en_split_points(t, target_ratio=target_ratio, pause_valleys=pause_valleys, top_k=1)
    )
    _, tier, left, right, ratio = ranked[0]
    return left, right, tier, ratio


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
    if total_dur < 500:
        mid = start_ms + total_dur // 2
        return mid, mid
    default_gap = 30 if total_dur >= 900 else 0
    cut = max(start_ms + 250, min(end_ms - 250, est_mid_ms))
    fallback = (max(start_ms + 250, cut - default_gap), cut)
    if not isinstance(waveform_hint, dict) or total_dur < 700:
        return fallback

    wf_slice = _slice_waveform_for_cue(waveform_hint, start_ms, end_ms)
    if not wf_slice:
        return fallback

    try:
        pps = float(wf_slice.get("peaks_per_sec") or 0)
        slice_start_ms = float(wf_slice.get("slice_start_ms") or 0)
        peaks = [float(x) for x in (wf_slice.get("peaks") or [])]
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


def _repair_adjacent_cue_boundary(first: dict[str, Any], second: dict[str, Any]) -> bool:
    """Trim overlapping rows without extending either row beyond its original time."""
    s1, e1 = int(first["start_ms"]), int(first["end_ms"])
    s2, e2 = int(second["start_ms"]), int(second["end_ms"])
    if e1 <= s2 or s2 < s1 or e2 - s1 < 2 or e1 <= s1 or e2 <= s2:
        return False
    # For existing flash cues, a shorter duration is preferable to a negative start.
    minimum = min(250, (e2 - s1) // 2, e1 - s1, e2 - s2)
    lo, hi = max(s2, s1 + minimum), min(e1, e2 - minimum)
    if lo > hi:
        return False
    if s2 >= s1 + minimum + 20:
        first["end_ms"] = s2 - 20
    elif e1 <= e2 - minimum - 20:
        second["start_ms"] = e1 + 20
    else:
        mid = (lo + hi) // 2
        first["end_ms"] = max(lo, mid - 10)
        second["start_ms"] = min(hi, mid + 10)
    return True


def _zh_clause_boundary(text: str, left: str, right: str) -> bool:
    """Avoid treating an arbitrary character midpoint as a spoken boundary."""
    if not left or not right:
        return False
    if right.startswith(_ZH_CONNECTIVES) or re.search(r"[，,。？！?!；;：:、…—][\"'”’』」）】]*$", left):
        return True
    if text[len(left):len(left) + 1].isspace():
        return not (left[-1].isascii() and left[-1].isalnum() and right[0].isascii() and right[0].isalnum())
    return _starts_zh_subject(left, right)


def _resolve_asymmetric_dual_turns(
    single_txt: str,
    dual_turns: list[str],
    *,
    is_en_dual: bool,
    zh_hint_1: str = "",
    zh_hint_2: str = "",
) -> tuple[str, str, str, str]:
    """
    Resolve a cue where one language has 2 explicit `-` speaker turns `dual_turns = [t1, t2]`
    while the other language `single_txt` has no `-` marker:
      - If `single_txt` semantically covers ONLY `t2` (e.g. '对,我们约好下周要跟艾瑞克会面' vs
        ['She can't lose him.', 'Yeah. We, uh, we have a meeting with Eric...']), keep `single_txt`
        intact on turn 2 and leave turn 1 empty for translation rather than mangling `single_txt`!
      - Mirror if `single_txt` covers ONLY `t1`.
      - Otherwise split `single_txt` into 2 clean clauses aligned with `(t1, t2)`.
    Returns `(zh1, zh2, en1, en2)`. An empty second cue signals an ambiguous pairing.
    """
    t1, t2 = dual_turns[0], dual_turns[1]
    clean_single = _strip_leading_speaker_dash(single_txt)

    if is_en_dual:
        m1, p1 = _bilingual_clause_affinity(clean_single, t1, zh_hint_1)
        m2, p2 = _bilingual_clause_affinity(clean_single, t2, zh_hint_2)
        cjk_n = len(CJK_RE.findall(clean_single))
        zh_cands_probe = _rank_zh_split_points(clean_single, target_ratio=0.5, top_k=3)
        zh_has_two_clauses = any(
            tier >= 1 and len(CJK_RE.findall(zl)) >= 3 and len(CJK_RE.findall(zr)) >= 3
            for _, tier, zl, zr, _ in zh_cands_probe
        )
        # Only leave a turn empty if ZH lacks two substantial clauses OR explicitly contradicts one turn!
        if not zh_has_two_clauses:
            if (m2 >= 1.8 and m1 < 0.8) or (
                p1 >= 2.2 and m1 == 0.0 and m2 >= 1.2 and cjk_n <= max(18, int(len(t2) * 0.36))
            ):
                return "", clean_single, t1, t2
            if (m1 >= 1.8 and m2 < 0.8) or (
                p2 >= 2.2 and m2 == 0.0 and m1 >= 1.2 and cjk_n <= max(18, int(len(t1) * 0.36))
            ):
                return clean_single, "", t1, t2
        else:
            if p1 >= 2.6 and m1 == 0.0 and m2 >= 3.2 and cjk_n <= 12:
                return "", clean_single, t1, t2
            if p2 >= 2.6 and m2 == 0.0 and m1 >= 3.2 and cjk_n <= 12:
                return clean_single, "", t1, t2

        target_r = max(0.18, min(0.82, len(t1) / max(1.0, float(len(t1) + len(t2)))))
        cands = _rank_zh_split_points(clean_single, target_ratio=target_r, top_k=6)
        best_pair = None
        best_sc = -math.inf
        for sc, _, z1, z2, _ in cands:
            a11, _ = _bilingual_clause_affinity(z1, t1, zh_hint_1)
            a22, _ = _bilingual_clause_affinity(z2, t2, zh_hint_2)
            a12, _ = _bilingual_clause_affinity(z1, t2, zh_hint_2)
            a21, _ = _bilingual_clause_affinity(z2, t1, zh_hint_1)
            if not _zh_clause_boundary(clean_single, z1, z2) and not (a11 > a12 and a22 > a21):
                continue
            tot = sc * 0.45 + (a11 + a22 - a12 - a21) * 5.0
            if tot > best_sc and z1 and z2:
                best_sc = tot
                best_pair = (z1, z2)
        if best_pair is None:
            return clean_single, "", "- " + " - ".join(dual_turns), ""
        return best_pair[0], best_pair[1], t1, t2

    # Mirror: ZH has 2 `-` speaker turns `[t1, t2]`, EN is single un-dashed string
    m1, _ = _bilingual_clause_affinity(t1, clean_single)
    m2, _ = _bilingual_clause_affinity(t2, clean_single)
    # Only leave one English side empty when `clean_single` is a SINGLE uninterrupted utterance!
    # When `_has_multiple_en_utterances(clean_single)` is True (e.g. 'Just closed on a place with Brandy. As in Dr. Brandy?'),
    # `clean_single` ALREADY contains both speakers' utterances and MUST be split across `(t1, t2)`!
    if not _has_multiple_en_utterances(clean_single):
        if m2 >= m1 + 1.5:
            return t1, t2, "", clean_single
        return t1, t2, clean_single, ""

    target_r = max(0.18, min(0.82, len(t1) / max(1.0, float(len(t1) + len(t2)))))
    cands = _rank_en_split_points(clean_single, target_ratio=target_r, top_k=6)
    best_pair = (cands[0][2], cands[0][3])
    best_sc = -1e9
    for sc, _, e1, e2, _ in cands:
        a11, _ = _bilingual_clause_affinity(t1, e1)
        a22, _ = _bilingual_clause_affinity(t2, e2)
        a12, _ = _bilingual_clause_affinity(t1, e2)
        a21, _ = _bilingual_clause_affinity(t2, e1)
        tot = sc * 0.45 + (a11 + a22 - a12 - a21) * 5.0
        if tot > best_sc and e1 and e2:
            best_sc = tot
            best_pair = (e1, e2)
    if best_pair[0] and best_pair[1]:
        return t1, t2, best_pair[0], best_pair[1]
    return t1, t2, "", clean_single


def _has_multiple_en_utterances(en_txt: str) -> bool:
    """Return True iff `en_txt` contains at least two distinct sentences or dash-interrupted clauses."""
    s = (en_txt or "").strip()
    if not s:
        return False
    if re.search(r"\S\s*(?:--|—)\s+[A-Za-z\"']", s):
        return True
    cands = _rank_en_split_points(s, target_ratio=0.5, top_k=4)
    return any(tier >= 2 for _, tier, lft, rgt, _ in cands if lft and rgt)


def _has_multiple_zh_clauses(zh_txt: str) -> bool:
    """Return True iff `zh_txt` has internal clause punctuation or US-drama space breaks."""
    core = (zh_txt or "").strip().strip("，,。？！?!；;：:、…—\"'”’』」）】 \t")
    numeric = _numeric_cuts(core)
    return any(m.end() not in numeric for m in re.finditer(r"[，,。？！?!；;：:、…—\s]", core))


def _emit_three_staggered_cues(
    row1: dict[str, Any],
    row2: dict[str, Any],
    zh1: str,
    en1: str,
    zh2: str,
    en2: str,
    zh3: str,
    en3: str,
) -> list[dict[str, Any]]:
    """
    Build 3 chronological, non-overlapping bilingual cues from a staggered 2-row handoff
    `(row1, row2)` where Turn 2 straddles the boundary between `row1` and `row2`!
    """
    s1, e1 = int(row1.get("start_ms", 0)), int(row1.get("end_ms", 0))
    s2, e2 = int(row2.get("start_ms", 0)), int(row2.get("end_ms", 0))
    span_s = min(s1, s2)
    span_e = max(e1, e2)
    total = span_e - span_s
    if total < 750:
        return [dict(row1), dict(row2)]

    w1 = max(1, len(zh1) * 2 + len(en1))
    w2 = max(1, len(zh2) * 2 + len(en2))
    w3 = max(1, len(zh3) * 2 + len(en3))
    w_sum = float(w1 + w2 + w3)

    # Anchor Turn 2 around the real overlap/boundary between row1 and row2 when available
    if span_s + 300 <= s2 < e1 <= span_e - 300:
        t1_end = max(span_s + 300, s2 - 20)
        min_t2_dur = max(750, min(1600, int(round(total * (w2 / w_sum)))))
        t2_start = s2
        t2_end = min(span_e - 350, max(e1, t2_start + min_t2_dur))
        t3_start = t2_end + 20
    else:
        cut1 = span_s + max(300, int(round(total * (w1 / w_sum))))
        cut2 = min(span_e - 300, cut1 + max(350, int(round(total * (w2 / w_sum)))))
        t1_end, t2_start, t2_end, t3_start = cut1 - 15, cut1, cut2 - 15, cut2

    # Reserve room for all three before assigning the two optional gaps.
    t2_start = min(t2_start, span_e - 500)
    t1_end = min(t2_start, max(span_s + 250, t1_end))
    t2_end = min(span_e - 250, max(t2_start + 250, t2_end))
    t3_start = min(span_e - 250, max(t2_end, t3_start))

    c1 = dict(row1)
    c1["start_ms"], c1["end_ms"] = span_s, t1_end
    c1["zh"], c1["en"] = zh1, en1

    c2 = dict(row1)
    c2["start_ms"], c2["end_ms"] = t2_start, t2_end
    c2["zh"], c2["en"] = zh2, en2

    c3 = dict(row2)
    c3["start_ms"], c3["end_ms"] = t3_start, span_e
    c3["zh"], c3["en"] = zh3, en3
    return [c1, c2, c3]


def _is_clean_single_lang_orphan(row: dict[str, Any], lang: str) -> bool:
    if _is_top_pos(row) or row.get("motion") or row.get("credit"):
        return False
    zh = (row.get("zh") or "").strip()
    en = (row.get("en") or "").strip()
    if lang == "zh":
        return bool(zh and not en and not is_pure_sdh_noise(zh) and not is_credits_or_watermark(zh))
    return bool(en and not zh and not is_pure_sdh_noise(en) and not is_credits_or_watermark(en))


def _speaker_boundary(start: int, end: int, estimate: int, waveform: dict[str, Any] | None) -> tuple[int, int]:
    # A one-word reply must stay readable even next to a much longer turn.
    minimum = min(500, (end - start) // 2)
    lo, hi = start + minimum, end - minimum
    first_end, second_start = _snap_split_ms_to_waveform_valley(start, end, estimate, waveform)
    return max(lo, min(hi, first_end)), max(lo, min(hi, second_start))


def split_dual_speaker_and_clean_dashes(
    subtitles: list[dict[str, Any]],
    *,
    split_dual: bool = True,
    min_split_dur_ms: int = 1400,
    waveform: dict[str, Any] | None = None,
) -> tuple[list[dict[str, Any]], dict[str, int]]:
    """
    Scheme A+ for dialogue hyphens ('-') and asymmetric dual-speaker cues:
      1) Single-speaker orphan leading '-' (e.g. '- 快跑！', '- Run!') -> stripped unconditionally.
      2) Symmetric dual-speaker cues ('- 甲 - 乙' on both sides, >= `min_split_dur_ms`):
         split into 2 sequential single-speaker cues with '-' cleanly removed!
      3) Asymmetric dual-speaker cues (e.g. EN '- She can't lose him. - Yeah. We...' + single ZH):
         - First checks adjacent ±900ms single-language orphan rows (`i-1` or `i+1`) to reunite
           the missing turn without creating duplicate rows!
         - Otherwise splits >= `min_split_dur_ms` cues via semantic anchor matching (separating
           an untranslated turn cleanly as missing rather than corrupting the existing translation).
    """
    out: list[dict[str, Any]] = []
    split_count = 0
    orphan_dash_cleaned = 0
    n_total = len(subtitles)
    i = 0

    while i < n_total:
        row = dict(subtitles[i])
        if row.get("motion") or row.get("credit"):
            out.append(row)
            i += 1
            continue

        zh = (row.get("zh") or "").strip()
        en = (row.get("en") or "").strip()
        zh_turns = _extract_dual_speaker_turns(zh) if zh else None
        en_turns = _extract_dual_speaker_turns(en) if en else None

        is_sym_dual = False
        if zh and en:
            is_sym_dual = bool(zh_turns and en_turns and len(zh_turns) == 2 and len(en_turns) == 2)
        elif zh:
            is_sym_dual = bool(zh_turns and len(zh_turns) == 2)
        elif en:
            is_sym_dual = bool(en_turns and len(en_turns) == 2)

        start_ms = int(row.get("start_ms", 0))
        end_ms = int(row.get("end_ms", start_ms + 1500))
        dur = end_ms - start_ms

        if is_sym_dual:
            if split_dual and not _is_top_pos(row) and dur >= max(500, min_split_dur_ms):
                zt1, zt2 = zh_turns if zh_turns else ("", "")
                et1, et2 = en_turns if en_turns else ("", "")
                w1 = max(1, len(zt1) * 2 + len(et1))
                w2 = max(1, len(zt2) * 2 + len(et2))
                ratio = max(0.20, min(0.80, w1 / (w1 + w2)))
                est_mid = start_ms + int(round(dur * ratio))
                e1, s2 = _speaker_boundary(start_ms, end_ms, est_mid, waveform)

                c1 = dict(row)
                c1["start_ms"], c1["end_ms"] = start_ms, e1
                c1["zh"], c1["en"] = zt1, et1

                c2 = dict(row)
                c2["start_ms"], c2["end_ms"] = s2, end_ms
                c2["zh"], c2["en"] = zt2, et2

                out.extend([c1, c2])
                split_count += 1
                i += 1
                continue

            if zh_turns:
                row["zh"] = "- " + " - ".join(zh_turns)
            if en_turns:
                row["en"] = "- " + " - ".join(en_turns)
            out.append(row)
            i += 1
            continue

        # Asymmetric dual-speaker: EN has 2 turns ['- A', '- B'], ZH is single-turn non-empty
        if split_dual and not _is_top_pos(row) and zh and en_turns and len(en_turns) == 2 and not zh_turns:
            et1, et2 = en_turns
            clean_zh = _strip_leading_speaker_dash(zh)
            # 0) Staggered [1:2] + [2:1] or [1:2] + [1:1 multi-clause ZH] handoff with next row!
            if i + 1 < n_total:
                nxt = subtitles[i + 1]
                nxt_s = int(nxt.get("start_ms", 0))
                if (
                    not _is_top_pos(nxt)
                    and not nxt.get("motion")
                    and not nxt.get("credit")
                    and nxt_s - end_ms <= 900
                    and max(end_ms, int(nxt.get("end_ms", 0))) - min(start_ms, nxt_s) >= 750
                    and int(nxt.get("end_ms", 0)) >= start_ms
                ):
                    nxt_zh = (nxt.get("zh") or "").strip()
                    nxt_en = (nxt.get("en") or "").strip()
                    nxt_zt = _extract_dual_speaker_turns(nxt_zh) if nxt_zh else None
                    nxt_et = _extract_dual_speaker_turns(nxt_en) if nxt_en else None
                    if nxt_zt and len(nxt_zt) == 2 and nxt_en and not nxt_et:
                        clean_nxt_en = _strip_leading_speaker_dash(nxt_en)
                        out.extend(
                            _emit_three_staggered_cues(
                                row, nxt, clean_zh, et1, nxt_zt[0], et2, nxt_zt[1], clean_nxt_en
                            )
                        )
                        split_count += 2
                        i += 2
                        continue
                    if (
                        nxt_zh
                        and nxt_en
                        and not nxt_zt
                        and not nxt_et
                        and not _has_multiple_zh_clauses(clean_zh)
                        and _has_multiple_zh_clauses(nxt_zh)
                    ):
                        clean_nxt_en = _strip_leading_speaker_dash(nxt_en)
                        nz_r = max(0.18, min(0.82, len(et2) / max(1.0, float(len(et2) + len(clean_nxt_en)))))
                        nz1, nz2, nz_tier, _ = _find_tiered_split_point(nxt_zh, nz_r)
                        if nz_tier >= 1 and nz1 and nz2:
                            out.extend(
                                _emit_three_staggered_cues(
                                    row, nxt, clean_zh, et1, nz1, et2, nz2, clean_nxt_en
                                )
                            )
                            split_count += 1
                            i += 2
                            continue

            # 1) Reunite with preceding ZH-only orphan within 900ms
            if out and _is_clean_single_lang_orphan(out[-1], "zh"):
                prev = out[-1]
                gap_prev = start_ms - int(prev.get("end_ms", 0))
                if gap_prev <= 900 and int(prev.get("start_ms", 0)) <= end_ms:
                    prev["en"] = et1
                    row["zh"] = clean_zh
                    row["en"] = et2
                    _repair_adjacent_cue_boundary(prev, row)
                    out.append(row)
                    split_count += 1
                    i += 1
                    continue
            # 2) Reunite with following ZH-only orphan within 900ms
            if i + 1 < n_total and _is_clean_single_lang_orphan(subtitles[i + 1], "zh"):
                nxt = dict(subtitles[i + 1])
                gap_nxt = int(nxt.get("start_ms", 0)) - end_ms
                if gap_nxt <= 900 and int(nxt.get("end_ms", 0)) >= start_ms:
                    row["zh"] = clean_zh
                    row["en"] = et1
                    nxt["en"] = et2
                    _repair_adjacent_cue_boundary(row, nxt)
                    out.extend([row, nxt])
                    split_count += 1
                    i += 2
                    continue
            # 3) Split in-place if duration >= min_split_dur_ms
            if dur >= max(500, min_split_dur_ms):
                zt1, zt2, s_et1, s_et2 = _resolve_asymmetric_dual_turns(
                    clean_zh, [et1, et2], is_en_dual=True
                )
                if not s_et1 or not s_et2:
                    out.append(row)
                    i += 1
                    continue
                w1 = max(1, len(s_et1) + 2 * len(zt1))
                w2 = max(1, len(s_et2) + 2 * len(zt2))
                ratio = max(0.18, min(0.82, w1 / (w1 + w2)))
                est_mid = start_ms + int(round(dur * ratio))
                e1, s2 = _speaker_boundary(start_ms, end_ms, est_mid, waveform)

                c1 = dict(row)
                c1["start_ms"], c1["end_ms"] = start_ms, e1
                c1["zh"], c1["en"] = zt1, s_et1

                c2 = dict(row)
                c2["start_ms"], c2["end_ms"] = s2, end_ms
                c2["zh"], c2["en"] = zt2, s_et2

                out.extend([c1, c2])
                split_count += 1
                i += 1
                continue

        # Mirror asymmetric dual-speaker: ZH has 2 turns, EN is single-turn non-empty
        if split_dual and not _is_top_pos(row) and en and zh_turns and len(zh_turns) == 2 and not en_turns:
            zt1, zt2 = zh_turns
            clean_en = _strip_leading_speaker_dash(en)
            # 0) Staggered [2:1] + [1:2] (EXACT SCREENSHOT PATTERN!) or [2:1] + [1:1 multi-sentence EN] handoff!
            if i + 1 < n_total:
                nxt = subtitles[i + 1]
                nxt_s = int(nxt.get("start_ms", 0))
                if (
                    not _is_top_pos(nxt)
                    and not nxt.get("motion")
                    and not nxt.get("credit")
                    and nxt_s - end_ms <= 900
                    and max(end_ms, int(nxt.get("end_ms", 0))) - min(start_ms, nxt_s) >= 750
                    and int(nxt.get("end_ms", 0)) >= start_ms
                ):
                    nxt_zh = (nxt.get("zh") or "").strip()
                    nxt_en = (nxt.get("en") or "").strip()
                    nxt_zt = _extract_dual_speaker_turns(nxt_zh) if nxt_zh else None
                    nxt_et = _extract_dual_speaker_turns(nxt_en) if nxt_en else None
                    if nxt_et and len(nxt_et) == 2 and nxt_zh and not nxt_zt:
                        clean_nxt_zh = _strip_leading_speaker_dash(nxt_zh)
                        out.extend(
                            _emit_three_staggered_cues(
                                row, nxt, zt1, clean_en, zt2, nxt_et[0], clean_nxt_zh, nxt_et[1]
                            )
                        )
                        split_count += 2
                        i += 2
                        continue
                    if (
                        nxt_zh
                        and nxt_en
                        and not nxt_zt
                        and not nxt_et
                        and not _has_multiple_en_utterances(clean_en)
                        and _has_multiple_en_utterances(nxt_en)
                    ):
                        clean_nxt_zh = _strip_leading_speaker_dash(nxt_zh)
                        ne_r = max(0.18, min(0.82, len(zt2) / max(1.0, float(len(zt2) + len(clean_nxt_zh)))))
                        ne1, ne2, ne_tier, _ = _find_tiered_split_point(nxt_en, ne_r)
                        if ne_tier >= 2 and ne1 and ne2:
                            out.extend(
                                _emit_three_staggered_cues(
                                    row, nxt, zt1, clean_en, zt2, ne1, clean_nxt_zh, ne2
                                )
                            )
                            split_count += 1
                            i += 2
                            continue

            if out and _is_clean_single_lang_orphan(out[-1], "en"):
                prev = out[-1]
                gap_prev = start_ms - int(prev.get("end_ms", 0))
                if gap_prev <= 900 and int(prev.get("start_ms", 0)) <= end_ms:
                    prev["zh"] = zt1
                    row["zh"] = zt2
                    row["en"] = clean_en
                    _repair_adjacent_cue_boundary(prev, row)
                    out.append(row)
                    split_count += 1
                    i += 1
                    continue
            if i + 1 < n_total and _is_clean_single_lang_orphan(subtitles[i + 1], "en"):
                nxt = dict(subtitles[i + 1])
                gap_nxt = int(nxt.get("start_ms", 0)) - end_ms
                if gap_nxt <= 900 and int(nxt.get("end_ms", 0)) >= start_ms:
                    row["zh"] = zt1
                    row["en"] = clean_en
                    nxt["zh"] = zt2
                    _repair_adjacent_cue_boundary(row, nxt)
                    out.extend([row, nxt])
                    split_count += 1
                    i += 2
                    continue
            if dur >= max(500, min_split_dur_ms):
                s_zt1, s_zt2, et1, et2 = _resolve_asymmetric_dual_turns(
                    clean_en, [zt1, zt2], is_en_dual=False
                )
                w1 = max(1, len(s_zt1) * 2 + len(et1))
                w2 = max(1, len(s_zt2) * 2 + len(et2))
                ratio = max(0.18, min(0.82, w1 / (w1 + w2)))
                est_mid = start_ms + int(round(dur * ratio))
                e1, s2 = _speaker_boundary(start_ms, end_ms, est_mid, waveform)

                c1 = dict(row)
                c1["start_ms"], c1["end_ms"] = start_ms, e1
                c1["zh"], c1["en"] = s_zt1, et1

                c2 = dict(row)
                c2["start_ms"], c2["end_ms"] = s2, end_ms
                c2["zh"], c2["en"] = s_zt2, et2

                out.extend([c1, c2])
                split_count += 1
                i += 1
                continue

        if (zh_turns and len(zh_turns) >= 2) or (en_turns and len(en_turns) >= 2):
            if zh_turns and len(zh_turns) >= 2:
                row["zh"] = "- " + " - ".join(zh_turns)
            if en_turns and len(en_turns) >= 2:
                row["en"] = "- " + " - ".join(en_turns)
            out.append(row)
            i += 1
            continue

        # Single-speaker cue: strip any orphan leading '-'!
        new_zh = _strip_leading_speaker_dash(zh) if zh else ""
        new_en = _strip_leading_speaker_dash(en) if en else ""
        if new_zh != zh or new_en != en:
            orphan_dash_cleaned += 1
            row["zh"] = new_zh
            row["en"] = new_en
        out.append(row)
        i += 1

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
      - Clear full-width & half-width ! / ！ / ? / ？ on Chinese lines (internal -> space, trailing -> stripped);
        normalize half-width ! / ? on English lines
      - Chinese internal commas/enumeration commas/semicolons -> single space; ASCII '...' -> '……'
      - Strip trailing periods/commas/semicolons on Chinese lines
      - Fix unambiguous homophone typos (e.g. '我说的算' -> '我说了算')
      - Scheme A+ for '-': delete single-speaker orphan '-', auto-split >=1.4s symmetric & asymmetric
        dual-speaker '- A - B' cues into dash-free single-speaker cues (and normalize <1.4s overlaps)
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
                en = "- " + " - ".join(norm_et)
            else:
                en = _normalize_en_single_turn_punct(orig_en)
            zh = "- " + " - ".join(norm_zt)
        else:
            en = _normalize_en_single_turn_punct(orig_en)
            if orig_zh.strip() and not row.get("credit") and not is_credits_or_watermark(orig_zh):
                zh = _normalize_zh_single_turn_punct(orig_zh)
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


def _select_best_bilingual_split(
    raw_zh: str,
    raw_en: str,
    *,
    pause_valleys: list[tuple[float, float]] | None = None,
    zh_hint_1: str = "",
    zh_hint_2: str = "",
) -> tuple[str, str, str, str, bool]:
    """
    Jointly select `(zh1, zh2, en1, en2, is_inverted)` across linguistic, acoustic, and
    cross-lingual semantic anchor candidates!
    """
    zh_s = (raw_zh or "").strip()
    en_s = (raw_en or "").strip()

    if not zh_s and not en_s:
        return "", "", "", "", False
    if zh_s and not en_s:
        z1, z2, _, _ = _find_tiered_split_point(zh_s, 0.5, pause_valleys=pause_valleys)
        return z1, z2, "", "", False
    if en_s and not zh_s:
        e1, e2, _, _ = _find_tiered_split_point(en_s, 0.5, pause_valleys=pause_valleys)
        return "", "", e1, e2, False

    zh_turns = _extract_dual_speaker_turns(zh_s)
    en_turns = _extract_dual_speaker_turns(en_s)
    if zh_turns and len(zh_turns) == 2 and en_turns and len(en_turns) == 2:
        return zh_turns[0], zh_turns[1], en_turns[0], en_turns[1], False
    if en_turns and len(en_turns) == 2 and not zh_turns:
        z1, z2, e1, e2 = _resolve_asymmetric_dual_turns(
            zh_s, en_turns, is_en_dual=True, zh_hint_1=zh_hint_1, zh_hint_2=zh_hint_2
        )
        return z1, z2, e1, e2, False
    if zh_turns and len(zh_turns) == 2 and not en_turns:
        z1, z2, e1, e2 = _resolve_asymmetric_dual_turns(
            en_s, zh_turns, is_en_dual=False
        )
        return z1, z2, e1, e2, False

    en_cands = _rank_en_split_points(en_s, target_ratio=0.5, pause_valleys=pause_valleys, top_k=5)
    zh_cands = _rank_zh_split_points(zh_s, target_ratio=0.5, pause_valleys=pause_valleys, top_k=5)

    # Also seed guided candidates around the opposite language's strongest punctuation cut!
    if en_cands[0][1] > zh_cands[0][1]:
        guided_zh = _rank_zh_split_points(zh_s, target_ratio=en_cands[0][4], pause_valleys=pause_valleys, top_k=3)
        seen_z = {(c[2], c[3]) for c in zh_cands}
        for gz in guided_zh:
            if (gz[2], gz[3]) not in seen_z:
                zh_cands.append(gz)
                seen_z.add((gz[2], gz[3]))
    elif zh_cands[0][1] > en_cands[0][1]:
        guided_en = _rank_en_split_points(en_s, target_ratio=zh_cands[0][4], pause_valleys=pause_valleys, top_k=3)
        seen_e = {(c[2], c[3]) for c in en_cands}
        for ge in guided_en:
            if (ge[2], ge[3]) not in seen_e:
                en_cands.append(ge)
                seen_e.add((ge[2], ge[3]))

    # Check if the primary syntactic clause break itself is cross-lingually inverted
    # BEFORE anchor penalties tempt the loop into picking an unnatural mid-phrase dodge cut!
    pz1, pz2 = zh_cands[0][2], zh_cands[0][3]
    pe1, pe2 = en_cands[0][2], en_cands[0][3]
    pa11, _ = _bilingual_clause_affinity(pz1, pe1, zh_hint_1)
    pa22, _ = _bilingual_clause_affinity(pz2, pe2, zh_hint_2)
    pa12, _ = _bilingual_clause_affinity(pz1, pe2, zh_hint_2)
    pa21, _ = _bilingual_clause_affinity(pz2, pe1, zh_hint_1)
    pri_direct = pa11 + pa22
    pri_cross = pa12 + pa21
    pri_inverted = bool(
        (
            _EN_POSTPOSED_SUBORD_RE.search(pe2)
            and _ZH_PREPOSED_SUBORD_RE.search(pz1)
            and pri_cross >= pri_direct + 0.8
        )
        or (pri_cross >= pri_direct + 3.4 and pri_cross >= 4.0)
    )

    best_tuple = (pz1, pz2, pe1, pe2)
    best_pair_score = -1e12
    best_direct = pri_direct
    best_cross = pri_cross
    has_strong_same_order_clause = False

    for idx_e, (e_sc, e_tier, e1, e2, e_rat) in enumerate(en_cands):
        # Neural hints zh_hint_1/zh_hint_2 correspond specifically to the primary EN cut (idx_e == 0)
        h1 = zh_hint_1 if idx_e == 0 else ""
        h2 = zh_hint_2 if idx_e == 0 else ""
        # Recover unbiased syntactic tier quality before applying joint cross-lingual ratio alignment
        e_syn = e_sc + abs(e_rat - 0.5) * 32.0
        for z_sc, z_tier, z1, z2, z_rat in zh_cands:
            if not (z1 and z2 and e1 and e2):
                continue
            z_syn = z_sc + abs(z_rat - 0.5) * 32.0
            a11, _ = _bilingual_clause_affinity(z1, e1, h1)
            a22, _ = _bilingual_clause_affinity(z2, e2, h2)
            a12, _ = _bilingual_clause_affinity(z1, e2, h2)
            a21, _ = _bilingual_clause_affinity(z2, e1, h1)
            direct = a11 + a22
            cross = a12 + a21
            if e_tier >= 1 and z_tier >= 1 and direct >= cross + 2.2:
                has_strong_same_order_clause = True
            ratio_pen = abs(e_rat - z_rat) * 30.0 + abs((e_rat + z_rat) * 0.5 - 0.5) * 16.0
            pair_sc = e_syn * 0.52 + z_syn * 0.52 - ratio_pen + (direct - cross) * 4.6
            if pair_sc > best_pair_score:
                best_pair_score = pair_sc
                best_tuple = (z1, z2, e1, e2)
                best_direct = direct
                best_cross = cross

    if pri_inverted and not has_strong_same_order_clause:
        return pz1, pz2, pe1, pe2, True

    bz1, bz2, be1, be2 = best_tuple
    subord_inverted = bool(
        _EN_POSTPOSED_SUBORD_RE.search(be2)
        and _ZH_PREPOSED_SUBORD_RE.search(bz1)
        and best_cross >= best_direct + 0.8
    )
    anchor_inverted = best_cross >= best_direct + 3.4 and best_cross >= 4.0
    is_inverted = subord_inverted or anchor_inverted
    return bz1, bz2, be1, be2, is_inverted


def _split_single_sentence_near_mid(text: str) -> tuple[str, str]:
    left, right, _, _ = _find_tiered_split_point(text, 0.5)
    return left, right


def split_subtitle_cue_in_two(
    cue: dict[str, Any],
    waveform_hint: dict[str, Any] | None = None,
    *,
    prev_cue: dict[str, Any] | None = None,
    next_cue: dict[str, Any] | None = None,
    return_meta: bool = False,
) -> Any:
    """
    Intelligently split one composite subtitle cue into two sequential cues:
      1) Recovers asymmetric dual-speaker cues (donating extra turn to adjacent single-lang orphan
         when `prev_cue`/`next_cue` matches, or cleanly separating untranslated half).
      2) Jointly scores syntactic boundaries + acoustic breath pauses + cross-lingual semantic anchors,
         guarding against filler/opener cuts ('Yeah.', 'We, uh,').
      3) Snaps split timestamp to the actual audio waveform breath pause when waveform data is available!
    """
    raw_zh = (cue.get("zh") or "").strip()
    raw_en = (cue.get("en") or "").strip()
    start_ms = int(cue.get("start_ms", 0))
    end_ms = int(cue.get("end_ms", start_ms + 2000))
    total_dur = end_ms - start_ms

    # Optional neighbor-orphan reunion when invoked from row action with prev_cue / next_cue
    en_turns = _extract_dual_speaker_turns(raw_en) if raw_en else None
    zh_turns = _extract_dual_speaker_turns(raw_zh) if raw_zh else None
    if return_meta and raw_zh and en_turns and len(en_turns) == 2 and not zh_turns:
        et1, et2 = en_turns
        clean_zh = _strip_leading_speaker_dash(raw_zh)
        if isinstance(prev_cue, dict) and _is_clean_single_lang_orphan(prev_cue, "zh"):
            if start_ms - int(prev_cue.get("end_ms", 0)) <= 900:
                p_fixed = dict(prev_cue)
                c_fixed = dict(cue)
                p_fixed["en"] = et1
                c_fixed["zh"] = clean_zh
                c_fixed["en"] = et2
                _repair_adjacent_cue_boundary(p_fixed, c_fixed)
                return [c_fixed], {"repaired_prev": p_fixed, "inverted_warn": False}
        if isinstance(next_cue, dict) and _is_clean_single_lang_orphan(next_cue, "zh"):
            if int(next_cue.get("start_ms", 0)) - end_ms <= 900:
                c_fixed = dict(cue)
                n_fixed = dict(next_cue)
                c_fixed["zh"] = clean_zh
                c_fixed["en"] = et1
                n_fixed["en"] = et2
                _repair_adjacent_cue_boundary(c_fixed, n_fixed)
                return [c_fixed], {"repaired_next": n_fixed, "inverted_warn": False}

    if total_dur < 500:
        unchanged = [dict(cue)]
        return (unchanged, {"too_short": True}) if return_meta else unchanged
    pause_valleys = _extract_waveform_pause_valleys(start_ms, end_ms, waveform_hint)
    zh1, zh2, en1, en2, is_inverted = _select_best_bilingual_split(
        raw_zh, raw_en, pause_valleys=pause_valleys
    )

    plain_dialogue = not (zh_turns or en_turns)
    if not (zh1 or en1) or not (zh2 or en2) or (
        plain_dialogue and raw_zh and raw_en and not (zh1 and zh2 and en1 and en2)
    ) or (
        plain_dialogue and raw_zh and len(raw_zh) <= 4 and not _has_multiple_zh_clauses(raw_zh)
    ):
        unchanged = [dict(cue)]
        return (unchanged, {"no_boundary": True}) if return_meta else unchanged

    len1 = max(1, len(zh1) * 2 + len(en1))
    len2 = max(1, len(zh2) * 2 + len(en2))
    ratio = max(0.18, min(0.82, len1 / (len1 + len2)))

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
    second["end_ms"] = end_ms
    second["zh"] = zh2
    second["en"] = en2

    if return_meta:
        return [first, second], {"inverted_warn": is_inverted}
    return [first, second]


def smart_split_long_subtitles(
    subtitles: list[dict[str, Any]],
    *,
    zh_max: int = LONG_ZH_MAX_CHARS,
    en_max: int = LONG_EN_MAX_CHARS,
    min_cue_dur_ms: int = 1800,
    min_part_dur_ms: int = 800,
    split_dual: bool = True,
    waveform: dict[str, Any] | None = None,
    use_fast_anchor_hints: bool = False,
    max_passes: int = 2,
) -> tuple[list[dict[str, Any]], dict[str, int]]:
    """
    Batch intelligent long-sentence splitter combining:
      1) Asymmetric dual-speaker & neighbor-orphan self-healing
      2) Linguistic chunking + bidirectional waveform breath-valley resonance
      3) Cross-lingual semantic anchor alignment + clause-inversion immunity
      4) Fast-speech & inverted-clause protection (leaving protected cues intact for
         Spatial Syntactic Balanced Wrapping rather than creating flash/inverted cues)
    """
    if split_dual:
        work, dual_st = split_dual_speaker_and_clean_dashes(
            [dict(x) for x in subtitles],
            split_dual=True,
            min_split_dur_ms=1400,
            waveform=waveform,
        )
    else:
        work = [dict(x) for x in subtitles]
        dual_st = {"split_count": 0, "orphan_dash_cleaned": 0}
    split_count = dual_st["split_count"]
    inverted_protected = 0
    fast_protected = 0
    boundary_protected = 0
    already_protected_ids: set[int] = set()

    for _pass in range(max(1, max_passes)):
        cand_indices: list[int] = []
        primary_en_halves: list[str] = []
        cand_has_bi: list[bool] = []
        cand_valleys: dict[int, list[tuple[float, float]]] = {}

        for idx, row in enumerate(work):
            if id(row) in already_protected_ids:
                continue
            if not is_overlong_cue(row, zh_max=zh_max, en_max=en_max):
                continue
            s_ms = int(row.get("start_ms", 0))
            e_ms = int(row.get("end_ms", s_ms))
            if e_ms - s_ms < max(500, min_cue_dur_ms):
                fast_protected += 1
                already_protected_ids.add(id(row))
                continue

            # The speaker pass already handled safe pairs. Never bypass a
            # disabled speaker option or reinterpret an unresolved turn as prose.
            z_turns = _extract_dual_speaker_turns(row.get("zh") or "")
            e_turns = _extract_dual_speaker_turns(row.get("en") or "")
            if (z_turns or e_turns) and (
                not split_dual or len(z_turns or e_turns) == 2 or
                (row.get("zh") and row.get("en") and len(z_turns or ()) != len(e_turns or ()))
            ):
                boundary_protected += 1
                already_protected_ids.add(id(row))
                continue
            valleys = _extract_waveform_pause_valleys(s_ms, e_ms, waveform)
            cand_valleys[idx] = valleys
            cand_indices.append(idx)

            zh_txt = (row.get("zh") or "").strip()
            en_txt = (row.get("en") or "").strip()
            if use_fast_anchor_hints and zh_txt and en_txt and not e_turns:
                en_top = _rank_en_split_points(en_txt, target_ratio=0.5, pause_valleys=valleys, top_k=1)[0]
                primary_en_halves.extend([en_top[2], en_top[3]])
                cand_has_bi.append(True)
            else:
                cand_has_bi.append(False)

        if not cand_indices:
            break

        hint_pairs: dict[int, tuple[str, str]] = {}
        if use_fast_anchor_hints and primary_en_halves:
            hints = _fetch_fast_zh_anchor_hints(primary_en_halves)
            ptr = 0
            for idx, is_bi in zip(cand_indices, cand_has_bi):
                if is_bi:
                    h1 = hints[ptr] if ptr < len(hints) else ""
                    h2 = hints[ptr + 1] if ptr + 1 < len(hints) else ""
                    hint_pairs[idx] = (h1, h2)
                    ptr += 2

        split_map: dict[int, tuple[dict[str, Any], dict[str, Any]]] = {}
        for idx in cand_indices:
            row = work[idx]
            zh_txt = (row.get("zh") or "").strip()
            en_txt = (row.get("en") or "").strip()
            s_ms = int(row.get("start_ms", 0))
            e_ms = int(row.get("end_ms", s_ms))
            dur = e_ms - s_ms
            valleys = cand_valleys.get(idx) or []
            h1, h2 = hint_pairs.get(idx, ("", ""))

            zh1, zh2, en1, en2, is_inverted = _select_best_bilingual_split(
                zh_txt,
                en_txt,
                pause_valleys=valleys,
                zh_hint_1=h1,
                zh_hint_2=h2,
            )

            if is_inverted:
                inverted_protected += 1
                already_protected_ids.add(id(row))
                continue

            # Validate both resulting segments are substantial and genuinely shorten the long line
            if en_txt:
                if _is_japanese_line(en_txt) or (has_cjk(en_txt) and en_txt.count(" ") <= 1):
                    if len(re.sub(r"\s+", "", en1)) < 3 or len(re.sub(r"\s+", "", en2)) < 3:
                        fast_protected += 1
                        already_protected_ids.add(id(row))
                        continue
                elif len(en1.split()) < 2 or len(en2.split()) < 2:
                    fast_protected += 1
                    already_protected_ids.add(id(row))
                    continue
            if zh_txt and _extract_dual_speaker_turns(zh_txt):
                # Both tracks must cut after the same turn, even if their lengths differ.
                zh_count = len(_extract_dual_speaker_turns(zh1) or [zh1])
                if en_txt and zh_count != len(_extract_dual_speaker_turns(en1) or [en1]):
                    boundary_protected += 1
                    already_protected_ids.add(id(row))
                    continue
            elif zh_txt:
                if not _zh_clause_boundary(zh_txt, zh1, zh2):
                    boundary_protected += 1
                    already_protected_ids.add(id(row))
                    continue
                cjk_total = len(CJK_RE.findall(zh_txt))
                # Never slice mid-word inside a compact <=16-char Chinese clause lacking any comma/space break!
                if cjk_total <= 16 and not _has_multiple_zh_clauses(zh_txt):
                    fast_protected += 1
                    already_protected_ids.add(id(row))
                    continue
                if len(CJK_RE.findall(zh1)) < 2 or len(CJK_RE.findall(zh2)) < 2:
                    fast_protected += 1
                    already_protected_ids.add(id(row))
                    continue

            len1 = max(1, len(zh1) * 2 + len(en1))
            len2 = max(1, len(zh2) * 2 + len(en2))
            ratio = max(0.20, min(0.80, len1 / (len1 + len2)))
            est_mid = s_ms + int(round(dur * ratio))
            first_end, second_start = _snap_split_ms_to_waveform_valley(
                s_ms, e_ms, est_mid, waveform
            )

            # Allow two 25 Hz waveform bins of rounding / pause margin. Do not
            # move a far-off clause to the middle just to make its duration fit.
            lo, hi = s_ms + min_part_dur_ms, e_ms - min_part_dur_ms
            if lo > hi or first_end < lo - 80 or second_start > hi + 80:
                fast_protected += 1
                already_protected_ids.add(id(row))
                continue

            first_end = max(lo, min(hi, first_end))
            second_start = max(lo, min(hi, second_start))
            c1 = dict(row)
            c1["start_ms"], c1["end_ms"] = s_ms, first_end
            c1["zh"], c1["en"] = zh1, en1

            c2 = dict(row)
            c2["start_ms"], c2["end_ms"] = second_start, e_ms
            c2["zh"], c2["en"] = zh2, en2

            split_map[idx] = (c1, c2)

        if not split_map:
            break

        next_work: list[dict[str, Any]] = []
        for idx, row in enumerate(work):
            if idx in split_map:
                next_work.extend(split_map[idx])
                split_count += 1
            else:
                next_work.append(row)
        work = next_work

    return reindex_subtitles(work), {
        "split_count": split_count,
        "dual_split_count": dual_st["split_count"],
        "orphan_dash_cleaned": dual_st["orphan_dash_cleaned"],
        "inverted_protected": inverted_protected,
        "fast_protected": fast_protected,
        "boundary_protected": boundary_protected,
    }


def reindex_subtitles(subs: list[dict[str, Any]]) -> list[dict[str, Any]]:
    for idx, item in enumerate(subs, start=1):
        item["id"] = idx
    return subs


def hex_to_ass_color(hex_color: str, opacity: float = 1.0) -> str:
    """
    Convert CSS #RRGGBB + opacity (1.0=opaque, 0.0=transparent)
    to ASS color format &HAABBGGRR (where AA=00 is opaque, FF is transparent!).
    """
    c = hex_color.strip().lstrip("#") if isinstance(hex_color, str) else ""
    if len(c) == 3:
        c = "".join(ch * 2 for ch in c)
    if not re.fullmatch(r"[0-9a-fA-F]{6}", c):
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


_WIDE_LATIN_FONT_RE = re.compile(
    r"avant\s*garde|futura|century\s*gothic|montserrat|poppins|nunito|verdana|tahoma",
    re.IGNORECASE,
)


def _estimate_text_px_width(txt: str, fsize: float, sx: float, font_name: str = "") -> float:
    """Character-class aware pixel width estimate on a 1920x1080 ASS canvas."""
    sx_factor = max(0.5, sx / 100.0)
    latin_font_mult = 1.12 if (font_name and _WIDE_LATIN_FONT_RE.search(font_name)) else 1.0
    w = 0.0
    for ch in txt:
        cp = ord(ch)
        if cp > 0x2E7F:
            w += fsize * sx_factor
        elif ch in "ijlI1|.,:;!'` ":
            w += fsize * 0.28 * sx_factor * latin_font_mult
        elif ch in "mwMW@%&":
            w += fsize * 0.72 * sx_factor * latin_font_mult
        elif "A" <= ch <= "Z":
            w += fsize * 0.58 * sx_factor * latin_font_mult
        else:
            w += fsize * 0.48 * sx_factor * latin_font_mult
    return w


def _escape_ass_text(text: str) -> str:
    # Doubling backslashes still triggers ASS line breaks. A zero-width word
    # joiner protects literal controls without touching generated layout tags.
    text = re.sub(r"\\(?=[Nnh])", lambda _: "\\\u2060", text)
    return text.replace("{", r"\{").replace("}", r"\}")


def smart_wrap_subtitle_line(
    txt: str,
    fsize: float,
    sx: float,
    margin_lr: int,
    *,
    literal: bool = False,
    font_name: str = "",
) -> tuple[str, int]:
    # Measure and wrap the visible text first. Breaking an escape pair can hide
    # the rest of a line in libass. Existing ASS callers retain explicit breaks.
    lines, count = _wrapped_lines(txt, fsize, sx, margin_lr, literal, font_name=font_name)
    return r"\N".join(_escape_ass_text(line) if literal else line for line in lines), count


def _wrapped_lines(
    txt: str, fsize: float, sx: float, margin_lr: int, literal: bool, *, font_name: str = "",
) -> tuple[list[str], int]:
    """
    Spatial Syntactic Balanced Wrapper for ASS / SUP export:
      - Keeps normal lines on 1 crisp single line.
      - When a line exceeds comfortable reading width (~1500px for Latin, ~1820px for CJK),
        inserts explicit `\\N` at the optimal syntactic midpoint so libass / VSFilterMod
        never stretches 80+ chars edge-to-edge or collides with the upper bilingual line,
        and returns the exact visual line count so `top_mv` never has a phantom line gap!
    """
    clean = (txt or "").strip()
    if not clean:
        return [], 1

    hard_avail_w = max(600.0, 1920.0 - margin_lr)
    if not literal and ("\\N" in clean or "\\n" in clean):
        segs = [s.strip() for s in re.split(r"\\[Nn]", clean) if s.strip()]
        if not segs:
            return [], 1
        total_ln = sum(
            max(1, int(math.ceil(_estimate_text_px_width(seg, fsize, sx, font_name) / hard_avail_w)))
            for seg in segs
        )
        return segs, total_ln

    is_cjk = has_cjk(clean) or has_jp_kana(clean) or has_hangul(clean)
    comfort_w = min(hard_avail_w, 1820.0 if is_cjk else 1500.0)
    est_w = _estimate_text_px_width(clean, fsize, sx, font_name)

    # Multi-speaker lines: wrap cleanly at a speaker turn boundary rather than
    # jamming 3+ speakers onto one line or splitting mid-utterance.
    turns = _extract_dual_speaker_turns(clean)
    if turns and (
        (len(turns) >= 3 and est_w > comfort_w * 0.65)
        or (len(turns) >= 2 and est_w > comfort_w)
    ):
        best_split: tuple[float, str, str] | None = None
        for k in range(1, len(turns)):
            top = "- " + " - ".join(turns[:k])
            bot = "- " + " - ".join(turns[k:])
            wt = _estimate_text_px_width(top, fsize, sx, font_name)
            wb = _estimate_text_px_width(bot, fsize, sx, font_name)
            penalty = abs(wt - wb) + (max(0.0, wt - hard_avail_w) + max(0.0, wb - hard_avail_w)) * 4.0
            if best_split is None or penalty < best_split[0]:
                best_split = (penalty, top, bot)
        if best_split is not None:
            _, top, bot = best_split
            total_ln = (
                max(1, int(math.ceil(_estimate_text_px_width(top, fsize, sx, font_name) / hard_avail_w)))
                + max(1, int(math.ceil(_estimate_text_px_width(bot, fsize, sx, font_name) / hard_avail_w)))
            )
            return [top, bot], max(2, total_ln)

    if est_w <= comfort_w:
        return [clean], 1

    l1, l2, _, _ = _find_tiered_split_point(clean, target_ratio=0.48)
    if not l1 or not l2:
        return [clean], max(1, int(math.ceil(est_w / hard_avail_w)))

    lines: list[str] = []
    for half in (l1, l2):
        if _estimate_text_px_width(half, fsize, sx, font_name) > hard_avail_w * 0.96:
            sub1, sub2, _, _ = _find_tiered_split_point(half, target_ratio=0.5)
            if sub1 and sub2:
                lines.extend([sub1, sub2])
                continue
        lines.append(half)

    total_ln = sum(
        max(1, int(math.ceil(_estimate_text_px_width(seg, fsize, sx, font_name) / hard_avail_w)))
        for seg in lines
    )
    return lines, max(len(lines), total_ln)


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
    def clean_meta(val: Any, default: str = "") -> str:
        text = re.sub(r"[\r\n]+", " ", str(val if val is not None else "")).strip()
        return text or default

    title = clean_meta(title, "EasySub Studio")
    ycbcr_matrix = clean_meta(style.get("ycbcr_matrix"), "None")
    base_zh = style.get("zh", {})
    base_en = style.get("en", {})
    base_zh_name = clean_meta(base_zh.get("style_name"), "默认文泉").replace(",", " ")
    base_en_name = clean_meta(base_en.get("style_name"), "Eng - ITC").replace(",", " ")
    base_note_name = "注释-雅黑"
    base_note = {
        "font": "微软雅黑", "size": 75, "color": base_zh.get("color", "#B7B7B7"),
        "outline": 1, "shadow": 1, "scale_x": 90, "margin_l": 10, "margin_r": 10,
    }
    note_layout = {**style, "margin_v": 40, "box_mode": False, "blur": 0 if style.get("box_mode") else style.get("blur", 2.0)}

    def fmt_num(val: float) -> str:
        rounded = round(val, 2)
        return str(int(rounded)) if rounded == int(rounded) else f"{rounded:g}"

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
        font = clean_meta(cfg.get("font"), "WenQuanYi Micro Hei").replace(",", " ")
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

    events: list[str] = []
    for idx, item in enumerate(subtitles):
        zh = re.sub(r"\r\n?|\n", " ", item.get("zh") or "").strip()
        en = re.sub(r"\r\n?|\n", " ", item.get("en") or "").strip()
        tracked = bool(item.get("motion"))
        is_top_right = item.get("pos") == "top_right" and not tracked
        is_top_note = item.get("pos") == "top" and not tracked
        if tracked or is_top_right or is_top_note:
            zh, en = _escape_ass_text(zh), _escape_ass_text(en)
        override = _cue_style_override(item)
        lyric_layout = {
            **style,
            "margin_v": 36,
            "box_mode": False,
            "blur": 0 if style.get("box_mode") else style.get("blur", 2.0),
        }
        layout = lyric_layout if is_top_right else (note_layout if is_top_note else style)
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
            z = zh if lang_mode != "en_only" else ""
            e = en if lang_mode != "zh_only" else ""
            if z or e:
                text = r"\N".join(filter(None, (z, e) if order == "zh_top" else (e, z)))
                lang = "zh" if z else "en"
                base = base_zh if z else base_en
                tr_cfg = {**base, **override.get(lang, {})} if override else base
                name = style_name(tr_cfg, layout, lang=lang) if override else (base_zh_name if z else base_en_name)
                tr_grad = "" if box_mode else build_ass_gradient_tag(tr_cfg.get("gradient"))
                for t1, t2, p1, p2 in _motion_segments(item):
                    start, end = format_ass_timestamp(t1), format_ass_timestamp(t2)
                    if start == end:
                        continue
                    tag = f"\\pos({p1})" if p1 == p2 else f"\\move({p1},{p2})"
                    fade_tag = _ass_fade(layout, item, (t1, t2)) if include_fades else ""
                    events.append(f"Dialogue: 3,{start},{end},{name},,0,0,0,,{{\\an2{tag}{blur_tag}{fade_tag}{tr_grad}}}{text}")
            continue

        fade_tag = _ass_fade(layout, item) if include_fades else ""
        anim_id = layout.get("anim", "none") if (include_fades and not box_mode) else "none"
        main_anim_tag = build_ass_anim_tag(anim_id, layout.get("anim_mult", 1.0))
        sub_anim_tag = main_anim_tag if layout.get("sub_anim", True) is not False else ""

        def _anim_has_leading_blur(anim_tag: str) -> bool:
            if not anim_tag:
                return False
            return bool(re.search(r"\\blur(?:\d|\.)", anim_tag.split("\\t(", 1)[0]))

        main_blur_tag = "" if _anim_has_leading_blur(main_anim_tag) else blur_tag
        sub_blur_tag = "" if _anim_has_leading_blur(sub_anim_tag) else blur_tag
        start_str = format_ass_timestamp(item["start_ms"])
        end_str = format_ass_timestamp(item["end_ms"])

        if is_top_right:
            # Top-right music/lyric cue (Layer 2, Alignment 9 at top-right corner)
            parts_tr = [p for p in ([zh, en] if order == "zh_top" else [en, zh]) if p]
            if lang_mode == "zh_only":
                parts_tr = [zh] if zh else []
            elif lang_mode == "en_only":
                parts_tr = [en] if en else []
            if parts_tr:
                base_tr = base_zh if zh else base_en
                tr_cfg = {
                    **base_tr,
                    **(override.get("zh", {}) if (override and zh) else (override.get("en", {}) if override else {})),
                }
                tr_cfg["margin_r"] = max(42, int(tr_cfg.get("margin_r", 11)))
                name = style_name(tr_cfg, layout, alignment=9)
                tr_grad = "" if box_mode else build_ass_gradient_tag(tr_cfg.get("gradient"))
                tr_prefix = wrap_tags(fade_tag, main_blur_tag, main_anim_tag, tr_grad)
                joined_tr = "\\N".join(parts_tr)
                events.append(
                    f"Dialogue: 2,{start_str},{end_str},{name},,0,0,0,,{tr_prefix}{joined_tr}"
                )
            continue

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
                top_prefix = wrap_tags(fade_tag, main_blur_tag, main_anim_tag, note_grad)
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

        zh_size_val = float(zh_cfg.get("size", 70))
        en_size_val = float(en_cfg.get("size", 47))
        zh_scale_x = float(zh_cfg.get("scale_x", 93))
        en_scale_x = float(en_cfg.get("scale_x", 95))
        zh_margin_lr = int(zh_cfg.get("margin_l", 10)) + int(zh_cfg.get("margin_r", 11))
        en_margin_lr = int(en_cfg.get("margin_l", 15)) + int(en_cfg.get("margin_r", 15))

        zh_wrapped, zh_lines = smart_wrap_subtitle_line(
            zh, zh_size_val, zh_scale_x, zh_margin_lr, literal=True, font_name=str(zh_cfg.get("font") or "")
        )
        en_wrapped, en_lines = smart_wrap_subtitle_line(
            en, en_size_val, en_scale_x, en_margin_lr, literal=True, font_name=str(en_cfg.get("font") or "")
        )

        if lang_mode == "zh_only":
            if not zh_wrapped:
                continue
            zh_prefix = wrap_tags(fade_tag, main_blur_tag, main_anim_tag, zh_grad_tag)
            events.append(f"Dialogue: 0,{start_str},{end_str},{zh_style_name},,0,0,{zh_mv},,{zh_prefix}{zh_wrapped}")
        elif lang_mode == "en_only":
            if not en_wrapped:
                continue
            en_prefix = wrap_tags(fade_tag, main_blur_tag, main_anim_tag, en_grad_tag)
            events.append(f"Dialogue: 0,{start_str},{end_str},{en_style_name},,0,0,{en_mv},,{en_prefix}{en_wrapped}")
        else:
            if zh_wrapped and en_wrapped:
                # Aegisub has no vertical line-spacing parameter (its “Spacing” is
                # horizontal letter spacing), so `line_gap` is the visible gap between the
                # two lines' ink.  The preview measures each line's ink padding for the
                # fonts it draws with and passes it in; without that hint fall back to the
                # old 0.75/0.86 font-ratio approximation, which targets the same distance.
                if order == "zh_top":
                    upper_text, lower_body = zh_wrapped, en_wrapped
                    upper_cfg, lower_cfg = zh_cfg, en_cfg
                    upper_grad, lower_grad = zh_grad_tag, en_grad_tag
                    upper_name, lower_name = zh_style_name, en_style_name
                    lower_size, lower_lines = en_size_val, en_lines
                else:
                    upper_text, lower_body = en_wrapped, zh_wrapped
                    upper_cfg, lower_cfg = en_cfg, zh_cfg
                    upper_grad, lower_grad = en_grad_tag, zh_grad_tag
                    upper_name, lower_name = en_style_name, zh_style_name
                    lower_size, lower_lines = zh_size_val, zh_lines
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
                upper_prefix = wrap_tags(fade_tag, main_blur_tag, main_anim_tag, upper_grad)
                lower_prefix = wrap_tags(fade_tag, sub_blur_tag, sub_anim_tag, lower_grad)
                events.append(
                    f"Dialogue: 1,{start_str},{end_str},{upper_name},,0,0,{top_mv},,{upper_prefix}{upper_text}"
                )
                events.append(
                    f"Dialogue: 0,{start_str},{end_str},{lower_name},,0,0,{bot_mv},,{lower_prefix}{lower_body}"
                )
            elif zh_wrapped:
                zh_prefix = wrap_tags(fade_tag, main_blur_tag, main_anim_tag, zh_grad_tag)
                events.append(f"Dialogue: 0,{start_str},{end_str},{zh_style_name},,0,0,{zh_mv},,{zh_prefix}{zh_wrapped}")
            elif en_wrapped:
                en_prefix = wrap_tags(fade_tag, main_blur_tag, main_anim_tag, en_grad_tag)
                events.append(f"Dialogue: 0,{start_str},{end_str},{en_style_name},,0,0,{en_mv},,{en_prefix}{en_wrapped}")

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
