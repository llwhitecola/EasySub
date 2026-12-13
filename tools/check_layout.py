"""Verify how the exported ASS places the upper bilingual event.

`line_gap` is a visible pixel gap: the upper event's MarginV is
`lowerMarginV + lowerLines × lowerFontSize - lowerInkTop - upperInkBottom + gap + 1`
when the preview supplies the per-cue ink padding, and a font-ratio approximation when it
does not. BorderStyle 3 measures between the drawn boxes instead. This script checks that
arithmetic for every built-in preset, both language orders, box mode, wrapped lines and
per-cue overrides.

    python tools/check_layout.py
"""

from __future__ import annotations

import copy
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from core.subtitles import DEFAULT_PRESETS, export_ass, parse_ass  # noqa: E402

ZH = "这是一句中文测试台词"
EN = "This is an English test line"
LONG_EN = "This is a deliberately long English subtitle line that should wrap onto a second row of text"
LONG_ZH = (
    "这是一句故意写得很长的中文测试台词用来确认换行之后上行位置仍然保持精确的间距"
    "并且第二行也不会把两行字幕之间的距离挤掉哪怕一个像素"
)
HINT = [10.5, 8.25]


def styles(ass: str) -> dict[str, dict]:
    found = {}
    for line in ass.splitlines():
        if not line.startswith("Style:"):
            continue
        parts = line[len("Style: "):].split(",")
        found[parts[0]] = {
            "size": int(parts[2]),
            "border": int(parts[15]),
            "outline": float(parts[16]),
            "margin_v": int(parts[21]),
        }
    return found


def events(ass: str) -> list[dict]:
    found = []
    for line in ass.splitlines():
        if not (line.startswith("Dialogue: 0,") or line.startswith("Dialogue: 1,")):
            continue
        parts = line.split(",")
        found.append(
            {
                "layer": int(parts[0].split(":")[1]),
                "style": parts[3],
                "margin_v": int(parts[7]),
            }
        )
    return found


def cue(zh: str = ZH, en: str = EN, **extra) -> dict:
    return {"start_ms": 0, "end_ms": 3000, "zh": zh, "en": en, **extra}


def two_events(name: str, style: dict, item: dict, ink: list | None) -> tuple[dict, dict, str]:
    ass = export_ass([item], style, "bilingual", "layout check", ink=[ink] if ink else None)
    st, ev = styles(ass), events(ass)
    if len(ev) != 2:
        raise AssertionError(f"{name}: 预期两条事件，实际 {len(ev)} 条")
    upper = next(e for e in ev if e["layer"] == 1)
    lower = next(e for e in ev if e["layer"] == 0)
    return upper, lower, st


def check_hint(name: str, style: dict, item: dict, hint: list, expected_gap: int | None = None) -> bool:
    upper, lower, st = two_events(name, style, item, hint)
    lower_style = st[lower["style"]]
    gap = int(round(float(style.get("line_gap", 4)))) if expected_gap is None else expected_gap
    t, b = hint
    span = upper["margin_v"] - lower["margin_v"] + t + b - gap - 1
    lines, remainder = divmod(int(round(span)), lower_style["size"])
    ok = remainder == 0 and lines >= 1 and lower["margin_v"] == lower_style["margin_v"]
    detail = (
        f"上行 MV {upper['margin_v']} = 下行 {lower['margin_v']} + {lines} 行 × {lower_style['size']} "
        f"- 墨迹 {t:g} - {b:g} + 间距 {gap} + 1"
    )
    print(("通过  " if ok else "失败  ") + name + ("  " + detail if ok else f"  {detail} (span={span})"))
    return ok


def check_box(name: str, style: dict, item: dict) -> bool:
    upper, lower, st = two_events(name, style, item, None)
    up_style, lower_style = st[upper["style"]], st[lower["style"]]
    gap = int(round(float(style.get("line_gap", 4))))
    pad = up_style["outline"] + lower_style["outline"]
    span = upper["margin_v"] - lower["margin_v"] - pad - gap
    lines, remainder = divmod(int(round(span)), lower_style["size"])
    ok = remainder == 0 and lines >= 1
    detail = (
        f"上行 MV {upper['margin_v']} = 下行 {lower['margin_v']} + {lines} 行 × {lower_style['size']} "
        f"+ 盒边 {pad:g} + 间距 {gap}"
    )
    print(("通过  " if ok else "失败  ") + name + ("  " + detail if ok else f"  {detail} (span={span})"))
    return ok


def check_fallback(name: str, style: dict, item: dict, order: str) -> bool:
    upper, lower, st = two_events(name, style, item, None)
    up_size = st[upper["style"]]["size"]
    lower_size = st[lower["style"]]["size"]
    gap = int(round(float(style.get("line_gap", 4))))
    extra = 0.25 * lower_size + 0.10 * up_size if order == "zh_top" else 0.14 * lower_size + 0.02 * up_size
    want = max(0, int(round(lower["margin_v"] + lower_size - extra + gap)))
    ok = upper["margin_v"] == want
    print(("通过  " if ok else "失败  ") + name + f"  上行 MV {upper['margin_v']}（期望 {want}，无预览提示时的回退）")
    return ok


def check_cmct_bluray(style: dict) -> bool:
    ass = export_ass([cue()], style, ink=[HINT])
    expected_styles = (
        "Style: CMCT-Chs,华文楷体,75,&H00E0E0E0,&H00000000,&H000D0500,&H00000000,0,0,0,0,100,100,0,0,1,1.1,1.1,2,10,10,60,1",
        "Style: CMCT-Eng,Cronos Pro,52,&H003CF1F3,&H00000000,&H000D0500,&H00000000,0,0,0,0,100,100,0,0,1,1.1,1.1,2,10,10,60,1",
    )
    ok = all(line in ass.splitlines() for line in expected_styles)
    ok &= "YCbCr Matrix: None" in ass and r"\blur3" in ass
    expected_gap = DEFAULT_PRESETS[0]["line_gap"]
    ok &= style["line_gap"] == expected_gap
    ok &= check_hint("CMCT 蓝光与默认模板使用相同行距", style, cue(), HINT, expected_gap)
    legacy = {**style, "line_gap_mode": "ass_margin", "line_gap": 125}
    old_rows = events(export_ass([cue()], legacy, ink=[HINT]))
    ok &= {event["style"]: event["margin_v"] for event in old_rows} == {"CMCT-Chs": 185, "CMCT-Eng": 60}
    # A per-cue preset must switch away from the old project's fixed-margin mode.
    override = cue(style_override={**style, "line_gap_mode": "ink"})
    ok &= check_hint("旧工程中的CMCT 蓝光本句样式", legacy, override, HINT, expected_gap)
    print(("通过  " if ok else "失败  ") + "CMCT 蓝光保留原字体颜色，兼容旧工程距底位置")
    return ok


def check_original_ass_style() -> bool:
    source = r"""[Script Info]
PlayResX: 960
PlayResY: 540
YCbCr Matrix: TV.709
[V4+ Styles]
Format: Name, Fontname, Fontsize, PrimaryColour, SecondaryColour, OutlineColour, BackColour, Bold, Italic, Underline, StrikeOut, ScaleX, ScaleY, Spacing, Angle, BorderStyle, Outline, Shadow, Alignment, MarginL, MarginR, MarginV, Encoding
Style: Unused,Tahoma,50,&H00FFFFFF,&H000000FF,&H00000000,&H00000000,0,0,0,0,100,100,0,0,1,2,0,2,8,8,20,1
Style: CHS,Microsoft YaHei,24,&H00AAEEFF,&H000000FF,&H00202020,&H80123456,-1,0,0,0,90,100,0,0,1,1.5,1,2,10,12,12,1
Style: ENG,Arial,18,&H004488CC,&H000000FF,&H00000000,&H00000000,0,-1,0,0,100,100,0,0,1,1,0,2,10,10,42,1
[Events]
Format: Layer, Start, End, Style, Name, MarginL, MarginR, MarginV, Effect, Text
Dialogue: 1,0:00:01.00,0:00:03.50,ENG,,0,0,65,,This is an example.
Dialogue: 0,0:00:01.00,0:00:03.50,CHS,,15,0,0,,{\blur0.55}这是一个例子
"""
    original = {}
    cues = parse_ass(source, original_style=original)
    assert cues == parse_ass(source) and len(cues) == 1
    assert original["order"] == "en_top" and original["margin_v"] == 24
    assert original["line_gap_mode"] == "ass_margin" and original["line_gap"] == 106
    assert original["blur"] == 1.1 and original["ycbcr_matrix"] == "TV.709"
    assert original["zh"]["font"] == "Microsoft YaHei" and original["zh"]["size"] == 48
    assert original["zh"]["color"] == "#FFEEAA" and original["zh"]["outline"] == 3
    assert original["zh"]["margin_l"] == 30 and original["zh"]["bold"]
    assert original["en"]["font"] == "Arial" and original["en"]["italic"]
    exported = export_ass(cues, original)
    assert {event["style"]: event["margin_v"] for event in events(exported)} == {"ENG": 130, "CHS": 24}

    inline = source.split("Dialogue:", 1)[0] + (
        r"Dialogue: 0,0:00:01.00,0:00:03.50,ENG,,0,0,0,,Hello there\N{\rCHS}你好"
    )
    inline_style = {}
    assert len(parse_ass(inline, original_style=inline_style)) == 1
    assert inline_style["zh"]["font"] == "Microsoft YaHei" and inline_style["en"]["font"] == "Arial"
    print("通过  导入 ASS 原始字体、配色和双语边距并导回 ASS")
    return True


def main() -> int:
    results = []

    for preset in DEFAULT_PRESETS:
        style = copy.deepcopy(preset)
        if style.get("box_mode"):
            results.append(check_box(preset["name"] + " · 黑底盒", style, cue()))
        else:
            results.append(check_hint(preset["name"], style, cue(), HINT))

    results.append(check_cmct_bluray(next(p for p in DEFAULT_PRESETS if p["id"] == "cmct_bluray_movie")))
    box_style = copy.deepcopy(DEFAULT_PRESETS[0])
    box_style["box_mode"] = True
    results.append(check_box("黑底盒模式", box_style, cue()))

    results.append(check_hint("默认模板 · 英文折行", copy.deepcopy(DEFAULT_PRESETS[0]), cue(en=LONG_EN), HINT))
    results.append(check_hint("默认模板 · 中文折行", copy.deepcopy(DEFAULT_PRESETS[0]), cue(zh=LONG_ZH), HINT))

    en_top_style = copy.deepcopy(DEFAULT_PRESETS[0])
    en_top_style["order"] = "en_top"
    results.append(check_hint("英文在上布局", copy.deepcopy(en_top_style), cue(), HINT))

    override = copy.deepcopy(DEFAULT_PRESETS[0])
    results.append(
        check_hint(
            "本句覆盖（间距 12 / 字号 80+40）",
            override,
            cue(style_override={"line_gap": 12, "zh": {"size": 80}, "en": {"size": 40}}),
            HINT,
            expected_gap=12,
        )
    )

    negative = copy.deepcopy(DEFAULT_PRESETS[0])
    negative["line_gap"] = -6
    results.append(check_hint("负间距（-6）", negative, cue(), HINT))

    results.append(check_fallback("无预览提示 · 中文在上", copy.deepcopy(DEFAULT_PRESETS[0]), cue("你好", "Hi"), "zh_top"))
    results.append(check_fallback("无预览提示 · 英文在上", copy.deepcopy(en_top_style), cue("你好", "Hi"), "en_top"))

    results.append(check_original_ass_style())
    ok = sum(results)
    print(f"\n{ok}/{len(results)} 项通过")
    return 0 if ok == len(results) else 1


if __name__ == "__main__":
    raise SystemExit(main())
