/* Headless tests of the actual editor modules with a delayed desktop bridge. */
import assert from "node:assert/strict";

const resultPill = { hidden: true };
const element = { classList: { toggle() {}, contains: () => false }, querySelector: () => ({}) };
const elements = { resultPill, video: { load() {} }, stageBusy: element, mediaChip: element, mediaName: {}, mediaMeta: {} };
const measureText = text => ({ width: text.length * 10 });
globalThis.document = {
  documentElement: element,
  addEventListener() {},
  getElementById(id) { return elements[id] ?? null; },
  createElement() { return { getContext: () => ({ measureText }) }; },
};
globalThis.cancelAnimationFrame = () => {};
globalThis.requestAnimationFrame = () => 1;
globalThis.window = { addEventListener() {}, pywebview: { api: {} } };
globalThis.addEventListener = () => {};

const store = await import("../ui/js/store.js");
const { state, undo, redo, replaceCues, ownCues, clearDemo, emit, pushHistory } = store;
const { markStart, cleanPunctuation, splitLongCues, splitCue, addCueAt } = await import("../ui/js/cues.js");
const tasks = await import("../ui/js/tasks.js");
const { setStageMargin } = await import("../ui/js/styles.js");

markStart();
assert.equal(ownCues().length, 0);
assert.equal(state.isDemo, true);
const oldMargin = state.style.margin_v;
setStageMargin(0, 100);
const duringDrag = tasks.jobMark();
setStageMargin(0, 110);
assert.equal(store.isCurrent(duringDrag), false);
undo();
assert.equal(state.style.margin_v, oldMargin);
redo();
assert.equal(state.style.margin_v, 110);
assert.equal(state.isDemo, true);
addCueAt(500);
assert.equal(ownCues().length, 1);
undo();
assert.equal(state.isDemo, true);
clearDemo();
assert.equal(state.subtitles.length, 0);

const original = { en: "original", start_ms: 0, end_ms: 1200 };
replaceCues([original], "test");
clearDemo();
assert.equal(ownCues()[0].id, 1);
for (const [fn, method] of [[cleanPunctuation, "clean_us_drama_punctuation"], [splitLongCues, "split_long_cues_batch"], [() => splitCue(0), "split_cue_item"]]) {
  let reply;
  window.pywebview.api[method] = () => new Promise(resolve => {
    const subtitles = [{ ...original, en: "result" }];
    reply = () => resolve({ ok: true, subtitles, parts: [...subtitles, original], changed_count: 1, split_count: 1 });
  });
  pushHistory("typing");
  const pending = fn();
  state.subtitles[0].en = method;
  emit("cue", { idx: 0, what: "text" });
  reply();
  await pending;
  assert.equal(state.subtitles[0].en, method);
  assert.equal(state.subtitles.length, 1);
  if (method !== "split_cue_item") {
    const done = fn();
    reply();
    await done;
    assert.equal(state.subtitles[0].en, "result");
    undo();
    assert.equal(state.subtitles[0].en, method);
  }
}
const mark = tasks.jobMark();
state.subtitles[0].en = "edited again";
emit("cue", { idx: 0, what: "text" });
assert.equal(tasks.applyTaskResult({ mark, subs: [original] }), false);
assert.equal(state.subtitles[0].en, "edited again");
assert.equal(resultPill.hidden, false);
assert.equal(tasks.applyTaskResult({ mark: tasks.jobMark(), subs: [original], label: "result" }), true);
assert.equal(state.subtitles[0].en, original.en);
const { loadVideo } = await import("../ui/js/media.js");
const api = window.pywebview.api;
let finishLoad;
api.load_video_by_path = () => new Promise(resolve => {
  finishLoad = () => resolve({ ok: true, video_name: "film", matching_subtitle_path: "film.srt" });
});
api.get_video_waveform = async () => ({ ok: true, peaks: [1] });
api.get_embedded_subtitles = async () => ({ ok: true, tracks: [] });
api.load_subtitle_by_path = async () => ({ ok: true, subtitles: [{ ...original, en: "matched" }] });
for (const edit of [true, false]) {
  const loading = loadVideo("film.mp4");
  if (edit) {
    state.subtitles[0].en = "edited during video conversion";
    emit("cue", { idx: 0, what: "text" });
  }
  finishLoad();
  await loading;
  assert.equal(state.subtitles[0].en, edit ? "edited during video conversion" : "matched");
}

// Auto-extract and auto-load embedded track when no external subtitle exists
replaceCues([], "clear");
api.load_video_by_path = async () => ({ ok: true, video_name: "show.mkv", matching_subtitle_path: null });
api.get_embedded_subtitles = async () => ({
  ok: true,
  tracks: [{ sub_index: 0, extracted: true, label: "轨 #1 · 中文 (ASS)" }],
  default_sub_index: 0,
});
api.load_embedded_subtitle = async () => ({
  ok: true,
  subtitles: [{ id: 1, start_ms: 0, end_ms: 1500, zh: "内嵌中文字幕", en: "" }],
  count: 1,
  track_label: "轨 #1 · 中文 (ASS)",
});
await loadVideo("show.mkv");
await new Promise(r => setTimeout(r, 0));
assert.equal(state.embeddedTracks.length, 1);
assert.equal(state.subtitles[0].zh, "内嵌中文字幕");

// Dropping a second opposite-language subtitle auto-merges instead of overwriting!
const { loadSubtitleFile } = await import("../ui/js/media.js");
let seenAction = "";
api.load_subtitle_by_path = async (_path, action) => {
  seenAction = action;
  return {
    ok: true,
    merged: true,
    count: 1,
    matched_count: 1,
    unmatched_secondary: 0,
    subtitles: [{ id: 1, start_ms: 0, end_ms: 1500, zh: "内嵌中文字幕", en: "Embedded EN" }],
  };
};
assert.equal(store.dominantMonoLang(), "zh");
await loadSubtitleFile("second.en.srt");
assert.equal(seenAction, "auto_merge");
assert.equal(state.subtitles[0].zh, "内嵌中文字幕");
assert.equal(state.subtitles[0].en, "Embedded EN");
assert.equal(store.dominantMonoLang(), "");
// Once already bilingual, dropping a new file replaces as usual
api.load_subtitle_by_path = async (_path, action) => {
  seenAction = action;
  return { ok: true, count: 1, file_name: "fresh.srt", subtitles: [{ id: 1, start_ms: 0, end_ms: 1200, zh: "新字幕", en: "" }] };
};
await loadSubtitleFile("fresh.srt");
assert.equal(seenAction, "replace");
assert.equal(state.subtitles[0].zh, "新字幕");

const { drawCue } = await import("../ui/js/subs-render.js");
const painted = [];
const ctx = { measureText, save() {}, restore() {}, translate() {}, scale() {}, fillText: t => painted.push(t) };
const style = { zh: {}, en: {}, blur: 0 };
const text = "a\\Nb C:\\new";
drawCue(ctx, { W: 1920, H: 1080, style, cue: { en: text } });
assert.deepEqual(painted, [text]);
painted.length = 0;
drawCue(ctx, { W: 1920, H: 1080, style, cue: { en: text, zh: "出口" }, anchor: [.5, .5] });
assert.deepEqual(painted, ["出口", text]);
console.log("Demo ownership, style undo, async editing, video loading and preview checks passed.");
