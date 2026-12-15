/* Export dialog and the Blu-ray SUP workbench. */

import { $, byId } from "./util.js";
import { on, state } from "./store.js";
import { closeModal, openModal, toast, withBusy } from "./feedback.js";
import { call, callQuiet } from "./bridge.js";
import { bindSeg } from "./controls.js";
import { followTask, taskRunning } from "./tasks.js";
import { gapHint } from "./subs-render.js";
import { resolveCueStyle } from "./cue-style.js";
import { currentTmdbMetadata } from "./tmdb.js";

const LANG_LABEL = { bilingual: "双语", zh_only: "仅中文", en_only: "仅外语" };
const SOURCE_LABEL = {
  video: "来自影片",
  subtitle: "来自字幕",
  tmdb: "来自 TMDB",
  custom: "自定义",
  default: "自动命名",
  fallback: "默认命名",
};
const NAMING_STYLES = new Set(["cn_label", "chs_eng", "media_iso", "none"]);

let lang = "bilingual";
let langSeg;
let namingStyle = "cn_label";
let customStem = "";
let lastAutoStem = "";
let previewSeq = 0;

function readSavedNamingStyle() {
  const saved = String(state.settings?.export_naming_style || "").trim().toLowerCase();
  return NAMING_STYLES.has(saved) ? saved : "cn_label";
}

function setNamingStyle(value, { persist = false } = {}) {
  const next = NAMING_STYLES.has(value) ? value : "cn_label";
  namingStyle = next;
  const selExport = byId("exportNamingStyle");
  const selSup = byId("supNamingStyle");
  if (selExport && selExport.value !== next) selExport.value = next;
  if (selSup && selSup.value !== next) selSup.value = next;
  if (persist) {
    state.settings.export_naming_style = next;
    if (state.settingsLoaded) callQuiet("update_user_settings", { export_naming_style: next });
  }
}

function fallbackPreview(activeLang, resolution) {
  const rawSub = (state.subtitleFileName || "").replace(/\.(?:ebsub\.json|srt|ass|ssa|vtt|txt|json|sup)$/i, "");
  const cleanSub = rawSub.replace(/(?:[._\s]+)(?:中[英日韩法德西俄葡意泰越阿印土外]双语|双语字幕|双语|中文字幕|繁体中字|外语字幕|chs&eng|cht&eng|zh-cn|zh-tw|zh|chs|cht|eng|en|jpn|ja|kor|ko|forced|sdh|cc|ebsub)$/i, "").trim();
  const tmdb = currentTmdbMetadata();
  const tmdbStem = tmdb?.title
    ? Number.isInteger(tmdb.season) && Number.isInteger(tmdb.episode)
      ? `${tmdb.title}.S${String(tmdb.season).padStart(2, "0")}E${String(tmdb.episode).padStart(2, "0")}`
      : tmdb.year ? `${tmdb.title}.${tmdb.year}` : tmdb.title
    : "";
  const now = new Date();
  const stamp = `${now.getFullYear()}${String(now.getMonth() + 1).padStart(2, "0")}${String(now.getDate()).padStart(2, "0")}`;
  const autoStem = state.videoStem || cleanSub || tmdbStem || `字幕_${stamp}`;
  const autoSource = state.videoStem ? "video" : cleanSub ? "subtitle" : tmdbStem ? "tmdb" : "fallback";
  const stem = customStem.trim() || autoStem;
  const source = customStem.trim() ? "custom" : autoSource;
  const styleSuffixes = {
    cn_label: activeLang === "zh_only" ? "中文字幕" : activeLang === "en_only" ? "英文字幕" : "中英双语",
    chs_eng: activeLang === "zh_only" ? "chs" : activeLang === "en_only" ? "eng" : "chs&eng",
    media_iso: activeLang === "en_only" ? "en" : "zh-CN",
    none: "",
  };
  const suffix = styleSuffixes[namingStyle] || "";
  const withSuf = (ext) => (suffix ? `${stem}.${suffix}.${ext}` : `${stem}.${ext}`);
  const supFile = namingStyle === "none"
    ? `${stem}.sup`
    : namingStyle === "media_iso"
      ? `${stem}.${suffix}.sup`
      : namingStyle === "chs_eng"
        ? `${stem}.${resolution}.${suffix}.sup`
        : `${stem}.${suffix}.${resolution}.sup`;
  return {
    auto_stem: autoStem,
    auto_source: autoSource,
    stem,
    source,
    naming_style: namingStyle,
    suffix,
    style_suffixes: styleSuffixes,
    files: {
      ass: withSuf("ass"),
      srt: withSuf("srt"),
      sup: supFile,
      project: `${stem}.ebsub.json`,
    },
  };
}

function paintStyleOptions(selectEl, suffixes) {
  if (!selectEl || !suffixes) return;
  const labels = {
    cn_label: suffixes.cn_label ? `中文标签（.${suffixes.cn_label}）` : "中文标签",
    chs_eng: suffixes.chs_eng ? `字幕组缩写（.${suffixes.chs_eng}）` : "字幕组缩写",
    media_iso: suffixes.media_iso ? `媒体库规范（.${suffixes.media_iso}）` : "媒体库规范",
    none: "与片名同名（无后缀）",
  };
  for (const opt of selectEl.options) {
    if (labels[opt.value]) opt.textContent = labels[opt.value];
  }
}

function setFilePreview(id, name) {
  const el = byId(id);
  if (!el) return;
  el.textContent = name || "";
  el.title = name || "";
}

function applyPreview(data, mode) {
  lastAutoStem = data.auto_stem || "";
  const displayStem = customStem || lastAutoStem;
  const isCustom = Boolean(customStem);
  const srcText = SOURCE_LABEL[data.source] || "";

  const syncField = (inputId, resetId, srcId) => {
    const input = byId(inputId);
    if (input && document.activeElement !== input && input.value !== displayStem) {
      input.value = displayStem;
    }
    const reset = byId(resetId);
    if (reset) reset.hidden = !isCustom;
    const src = byId(srcId);
    if (src) src.textContent = srcText;
  };

  syncField("exportStem", "btnExportStemReset", "exportStemSource");
  syncField("supStem", "btnSupStemReset", "supStemSource");

  if (mode === "export") {
    paintStyleOptions(byId("exportNamingStyle"), data.style_suffixes);
    setFilePreview("expAssName", data.files?.ass);
    setFilePreview("expSupName", data.files?.sup);
    setFilePreview("expSrtName", data.files?.srt);
    setFilePreview("expProjectName", data.files?.project);
  } else {
    paintStyleOptions(byId("supNamingStyle"), data.style_suffixes);
    setFilePreview("supFilePreview", data.files?.sup);
  }
}

async function refreshPreview(mode = "export") {
  const seq = ++previewSeq;
  const activeLang = mode === "sup" ? byId("supLang").value : lang;
  const resVal = byId("supRes")?.value || "1080p";
  const hasBridge = Boolean(window.pywebview?.api?.preview_export_names);
  if (!hasBridge) {
    applyPreview(fallbackPreview(activeLang, resVal), mode);
    return;
  }
  try {
    const res = await callQuiet(
      "preview_export_names",
      activeLang,
      state.subtitles,
      customStem,
      namingStyle,
      resVal,
      state.subtitleFileName,
      state.subtitlePath,
      currentTmdbMetadata(),
      state.videoStem,
    );
    if (seq !== previewSeq) return;
    if (res?.ok) applyPreview(res, mode);
    else applyPreview(fallbackPreview(activeLang, resVal), mode);
  } catch {
    if (seq === previewSeq) applyPreview(fallbackPreview(activeLang, resVal), mode);
  }
}

function paintExport() {
  const rows = state.subtitles.length;
  byId("exportCount").textContent = rows
    ? state.isDemo
      ? `当前是 ${rows} 句演示字幕`
      : `当前共 ${rows} 句`
    : "当前没有字幕";
  for (const id of ["expAss", "expSrt"]) $(".exp-lang", byId(id)).textContent = LANG_LABEL[lang];
  refreshPreview("export");
}

export function openExport() {
  lang = state.langMode;
  langSeg.set(lang, { animate: false });
  setNamingStyle(readSavedNamingStyle());
  paintExport();
  openModal("modalExport");
}

let cheerTimer = 0;
function celebrate() {
  const btn = byId("btnOpenExport");
  btn.classList.add("done");
  clearTimeout(cheerTimer);
  cheerTimer = setTimeout(() => btn.classList.remove("done"), 2200);
}

/**
 * The preview measures each line's ink padding for the fonts it actually draws with;
 * hand the exporter the same numbers so `中英间距` stays the visible pixel gap it shows.
 */
function collectInk() {
  return state.subtitles.map((cue) => {
    if (cue.pos === "top" || cue.pos === "top_right" || Array.isArray(cue.motion)) return null;
    return gapHint(resolveCueStyle(state.style, cue), cue.zh, cue.en);
  });
}

async function doExport(fmt, btn) {
  return withBusy(btn, async () => {
    if (!state.subtitles.length) return toast("还没有字幕可以导出");
    const ink = fmt === "ass" ? collectInk() : null;
    const original = fmt === "project" ? state.assOriginalStyle : null;
    const res = await call(
      "export_subtitle_dialog",
      fmt,
      fmt === "project" ? "bilingual" : lang,
      state.subtitles,
      state.style,
      state.videoStem,
      ink,
      original,
      namingStyle,
      customStem,
      state.subtitleFileName,
      state.subtitlePath,
      currentTmdbMetadata(),
    );
    if (res.ok) {
      closeModal("modalExport");
      celebrate();
      toast(`已保存到 ${res.saved_path}`, { type: "success", ms: 6000 });
    } else if (res.error) toast(res.error, { type: "error" });
  });
}

/* ---------- SUP ---------- */
function paintSupRenderer() {
  byId("supVsFilterOptions").hidden = byId("supRenderer").value !== "vsfiltermod";
  byId("supPluginPath").textContent = state.settings.sup_vsfiltermod_dll || "尚未选择插件";
}

export function openSup(initialLang = null) {
  byId("supLang").value = initialLang || state.langMode;
  byId("supCurrentCount").textContent = state.subtitles.length ? `${state.subtitles.length} 句` : "没有字幕";
  if (!taskRunning()) byId("supProgress").hidden = true;
  setNamingStyle(readSavedNamingStyle());
  paintSupRenderer();
  refreshPreview("sup");
  openModal("modalSup");
}

async function runSup(btn, start) {
  if (taskRunning()) return toast("已有任务在运行，请等它完成");
  const renderer = byId("supRenderer").value;
  if (renderer === "vsfiltermod" && !state.settings.sup_vsfiltermod_dll) {
    return toast("请先选择 VSFilterMod.dll", { type: "error" });
  }
  return withBusy(btn, async () => {
    const res = await start(byId("supRes").value, byId("supFps").value, renderer);
    if (res.cancelled) return;
    if (!res.ok || !res.started) return res.error && toast(res.error, { type: "error" });
    followTask({
      label: "SUP",
      modal: "modalSup",
      box: byId("supProgress"),
      onStart: () => setSupRunning(true),
      onEnd: () => setSupRunning(false),
      onDone: (st) => {
        celebrate();
        toast(st.message || "SUP 已生成", { type: "success", ms: 6500 });
      },
    });
  });
}

function setSupRunning(on_) {
  byId("supForm").inert = on_;
  byId("modalSup").classList.toggle("running", on_);
}

function bindStemField(inputId, resetId, mode) {
  const input = byId(inputId);
  const reset = byId(resetId);
  input.addEventListener("input", () => {
    const val = input.value.trim();
    customStem = !val || val === lastAutoStem ? "" : val;
    refreshPreview(mode);
  });
  input.addEventListener("blur", () => {
    if (!input.value.trim() && lastAutoStem) input.value = lastAutoStem;
  });
  reset.addEventListener("click", () => {
    customStem = "";
    input.value = lastAutoStem;
    refreshPreview(mode);
    input.focus();
  });
}

export function initExporter() {
  langSeg = bindSeg(byId("exportLang"), (v) => {
    lang = v;
    paintExport();
  });

  bindStemField("exportStem", "btnExportStemReset", "export");
  bindStemField("supStem", "btnSupStemReset", "sup");

  byId("exportNamingStyle").addEventListener("change", (e) => {
    setNamingStyle(e.currentTarget.value, { persist: true });
    refreshPreview("export");
  });
  byId("supNamingStyle").addEventListener("change", (e) => {
    setNamingStyle(e.currentTarget.value, { persist: true });
    refreshPreview("sup");
  });

  for (const ev of ["media-changed", "subtitle-source", "tmdb-changed"]) {
    on(ev, () => {
      customStem = "";
    });
  }

  byId("btnOpenExport").addEventListener("click", openExport);
  byId("expAss").addEventListener("click", (e) => doExport("ass", e.currentTarget));
  byId("expSrt").addEventListener("click", (e) => doExport("srt", e.currentTarget));
  byId("expProject").addEventListener("click", (e) => doExport("project", e.currentTarget));
  byId("expSup").addEventListener("click", () => {
    closeModal("modalExport");
    openSup(lang);
  });

  byId("btnOpenSup").addEventListener("click", () => openSup());
  byId("supRenderer").addEventListener("change", paintSupRenderer);
  byId("supRes").addEventListener("change", () => refreshPreview("sup"));
  byId("supLang").addEventListener("change", () => refreshPreview("sup"));
  byId("btnSupPlugin").addEventListener("click", (e) => withBusy(e.currentTarget, async () => {
    const res = await call("pick_vsfiltermod_dll");
    if (res.ok) {
      state.settings.sup_vsfiltermod_dll = res.path;
      paintSupRenderer();
    } else if (res.error) toast(res.error, { type: "error" });
  }));
  byId("btnSupFiles").addEventListener("click", (e) =>
    runSup(e.currentTarget, (res, fps, renderer) => call("pick_and_convert_ass_to_sup", res, fps, renderer)),
  );
  byId("btnSupCurrent").addEventListener("click", (e) => {
    if (!state.subtitles.length) return toast("还没有字幕可以压制");
    return runSup(e.currentTarget, (res, fps, renderer) =>
      call(
        "export_current_to_sup_dialog",
        byId("supLang").value,
        state.subtitles,
        state.style,
        res,
        fps,
        state.videoStem,
        collectInk(),
        renderer,
        namingStyle,
        customStem,
        state.subtitleFileName,
        state.subtitlePath,
        currentTmdbMetadata(),
      ),
    );
  });
}
