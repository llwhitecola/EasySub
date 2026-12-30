/* Smart fix: scan the list, show what is wrong, repair it in one undoable step. */

import { $, byId, prefersReducedMotion } from "./util.js";
import { isCurrent, state } from "./store.js";
import { closeModal, openModal, toast, withBusy } from "./feedback.js";
import { bindSeg } from "./controls.js";
import { call } from "./bridge.js";
import { applyTaskResult, followTask, jobMark, taskRunning } from "./tasks.js";
import { filmMetadataForTranslation } from "./tmdb.js";
import { activeMemoryOverride } from "./memory.js";

let orphanMode = "merge";
let orphanSeg;
let scanToken = 0;

const ORPHAN_NOTE = {
  merge: "把被拆开的上下两行合成完整一句，立即完成。",
  ai_split: "保留两段时间轴，用 AI 按语义把长句切开填回空行。",
  none: "断句孤行保持原样。",
};

/* ---------- diagnosis tiles ---------- */
const countAnimations = new WeakMap();

function cancelCountUp(node) {
  const prev = countAnimations.get(node);
  if (!prev) return;
  if (prev.raf) cancelAnimationFrame(prev.raf);
  if (prev.timer) clearTimeout(prev.timer);
  countAnimations.delete(node);
}

function countUp(node, to) {
  cancelCountUp(node);
  if (prefersReducedMotion() || to <= 0) {
    node.textContent = String(to);
    return;
  }
  const t0 = performance.now();
  const entry = { raf: 0, timer: 0 };
  countAnimations.set(node, entry);
  const run = (now) => {
    if (countAnimations.get(node) !== entry) return;
    const p = Math.min(1, (now - t0) / 620);
    node.textContent = String(Math.round(to * (1 - (1 - p) ** 3)));
    if (p < 1) {
      entry.raf = requestAnimationFrame(run);
    } else {
      entry.raf = 0;
    }
  };
  entry.raf = requestAnimationFrame(run);
  // rAF is paused in background windows
  entry.timer = setTimeout(() => {
    if (countAnimations.get(node) !== entry) return;
    if (entry.raf) cancelAnimationFrame(entry.raf);
    countAnimations.delete(node);
    node.textContent = String(to);
  }, 760);
}

function setTile(id, n, note = "") {
  const tile = byId(id);
  tile.classList.toggle("clean", n === 0);
  tile.classList.remove("wait");
  countUp($("b", tile), n);
  $("small", tile).textContent = n === 0 ? "没有问题" : note;
}

async function scan() {
  const token = ++scanToken;
  for (const id of ["diagOrphan", "diagSdh", "diagOverlap", "diagMissing"]) {
    byId(id).classList.add("wait");
    const num = $("b", byId(id));
    cancelCountUp(num);
    num.textContent = "–";
    $("small", byId(id)).textContent = "正在检查";
  }
  const d = await call("diagnose_subtitle_issues", state.subtitles);
  if (token !== scanToken) return;
  if (!d.ok) {
    for (const id of ["diagOrphan", "diagSdh", "diagOverlap", "diagMissing"]) $("small", byId(id)).textContent = "检查失败";
    return d.error && toast(d.error, { type: "error" });
  }
  setTile("diagOrphan", d.split_orphan_count, "一句被拆成两行");
  setTile("diagSdh", d.pure_sdh_row_count + d.inline_sdh_count, `${d.pure_sdh_row_count} 行 + ${d.inline_sdh_count} 处`);
  setTile("diagOverlap", d.time_overlap_count, "上下句打架");
  const missingNotes = [];
  if (d.foreign_note_count) missingNotes.push(`${d.foreign_note_count} 句外语标注`);
  if (d.credit_row_count) missingNotes.push(`${d.credit_row_count} 条署名已豁免`);
  setTile("diagMissing", d.missing_trans_count, missingNotes.length ? `另有 ${missingNotes.join("、")}` : "只有一种语言");
  const credNote = byId("fixCreditsNote");
  if (credNote) {
    credNote.textContent = d.credit_row_count
      ? `检测到 ${d.credit_row_count} 条“翻译/校对/时间轴/仅供交流”署名水词，勾选即可一键清除`
      : "删除片头片尾“翻译/校对/时间轴/仅供交流”等单语署名行";
  }
  const dualNote = byId("fixDualNote");
  if (dualNote) {
    const parts = [];
    if (d.dual_speaker_count) parts.push(`${d.dual_speaker_count} 处双人同轴对话可拆开去“-”`);
    if (d.orphan_dash_count) parts.push(`${d.orphan_dash_count} 处单句冗余“-”`);
    dualNote.textContent = parts.length
      ? `检测到 ${parts.join("、")}`
      : "把“- 甲 - 乙”拆成前后两句并去掉“-”，单句孤立“-”一并清除";
  }
  const longNote = byId("fixLongNote");
  if (longNote) {
    longNote.textContent = d.long_cue_count
      ? `检测到 ${d.long_cue_count} 句超长台词，将按语法意群和声波气口切分（倒装与快语速句自动转为平衡折行）`
      : "按语法意群和声波气口拆开超长句，倒装与快语速句自动转为平衡折行";
  }
  const anchorNote = byId("fixAnchorNote");
  if (anchorNote) {
    anchorNote.textContent = d.misaligned_count
      ? `检测到 ${d.misaligned_count} 句疑似中英错位！开启后将对疑似错位段与候选长句调用翻译进行语义重对齐`
      : "本次精修会将疑似错位段和候选长句的外语片段发给翻译引擎做语义对齐，关闭时仅在本地纠偏与分割";
  }
}

export function openSmartFix() {
  if (!state.subtitles.length) return toast("还没有字幕可以精修");
  openModal("modalSmartFix");
  if (!taskRunning()) {
    clearTimeout(fixCloseTimer);
    byId("fixProgress").hidden = true;
    byId("fixOnlineAnchors").checked = false;
    scan();
  }
}

/* ---------- run ---------- */
async function run(btn) {
  if (taskRunning()) return toast("已有任务在运行，请等它完成");
  if (!state.subtitles.length) return toast("还没有字幕可以精修");
  return withBusy(btn, async () => {
    const punct = byId("fixPunct").checked;
    const mark = jobMark();
    const demo = state.isDemo;
    const options = {
      orphan_mode: orphanMode,
      clean_sdh: byId("fixSdh").checked,
      split_dual_speaker: Boolean(byId("fixDualSpeaker")?.checked ?? true),
      split_long_cues: Boolean(byId("fixSplitLong")?.checked ?? true),
      online_anchors: Boolean(byId("fixOnlineAnchors")?.checked),
      clean_credits: Boolean(byId("fixCredits")?.checked),
      fix_overlaps: byId("fixOverlap").checked,
      fill_missing_ai: byId("fixFill").checked,
      skip_foreign_notes: byId("fixSkipForeign").checked,
    };
    if (options.orphan_mode === "ai_split" || options.fill_missing_ai) {
      options.film_metadata = await filmMetadataForTranslation();
      options.media_name = state.videoName || state.subtitleFileName || "";
      options.manual_memory_override = activeMemoryOverride();
    }
    if (!isCurrent(mark)) {
      return toast("当前影片或字幕已切换，请重新开始精修");
    }
    const res = await call("start_smart_bilingual_autofix", mark.cues, options);
    if (!res.ok) return toast(res.error || "没能启动精修", { type: "error" });
    byId("fixOnlineAnchors").checked = false;
    clearTimeout(fixCloseTimer);
    followTask({
      label: "FIX",
      modal: "modalSmartFix",
      box: byId("fixProgress"),
      onStart: () => setRunning(true),
      onEnd: () => setRunning(false),
      onDone: async (st) => {
        let subs = st.result?.subtitles;
        if (!subs) return;
        if (punct) {
          // The speaker pass already ran if requested. Punctuation must not split again.
          const p = await call("clean_us_drama_punctuation", subs, false);
          if (p.ok) subs = p.subtitles;
        }
        const message = String(st.message || "精修完成").replace("（可按 Ctrl+Z 撤销）", "").replace(/！$/, "");
        const applied = applyTaskResult({ subs, label: "智能精修", mark, demo, message, select: state.selectedIdx });
        clearTimeout(fixCloseTimer);
        fixCloseTimer = setTimeout(() => {
          byId("fixProgress").hidden = true;
          if (applied) closeModal("modalSmartFix");
        }, 700);
      },
    });
  });
}

let fixCloseTimer = 0;

function setRunning(on) {
  byId("fixForm").inert = on;
  const btn = byId("btnFixRun");
  btn.disabled = on;
  $("span", btn).textContent = on ? "正在精修…" : "开始精修";
}

export function initSmartFix() {
  orphanSeg = bindSeg(byId("fixOrphan"), (v) => {
    orphanMode = v;
    byId("fixOrphanNote").textContent = ORPHAN_NOTE[v];
  });
  orphanSeg.set(orphanMode, { animate: false });
  byId("fixOrphanNote").textContent = ORPHAN_NOTE[orphanMode];
  const fill = byId("fixFill");
  const syncFill = () => {
    byId("fixSkipRow").hidden = !fill.checked;
  };
  fill.addEventListener("change", syncFill);
  syncFill();
  byId("btnFixRun").addEventListener("click", (e) => run(e.currentTarget));
}
