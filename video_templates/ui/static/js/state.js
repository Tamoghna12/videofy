// Reactive Studio State Store with Undo Stack & Debounced Live Validation

import { api } from "./api.js";

export const state = {
  meta: null,
  doctor: null,
  projectGroups: [],
  currentPath: null,
  recipe: null,
  rawYaml: "",
  footageDirResolved: null,
  footageItems: [],
  footageCatalogedCount: 0,
  deliverables: null,
  validation: null,
  storyPlan: null,
  shotMetrics: [],
  selectedShotIdx: 0,
  dirty: false,
  undoStack: [],
  openreel: null,
  openreelDiff: null,
  activeJob: null,
  activeStageTab: "storyboard",
};

const listeners = new Set();
let validateTimer = null;

export function subscribe(fn) {
  listeners.add(fn);
  return () => listeners.delete(fn);
}

export function notify(topic = "all") {
  for (const fn of listeners) {
    try {
      fn(topic, state);
    } catch (err) {
      console.error("[Studio listener error]", err);
    }
  }
}

export function pushUndoSnapshot() {
  if (!state.recipe) return;
  state.undoStack.push(JSON.stringify(state.recipe));
  if (state.undoStack.length > 35) state.undoStack.shift();
}

export function undoRecipeEdit() {
  if (!state.undoStack.length) return false;
  const prev = state.undoStack.pop();
  state.recipe = JSON.parse(prev);
  state.dirty = true;
  scheduleLiveValidation();
  notify("recipe");
  return true;
}

export function mutateRecipe(mutator, { recordUndo = true, refreshStoryboard = true } = {}) {
  if (!state.recipe) return;
  if (recordUndo) pushUndoSnapshot();
  mutator(state.recipe);
  state.dirty = true;
  scheduleLiveValidation();
  notify(refreshStoryboard ? "recipe" : "recipe-meta");
}

export function scheduleLiveValidation(delayMs = 260) {
  if (validateTimer) window.clearTimeout(validateTimer);
  validateTimer = window.setTimeout(async () => {
    if (!state.recipe) return;
    try {
      const res = await api.validateProject({ path: state.currentPath, recipe: state.recipe });
      state.validation = res.validation;
      state.storyPlan = res.story_plan;
      state.shotMetrics = res.shot_metrics || [];
      if (typeof res.raw_yaml === "string") state.rawYaml = res.raw_yaml;
      notify("validation");
    } catch (err) {
      console.warn("[Live validation skipped]", err);
    }
  }, delayMs);
}

export function resolveClipAbsPath(fileRef) {
  if (!fileRef) return null;
  const trimmed = String(fileRef).trim();
  if (!trimmed) return null;
  if (/^[A-Za-z]:[\\/]/.test(trimmed) || trimmed.startsWith("/")) {
    return trimmed;
  }
  if (!state.footageDirResolved) return null;
  const sep = state.footageDirResolved.includes("\\") ? "\\" : "/";
  const base = state.footageDirResolved.replace(/[\\/]+$/, "");
  return `${base}${sep}${trimmed.replace(/^[\\/]+/, "")}`;
}

export function escapeHtml(str) {
  return String(str ?? "")
    .replace(/&/g, "&amp;")
    .replace(/</g, "&lt;")
    .replace(/>/g, "&gt;")
    .replace(/"/g, "&quot;")
    .replace(/'/g, "&#39;");
}
