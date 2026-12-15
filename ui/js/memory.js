/* Prior-season subtitle learning & local translation memory manager. */

import { $, $$, byId, debounce, h } from "./util.js";
import { on, state } from "./store.js";
import { closeModal, confirmBox, openModal, toast, withBusy } from "./feedback.js";
import { call, callQuiet } from "./bridge.js";
import { bindSeg } from "./controls.js";
import { followTask, taskRunning } from "./tasks.js";
import { currentTmdbMetadata } from "./tmdb.js";

let memories = [];
let memoriesHydrated = false;
let activeTab = "libraries";
let modalMemoryId = "";
let importPlan = null; // { memory_id, items, errors, mono_zh_options, mono_foreign_options }
let importPaths = [];
let manualPairs = [];
let manualSeriesOverride = false;
let seriesCompat = { compatible: true, message: "" };
let compatToken = 0;
let hooks = { getSettings: () => ({}), onSettingsChange: () => {}, getSeasonBatch: () => null };
let tabSeg = null;

function findMemory(id) {
  return memories.find((m) => m.id === id) || null;
}

export function activeMediaName() {
  const season = hooks.getSeasonBatch?.();
  if (season?.lookup_name) return season.lookup_name;
  if (season?.files?.length) return season.files[0].name || "";
  return state.videoName || state.subtitleFileName || "";
}

export function activeMemoryOverride() {
  return manualSeriesOverride;
}

function formatStatsLine(mem) {
  if (!mem) return "尚未选择记忆库";
  const st = mem.stats || {};
  const parts = [`已导入 ${st.episode_count || 0} 集`];
  if (st.bilingual_pairs > 0 || (st.zh_only_samples === 0 && st.foreign_only_samples === 0)) {
    parts.push(`有效双语 ${st.bilingual_pairs || 0} 对`);
  }
  if (st.zh_only_samples > 0) parts.push(`中文风格样本 ${st.zh_only_samples} 句`);
  if (st.foreign_only_samples > 0) parts.push(`纯外语样本 ${st.foreign_only_samples} 句`);
  parts.push(`已确认译名 ${st.confirmed_terms || 0} 条`);
  parts.push(`待核对 ${st.pending_count || 0} 条`);
  return parts.join(" · ");
}

function renderSelectOptions(selectEl, selectedId, includeBlank = false) {
  if (!selectEl) return;
  const opts = [];
  if (includeBlank) opts.push(h("option", { value: "" }, memories.length ? "请选择记忆库" : "暂无记忆库（请点右侧新建）"));
  for (const m of memories) {
    const langTag = m.foreign_lang ? ` · ${m.foreign_lang.toUpperCase()}` : "";
    opts.push(h("option", { value: m.id }, `${m.name}${langTag}`));
  }
  if (!includeBlank && !opts.length) opts.push(h("option", { value: "" }, "暂无记忆库"));
  selectEl.replaceChildren(...opts);
  const valid = memories.some((m) => m.id === selectedId);
  selectEl.value = valid ? selectedId : includeBlank ? "" : (memories[0]?.id || "");
}

export function setMemories(list) {
  memories = Array.isArray(list) ? list : [];
  const sel = byId("aiMemoryId");
  const want = memoriesHydrated ? (sel?.value || "") : (sel?.value || state.settings?.trans_memory_id || "");
  memoriesHydrated = true;
  renderSelectOptions(sel, want, true);
  if (!modalMemoryId || !findMemory(modalMemoryId)) {
    modalMemoryId = sel?.value || memories[0]?.id || "";
  }
  renderSelectOptions(byId("tmModalSelect"), modalMemoryId, false);
  syncMemoryControls();
}

export async function refreshMemories() {
  const res = await callQuiet("list_translation_memories");
  if (res.ok && Array.isArray(res.memories)) {
    setMemories(res.memories);
    if (res.warning) toast(res.warning, { type: "error" });
  }
}

export function syncMemoryControls() {
  const enabledEl = byId("aiMemoryEnabled");
  const selEl = byId("aiMemoryId");
  const reviewEl = byId("aiReviewMode");
  const tmReviewEl = byId("aiMemoryUseInReview");
  const tmReviewWrap = byId("wrapTmReviewOpt");
  if (!enabledEl || !selEl) return;

  const memId = selEl.value;
  const mem = findMemory(memId);
  const onFlag = enabledEl.checked;
  const reviewOn = Boolean(reviewEl?.checked);

  if (tmReviewEl) tmReviewEl.disabled = !reviewOn;
  if (tmReviewWrap) tmReviewWrap.classList.toggle("disabled", !reviewOn);

  const statsEl = byId("tmStats");
  if (statsEl) statsEl.textContent = formatStatsLine(mem);

  const badge = byId("tmBadge");
  const activeTag = byId("tmActiveTag");
  if (badge) {
    badge.classList.remove("on", "warn");
    if (!onFlag) {
      badge.textContent = "未启用";
    } else if (!mem) {
      badge.textContent = "未选择记忆库";
      badge.classList.add("warn");
    } else if (!seriesCompat.compatible && !manualSeriesOverride) {
      badge.textContent = `剧集不匹配：${mem.name}`;
      badge.classList.add("warn");
    } else {
      badge.textContent = `使用中：${mem.name}`;
      badge.classList.add("on");
    }
  }
  if (activeTag) {
    if (!onFlag) activeTag.textContent = "";
    else if (!mem) activeTag.textContent = "请先选择或新建记忆库";
    else activeTag.textContent = `本次任务将使用：${mem.name}`;
  }

  const hasMem = Boolean(mem);
  for (const id of ["btnTmImport", "btnTmAnalyze", "btnTmInspect"]) {
    const b = byId(id);
    if (b) b.disabled = !hasMem;
  }
  const notice = byId("tmSeriesNotice");
  if (notice) {
    const showWarn = onFlag && hasMem && !seriesCompat.compatible && !manualSeriesOverride;
    notice.hidden = !showWarn;
    if (showWarn) byId("tmSeriesNoticeText").textContent = seriesCompat.message || "当前剧集与所选记忆库可能不一致。";
  }
}

export async function checkSeriesCompatibilityNow() {
  const enabled = Boolean(byId("aiMemoryEnabled")?.checked);
  const memId = byId("aiMemoryId")?.value || "";
  if (!enabled || !memId) {
    seriesCompat = { compatible: true, message: "" };
    syncMemoryControls();
    return;
  }
  const token = ++compatToken;
  const res = await callQuiet("check_memory_series_match", memId, {
    film_metadata: currentTmdbMetadata(),
    media_name: activeMediaName(),
    manual_override: manualSeriesOverride,
  });
  if (token !== compatToken) return;
  if (res.ok) {
    seriesCompat = { compatible: Boolean(res.compatible), message: res.message || "" };
  }
  syncMemoryControls();
}

/* ---------- Modal tabs & rendering ---------- */

function setModalTab(tab) {
  activeTab = tab;
  tabSeg?.set(tab, { animate: false });
  for (const pane of $$("#tmModalBody [data-tmpane]")) {
    pane.hidden = pane.dataset.tmpane !== tab;
  }
  for (const btn of $$("#tmTabs [role='tab']")) {
    btn.setAttribute("aria-selected", String(btn.dataset.value === tab));
  }
  if (tab === "libraries") renderLibraryList();
  else loadModalDetail();
}

function syncNewFormTmdbHint() {
  const meta = currentTmdbMetadata();
  const wrap = byId("wrapTmNewBindTmdb");
  if (!wrap) return;
  const match = meta?.tmdb_url?.match(/themoviedb\.org\/(tv|movie)\/(\d+)/i);
  if (match && meta?.title) {
    wrap.hidden = false;
    byId("tmNewBindTmdbText").textContent = `关联当前 TMDB 条目：${meta.title} (#${match[2]})`;
    if (!byId("tmNewSeries").value.trim()) byId("tmNewSeries").placeholder = meta.title;
  } else {
    wrap.hidden = true;
  }
}

function renderLibraryList() {
  const host = byId("tmLibraryList");
  if (!host) return;
  syncNewFormTmdbHint();
  if (!memories.length) {
    host.replaceChildren(h("div", { class: "tm-empty" }, "还没有翻译记忆库。可在上方新建一个，例如「剧名 · 第一季」。"));
    return;
  }
  const activeId = byId("aiMemoryId")?.value || "";
  host.replaceChildren(...memories.map((m) => {
    const isCurrent = m.id === activeId;
    const tmdbTag = m.tmdb_id ? `TMDB #${m.tmdb_id}` : (m.series_title ? `剧名：${m.series_title}` : "未绑定剧集");
    const modeMap = { bilingual: "双语", zh_only: "纯中文风格", foreign_only: "纯外语", mixed: "混合" };
    const row = h("div", { class: "tm-row" },
      h("div", { class: "tm-row-top" },
        h("div", { class: "tm-row-main" },
          h("strong", {}, m.name),
          isCurrent && h("span", { class: "tm-pill ok" }, "当前选中"),
          h("span", { class: "tm-pill" }, tmdbTag),
          h("span", { class: "tm-pill" }, `${(m.foreign_lang || "AUTO").toUpperCase()} / ${m.zh_variant || "zh-CN"} · ${modeMap[m.corpus_mode] || m.corpus_mode}`),
        ),
        h("div", { class: "tm-row-acts" },
          !isCurrent && h("button", { class: "btn btn-sm", type: "button", onclick: () => selectMemoryForTask(m.id) }, "设为当前"),
          h("button", { class: "btn btn-sm", type: "button", onclick: () => { modalMemoryId = m.id; byId("tmModalSelect").value = m.id; setModalTab("import"); } }, "导入字幕"),
          h("button", { class: "btn btn-sm", type: "button", onclick: () => { modalMemoryId = m.id; byId("tmModalSelect").value = m.id; setModalTab("terms"); } }, "查看结果"),
          h("button", { class: "btn btn-sm", type: "button", onclick: () => openInlineRename(row, m) }, "重命名"),
          h("button", { class: "btn btn-sm", type: "button", onclick: () => bindMemoryToCurrentShow(m) }, "绑定当前剧"),
          h("button", { class: "btn btn-ghost btn-sm", type: "button", onclick: () => deleteMemoryConfirm(m) }, "删除"),
        ),
      ),
      h("small", { class: "hint" }, formatStatsLine(m)),
    );
    return row;
  }));
}

function selectMemoryForTask(memoryId) {
  const sel = byId("aiMemoryId");
  if (sel) sel.value = memoryId;
  if (state.settings) state.settings.trans_memory_id = memoryId;
  modalMemoryId = memoryId;
  manualSeriesOverride = false;
  renderSelectOptions(byId("tmModalSelect"), modalMemoryId, false);
  hooks.onSettingsChange?.();
  checkSeriesCompatibilityNow();
  renderLibraryList();
}

function mountInlineEditor(row, { initialValue, placeholder, onSave }) {
  const existing = $(".tm-inline-edit", row);
  if (existing) {
    $("input", existing)?.focus();
    return;
  }
  const input = h("input", { class: "field field-sm", type: "text", value: initialValue, placeholder });
  const close = () => box.remove();
  const commit = async () => {
    const val = input.value.trim();
    if (!val) return toast("内容不能为空", { type: "error" });
    if (val === initialValue) return close();
    await onSave(val);
    close();
  };
  input.addEventListener("keydown", (e) => {
    if (e.key === "Enter") {
      e.preventDefault();
      commit();
    } else if (e.key === "Escape") {
      e.preventDefault();
      e.stopPropagation();
      close();
    }
  });
  const box = h("div", { class: "tm-inline-edit" },
    input,
    h("button", { class: "btn btn-primary btn-sm", type: "button", onclick: commit }, "保存"),
    h("button", { class: "btn btn-ghost btn-sm", type: "button", onclick: close }, "取消"),
  );
  row.append(box);
  input.focus();
  input.select();
}

function openInlineRename(row, mem) {
  mountInlineEditor(row, {
    initialValue: mem.name,
    placeholder: "输入新的记忆库名称",
    onSave: async (trimmed) => {
      const res = await call("update_translation_memory", mem.id, { name: trimmed });
      if (!res.ok) return toast(res.error || "重命名失败", { type: "error" });
      setMemories(res.memories);
      renderLibraryList();
      toast("记忆库已重命名", { type: "success" });
    },
  });
}

async function bindMemoryToCurrentShow(mem) {
  const meta = currentTmdbMetadata();
  const match = meta?.tmdb_url?.match(/themoviedb\.org\/(tv|movie)\/(\d+)/i);
  const tmdbId = match ? Number(match[2]) : null;
  const title = meta?.title || activeMediaName();
  if (!tmdbId && !title) {
    return toast("当前未载入视频/字幕，也没有关联 TMDB 条目", { type: "info" });
  }
  const updates = { series_title: title };
  if (tmdbId) {
    updates.tmdb_id = tmdbId;
    updates.tmdb_kind = match[1].toLowerCase();
  }
  const res = await call("update_translation_memory", mem.id, updates);
  if (!res.ok) return toast(res.error || "绑定失败", { type: "error" });
  manualSeriesOverride = false;
  setMemories(res.memories);
  await checkSeriesCompatibilityNow();
  renderLibraryList();
  toast(`已将「${mem.name}」绑定到当前剧集`, { type: "success" });
}

async function deleteMemoryConfirm(mem) {
  const st = mem.stats || {};
  const ok = await confirmBox({
    title: `删除记忆库「${mem.name}」？`,
    body: `将删除库内 ${st.episode_count || 0} 集记录、${st.total_examples || 0} 条学习例句与 ${st.confirmed_terms || 0} 条已确认译名。绝不会删除你硬盘上的原始字幕文件。`,
    okLabel: "确认删除",
    danger: true,
  });
  if (!ok) return;
  const res = await call("delete_translation_memory", mem.id);
  if (!res.ok) return toast(res.error || "删除失败", { type: "error" });
  if (byId("aiMemoryId").value === mem.id) {
    byId("aiMemoryId").value = "";
    byId("aiMemoryEnabled").checked = false;
  }
  setMemories(res.memories);
  hooks.onSettingsChange?.();
  renderLibraryList();
  toast(`已删除记忆库「${mem.name}」`, { type: "success" });
}

async function createLibrary() {
  const name = byId("tmNewName").value.trim();
  if (!name) return toast("请填写记忆库名称，例如：剧名 · 第一季", { type: "error" });
  const meta = currentTmdbMetadata();
  const match = meta?.tmdb_url?.match(/themoviedb\.org\/(tv|movie)\/(\d+)/i);
  const bindTmdb = Boolean(match && byId("tmNewBindTmdb")?.checked && !byId("wrapTmNewBindTmdb")?.hidden);
  const payload = {
    name,
    series_title: byId("tmNewSeries").value.trim() || (bindTmdb ? meta.title : ""),
    zh_variant: byId("tmNewZhVariant").value || "zh-CN",
    tmdb_id: bindTmdb ? Number(match[2]) : null,
    tmdb_kind: bindTmdb ? match[1].toLowerCase() : "tv",
  };
  const res = await call("create_translation_memory", payload);
  if (!res.ok) return toast(res.error || "创建记忆库失败", { type: "error" });
  byId("tmNewName").value = "";
  byId("tmNewSeries").value = "";
  setMemories(res.memories);
  selectMemoryForTask(res.memory.id);
  toast(`已新建记忆库「${res.memory.name}」`, { type: "success" });
}

/* ---------- Import Preview & Execution ---------- */

function renderImportPlan() {
  const list = byId("tmImportPreview");
  const footer = byId("tmImportFooter");
  const pairBar = byId("tmManualPairBar");
  if (!list) return;
  if (!importPlan) {
    list.replaceChildren(h("div", { class: "tm-empty" }, "点击上方「选择字幕文件…」多选第一季字幕，导入前可先预览配对结果。"));
    footer.hidden = true;
    pairBar.hidden = true;
    return;
  }

  const zhOpts = importPlan.mono_zh_options || [];
  const forOpts = importPlan.mono_foreign_options || [];
  if (zhOpts.length && forOpts.length) {
    pairBar.hidden = false;
    byId("tmPairForSel").replaceChildren(...forOpts.map((f) => h("option", { value: f.path }, f.name)));
    byId("tmPairZhSel").replaceChildren(...zhOpts.map((f) => h("option", { value: f.path }, f.name)));
  } else {
    pairBar.hidden = true;
  }

  const rows = [];
  for (const err of importPlan.errors || []) {
    rows.push(h("div", { class: "tm-row" },
      h("div", { class: "tm-row-top" },
        h("strong", {}, err.name || err.path),
        h("span", { class: "tm-pill warn" }, "无法解析"),
      ),
      h("small", { class: "hint" }, err.error),
    ));
  }

  const modeLabels = {
    bilingual: "双语字幕",
    paired: "中外时间轴配对",
    zh_only: "纯中文（风格样本）",
    foreign_only: "纯外语样本",
  };

  for (const item of importPlan.items || []) {
    const title = item.mode === "paired" ? `${item.foreign_name} + ${item.zh_name}` : item.name;
    const statusPill = h(
      "span",
      { class: `tm-pill ${item.warning ? "warn" : "ok"}` },
      item.duplicate ? "重复跳过" : (item.action === "import" ? "待导入" : "跳过"),
    );
    const chk = h("input", {
      type: "checkbox",
      checked: item.action === "import",
      disabled: item.duplicate,
      onchange: (e) => {
        item.action = e.target.checked ? "import" : "skip";
        if (item.ambiguous && item.mode === "paired") item.force_misaligned = e.target.checked;
        statusPill.textContent = e.target.checked ? (item.force_misaligned ? "强制导入" : "待导入") : "跳过";
        updateImportSummary();
      },
    });
    const detailParts = [
      item.episode_label,
      modeLabels[item.mode] || item.mode,
      `预计有效 ${item.active_preview || 0} 条`,
    ];
    if (item.pending_preview) detailParts.push(`待核对 ${item.pending_preview} 条`);
    if (item.mode === "paired" && item.match_ratio != null) {
      detailParts.push(`匹配率 ${Math.round(item.match_ratio * 100)}%`);
    }
    rows.push(h("div", { class: "tm-row" },
      h("div", { class: "tm-row-top" },
        h("label", { class: "tm-chk" }, chk, h("strong", {}, title)),
        statusPill,
      ),
      h("small", { class: "hint" }, detailParts.filter(Boolean).join(" · ")),
      item.warning && h("small", { class: "tm-ev" }, item.warning),
    ));
  }

  list.replaceChildren(...(rows.length ? rows : [h("div", { class: "tm-empty" }, "没有可导入的字幕文件")]));
  footer.hidden = !(importPlan.items || []).length;
  updateImportSummary();
}

function updateImportSummary() {
  const items = importPlan?.items || [];
  const selected = items.filter((it) => it.action === "import").length;
  byId("tmImportSummary").textContent = `共识别 ${items.length} 项，将导入 ${selected} 项`;
  byId("btnTmRunImport").disabled = selected === 0;
}

async function pickImportFiles(btn) {
  if (!modalMemoryId) return toast("请先新建或选择一个记忆库", { type: "error" });
  return withBusy(btn, async () => {
    const res = await call("pick_memory_import_files", modalMemoryId);
    if (!res.ok) {
      if (res.error) toast(res.error, { type: "error" });
      return;
    }
    importPlan = res;
    manualPairs = [];
    importPaths = [];
    for (const it of res.items || []) {
      if (it.path) importPaths.push(it.path);
      if (it.foreign_path) importPaths.push(it.foreign_path);
      if (it.zh_path) importPaths.push(it.zh_path);
    }
    renderImportPlan();
  });
}

async function addManualPairPreview() {
  const forPath = byId("tmPairForSel")?.value;
  const zhPath = byId("tmPairZhSel")?.value;
  if (!forPath || !zhPath || !modalMemoryId) return;
  manualPairs = manualPairs.filter((p) => p.foreign_path !== forPath && p.zh_path !== zhPath);
  manualPairs.push({ foreign_path: forPath, zh_path: zhPath });
  const res = await call("preview_memory_import_paths", modalMemoryId, importPaths, manualPairs);
  if (!res.ok) return toast(res.error || "手动配对预览失败", { type: "error" });
  importPlan = res;
  renderImportPlan();
}

function setMemoryTaskUi(running) {
  byId("tmModalBody").inert = false;
  const stopBtn = byId("btnTmStop");
  if (stopBtn) {
    stopBtn.hidden = !running;
    stopBtn.disabled = false;
    stopBtn.textContent = "停止";
  }
  for (const id of ["btnTmRunImport", "btnTmPickImport", "btnTmModalAnalyze", "btnTmAnalyze"]) {
    const b = byId(id);
    if (b) b.disabled = running || (!modalMemoryId && !byId("aiMemoryId")?.value);
  }
}

async function runImport(btn) {
  if (!modalMemoryId || !importPlan?.items?.length) return;
  if (taskRunning()) return toast("已有后台任务正在运行，请稍候");
  return withBusy(btn, async () => {
    const res = await call("start_memory_import", modalMemoryId, importPlan.items);
    if (!res.ok) return toast(res.error || "无法启动导入任务", { type: "error" });
    followTask({
      label: "TM",
      modal: "modalMemory",
      box: byId("tmProgress"),
      onStart: () => setMemoryTaskUi(true),
      onEnd: () => setMemoryTaskUi(false),
      onDone: (st) => {
        if (st.result?.memories) setMemories(st.result.memories);
        importPlan = null;
        renderImportPlan();
        loadModalDetail();
        toast(st.message || "参考字幕本地导入完成", { type: "success", ms: 6000 });
      },
    });
  });
}

/* ---------- Explicit AI Analysis ---------- */

export async function triggerAiAnalysis(targetMemoryId = "") {
  const memId = targetMemoryId || byId("aiMemoryId")?.value || modalMemoryId;
  if (!memId) return toast("请先选择或新建一个记忆库", { type: "error" });
  if (taskRunning()) return toast("已有后台任务正在运行，请稍候");

  const settings = hooks.getSettings?.() || {};
  const est = await call("estimate_memory_analysis", memId, settings);
  if (!est.ok) return toast(est.error || "无法准备 AI 分析", { type: "error" });

  const ok = await confirmBox({
    title: `开始 AI 分析学习「${est.memory_name}」？`,
    body: `发送内容：${est.content_description}。\n使用模型：${est.model} · 预计 ${est.batch_count} 批（约 ${est.sample_count} 句抽样对白）。\n${est.cost_notice}\n已人工确认或编辑过的术语与风格不会被覆盖。`,
    okLabel: "确认并开始分析",
  });
  if (!ok) return;

  const res = await call("start_memory_analysis", memId, settings);
  if (!res.ok) return toast(res.error || "无法启动 AI 分析", { type: "error" });

  modalMemoryId = memId;
  await openMemoryModal("terms", memId);
  followTask({
    label: "TM",
    modal: "modalMemory",
    box: byId("tmProgress"),
    onStart: () => setMemoryTaskUi(true),
    onEnd: () => setMemoryTaskUi(false),
    onDone: (st) => {
      if (st.result?.memories) setMemories(st.result.memories);
      loadModalDetail();
      toast(st.message || "AI 分析学习完成", { type: "success", ms: 7000 });
    },
  });
}

/* ---------- Detail Inspection & Editing ---------- */

async function loadModalDetail() {
  if (!modalMemoryId) {
    for (const id of ["tmSourceFileList", "tmTermList", "tmRelList", "tmExampleList"]) {
      const el = byId(id);
      if (el) el.replaceChildren(h("div", { class: "tm-empty" }, "请先在「记忆库列表」新建或选择一个记忆库"));
    }
    return;
  }
  const query = activeTab === "terms" ? (byId("tmTermSearch")?.value || "") : (byId("tmExampleSearch")?.value || "");
  const termStatus = byId("tmTermStatusFilter")?.value || "all";
  const exampleFilter = byId("tmExampleFilter")?.value || "all";
  const res = await callQuiet("get_translation_memory_detail", modalMemoryId, query, termStatus, exampleFilter, 100, 0);
  if (!res.ok) return;

  renderSourceFiles(res.source_files || []);
  renderTerms(res.terms || []);
  renderRelationships(res.relationships || []);
  renderStyleAndExamples(res.memory, res.examples || []);
}

function renderSourceFiles(files) {
  const host = byId("tmSourceFileList");
  if (!host) return;
  if (!files.length) {
    host.replaceChildren(h("div", { class: "tm-empty" }, "尚未导入任何参考字幕"));
    return;
  }
  host.replaceChildren(...files.map((f) => {
    const label = f.paired_with_name ? `${f.file_name} + ${f.paired_with_name}` : f.file_name;
    return h("div", { class: "tm-row" },
      h("div", { class: "tm-row-top" },
        h("strong", {}, label),
        h("span", { class: "tm-pill" }, `${f.role} · 有效 ${f.cue_count} / 待核对 ${f.pending_count}`),
      ),
      h("small", { class: "hint" }, `语种：${(f.detected_foreign_lang || "-").toUpperCase()} / ${f.detected_zh_variant || "-"} · 导入于 ${f.imported_at}`),
    );
  }));
}

function renderTerms(terms) {
  const host = byId("tmTermList");
  if (!host) return;
  if (!terms.length) {
    host.replaceChildren(h("div", { class: "tm-empty" }, "暂无匹配术语。可导入双语字幕、点击“AI 分析学习”或在上方手动添加。"));
    return;
  }
  const statusMap = {
    confirmed: ["已确认", "ok"],
    suggested: ["建议", ""],
    conflict: ["冲突", "warn"],
    disabled: ["已禁用", ""],
  };
  host.replaceChildren(...terms.map((t) => {
    const [stLabel, stCls] = statusMap[t.status] || [t.status, ""];
    const row = h("div", { class: "tm-row" },
      h("div", { class: "tm-row-top" },
        h("div", { class: "tm-row-main" },
          h("strong", {}, `${t.source_term} → ${t.target_term}`),
          h("span", { class: `tm-pill ${stCls}` }, stLabel),
          h("span", { class: "tm-pill" }, `${t.category} · ${t.occurrence_count} 次`),
          t.is_ambiguous && h("span", { class: "tm-pill warn" }, "同形多义"),
        ),
        h("div", { class: "tm-row-acts" },
          t.status !== "confirmed" && h("button", { class: "btn btn-sm", type: "button", onclick: () => setTermStatus(t.id, "confirmed") }, "确认"),
          h("button", { class: "btn btn-sm", type: "button", onclick: () => openInlineTermEdit(row, t) }, "编辑"),
          t.status !== "disabled"
            ? h("button", { class: "btn btn-sm", type: "button", onclick: () => setTermStatus(t.id, "disabled") }, "禁用")
            : h("button", { class: "btn btn-sm", type: "button", onclick: () => setTermStatus(t.id, "suggested") }, "恢复"),
          h("button", { class: "btn btn-ghost btn-sm", type: "button", onclick: () => removeTerm(t.id) }, "删除"),
        ),
      ),
    );
    if (t.context_note) row.append(h("small", { class: "hint" }, t.context_note));
    if (t.status === "conflict" && t.candidates?.length) {
      row.append(h("div", { class: "tm-row-acts" },
        h("small", { class: "hint" }, "候选译法："),
        ...t.candidates.map((c) =>
          h("button", {
            class: "btn btn-sm",
            type: "button",
            onclick: () => setTermStatus(t.id, "confirmed", c.translation),
          }, `采用「${c.translation}」(${c.count})`),
        ),
      ));
    }
    for (const ev of t.evidence_preview || []) {
      row.append(h("div", { class: "tm-ev" }, `[${ev.origin}] ${ev.foreign_text}  /  ${ev.zh_text}`));
    }
    return row;
  }));
}

async function setTermStatus(termId, status, targetTerm = null) {
  const res = await call("update_memory_term_status", modalMemoryId, termId, status, targetTerm);
  if (!res.ok) return toast(res.error || "更新术语失败", { type: "error" });
  setMemories(res.memories);
  loadModalDetail();
}

function openInlineTermEdit(row, t) {
  mountInlineEditor(row, {
    initialValue: t.target_term,
    placeholder: `修改「${t.source_term}」的推荐译名`,
    onSave: async (val) => {
      await setTermStatus(t.id, "confirmed", val);
      toast("已保存并确认译名", { type: "success" });
    },
  });
}

async function removeTerm(termId) {
  const res = await call("delete_memory_term", modalMemoryId, termId);
  if (!res.ok) return toast(res.error || "删除术语失败", { type: "error" });
  setMemories(res.memories);
  loadModalDetail();
}

async function addManualTerm() {
  const src = byId("tmAddSrc").value.trim();
  const dst = byId("tmAddDst").value.trim();
  if (!src || !dst) return toast("请填写原文和译名", { type: "error" });
  const res = await call("upsert_memory_term", modalMemoryId, {
    source_term: src,
    target_term: dst,
    category: byId("tmAddCat").value || "term",
    context_note: byId("tmAddCtx").value.trim(),
    status: "confirmed",
  });
  if (!res.ok) return toast(res.error || "添加术语失败", { type: "error" });
  byId("tmAddSrc").value = "";
  byId("tmAddDst").value = "";
  byId("tmAddCtx").value = "";
  setMemories(res.memories);
  loadModalDetail();
  toast("术语已添加并确认", { type: "success" });
}

function renderRelationships(rels) {
  const host = byId("tmRelList");
  if (!host) return;
  if (!rels.length) {
    host.replaceChildren(h("div", { class: "tm-empty" }, "暂无人物关系与称谓记录"));
    return;
  }
  host.replaceChildren(...rels.map((r) => {
    const title = `${r.speaker || "?"} → ${r.addressee || "?"}：称呼「${r.address_term}」`;
    const meta = [r.relation, r.politeness, r.scene_note].filter(Boolean).join(" · ");
    const row = h("div", { class: "tm-row" },
      h("div", { class: "tm-row-top" },
        h("div", { class: "tm-row-main" },
          h("strong", {}, title),
          h("span", { class: `tm-pill ${r.status === "confirmed" ? "ok" : ""}` }, r.status === "confirmed" ? "已确认" : r.status === "disabled" ? "已禁用" : "建议"),
        ),
        h("div", { class: "tm-row-acts" },
          r.status !== "confirmed" && h("button", { class: "btn btn-sm", type: "button", onclick: () => saveRelStatus(r, "confirmed") }, "确认"),
          r.status !== "disabled" && h("button", { class: "btn btn-sm", type: "button", onclick: () => saveRelStatus(r, "disabled") }, "禁用"),
          h("button", { class: "btn btn-ghost btn-sm", type: "button", onclick: () => removeRel(r.id) }, "删除"),
        ),
      ),
      meta && h("small", { class: "hint" }, meta),
    );
    for (const ev of r.evidence_preview || []) {
      row.append(h("div", { class: "tm-ev" }, `[${ev.origin}] ${ev.foreign_text}  /  ${ev.zh_text}`));
    }
    return row;
  }));
}

async function saveRelStatus(rel, status) {
  const res = await call("upsert_memory_relationship", modalMemoryId, {
    rel_id: rel.id,
    speaker: rel.speaker,
    addressee: rel.addressee,
    address_term: rel.address_term,
    relation: rel.relation,
    politeness: rel.politeness,
    scene_note: rel.scene_note,
    status,
  });
  if (!res.ok) return toast(res.error || "更新称谓失败", { type: "error" });
  setMemories(res.memories);
  loadModalDetail();
}

async function removeRel(relId) {
  const res = await call("delete_memory_relationship", modalMemoryId, relId);
  if (!res.ok) return toast(res.error || "删除称谓失败", { type: "error" });
  setMemories(res.memories);
  loadModalDetail();
}

async function addManualRel() {
  const speaker = byId("tmRelFrom").value.trim();
  const addressee = byId("tmRelTo").value.trim();
  const addressTerm = byId("tmRelAddr").value.trim();
  const role = byId("tmRelRole").value.trim();
  if ((!speaker && !addressee) || !addressTerm) return toast("请填写人物与称呼", { type: "error" });
  const res = await call("upsert_memory_relationship", modalMemoryId, {
    speaker,
    addressee,
    address_term: addressTerm,
    relation: role,
    status: "confirmed",
  });
  if (!res.ok) return toast(res.error || "添加称谓失败", { type: "error" });
  byId("tmRelFrom").value = "";
  byId("tmRelTo").value = "";
  byId("tmRelAddr").value = "";
  byId("tmRelRole").value = "";
  setMemories(res.memories);
  loadModalDetail();
  toast("人物称谓已添加", { type: "success" });
}

function renderStyleAndExamples(mem, examples) {
  const box = byId("tmStyleSummary");
  if (box && document.activeElement !== box) box.value = mem?.style_summary || "";
  const aiSt = mem?.style_profile?.ai || {};
  const loc = mem?.style_profile?.local || {};
  const metaParts = [];
  if (loc.local_summary) metaParts.push(`本地统计：${loc.local_summary}`);
  if (aiSt.catchphrases?.length) metaParts.push(`角色口头禅：${aiSt.catchphrases.join("、")}`);
  if (mem?.analyzed_at) metaParts.push(`最近 AI 分析：${mem.analyzed_at}`);
  byId("tmStyleMeta").textContent = metaParts.join(" ｜ ") || "尚无风格特征，可导入字幕或手动填写。";

  const host = byId("tmExampleList");
  if (!host) return;
  if (!examples.length) {
    host.replaceChildren(h("div", { class: "tm-empty" }, "暂无匹配例句"));
    return;
  }
  host.replaceChildren(...examples.map((ex) => {
    const statusLabel = ex.review_status === "active" ? "有效" : ex.review_status === "pending" ? "待核对" : "已禁用";
    const statusCls = ex.review_status === "active" ? "ok" : ex.review_status === "pending" ? "warn" : "";
    return h("div", { class: "tm-row" },
      h("div", { class: "tm-row-top" },
        h("div", { class: "tm-row-main" },
          h("span", { class: "tm-pill" }, `${ex.episode_label} ${ex.timecode}`),
          ex.speaker && h("span", { class: "tm-pill" }, ex.speaker),
          h("span", { class: `tm-pill ${statusCls}` }, `${statusLabel}${ex.confidence < 0.99 ? ` (${Math.round(ex.confidence * 100)}%)` : ""}`),
        ),
        h("div", { class: "tm-row-acts" },
          ex.review_status !== "active" && h("button", { class: "btn btn-sm", type: "button", onclick: () => setExampleStatus(ex.id, "active") }, "确认启用"),
          ex.review_status !== "disabled" && h("button", { class: "btn btn-ghost btn-sm", type: "button", onclick: () => setExampleStatus(ex.id, "disabled") }, "禁用"),
        ),
      ),
      ex.foreign_text && h("div", { class: "tm-ev" }, ex.foreign_text),
      ex.zh_text && h("div", { class: "tm-ev" }, ex.zh_text),
    );
  }));
}

async function setExampleStatus(exampleId, status) {
  const res = await call("update_memory_example_status", modalMemoryId, exampleId, status);
  if (!res.ok) return toast(res.error || "更新例句失败", { type: "error" });
  setMemories(res.memories);
  loadModalDetail();
}

async function saveStyleSummary() {
  if (!modalMemoryId) return;
  const text = byId("tmStyleSummary").value.trim();
  const res = await call("update_translation_memory", modalMemoryId, { style_summary: text });
  if (!res.ok) return toast(res.error || "保存风格摘要失败", { type: "error" });
  setMemories(res.memories);
  toast("语言风格摘要已保存（重新 AI 分析不会覆盖人工修订）", { type: "success" });
}

export async function openMemoryModal(tab = "libraries", memId = "") {
  await refreshMemories();
  modalMemoryId = memId || byId("aiMemoryId")?.value || memories[0]?.id || "";
  renderSelectOptions(byId("tmModalSelect"), modalMemoryId, false);
  byId("tmProgress").hidden = !taskRunning();
  setModalTab(tab);
  openModal("modalMemory");
}

/* ---------- Init ---------- */

export function initMemory(config = {}) {
  hooks = { ...hooks, ...config };
  tabSeg = bindSeg(byId("tmTabs"), (v) => setModalTab(v));

  byId("btnTmNew")?.addEventListener("click", () => {
    openMemoryModal("libraries");
    setTimeout(() => byId("tmNewName")?.focus(), 60);
  });
  byId("btnTmManage")?.addEventListener("click", () => openMemoryModal("libraries"));
  byId("btnTmImport")?.addEventListener("click", () => openMemoryModal("import", byId("aiMemoryId")?.value));
  byId("btnTmInspect")?.addEventListener("click", () => openMemoryModal("terms", byId("aiMemoryId")?.value));
  byId("btnTmAnalyze")?.addEventListener("click", () => triggerAiAnalysis(byId("aiMemoryId")?.value));
  byId("btnTmModalAnalyze")?.addEventListener("click", () => triggerAiAnalysis(modalMemoryId));

  byId("aiMemoryEnabled")?.addEventListener("change", () => {
    manualSeriesOverride = false;
    checkSeriesCompatibilityNow();
  });
  byId("aiMemoryId")?.addEventListener("change", () => {
    manualSeriesOverride = false;
    modalMemoryId = byId("aiMemoryId").value;
    if (state.settings) state.settings.trans_memory_id = modalMemoryId;
    checkSeriesCompatibilityNow();
  });
  byId("tmModalSelect")?.addEventListener("change", () => {
    modalMemoryId = byId("tmModalSelect").value;
    importPlan = null;
    renderImportPlan();
    loadModalDetail();
  });

  byId("btnTmBindCurrent")?.addEventListener("click", async () => {
    const mem = findMemory(byId("aiMemoryId")?.value);
    if (mem) await bindMemoryToCurrentShow(mem);
  });
  byId("btnTmAllowOnce")?.addEventListener("click", () => {
    manualSeriesOverride = true;
    syncMemoryControls();
    toast("本次会话已允许使用当前所选记忆库", { type: "info" });
  });
  byId("btnTmDisableNow")?.addEventListener("click", () => {
    byId("aiMemoryEnabled").checked = false;
    hooks.onSettingsChange?.();
    syncMemoryControls();
  });

  byId("btnTmCreateSubmit")?.addEventListener("click", createLibrary);
  byId("btnTmPickImport")?.addEventListener("click", (e) => pickImportFiles(e.currentTarget));
  byId("btnTmAddManualPair")?.addEventListener("click", addManualPairPreview);
  byId("btnTmRunImport")?.addEventListener("click", (e) => runImport(e.currentTarget));
  byId("btnTmStop")?.addEventListener("click", async (e) => {
    const btn = e.currentTarget;
    btn.disabled = true;
    const res = await call("stop_memory_task");
    if (res.ok) btn.textContent = "正在停止…";
    else btn.disabled = false;
  });

  byId("btnTmAddTerm")?.addEventListener("click", addManualTerm);
  byId("btnTmAddRel")?.addEventListener("click", addManualRel);
  byId("btnTmSaveStyle")?.addEventListener("click", saveStyleSummary);

  const debouncedDetail = debounce(() => loadModalDetail(), 240);
  byId("tmTermSearch")?.addEventListener("input", debouncedDetail);
  byId("tmTermStatusFilter")?.addEventListener("change", () => loadModalDetail());
  byId("tmExampleSearch")?.addEventListener("input", debouncedDetail);
  byId("tmExampleFilter")?.addEventListener("change", () => loadModalDetail());

  // React to show / media / subtitle / TMDB changes to guard against cross-series contamination
  const onShowChanged = () => {
    manualSeriesOverride = false;
    checkSeriesCompatibilityNow();
  };
  on("media-changed", onShowChanged);
  on("subtitle-source", onShowChanged);
  on("tmdb-changed", onShowChanged);
  syncMemoryControls();
}
