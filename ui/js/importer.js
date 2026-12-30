/* Import dialog: open a file, merge a second file, pair rows in the table, paste text. */

import { $$, byId, h } from "./util.js";
import { jobMark, on, ownCues, replaceCues, state } from "./store.js";
import { closeModal, openModal, toast, withBusy } from "./feedback.js";
import { bindSeg } from "./controls.js";
import { call } from "./bridge.js";
import { applyLoadedSubtitles } from "./media.js";
import { acceptReply, undoAction } from "./cues.js";

let tabs = null;

export function openImport(pane = "open") {
  showPane(pane);
  tabs.set(pane, { animate: false });
  openModal("modalImport");
}

function showPane(name) {
  for (const p of $$("#modalImport [data-pane]")) p.hidden = p.dataset.pane !== name;
  if (name === "pair") byId("pairReport").hidden = true;
  if (name === "tracks") renderTracks();
  if (name === "paste") setTimeout(() => byId("txtPaste").focus(), 60);
  const n = ownCues().length;
  byId("mergeState").textContent = n ? `当前列表有 ${n} 句，会作为第一份字幕。` : "当前列表还没有你的字幕，请先打开第一份。";
}

async function pickReplace(btn) {
  return withBusy(btn, async () => {
    const mark = jobMark();
    const res = await call("pick_subtitle_file", "replace", "auto", "time", []);
    if (res.cancelled || !acceptReply(mark)) return;
    if (applyLoadedSubtitles(res)) closeModal("modalImport");
  });
}

async function pickMerge(btn) {
  return withBusy(btn, async () => {
    if (!ownCues().length) return toast("请先打开第一份字幕，再合并第二份");
    const mark = jobMark();
    const res = await call(
      "pick_subtitle_file",
      "merge",
      "auto",
      byId("selMergeAlign").value,
      ownCues(),
      byId("selMergeBase").value,
      Math.max(0, Number(byId("numMergeTol").value) || 0),
    );
    if (res.cancelled || !acceptReply(mark)) return;
    if (!res.ok) return res.error && toast(res.error, { type: "error" });
    if (res.warning) toast(res.warning, { type: "error", ms: 10000 });
    replaceCues(res.subtitles, "合并双语", state.subtitleFileName ? {} : {
      sourceName: res.file_name || "",
      sourcePath: res.file_path || "",
    });
    closeModal("modalImport");
    const extra = [];
    if (res.detected_offset_ms) extra.push(`已自动补偿时间偏移 ${(res.detected_offset_ms / 1000).toFixed(2)}s`);
    if (res.repaired_mismatch_count) extra.push(`自动纠偏 ${res.repaired_mismatch_count} 处错位`);
    if (res.suspect_mismatch_count) extra.push(`另有 ${res.suspect_mismatch_count} 句疑似错位，可在智能精修中核对`);
    const extraNote = extra.length ? `，${extra.join("，")}` : "";
    const detail = res.matched_count !== undefined ? `：配对 ${res.matched_count} 组，单独保留 ${res.unmatched_secondary || 0} 句${extraNote}` : "";
    toast(`合并完成，共 ${res.count} 句${detail}`, { type: "success", action: undoAction() });
  });
}

async function pairRows(previewOnly, btn) {
  return withBusy(btn, async () => {
    if (!ownCues().length) return toast("还没有字幕");
    const mark = jobMark();
    const res = await call(
      "merge_table_bilingual_rows",
      ownCues(),
      Math.max(0, Number(byId("numPairTol").value) || 0),
      byId("selPairBase").value,
      byId("selPairMode").value,
      previewOnly,
    );
    if (!acceptReply(mark)) return;
    if (!res.ok) return res.error && toast(res.error, { type: "error" });
    const report = byId("pairReport");
    report.textContent = res.report || "";
    report.hidden = false;
    report.scrollTop = 0;
    if (previewOnly) return;
    if (!res.matched_count) {
      toast("没有找到能配对的中外双语行，可以调大允许误差，或改用重叠匹配");
      return;
    }
    replaceCues(res.subtitles, "合并双语行");
    toast(`已合并 ${res.matched_count} 组双语字幕`, { type: "success", action: undoAction() });
  });
}

async function importPaste(btn) {
  return withBusy(btn, async () => {
    const text = byId("txtPaste").value.trim();
    if (!text) {
      toast("先把台词粘贴进来");
      byId("txtPaste").focus();
      return;
    }
    const merge = byId("chkPasteMerge").checked;
    const mark = jobMark();
    const res = await call("import_pasted_script", text, byId("selPasteMode").value, merge, ownCues());
    if (!acceptReply(mark)) return;
    if (!res.ok) return res.error && toast(res.error, { type: "error" });
    if (!res.subtitles?.length) return toast("没有识别到台词");
    replaceCues(res.subtitles, "粘贴台词", {
      sourceName: merge ? undefined : "",
      sourcePath: merge ? undefined : "",
      assOriginalStyle: merge ? undefined : null,
    });
    byId("txtPaste").value = "";
    closeModal("modalImport");
    toast(`已生成 ${res.count} 句，播放时按 F3 / F4 打轴`, { type: "success", action: undoAction() });
  });
}

async function loadTrack(subIndex, action, btn) {
  return withBusy(btn, async () => {
    const merge = action === "merge";
    if (merge && !ownCues().length) return toast("当前列表还没有字幕，请先载入第一条轨道");
    const mark = jobMark();
    const res = await call(
      "load_embedded_subtitle",
      subIndex,
      action,
      byId("selMergeAlign").value,
      merge ? ownCues() : [],
      byId("selMergeBase").value,
      Math.max(0, Number(byId("numMergeTol").value) || 0),
    );
    if (!acceptReply(mark)) return;
    if (!res.ok) return res.error && toast(res.error, { type: "error" });
    if (merge) {
      if (res.warning) toast(res.warning, { type: "error", ms: 10000 });
      replaceCues(res.subtitles, "合并内嵌双语", state.subtitleFileName ? {} : {
        sourceName: res.file_name || "",
        sourcePath: res.file_path || "",
      });
      closeModal("modalImport");
      const extra = [];
      if (res.detected_offset_ms) extra.push(`已自动补偿时间偏移 ${(res.detected_offset_ms / 1000).toFixed(2)}s`);
      if (res.repaired_mismatch_count) extra.push(`自动纠偏 ${res.repaired_mismatch_count} 处错位`);
      if (res.suspect_mismatch_count) extra.push(`另有 ${res.suspect_mismatch_count} 句疑似错位，可在智能精修中核对`);
      const extraNote = extra.length ? `，${extra.join("，")}` : "";
      const detail = res.matched_count !== undefined ? `：配对 ${res.matched_count} 组，单独保留 ${res.unmatched_secondary || 0} 句${extraNote}` : "";
      toast(`已合入 ${res.track_label || "内嵌轨道"}，共 ${res.count} 句${detail}`, { type: "success", action: undoAction() });
      return;
    }
    if (applyLoadedSubtitles(res)) closeModal("modalImport");
  });
}

function renderTracks() {
  const badge = byId("tracksTabCount");
  const list = byId("tracksList");
  const lead = byId("tracksLead");
  if (!list) return;
  const tracks = state.embeddedTracks || [];
  const extractedCount = tracks.filter((t) => t.extracted).length;
  badge.hidden = !tracks.length;
  badge.textContent = String(tracks.length);

  list.textContent = "";
  if (state.embeddedTracksLoading) {
    lead.textContent = "正在自动提取当前视频的全部内嵌字幕轨道…";
    list.append(h("div", { class: "track-empty" }, "正在分析并提取轨道，请稍候…"));
    return;
  }
  if (!state.mediaLoaded) {
    lead.textContent = "打开视频后会自动提取全部文本字幕轨道，无需外部拆轨即可直接载入或合入双语。";
    list.append(h("div", { class: "track-empty" }, "尚未打开视频文件。"));
    return;
  }
  if (!tracks.length) {
    lead.textContent = `当前影片「${state.videoName}」未检测到内嵌字幕轨道。`;
    list.append(h("div", { class: "track-empty" }, "这个视频文件里没有内嵌字幕轨道，你可以从左侧打开外部字幕文件。"));
    return;
  }

  const allNonExtractable = tracks.every((t) => !t.extractable);
  lead.textContent = extractedCount
    ? `已从「${state.videoName}」自动提取 ${extractedCount} / ${tracks.length} 条内嵌字幕轨道，点击即可载入或合入双语。`
    : allNonExtractable
      ? `「${state.videoName}」包含 ${tracks.length} 条内嵌字幕轨道，但均为图形或暂不支持的格式。`
      : `「${state.videoName}」检测到 ${tracks.length} 条内嵌字幕轨道，但未能成功提取，详情见下方轨道状态。`;

  const hasCues = ownCues().length > 0;
  for (const t of tracks) {
    const tags = [];
    if (t.lang_name) tags.push(h("span", { class: "track-tag" }, t.lang_name));
    if (t.default) tags.push(h("span", { class: "track-tag" }, "默认"));
    if (t.forced) tags.push(h("span", { class: "track-tag" }, "强制"));
    if (!t.extracted && t.reason) tags.push(h("span", {}, t.reason));

    const acts = h("div", { class: "track-acts" });
    if (t.extracted) {
      const btnLoad = h("button", { class: "btn btn-primary btn-sm", type: "button" }, "载入");
      btnLoad.addEventListener("click", () => loadTrack(t.sub_index, "replace", btnLoad));
      const btnMerge = h("button", { class: "btn btn-sm", type: "button", disabled: !hasCues, "data-tip": hasCues ? "按时间合并到当前字幕列表，组成双语" : "请先载入一条字幕后再合并" }, "合入双语");
      btnMerge.addEventListener("click", () => loadTrack(t.sub_index, "merge", btnMerge));
      acts.append(btnLoad, btnMerge);
    }

    list.append(
      h("div", { class: `track-row${t.extracted ? "" : " disabled"}`, role: "listitem" },
        h("span", { class: "track-fmt" }, t.format || "SUB"),
        h("div", { class: "track-info" },
          h("div", { class: "track-title" }, t.label),
          tags.length ? h("div", { class: "track-meta" }, ...tags) : null,
        ),
        acts,
      ),
    );
  }
}

export function initImporter() {
  tabs = bindSeg(byId("importTabs"), showPane, "aria-selected");
  on("tracks-changed", renderTracks);
  on("cues", () => { if (!byId("modalImport").hidden) renderTracks(); });
  on("open-import", (pane) => openImport(pane || "open"));
  byId("btnOpenImport").addEventListener("click", () => openImport("open"));
  byId("btnPickReplace").addEventListener("click", (e) => pickReplace(e.currentTarget));
  byId("btnPickMerge").addEventListener("click", (e) => pickMerge(e.currentTarget));
  byId("btnPairPreview").addEventListener("click", (e) => pairRows(true, e.currentTarget));
  byId("btnPairRun").addEventListener("click", (e) => pairRows(false, e.currentTarget));
  byId("btnPasteGo").addEventListener("click", (e) => importPaste(e.currentTarget));
  byId("txtPaste").addEventListener("keydown", (e) => {
    if (e.key === "Enter" && (e.ctrlKey || e.metaKey)) byId("btnPasteGo").click();
  });
}

