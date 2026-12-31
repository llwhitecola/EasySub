/* Opening video / audio, drag & drop, the media chip in the header. */

import { byId, fmtTime } from "./util.js";
import { isCurrent, jobMark, clearDemo, dominantMonoLang, emit, invalidate, normalizeCues, on, ownCues, replaceCues, state, syncDuration } from "./store.js";
import { toast, withBusy } from "./feedback.js";
import { call, callQuiet } from "./bridge.js";
import { attachMedia, isPlaying, seekTo } from "./player.js";
import { setWaveform } from "./timeline.js";
import { stageBusy, syncBackdrop } from "./stage.js";
import { applyStyle } from "./styles.js";
import { acceptReply, undoAction } from "./cues.js";

const SUB_EXT = /\.(srt|ass|ssa|vtt|webvtt|txt|json)$/i;
let loadToken = 0;
let lastAccepted = 0;
let inflight = 0;
let unplayable = false;

/* ---------- header chip ---------- */
function paintChip() {
  const chip = byId("mediaChip");
  chip.classList.toggle("loaded", state.mediaLoaded);
  byId("mediaName").textContent = state.mediaLoaded ? state.videoName : "未载入影片";
  const meta = [];
  if (state.mediaLoaded) {
    const v = byId("video");
    if (unplayable) meta.push("时间轴模式");
    else if (v.videoWidth) meta.push(`${v.videoWidth}×${v.videoHeight}`);
    else if (document.documentElement.classList.contains("audio-only")) meta.push("音频");
    if (state.mediaDurationMs) meta.push(fmtTime(state.mediaDurationMs).split(".")[0]);
  } else meta.push("演示画面");
  byId("mediaMeta").textContent = meta.join(" · ");
}

/* ---------- open ---------- */
export async function openVideoDialog(btn) {
  return withBusy(btn, async () => {
    const picked = await call("choose_video_file");
    if (picked.ok && picked.path) await loadVideo(picked.path);
    else if (picked.error) toast(picked.error, { type: "error" });
  });
}

/** keepCues: restoring a draft must never be overwritten by a same-name subtitle file. */
export async function loadVideo(path, { keepCues = false } = {}) {
  const request = ++loadToken;
  const beforeLoad = jobMark();
  inflight++;
  stageBusy("正在准备预览…");
  const res = await call("load_video_by_path", path);
  if (!--inflight) stageBusy("");
  // The backend decides which of several overlapping requests wins; follow it.
  if (res.superseded || request < lastAccepted) return false;
  if (!res.ok) {
    if (res.error) toast(res.error, { type: "error" });
    return false; // whatever was open before stays open, waveform included
  }
  lastAccepted = request;

  // Remuxing or transcoding can take minutes. Check before changing the media ID.
  const unchanged = isCurrent(beforeLoad);
  const media = ++state.mediaId;
  unplayable = false;
  state.mediaLoaded = true;
  state.videoName = res.video_name;
  state.videoStem = res.video_stem || "";
  state.mediaDurationMs = Math.max(0, res.duration_ms || 0);
  attachMedia(res.media_url);
  if (!keepCues) clearDemo();
  syncDuration();
  setWaveform({ peaks: [], peaks_per_sec: 25, duration_ms: 0 });
  state.waveformLoading = true;
  state.embeddedTracks = [];
  state.embeddedTracksLoading = true;
  syncBackdrop();
  emit("media-changed");
  emit("tracks-changed");
  emit("time", { seek: true });
  paintChip();
  loadWaveform(media); // in the background: nothing else waits for it
  const afterLoad = jobMark();
  loadEmbeddedSubtitles(media, {
    keepCues,
    hasExternalSub: Boolean(res.matching_subtitle_path),
    unchanged,
    afterLoad,
  });

  if (!keepCues) {
    if (res.matching_subtitle_path && !unchanged) {
      toast("影片准备期间字幕有变动，已保留当前编辑，未自动载入同名字幕");
      return true;
    }
    if (res.matching_subtitle_path) {
      const mark = jobMark();
      const sub = await call("load_subtitle_by_path", res.matching_subtitle_path, "replace", "auto", "time", []);
      if (media !== state.mediaId || !acceptReply(mark)) return false;
      if (!sub.ok && sub.error) toast(sub.error, { type: "error" });
      if (sub.ok && sub.subtitles?.length) {
        replaceImportedCues(sub, "载入同名字幕");
        toast(`已载入影片和同名字幕 ${sub.file_name}（${sub.count} 句）`, { type: "success", action: undoAction() });
        return true;
      }
    }
    toast(`已载入 ${res.video_name}`, { type: "success" });
  }
  return true;
}

async function loadEmbeddedSubtitles(media, { keepCues, hasExternalSub, unchanged, afterLoad }) {
  const res = await callQuiet("get_embedded_subtitles");
  if (media !== state.mediaId) return;
  state.embeddedTracksLoading = false;
  if (!res.ok || !Array.isArray(res.tracks)) {
    state.embeddedTracks = [];
    emit("tracks-changed");
    return;
  }
  state.embeddedTracks = res.tracks;
  emit("tracks-changed");

  const extracted = res.tracks.filter((t) => t.extracted);
  if (!extracted.length) {
    if (res.tracks.length && !keepCues && !hasExternalSub) {
      toast(`检测到 ${res.tracks.length} 条图形内嵌字幕，暂不支持直接文本提取`);
    }
    return;
  }

  const canAutoLoad = !keepCues && !hasExternalSub && unchanged && isCurrent(afterLoad) && ownCues().length === 0;
  if (canAutoLoad && res.default_sub_index != null) {
    const sub = await callQuiet("load_embedded_subtitle", res.default_sub_index, "replace", "time", []);
    if (media !== state.mediaId || !acceptReply(afterLoad)) return;
    if (sub.ok && sub.subtitles?.length) {
      replaceImportedCues(sub, "载入内嵌字幕");
      if (extracted.length === 1) {
        toast(`已自动提取并载入内嵌字幕：${sub.track_label}（${sub.count} 句）`, { type: "success", action: undoAction() });
      } else {
        toast(`已提取全部 ${extracted.length} 条内嵌字幕，已载入 ${sub.track_label}（${sub.count} 句）`, {
          type: "success",
          action: { label: "切换 / 合并轨道", run: () => emit("open-import", "tracks") },
          ms: 7000,
        });
      }
      return;
    }
  }

  toast(`已自动提取视频内嵌的 ${extracted.length} 条字幕轨道`, {
    action: { label: "查看轨道", run: () => emit("open-import", "tracks") },
    ms: 6000,
  });
}

async function loadWaveform(media) {
  const wf = await call("get_video_waveform");
  if (media !== state.mediaId) return;
  state.waveformLoading = false;
  if (wf.ok && wf.peaks?.length) {
    setWaveform(wf);
    if (wf.duration_ms > state.mediaDurationMs) {
      state.mediaDurationMs = wf.duration_ms;
      syncDuration();
      emit("media-ready");
    }
  } else {
    invalidate("strip");
    toast("没有提取到声轨波形（可能没有音频，或未安装 FFmpeg），仍可照常打轴");
  }
}

export function mergeDetails(res) {
  if (res.matched_count === undefined) return "";
  const notes = [`配对 ${res.matched_count} 组`, `单独保留 ${res.unmatched_secondary || 0} 句`];
  const seconds = (ms) => (ms / 1000).toFixed(2) + " 秒";
  if (res.detected_warp_mode === "piecewise") {
    const drift = res.detected_fps_ratio && res.detected_fps_ratio !== 1 ? "并修正时间漂移" : "";
    notes.push(`已分段校准${drift}（各段偏移量最大相差 ${seconds(res.detected_drift_ms)}）`);
  } else if (res.detected_warp_mode === "linear") {
    notes.push(`已校准时间漂移（累计 ${seconds(res.detected_drift_ms)}）`);
  } else if (res.detected_offset_ms) {
    const direction = res.detected_offset_ms > 0 ? "早" : "晚";
    notes.push(`已校准时差（原中文轨比外语轨${direction} ${seconds(Math.abs(res.detected_offset_ms))}）`);
  }
  if (res.repaired_mismatch_count) notes.push(`自动纠偏 ${res.repaired_mismatch_count} 处错位`);
  if (res.suspect_mismatch_count) notes.push(`另有 ${res.suspect_mismatch_count} 句疑似错位，可在智能精修中核对`);
  return "，" + notes.join("，");
}

/** Open or auto-merge a dropped subtitle / project file. */
export async function loadSubtitleFile(path) {
  const mark = jobMark();
  const existing = ownCues();
  const tryAutoMerge = existing.length > 0 && !/\.json$/i.test(path) && Boolean(dominantMonoLang(existing));
  const res = tryAutoMerge
    ? await call(
        "load_subtitle_by_path",
        path,
        "auto_merge",
        "auto",
        byId("selMergeAlign")?.value || "time",
        existing,
        byId("selMergeBase")?.value || "union",
        Math.max(0, Number(byId("numMergeTol")?.value) || 800),
      )
    : await call("load_subtitle_by_path", path, "replace", "auto", "time", []);
  if (!acceptReply(mark)) return false;
  if (res.ok && res.merged) {
    if (res.warning) toast(res.warning, { type: "error", ms: 10000 });
    replaceCues(res.subtitles, "合并双语", state.subtitleFileName ? {} : {
      sourceName: res.file_name || "",
      sourcePath: res.file_path || "",
    });
    toast(`已自动合入第二份字幕，共 ${res.count} 句${mergeDetails(res)}`, { type: "success", action: undoAction() });
    return true;
  }
  return applyLoadedSubtitles(res);
}

function replaceImportedCues(res, label) {
  if (res.warning) toast(res.warning, { type: "error", ms: 10000 });
  replaceCues(res.subtitles, label, {
    sourceName: res.file_name || "",
    sourcePath: res.file_path || "",
    includeStyle: Boolean(res.style),
    assOriginalStyle: res.ass_original_style ?? null,
  });
  if (res.style) applyStyle(res.style);
}

export function applyLoadedSubtitles(res) {
  if (!res.ok) {
    if (res.error) toast(res.error, { type: "error" });
    return false;
  }
  if (!normalizeCues(res.subtitles).length) {
    toast(`${res.file_name || "这个文件"} 里没有识别到字幕`, { type: "error" });
    return false;
  }
  replaceImportedCues(res, "导入字幕");
  if (!isPlaying()) seekTo(state.subtitles[0].start_ms + 20);
  toast(`已导入 ${res.track_label || res.file_name}（${res.count} 句）${res.style ? "，并恢复了工程样式" : ""}`, { type: "success", action: undoAction() });
  return true;
}

/* ---------- drag & drop ----------
   The browser side only draws the curtain; real paths arrive from Python. */
let dropQueue = Promise.resolve();
window.onNativeFileDropped = (kind, fullPath) => {
  hideCurtain();
  dropQueue = dropQueue
    .then(() => (kind === "subtitle" || SUB_EXT.test(fullPath) ? loadSubtitleFile(fullPath) : loadVideo(fullPath)))
    .catch((err) => console.error("[drop]", err));
  return true;
};

let depth = 0;
function hideCurtain() {
  depth = 0;
  byId("dropCurtain").classList.remove("on");
}
function bindDrop() {
  const curtain = byId("dropCurtain");
  const hasFiles = (e) => Array.from(e.dataTransfer?.types || []).includes("Files");
  window.addEventListener("dragenter", (e) => {
    if (!hasFiles(e)) return;
    depth++;
    const item = Array.from(e.dataTransfer.items || []).find((it) => it.kind === "file");
    const type = item?.type || "";
    const mono = dominantMonoLang(ownCues());
    const [title, note] = /^video\//.test(type)
      ? ["松手，打开这部影片", "会自动提取声波与内嵌字幕，同名字幕也会一起载入"]
      : /^audio\//.test(type)
        ? ["松手，打开这段声音", "会自动提取声波，方便对照声音打轴"]
        : /text|json|subrip/.test(type)
          ? mono
            ? ["松手，合入或导入这份字幕", "若为另一语种将自动合轴为双语；同语种或工程文件则替换当前列表（均可撤销）"]
            : ["松手，导入这份字幕", "会替换当前列表，可以撤销"]
          : mono
            ? ["松手载入", "另一语种字幕将自动合轴成双语；影片或同语种字幕将直接打开"]
            : ["松手载入", "视频、音频或字幕文件"];
    byId("dropTitle").textContent = title;
    byId("dropNote").textContent = note;
    curtain.classList.add("on");
  }, true);
  window.addEventListener("dragleave", (e) => {
    if (!hasFiles(e)) return;
    depth = Math.max(0, depth - 1);
    if (!depth) hideCurtain();
  }, true);
  window.addEventListener("dragover", (e) => {
    if (!hasFiles(e)) return;
    e.preventDefault();
    e.dataTransfer.dropEffect = "copy";
  }, true);
  window.addEventListener("drop", (e) => {
    if (!hasFiles(e)) return;
    e.preventDefault();
    hideCurtain();
  }, true);
}

export function initMedia() {
  byId("btnOpenVideo").addEventListener("click", (e) => openVideoDialog(e.currentTarget));
  byId("mediaChip").addEventListener("click", () => openVideoDialog(byId("btnOpenVideo")));
  byId("stageHero").addEventListener("click", () => openVideoDialog(byId("btnOpenVideo")));
  bindDrop();
  on("media-ready", paintChip);
  on("media-unplayable", () => {
    unplayable = true;
    paintChip();
  });
  paintChip();
}

