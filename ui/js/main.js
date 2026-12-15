/* EasySub Studio: boot order and wiring. */

import { $, $$, byId } from "./util.js";
import { jobMark, DEFAULT_STYLE, capture, emit, invalidate, pushHistory, replaceCues, state } from "./store.js";
import { initMenus, initModals, initTooltips, toast, withBusy } from "./feedback.js";
import { call, callQuiet, whenReady } from "./bridge.js";
import { initPlayer } from "./player.js";
import { initStage } from "./stage.js";
import { initTimeline } from "./timeline.js";
import { initScript } from "./script.js";
import { applyStyle, initStyles, renderPresets } from "./styles.js";
import { initMedia, loadVideo } from "./media.js";
import { initImporter, openImport } from "./importer.js";
import { initTasks } from "./tasks.js";
import { initAi, openAi, populateSettings } from "./ai.js";
import { initExporter } from "./exporter.js";
import { initFind } from "./find.js";
import { applyPrefs, initShell, showTab } from "./shell.js";
import { initPalette } from "./palette.js";
import { initSmartFix, openSmartFix } from "./smartfix.js";
import { initLyrics, openLyrics } from "./lyrics.js";
import { initPulse } from "./pulse.js";
import { initAura } from "./aura.js";
import { acceptReply, addCueAt, cleanPunctuation, clearAll, fixSwappedColumns, markEndNext, markStart, shiftAll, sortByTime } from "./cues.js";

const AUTOSAVE_MS = 25000;

/* Shown only when the page is opened without the desktop backend. */
const OFFLINE_PRESETS = [
  { id: "us_drama_default", name: "美剧双语经典", desc: "银灰白中文 + 暖沙金英文", ...structuredClone(DEFAULT_STYLE) },
  {
    id: "yyets_classic_blue", name: "人人影视 · 经典蓝边", desc: "方正黑体纯白中文配标志性深海蓝描边 + Cronos Pro 暖亮黄英文，黄金年代美剧情怀",
    order: "zh_top", margin_v: 18, line_gap: DEFAULT_STYLE.line_gap, blur: 0.8, ycbcr_matrix: "None",
    box_mode: false, box_color: "#000000", box_opacity: 0.55,
    zh: { style_name: "YYeTs-Chs", font: "方正黑体简体", size: 66, color: "#FFFFFF", secondary_color: "#000000", outline_color: "#00336C", back_color: "#000000", back_opacity: 0.65, outline: 2.2, shadow: 1.2, scale_x: 100, margin_l: 12, margin_r: 12, bold: true, italic: false },
    en: { style_name: "YYeTs-Eng", font: "Cronos Pro", size: 44, color: "#FFE84D", secondary_color: "#000000", outline_color: "#00244D", back_color: "#000000", back_opacity: 0.65, outline: 1.8, shadow: 1.0, scale_x: 100, margin_l: 12, margin_r: 12, bold: true, italic: false },
  },
  {
    id: "cmct_bluray_movie", name: "CMCT · 蓝光电影", desc: "华文楷体柔灰白中文 + Cronos Pro 柠檬黄英文，极细暗边与柔光羽化(\\blur3)",
    order: "zh_top", margin_v: 60, line_gap: DEFAULT_STYLE.line_gap, blur: 3.0, ycbcr_matrix: "None",
    box_mode: false, box_color: "#000000", box_opacity: 0.55,
    zh: { style_name: "CMCT-Chs", font: "华文楷体", size: 75, color: "#E0E0E0", secondary_color: "#000000", outline_color: "#00050D", back_color: "#000000", back_opacity: 1.0, outline: 1.1, shadow: 1.1, scale_x: 100, margin_l: 10, margin_r: 10, bold: false, italic: false },
    en: { style_name: "CMCT-Eng", font: "Cronos Pro", size: 52, color: "#F3F13C", secondary_color: "#000000", outline_color: "#00050D", back_color: "#000000", back_opacity: 1.0, outline: 1.1, shadow: 1.1, scale_x: 100, margin_l: 10, margin_r: 10, bold: false, italic: false },
  },
  {
    id: "ragbear_round", name: "破烂熊 · 柔圆英美剧", desc: "准圆柔白中文 + Trebuchet MS 浅灰英文，细黑描边克制温和，不抢画面质感",
    order: "zh_top", margin_v: 20, line_gap: DEFAULT_STYLE.line_gap, blur: 1.0, ycbcr_matrix: "None",
    box_mode: false, box_color: "#000000", box_opacity: 0.55,
    zh: { style_name: "Ragbear-Chs", font: "ZhunYuan", size: 66, color: "#F2F2F2", secondary_color: "#000000", outline_color: "#111111", back_color: "#000000", back_opacity: 0.55, outline: 1.6, shadow: 1.0, scale_x: 98, margin_l: 12, margin_r: 12, bold: false, italic: false },
    en: { style_name: "Ragbear-Eng", font: "Trebuchet MS", size: 42, color: "#D8D8D8", secondary_color: "#000000", outline_color: "#111111", back_color: "#000000", back_opacity: 0.55, outline: 1.4, shadow: 0.8, scale_x: 98, margin_l: 12, margin_r: 12, bold: false, italic: false },
  },
  {
    id: "fix_hd_clean", name: "FIX 字幕侠 · 锐利高清", desc: "思源黑体高纯白中文 + Segoe UI 浅灰白英文，利落细黑边低阴影，现代高清压制风",
    order: "zh_top", margin_v: 20, line_gap: DEFAULT_STYLE.line_gap, blur: 0.4, ycbcr_matrix: "None",
    box_mode: false, box_color: "#000000", box_opacity: 0.55,
    zh: { style_name: "FIX-Chs", font: "Source Han Sans CN", size: 64, color: "#FFFFFF", secondary_color: "#000000", outline_color: "#000000", back_color: "#000000", back_opacity: 0.45, outline: 1.8, shadow: 0.6, scale_x: 100, margin_l: 12, margin_r: 12, bold: true, italic: false },
    en: { style_name: "FIX-Eng", font: "Segoe UI", size: 42, color: "#E0E0E0", secondary_color: "#000000", outline_color: "#000000", back_color: "#000000", back_opacity: 0.45, outline: 1.4, shadow: 0.5, scale_x: 100, margin_l: 12, margin_r: 12, bold: false, italic: false },
  },
  {
    id: "scg_blue_song", name: "圣城 SCG · 蓝边宋体", desc: "粗体宋体柔白中文配湛蓝描边与蓝影 + Arial 粗体柔白英文，经典圣城家园美剧风",
    order: "zh_top", margin_v: 14, line_gap: DEFAULT_STYLE.line_gap, blur: 0, ycbcr_matrix: "None",
    box_mode: false, box_color: "#000000", box_opacity: 0.55,
    zh: { style_name: "SCG-Chs", font: "SimSun", size: 66, color: "#EFEFEF", secondary_color: "#000000", outline_color: "#0080FF", back_color: "#0080FF", back_opacity: 0.69, outline: 1.5, shadow: 2.5, scale_x: 100, margin_l: 30, margin_r: 30, bold: true, italic: false },
    en: { style_name: "SCG-Eng", font: "Arial", size: 51, color: "#EFEFEF", secondary_color: "#000000", outline_color: "#000000", back_color: "#0F0F0F", back_opacity: 1.0, outline: 1.2, shadow: 0.0, scale_x: 100, margin_l: 30, margin_r: 30, bold: true, italic: false },
  },
];

function bindToolbars() {
  byId("btnMarkStart").addEventListener("click", markStart);
  byId("btnMarkEnd").addEventListener("click", markEndNext);
  byId("btnAddCue").addEventListener("click", () => addCueAt(state.currentTimeMs));
  for (const b of $$("[data-shift]")) b.addEventListener("click", () => shiftAll(Number(b.dataset.shift)));

  const tidy = { fix: openSmartFix, lyrics: () => openLyrics("guide"), punct: cleanPunctuation, pair: () => openImport("pair"), swap: fixSwappedColumns, sort: sortByTime, clear: clearAll };
  for (const b of $$("#oneClick [data-do]")) {
    const label = $("span", b);
    const name = label?.textContent;
    let timer = 0;
    b.addEventListener("click", async () => {
      const said = await withBusy(b, async () => tidy[b.dataset.do]({ quiet: true }));
      if (typeof said !== "string" || !label) return;
      label.textContent = said;
      b.classList.add("told");
      clearTimeout(timer);
      timer = setTimeout(() => {
        label.textContent = name;
        b.classList.remove("told");
      }, 2400);
    });
  }
  byId("btnFootPreset").addEventListener("click", () => showTab("style"));

  byId("emptyImport").addEventListener("click", () => openImport("open"));
  byId("emptyPaste").addEventListener("click", () => openImport("paste"));
  byId("emptyAi").addEventListener("click", () => openAi("asr_and_translate"));
  byId("emptyNew").addEventListener("click", () => addCueAt(state.currentTimeMs));
}

/* ---------- crash recovery ---------- */
function offerDraft(meta) {
  const btn = byId("btnRestore");
  byId("restoreLabel").textContent = `恢复上次草稿（${meta.count} 句 · ${meta.saved_at}）`;
  const wrap = byId("restoreWrap");
  wrap.hidden = false;
  byId("btnRestoreDrop").onclick = () => {
    wrap.hidden = true;
  };
  btn.onclick = async () => {
    wrap.hidden = true; // one click only
    const mark = jobMark();
    const res = await call("load_autosave_draft");
    if (!res.ok || !acceptReply(mark)) {
      wrap.hidden = false;
      return res.error && toast(res.error, { type: "error" });
    }
    const { draft } = res;
    const hasStyle = Boolean(draft.style);
    const hasSubs = Boolean(draft.subtitles?.length);
    if (hasSubs) {
      replaceCues(draft.subtitles, "恢复草稿", {
        includeStyle: hasStyle,
        sourceName: draft.subtitle_file_name || "",
        sourcePath: draft.subtitle_path || "",
        assOriginalStyle: draft.ass_original_style ?? null,
      });
    } else if (hasStyle) {
      pushHistory("恢复草稿", capture({ includeStyle: true }));
    }
    if (hasStyle) applyStyle(draft.style);
    toast(`已恢复上次草稿，共 ${state.subtitles.length} 句`, { type: "success" });
    if (draft.video_path) await loadVideo(draft.video_path, { keepCues: true });
  };
}

function startAutosave() {
  setInterval(async () => {
    if (!state.dirty || state.isDemo || !state.subtitles.length) return;
    state.dirty = false;
    const res = await callQuiet("save_autosave_draft", {
      video_name: state.videoName,
      subtitle_file_name: state.subtitleFileName,
      subtitle_path: state.subtitlePath,
      style: state.style,
      ass_original_style: state.assOriginalStyle,
      subtitles: state.subtitles,
    });
    if (res.ok) {
      byId("footSave").textContent = `已自动暂存 ${res.saved_at}`;
    } else state.dirty = true;
  }, AUTOSAVE_MS);
}

function watchPixelRatio() {
  matchMedia(`(resolution: ${devicePixelRatio}dppx)`).addEventListener(
    "change",
    () => {
      emit("dpr");
      watchPixelRatio();
    },
    { once: true },
  );
}

async function boot() {
  initModals();
  initTooltips();
  initMenus();
  initTasks();
  initPlayer();
  initStage();
  initAura();
  initTimeline();
  initScript();
  initStyles();
  initMedia();
  initImporter();
  initAi();
  initExporter();
  initFind();
  initShell();
  initPalette();
  initSmartFix();
  initLyrics();
  initPulse();
  bindToolbars();
  watchPixelRatio();
  state.presets = OFFLINE_PRESETS;
  renderPresets();
  document.documentElement.classList.add("ready");

  await whenReady(); // in a plain browser this simply never resolves
  const data = await callQuiet("get_initial_bootstrap");
  byId("appVersion").textContent = data.version ? `EasySub Studio v${data.version}` : "EasySub Studio 源码运行";
  if (data.presets?.length) {
    state.presets = data.presets;
    applyStyle(data.presets[0], data.presets[0].id);
    renderPresets();
  }
  if (data.settings) {
    populateSettings(data.settings, data.memories || []);
    applyPrefs(data.settings.ui || {});
  }
  if (data.settings_warning) toast(data.settings_warning, { type: "error", ms: 12000 });
  if (data.autosave_meta?.count > 0) offerDraft(data.autosave_meta);
  startAutosave();
  invalidate("overlay", "strip", "head", "list");
}

boot();
