/* AI dialog: Whisper dictation, free translation, and the film-translation agent. */

import { $, $$, byId, debounce, h } from "./util.js";
import { isCurrent, state } from "./store.js";
import { closeModal, onModalClose, openModal, toast, withBusy } from "./feedback.js";
import { call, callQuiet } from "./bridge.js";
import { bindSeg } from "./controls.js";
import { applyTaskResult, followTask, jobMark, taskRunning } from "./tasks.js";
import { filmMetadataForTranslation, initTmdb, setTmdbSeason } from "./tmdb.js";
import {
  activeMediaName,
  activeMemoryOverride,
  checkSeriesCompatibilityNow,
  initMemory,
  setMemories,
  syncMemoryControls,
} from "./memory.js";

const SAVED_SECRET = "••••••••";
let workflow = "asr_and_translate";
let presetPrompts = null;
let seasonBatch = { files: [] };
let seasonOutput = "";
let startingSeason = false;

/* settings key → [control id, default] */
const FIELDS = {
  asr_engine: ["aiAsrEngine", "local"],
  asr_model_size: ["aiAsrModelSize", "base"],
  asr_source_lang: ["aiAsrLang", "auto"],
  asr_api_base: ["aiAsrApiBase", "https://api.openai.com/v1"],
  asr_api_key: ["aiAsrApiKey", ""],
  asr_api_model: ["aiAsrApiModel", "whisper-1"],
  trans_provider: ["aiTransProvider", "free"],
  trans_foreign_lang: ["aiTransLang", "auto"],
  trans_zh_variant: ["aiZhVariant", "zh-CN"],
  trans_preset: ["aiTransPreset", "us_drama"],
  trans_agent_mode: ["aiAgentMode", true],
  trans_review_mode: ["aiReviewMode", false],
  trans_memory_enabled: ["aiMemoryEnabled", false],
  trans_memory_id: ["aiMemoryId", ""],
  trans_memory_use_terms: ["aiMemoryUseTerms", true],
  trans_memory_use_style: ["aiMemoryUseStyle", true],
  trans_memory_use_examples: ["aiMemoryUseExamples", true],
  trans_memory_use_relationships: ["aiMemoryUseRelationships", true],
  trans_memory_use_in_review: ["aiMemoryUseInReview", true],
  trans_custom_prompt: ["aiCustomPrompt", ""],
  trans_context: ["aiContext", ""],
  trans_glossary: ["aiGlossary", ""],
  tmdb_auto_match: ["aiTmdbAutoMatch", true],
  tmdb_credential: ["aiTmdbCredential", ""],
  llm_base: ["aiLlmBase", "https://api.deepseek.com/v1"],
  llm_key: ["aiLlmKey", ""],
  llm_model: ["aiLlmModel", "deepseek-chat"],
};

/* ---------- settings ---------- */
export function populateSettings(s, memoriesList = null) {
  state.settings = s || {};
  state.settingsLoaded = true;
  if (Array.isArray(memoriesList)) setMemories(memoriesList);
  for (const [key, [id, dflt]] of Object.entries(FIELDS)) {
    const node = byId(id);
    if (!node) continue;
    const v = s?.[key];
    if (node.type === "checkbox") node.checked = typeof v === "boolean" ? v : dflt;
    else if (node.tagName === "SELECT") node.value = Array.from(node.options).some((o) => o.value === v) ? v : dflt;
    else node.value = typeof v === "string" && v ? v : dflt;
  }
  byId("wrapPrompt").hidden = byId("aiTransPreset").value !== "custom" && !byId("aiCustomPrompt").value.trim();
  syncPromptLink();
  syncVisibility();
  checkSeriesCompatibilityNow();
  if (byId("aiLlmKey").value) saved("已载入本机保存的 API Key 与配置");
}

function collectSettings() {
  const out = {};
  for (const [key, [id]] of Object.entries(FIELDS)) {
    const node = byId(id);
    out[key] = node.type === "checkbox" ? node.checked : node.value.trim();
  }
  return out;
}

function saved(text, ok = true) {
  const n = byId("aiSaved");
  n.textContent = text;
  n.classList.toggle("ok", ok);
}

/** Keys and personas are kept on this computer (settings.json), never lost on close. */
async function persistNow({ tell = false } = {}) {
  persistSoon.cancel();
  if (!state.settingsLoaded) return; // never write blanks over settings that were not read yet
  const res = await callQuiet("update_user_settings", collectSettings());
  if (res.offline) return;
  if (res.ok === false) return saved("保存失败，请检查磁盘权限", false);
  saved(byId("aiLlmKey").value.trim() ? "API Key 与配置已保存在本机" : "配置已保存在本机");
  if (tell) toast("AI 配置已保存，单句互译、智能精修和批量翻译都会用它", { type: "success" });
}
const persistSoon = debounce(() => persistNow(), 450);

/* ---------- what is visible ---------- */
function syncVisibility() {
  const season = workflow === "translate_season";
  const asr = workflow === "asr_and_translate" || workflow === "asr_only";
  const trans = workflow !== "asr_only";
  byId("secAsr").hidden = !asr;
  byId("secSeason").hidden = !season;
  byId("secTrans").hidden = !trans;
  byId("wrapLocalModel").hidden = byId("aiAsrEngine").value !== "local";
  byId("wrapAsrApi").hidden = byId("aiAsrEngine").value !== "api";
  const llm = byId("aiTransProvider").value === "llm";
  byId("wrapLlm").hidden = !llm;
  byId("secTmdb").hidden = season && !llm;
  setTmdbSeason(season ? seasonBatch : null, season && llm);
  syncMemoryControls();
  const base = byId("aiLlmBase").value.trim();
  for (const b of $$("#provChips [data-base]")) b.setAttribute("aria-pressed", String(llm && b.dataset.base === base));

  const hint = byId("aiHint");
  if (season) hint.textContent = seasonBatch.files.length ? "" : "先多选本季的字幕文件。";
  else if (asr && !state.mediaLoaded) hint.textContent = "需要先打开一个视频或音频文件。";
  else if (!asr && !state.subtitles.length) hint.textContent = "需要先有一份中文或外语字幕。";
  else if (asr && state.subtitles.length && !state.isDemo) hint.textContent = `会替换当前的 ${state.subtitles.length} 句字幕，完成后可以撤销。`;
  else hint.textContent = "";
  if (!byId("aiForm").inert) {
    const btn = byId("btnAiRun");
    btn.disabled = season && !seasonBatch.files.length;
    $("span", btn).textContent = season ? "开始整季翻译" : "开始生成";
  }
}

function setWorkflow(value) {
  if (workflow !== value) byId("aiProgress").hidden = true;
  workflow = value;
  for (const c of $$("#aiWorkflows .wf")) c.setAttribute("aria-checked", String(c.dataset.value === value));
  syncVisibility();
  checkSeriesCompatibilityNow();
}

let aiCloseTimer = 0;

export function openAi(wf) {
  if (wf && !taskRunning() && !startingSeason) setWorkflow(wf);
  if (!taskRunning() && !startingSeason) {
    clearTimeout(aiCloseTimer);
    byId("aiProgress").hidden = true;
  }
  syncVisibility();
  openModal("modalAi");
}

/* ---------- agent prompt ---------- */
function syncPromptLink() {
  byId("btnPrompt").textContent = byId("wrapPrompt").hidden ? "查看和微调提示词" : "收起提示词";
}
async function showBasePrompt() {
  const note = byId("promptBase");
  const id = byId("aiTransPreset").value;
  if (id === "custom") {
    note.textContent = "自定义会完全替换内置提示词。";
    return;
  }
  if (!presetPrompts) {
    const res = await callQuiet("get_agent_preset_prompts");
    presetPrompts = res.ok ? res.presets : null;
  }
  const text = presetPrompts?.[id]?.prompt;
  note.textContent = text ? `${text}` : "";
}
async function togglePrompt() {
  const wrap = byId("wrapPrompt");
  wrap.hidden = !wrap.hidden;
  syncPromptLink();
  if (!wrap.hidden) {
    await showBasePrompt();
    byId("aiCustomPrompt").focus();
  }
}

/* ---------- provider shortcuts + connection test ---------- */
function fillProvider(chip) {
  byId("aiTransProvider").value = "llm";
  byId("aiLlmBase").value = chip.dataset.base;
  byId("aiLlmModel").value = chip.dataset.model;
  syncVisibility();
  persistSoon();
  const local = chip.dataset.base.includes("127.0.0.1");
  toast(local ? `已填入 ${chip.textContent}，确认模型名后测试连接` : `已填入 ${chip.textContent} 的接口和推荐模型，请粘贴 API Key`);
  (local ? byId("aiLlmModel") : byId("aiLlmKey")).focus();
}

async function testConnection(btn) {
  return withBusy(btn, async () => {
    const label = $("span", btn);
    const name = label.textContent;
    label.textContent = "测试中…";
    persistSoon.cancel(); // the test itself saves, and its result should stay readable
    const res = await call("test_llm_connection", collectSettings());
    label.textContent = name;
    if (res.ok) {
      saved(`连接成功（${res.latency_ms} ms），配置已保存`);
      toast(`连接成功：${res.model}，用时 ${res.latency_ms} ms`, { type: "success" });
    } else if (res.error) toast(res.error, { type: "error" });
  });
}

/* ---------- season queue ---------- */
function paintSeasonFiles(result = null) {
  const list = byId("seasonFiles");
  const results = new Map((result?.files || []).map((item) => [item.path, item]));
  const files = seasonBatch.files;
  byId("seasonCount").textContent = files.length ? files.length + " 个文件" : "";
  byId("btnSeasonOutput").disabled = !files.length;
  byId("seasonOutput").textContent = seasonOutput;
  list.hidden = !files.length;
  list.replaceChildren(...files.map((file) => {
    const row = results.get(file.path);
    const messages = {
      done: "已保存 · " + (row?.translated ?? 0) + " 句译文",
      partial: "待补译 · " + (row?.missing ?? 0) + " 句未收到完整译文" + (row?.service_error ? " · " + row.service_error : ""),
      skipped: "已跳过 · 目标文件已存在",
      failed: row?.error || "处理失败",
    };
    let message = row ? messages[row.status] : result ? "未处理" : "";
    if (row?.reviewed != null) {
      message += " · 已审校 " + row.reviewed + " 句，修订 " + row.revised + " 句";
      if (row.review_skipped) message += "，" + row.review_skipped + " 句未完成审校，保留初译";
    }
    if (row?.memory_name && !row?.memory_warning) {
      message += ` · 记忆命中 术语 ${row.memory_terms_hit || 0} / 例句 ${row.memory_examples_hit || 0}`;
    } else if (row?.memory_warning) {
      message += ` · ${row.memory_warning}`;
    }
    return h("li", {}, h("strong", {}, file.name),
      message && h("small", { title: row?.output }, message + (row?.output ? " · " + row.output : "")));
  }));
}

async function pickSeason(btn) {
  return withBusy(btn, async () => {
    const result = await call("pick_season_subtitles");
    if (!result.ok) {
      if (result.error) toast(result.error, { type: "error" });
      return;
    }
    seasonBatch = result;
    seasonOutput = result.output_dir;
    byId("aiProgress").hidden = true;
    paintSeasonFiles();
    syncVisibility();
    checkSeriesCompatibilityNow();
  });
}

async function pickSeasonOutput(btn) {
  return withBusy(btn, async () => {
    const batch = seasonBatch;
    const result = await call("pick_season_output_dir", seasonOutput);
    if (result.ok && batch === seasonBatch) {
      seasonOutput = result.directory;
      byId("seasonOutput").textContent = seasonOutput;
    } else if (result.error) {
      toast(result.error, { type: "error" });
    }
  });
}

async function runSeason() {
  if (!seasonBatch.files.length) return;
  const settings = collectSettings();
  startingSeason = true;
  setRunning(true);
  let result;
  try {
    const filmMetadata = settings.trans_provider === "llm" ? await filmMetadataForTranslation() : null;
    result = await call("start_season_translation", seasonBatch.files.map((file) => file.path), seasonOutput, {
      settings,
      direction: byId("aiTransDir").dataset.value || "en_to_zh",
      overwrite: byId("aiOverwrite").checked,
      film_metadata: filmMetadata,
      manual_memory_override: activeMemoryOverride(),
    });
  } catch (error) {
    result = { error: String(error?.message || error) };
  } finally {
    startingSeason = false;
  }
  if (!result?.ok) {
    setRunning(false);
    return toast(result?.error || "没能启动整季翻译", { type: "error" });
  }
  clearTimeout(aiCloseTimer);
  paintSeasonFiles();
  followTask({
    label: "AI",
    modal: "modalAi",
    box: byId("aiProgress"),
    onStart: () => setRunning(true, true),
    onEnd: () => setRunning(false),
    onDone: (status) => {
      if (!status.result) return;
      paintSeasonFiles(status.result);
      toast(status.message, { action: { label: "查看队列", run: () => openAi("translate_season") }, ms: 7000 });
    },
  });
}

/* ---------- run ---------- */
async function run(btn) {
  if (taskRunning()) return toast("已有任务在运行，请等它完成");
  if (workflow === "translate_season") return withBusy(btn, runSeason);
  return withBusy(btn, async () => {
    const mark = jobMark();
    const demo = state.isDemo;
    const settings = collectSettings();
    const activeWorkflow = workflow;
    const filmMetadata = activeWorkflow !== "asr_only" && settings.trans_provider === "llm"
      ? await filmMetadataForTranslation() : null;
    if (!isCurrent(mark)) {
      return toast("当前影片或字幕已切换，请重新开始翻译");
    }
    const res = await call("start_ai_workflow", activeWorkflow, mark.cues, {
      settings,
      direction: byId("aiTransDir").dataset.value || "en_to_zh",
      overwrite: byId("aiOverwrite").checked,
      film_metadata: filmMetadata,
      media_name: activeMediaName(),
      manual_memory_override: activeMemoryOverride(),
    });
    if (!res.ok) return toast(res.error || "没能启动 AI 任务", { type: "error" });
    clearTimeout(aiCloseTimer);
    const translateOnly = activeWorkflow === "translate_only";
    followTask({
      label: "AI",
      modal: "modalAi",
      box: byId("aiProgress"),
      onStart: () => setRunning(true),
      onEnd: () => setRunning(false),
      onDone: async (st) => {
        const subs = st.result?.subtitles;
        if (!subs) return;
        if (!subs.length) {
          toast("没有识别到语音内容，字幕没有改动");
          return;
        }
        const applied = applyTaskResult({
          subs,
          label: "AI 生成",
          demo: translateOnly && demo,
          mark,
          message: st.message || `AI 处理完成，共 ${subs.length} 句`,
          select: translateOnly ? state.selectedIdx : 0,
        });
        clearTimeout(aiCloseTimer);
        aiCloseTimer = setTimeout(() => {
          byId("aiProgress").hidden = true;
          if (applied) closeModal("modalAi");
        }, 900);
      },
    });
  });
}

function setRunning(on, season = false) {
  byId("aiForm").inert = on;
  const btn = byId("btnAiRun");
  btn.disabled = on;
  if (on) $("span", btn).textContent = "正在处理…";
  else syncVisibility();
  const stop = byId("btnStopSeason");
  stop.hidden = !on || !season;
  stop.disabled = false;
  stop.textContent = "本集完成后停止";
}

export function initAi() {
  initTmdb();
  initMemory({
    getSettings: () => collectSettings(),
    onSettingsChange: () => {
      syncVisibility();
      persistSoon();
    },
    getSeasonBatch: () => (workflow === "translate_season" ? seasonBatch : null),
  });
  byId("btnOpenAi").addEventListener("click", () => openAi());
  byId("aiWorkflows").addEventListener("click", (e) => {
    const c = e.target.closest(".wf");
    if (c) setWorkflow(c.dataset.value);
  });
  byId("aiWorkflows").addEventListener("keydown", (e) => {
    const c = e.target.closest(".wf");
    if (c && (e.key === "Enter" || e.key === " ")) {
      e.preventDefault();
      setWorkflow(c.dataset.value);
    }
  });
  const dir = byId("aiTransDir");
  const dirSeg = bindSeg(dir, (v) => {
    dir.dataset.value = v;
  });
  dir.dataset.value = "en_to_zh";
  dirSeg.set("en_to_zh", { animate: false });

  const revealed = new WeakSet();
  let revealSession = 0;
  function hideKey(button) {
    const input = byId(button.dataset.reveal);
    if (revealed.delete(input)) input.value = SAVED_SECRET;
    input.type = "password";
    button.setAttribute("aria-pressed", "false");
  }

  for (const [, [id]] of Object.entries(FIELDS)) {
    const node = byId(id);
    if (node.type === "password") {
      node.addEventListener("focus", () => {
        if (node.value === SAVED_SECRET) node.select();
      });
      node.addEventListener("input", () => {
        revealed.delete(node); // A typed replacement still needs to be saved.
        if (node.value.includes("•")) node.value = node.value.replaceAll("•", "");
      });
    }
    node.addEventListener("input", () => {
      // Pasting a key means the person wants the model, not the free engine.
      if (id === "aiLlmKey" && node.value.trim().length > 5) byId("aiTransProvider").value = "llm";
      if (id === "aiLlmBase" || id === "aiLlmKey") syncVisibility();
      persistSoon();
    });
    node.addEventListener("change", () => {
      syncVisibility();
      persistSoon();
    });
  }
  byId("aiTransPreset").addEventListener("change", () => {
    if (byId("aiTransPreset").value === "custom") byId("wrapPrompt").hidden = false;
    syncPromptLink();
    if (!byId("wrapPrompt").hidden) showBasePrompt();
  });
  byId("btnPrompt").addEventListener("click", togglePrompt);
  for (const b of $$("#provChips [data-base]")) b.addEventListener("click", () => fillProvider(b));
  byId("btnTestLlm").addEventListener("click", (e) => testConnection(e.currentTarget));
  byId("btnSaveAi").addEventListener("click", () => persistNow({ tell: true }));
  byId("btnAiRun").addEventListener("click", (e) => run(e.currentTarget));
  byId("btnPickSeason").addEventListener("click", (e) => pickSeason(e.currentTarget));
  byId("btnSeasonOutput").addEventListener("click", (e) => pickSeasonOutput(e.currentTarget));
  byId("btnStopSeason").addEventListener("click", async (e) => {
    const btn = e.currentTarget;
    btn.disabled = true;
    const result = await call("stop_season_translation");
    if (result.ok) btn.textContent = "本集完成后将停止";
    else if (!btn.hidden) btn.disabled = false;
  });
  // Closing the dialog right after typing must not lose the last keystrokes.
  onModalClose("modalAi", () => {
    revealSession++;
    for (const b of $$("[data-reveal]")) hideKey(b);
    persistNow();
  });
  for (const b of $$("[data-reveal]")) {
    b.addEventListener("click", async () => {
      const inp = byId(b.dataset.reveal);
      if (inp.type === "text") return hideKey(b);
      if (inp.value === SAVED_SECRET) {
        const session = revealSession;
        const res = await call("reveal_api_key", inp.id === "aiLlmKey" ? "llm_key" : "asr_api_key");
        if (!res.ok || session !== revealSession || inp.value !== SAVED_SECRET || inp.type !== "password") return;
        revealed.add(inp);
        inp.value = res.value || "";
      }
      inp.type = "text";
      b.setAttribute("aria-pressed", "true");
    });
  }
  setWorkflow(workflow);
}
