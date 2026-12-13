// Videofy Studio UI Main Bootstrap & Orchestration

import { api, BOOT, showToast } from "./api.js";
import { initFootagePickerControls, refreshFootage, renderFootagePicker } from "./clip_picker.js";
import { renderDeliverablesView, setConsoleCollapsed, startStudioJob } from "./console.js";
import { initYamlControls, renderInspector, syncYamlTextarea } from "./inspector.js";
import { refreshOpenReelStatus, renderOpenReelWorkspace, updateOpenReelHeaderPill } from "./openreel.js";
import { escapeHtml, mutateRecipe, notify, state, subscribe, undoRecipeEdit } from "./state.js";
import { handleTrimHotkeys, initTrimModal, renderBeatTimeline, renderStoryboard, updatePacingBadgesOnly } from "./storyboard.js";

function renderProjectTree() {
  const tree = document.getElementById("project-tree");
  const query = (document.getElementById("project-search")?.value || "").trim().toLowerCase();
  if (!tree) return;

  const groups = state.projectGroups || [];
  const htmlParts = [];
  for (const grp of groups) {
    const items = (grp.projects || []).filter((p) => {
      if (!query) return true;
      return `${p.name} ${p.rel_path} ${p.preset} ${grp.group}`.toLowerCase().includes(query);
    });
    if (!items.length) continue;
    htmlParts.push(`
      <div class="proj-group">
        <div class="proj-group-title">${escapeHtml(grp.group)}</div>
        ${items
          .map(
            (p) => `
          <button type="button" class="proj-item ${state.currentPath === p.path ? "active" : ""}" data-open-proj="${escapeHtml(p.path)}">
            <span class="proj-item-name">${escapeHtml(p.name)}</span>
            <span class="proj-item-sub">
              <span>${escapeHtml(p.aspect)}</span>
              <span>•</span>
              <span>${p.shot_count} shots</span>
              <span>•</span>
              <span>v${p.recipe_version}</span>
            </span>
          </button>`
          )
          .join("")}
      </div>
    `);
  }

  tree.innerHTML = htmlParts.length ? htmlParts.join("") : `<div class="empty-hint">No matching recipes found.</div>`;
  tree.querySelectorAll("[data-open-proj]").forEach((btn) => {
    btn.addEventListener("click", () => loadProject(btn.dataset.openProj));
  });
}

function updateTopBar() {
  const nameEl = document.getElementById("active-project-name");
  const dirtyEl = document.getElementById("dirty-indicator");
  const valPill = document.getElementById("pill-validation");
  const valText = document.getElementById("pill-validation-text");
  const hasProj = Boolean(state.currentPath && state.recipe);

  nameEl.textContent = hasProj ? state.recipe.name || state.currentPath : "No Project Loaded";
  dirtyEl.classList.toggle("hidden", !state.dirty);

  document.getElementById("btn-undo").disabled = !state.undoStack.length;
  document.getElementById("btn-save").disabled = !hasProj;
  document.getElementById("btn-preview").disabled = !hasProj;
  document.getElementById("btn-openreel-quick").disabled = !hasProj;
  document.getElementById("btn-render").disabled = !hasProj;
  document.getElementById("btn-add-shot").disabled = !hasProj;

  if (!hasProj || !state.validation) {
    valPill.className = "status-pill neutral";
    valText.textContent = "Ready";
    return;
  }
  const errCount = (state.validation.errors || []).length;
  const warnCount = (state.validation.warnings || []).length;
  if (errCount > 0) {
    valPill.className = "status-pill err";
    valText.textContent = `${errCount} Error${errCount === 1 ? "" : "s"}`;
  } else if (warnCount > 0) {
    valPill.className = "status-pill warn";
    valText.textContent = `Valid (${warnCount} warn)`;
  } else {
    valPill.className = "status-pill ok";
    valText.textContent = "Valid v2";
  }
}

export async function loadProject(path) {
  if (!path) return;
  try {
    const res = await api.loadProject(path);
    state.currentPath = res.path;
    state.recipe = res.recipe;
    state.rawYaml = res.raw_yaml;
    state.footageDirResolved = res.footage_dir_resolved;
    state.deliverables = res.deliverables;
    state.validation = res.validation;
    state.storyPlan = res.story_plan;
    state.shotMetrics = res.shot_metrics || [];
    state.selectedShotIdx = 0;
    state.dirty = false;
    state.undoStack = [];
    state.openreelDiff = null;

    notify("project-loaded");
    refreshFootage();
    refreshOpenReelStatus({ silent: true });
  } catch (err) {
    showToast(`Failed to open project: ${err.message}`, "err", 5000);
  }
}

async function saveCurrentProject() {
  if (!state.currentPath || !state.recipe) return;
  try {
    const payload =
      state.activeStageTab === "yaml"
        ? { path: state.currentPath, raw_yaml: document.getElementById("yaml-editor").value }
        : { path: state.currentPath, recipe: state.recipe };
    const res = await api.saveProject(payload);
    state.recipe = res.recipe;
    state.rawYaml = res.raw_yaml;
    state.deliverables = res.deliverables;
    state.validation = res.validation;
    state.storyPlan = res.story_plan;
    state.shotMetrics = res.shot_metrics || [];
    state.dirty = false;
    notify("recipe");
    showToast(res.backup_yaml ? `Saved recipe (backup created: ${res.backup_yaml.split(/[\\/]/).pop()})` : "Saved recipe!", "ok");
  } catch (err) {
    showToast(`Save failed: ${err.message}`, "err", 5000);
  }
}

async function refreshDoctor() {
  const pill = document.getElementById("pill-doctor");
  const text = document.getElementById("pill-doctor-text");
  const body = document.getElementById("doctor-modal-body");
  try {
    const res = await api.getDoctor();
    state.doctor = res;
    const ready = res.studio?.core_ready;
    pill.className = `status-pill ${ready ? "ok" : "err"}`;
    const cacheGb = ((res.cache?.total_bytes || 0) / 1024 ** 3).toFixed(2);
    text.textContent = ready ? `Doctor OK • ${cacheGb}GB` : "Doctor Alert";

    const checks = res.studio?.checks || {};
    const rows = Object.entries(checks)
      .map(([k, info]) => {
        const cls = info.status === "ready" ? "ok" : info.status === "offline" || info.status === "warn" ? "warn" : "err";
        return `
          <div class="doctor-row">
            <div>
              <strong>${escapeHtml(k)}</strong>
              <div class="muted">${escapeHtml(info.detail || "")}</div>
              ${info.hint ? `<div class="muted" style="color:var(--gold-bright);margin-top:2px;">Hint: ${escapeHtml(info.hint)}</div>` : ""}
            </div>
            <span class="status-pill ${cls}"><span class="dot"></span>${escapeHtml(info.status)}</span>
          </div>
        `;
      })
      .join("");
    body.innerHTML = `
      <div class="doctor-list">
        ${rows}
        <div class="doctor-row">
          <div>
            <strong>Cache Storage</strong>
            <div class="muted mono">${escapeHtml(res.cache?.root || "")}</div>
            <div class="muted">${res.cache?.total_files || 0} files (${cacheGb} GB)</div>
          </div>
          <span class="status-pill neutral">CACHE</span>
        </div>
      </div>
    `;
  } catch (err) {
    pill.className = "status-pill err";
    text.textContent = "Doctor Err";
    body.innerHTML = `<div class="empty-hint">Doctor failed: ${escapeHtml(err.message)}</div>`;
  }
}

function switchStageTab(tabId) {
  state.activeStageTab = tabId;
  document.querySelectorAll(".stage-tab").forEach((b) => b.classList.toggle("active", b.dataset.stageTab === tabId));
  document.querySelectorAll(".stage-pane").forEach((p) => p.classList.toggle("active", p.id === `stage-pane-${tabId}`));
  if (tabId === "yaml") syncYamlTextarea();
  if (tabId === "openreel") refreshOpenReelStatus({ silent: true });
  if (tabId === "deliverables") renderDeliverablesView();
}

function bindGlobalUi() {
  // Left rail tabs
  document.querySelectorAll(".rail-tab").forEach((btn) => {
    btn.addEventListener("click", () => {
      const target = btn.dataset.railTab;
      document.querySelectorAll(".rail-tab").forEach((b) => b.classList.toggle("active", b === btn));
      document.querySelectorAll(".rail-pane").forEach((p) => p.classList.toggle("active", p.id === `rail-pane-${target}`));
    });
  });

  // Stage tabs
  document.querySelectorAll(".stage-tab").forEach((btn) => {
    btn.addEventListener("click", () => switchStageTab(btn.dataset.stageTab));
  });

  // Search filters
  document.getElementById("project-search")?.addEventListener("input", renderProjectTree);
  document.getElementById("footage-search")?.addEventListener("input", renderFootagePicker);

  // Header actions
  document.getElementById("btn-undo")?.addEventListener("click", () => {
    if (undoRecipeEdit()) showToast("Undid last storyboard change.", "info");
  });
  document.getElementById("btn-save")?.addEventListener("click", saveCurrentProject);
  document.getElementById("btn-preview")?.addEventListener("click", () => triggerJob("preview"));
  document.getElementById("btn-render")?.addEventListener("click", () => triggerJob("render"));
  document.getElementById("btn-openreel-quick")?.addEventListener("click", () => switchStageTab("openreel"));
  document.getElementById("pill-openreel")?.addEventListener("click", () => switchStageTab("openreel"));
  document.getElementById("pill-validation")?.addEventListener("click", () => switchStageTab("storyboard"));
  document.getElementById("btn-run-catalog")?.addEventListener("click", () => triggerJob("catalog"));

  document.getElementById("btn-add-shot")?.addEventListener("click", () => {
    const firstFile = state.footageItems[0]?.rel_path || "CLIP_001.MP4";
    mutateRecipe((r) => {
      r.shots = Array.isArray(r.shots) ? r.shots : [];
      r.shots.push({ file: firstFile, start: 0.0, end: 5.0, caption: `SCENE ${r.shots.length + 1}` });
    });
    state.selectedShotIdx = (state.recipe.shots?.length || 1) - 1;
  });

  // Console drawer toggle
  const toggleConsole = () => {
    const drawer = document.getElementById("console-drawer");
    setConsoleCollapsed(!drawer.classList.contains("collapsed"));
  };
  document.getElementById("btn-toggle-console")?.addEventListener("click", toggleConsole);
  document.getElementById("btn-console-collapse")?.addEventListener("click", (e) => {
    e.stopPropagation();
    toggleConsole();
  });
  document.querySelector(".console-header")?.addEventListener("click", toggleConsole);

  // Doctor modal
  document.getElementById("pill-doctor")?.addEventListener("click", () => {
    document.getElementById("modal-doctor").classList.remove("hidden");
    refreshDoctor();
  });
  document.getElementById("btn-doctor-refresh")?.addEventListener("click", refreshDoctor);

  // New project wizard
  document.getElementById("btn-new-project")?.addEventListener("click", () => {
    const modal = document.getElementById("modal-new-project");
    const presetSel = document.getElementById("new-proj-preset");
    const gradeSel = document.getElementById("new-proj-grade");
    const handleInp = document.getElementById("new-proj-handle");
    presetSel.innerHTML = (state.meta?.presets || [])
      .map((p) => `<option value="${escapeHtml(p.id)}">${escapeHtml(p.id)}</option>`)
      .join("");
    gradeSel.innerHTML = (state.meta?.grades || [])
      .map((g) => `<option value="${escapeHtml(g)}" ${g === "clean_landscape" ? "selected" : ""}>${escapeHtml(g)}</option>`)
      .join("");
    handleInp.value = state.meta?.config?.default_handle || "";
    modal.classList.remove("hidden");
  });

  document.getElementById("form-new-project")?.addEventListener("submit", async (e) => {
    e.preventDefault();
    const fd = new FormData(e.currentTarget);
    try {
      const created = await api.createProject(Object.fromEntries(fd.entries()));
      document.getElementById("modal-new-project").classList.add("hidden");
      showToast(`Created recipe: ${created.path}`, "ok");
      const projs = await api.listProjects();
      state.projectGroups = projs.groups || [];
      await loadProject(created.path);
    } catch (err) {
      showToast(`Create failed: ${err.message}`, "err", 5000);
    }
  });

  // Close modal buttons
  document.querySelectorAll("[data-close-modal]").forEach((btn) => {
    btn.addEventListener("click", () => {
      const id = btn.dataset.closeModal;
      const modal = document.getElementById(id);
      if (id === "modal-trim") document.getElementById("trim-video")?.pause();
      modal?.classList.add("hidden");
    });
  });

  // Job trigger event bus (from OpenReel tab etc.)
  window.addEventListener("videofy:enqueue-job", (e) => {
    if (e.detail?.action) triggerJob(e.detail.action);
  });

  // Global keyboard shortcuts
  window.addEventListener("keydown", (e) => {
    if ((e.ctrlKey || e.metaKey) && e.key.toLowerCase() === "s") {
      e.preventDefault();
      saveCurrentProject();
      return;
    }
    if ((e.ctrlKey || e.metaKey) && e.key.toLowerCase() === "z" && !["INPUT", "TEXTAREA"].includes(e.target?.tagName)) {
      e.preventDefault();
      if (undoRecipeEdit()) showToast("Undid last storyboard change.", "info");
      return;
    }
    if (e.key === "Escape") {
      document.querySelectorAll(".modal-backdrop:not(.hidden)").forEach((m) => {
        if (m.id === "modal-trim") document.getElementById("trim-video")?.pause();
        m.classList.add("hidden");
      });
      return;
    }
    handleTrimHotkeys(e);
  });
}

function triggerJob(action) {
  startStudioJob(action, {
    onComplete: async (snap) => {
      if (snap.status !== "succeeded") return;
      if (action === "catalog") {
        await refreshFootage();
      } else if (action === "openreel" || action === "openreel_stage" || action === "sync_openreel") {
        await refreshOpenReelStatus({ silent: true });
        if (action === "sync_openreel") await loadProject(state.currentPath);
      } else if (action === "preview" || action === "render" || action === "preview_voiceover") {
        const refreshed = await api.loadProject(state.currentPath);
        state.deliverables = refreshed.deliverables;
        renderDeliverablesView();
      }
    },
  });
}

subscribe((topic) => {
  updateTopBar();
  if (topic === "project-loaded" || topic === "recipe") {
    renderProjectTree();
    renderStoryboard();
    renderInspector();
    renderFootagePicker();
    renderOpenReelWorkspace();
    renderDeliverablesView();
    syncYamlTextarea();
  } else if (topic === "recipe-meta") {
    syncYamlTextarea();
  } else if (topic === "validation") {
    renderBeatTimeline();
    updatePacingBadgesOnly();
    syncYamlTextarea();
  }
});

async function bootStudio() {
  document.getElementById("brand-version").textContent = `v${BOOT.version || "1.2"}`;
  bindGlobalUi();
  initFootagePickerControls();
  initTrimModal();
  initYamlControls();

  try {
    const [meta, projects] = await Promise.all([api.getMeta(), api.listProjects()]);
    state.meta = meta;
    state.projectGroups = projects.groups || [];
    renderProjectTree();
    updateOpenReelHeaderPill();

    const initial =
      BOOT.initial_project ||
      meta.initial_project ||
      state.projectGroups.flatMap((g) => g.projects)[0]?.path ||
      null;
    if (initial) {
      await loadProject(initial);
    } else {
      refreshOpenReelStatus({ silent: true });
    }
    refreshDoctor();
  } catch (err) {
    showToast(`Studio bootstrap failed: ${err.message}`, "err", 6000);
  }
}

bootStudio();
