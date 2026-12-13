// Visual Storyboard, Story Plan Beat Timeline Bar, Drag-and-Drop Shot Cards & Trim Modal

import { api, showToast } from "./api.js";
import { escapeHtml, mutateRecipe, notify, resolveClipAbsPath, state } from "./state.js";

let dragSourceIdx = null;
let trimTarget = null; // { shotIdx, subIdx, filePath }
let previewStopTime = null;

function formatSec(val) {
  const num = Number(val);
  return Number.isFinite(num) ? `${num.toFixed(1)}s` : "0.0s";
}

function optionList(choices, current, includeNone = false) {
  const opts = [];
  if (includeNone) {
    opts.push(`<option value="" ${!current ? "selected" : ""}>(none)</option>`);
  }
  for (const item of choices) {
    const sel = String(current || "") === String(item) ? "selected" : "";
    opts.push(`<option value="${escapeHtml(item)}" ${sel}>${escapeHtml(item)}</option>`);
  }
  return opts.join("");
}

export function renderBeatTimeline() {
  const el = document.getElementById("beat-timeline-bar");
  const banner = document.getElementById("validation-banner");
  if (!el) return;

  if (!state.recipe) {
    el.innerHTML = `<div class="empty-hint">Open a project on the left to inspect its narrative beat timeline and shot cards.</div>`;
    banner?.classList.add("hidden");
    return;
  }

  const plan = state.storyPlan || {};
  const beats = Array.isArray(plan.beats) ? plan.beats : [];
  const projected = Number(plan.projected_duration_seconds || 0);
  const target = Number(plan.target_duration_seconds || state.recipe.max_duration || 60);
  const words = Number(plan.actual_word_count || 0);
  const wordBudget = Number(plan.target_word_budget || 0);
  const hookAlign = plan.hook_alignment !== undefined ? Math.round(Number(plan.hook_alignment) * 100) : null;
  const payoffAlign = plan.payoff_alignment !== undefined ? Math.round(Number(plan.payoff_alignment) * 100) : null;

  const totalDur = Math.max(1, beats.reduce((acc, b) => acc + Math.max(0.5, Number(b.duration_seconds || 1)), 0));
  const stripHtml = beats.length
    ? `<div class="beat-strip">${beats
        .map((b, i) => {
          const pct = Math.max(4, (Math.max(0.5, Number(b.duration_seconds || 1)) / totalDur) * 100);
          const role = String(b.role || "development").toLowerCase();
          const title = `#${i + 1} ${role.toUpperCase()} (${formatSec(b.duration_seconds)}, ${b.word_count || 0}w) — ${b.caption || ""}`;
          return `<button type="button" class="beat-block role-${escapeHtml(role)}" style="flex:${pct.toFixed(2)} 1 0%" data-jump-shot="${i}" title="${escapeHtml(title)}">
            <span>#${i + 1} ${escapeHtml(role)}</span>
            <span class="mono">${Number(b.duration_seconds || 0).toFixed(1)}s</span>
          </button>`;
        })
        .join("")}</div>`
    : `<div class="muted">Add shots below or pick clips from the Footage Picker to build your beat timeline.</div>`;

  el.innerHTML = `
    <div class="beat-stats-row">
      <div class="beat-kpis">
        <div class="kpi-item"><span>Projected</span><strong class="mono ${projected > target + 4 ? "gold" : ""}">${projected.toFixed(1)}s</strong> <span>/ ${target.toFixed(0)}s</span></div>
        <div class="kpi-item"><span>Words</span><strong class="mono">${words}</strong>${wordBudget ? ` <span>/ ${wordBudget}</span>` : ""}</div>
        <div class="kpi-item"><span>Shots</span><strong class="mono">${(state.recipe.shots || []).length}</strong></div>
        ${hookAlign !== null ? `<div class="kpi-item"><span>Hook</span><strong class="mono">${hookAlign}%</strong></div>` : ""}
        ${payoffAlign !== null ? `<div class="kpi-item"><span>Payoff</span><strong class="mono">${payoffAlign}%</strong></div>` : ""}
      </div>
      <div class="muted">${(plan.warnings || []).length ? `⚠ ${escapeHtml(plan.warnings[0])}` : "Beat pacing aligned"}</div>
    </div>
    ${stripHtml}
  `;

  el.querySelectorAll("[data-jump-shot]").forEach((btn) => {
    btn.addEventListener("click", () => {
      const idx = Number(btn.dataset.jumpShot);
      state.selectedShotIdx = idx;
      const card = document.querySelector(`.shot-card[data-shot-idx="${idx}"]`);
      if (card) {
        card.scrollIntoView({ behavior: "smooth", block: "center" });
        document.querySelectorAll(".shot-card").forEach((c) => c.classList.remove("selected"));
        card.classList.add("selected");
      }
    });
  });

  if (banner && state.validation) {
    const errs = state.validation.errors || [];
    const warns = state.validation.warnings || [];
    if (errs.length) {
      banner.className = "validation-banner";
      banner.innerHTML = `<strong>Validation Errors (${errs.length}):</strong> ${errs
        .slice(0, 3)
        .map((e) => `${escapeHtml(e.field ? `[${e.field}] ` : "")}${escapeHtml(e.message)}`)
        .join(" • ")}`;
    } else if (warns.length) {
      banner.className = "validation-banner warn-only";
      banner.innerHTML = `<strong>Warnings (${warns.length}):</strong> ${warns
        .slice(0, 2)
        .map((w) => escapeHtml(w.message))
        .join(" • ")}`;
    } else {
      banner.className = "validation-banner hidden";
      banner.textContent = "";
    }
  }
}

function renderSubclipsSection(shot, shotIdx, speedRamps) {
  const clips = Array.isArray(shot.clips) ? shot.clips : [];
  const rows = clips
    .map((sub, subIdx) => {
      const absPath = resolveClipAbsPath(sub.file);
      const startVal = sub.start ?? 0;
      const endVal = sub.end ?? (sub.duration ? Number(startVal) + Number(sub.duration) : 5);
      const thumbSrc = absPath ? api.thumbUrl(absPath, Number(startVal) + 0.5) : "";
      return `
        <div class="subclip-row" data-sub-idx="${subIdx}">
          ${thumbSrc ? `<img class="subclip-thumb" src="${thumbSrc}" alt="" loading="lazy" />` : `<div class="subclip-thumb"></div>`}
          <input class="input input-sm mono" data-sub-field="file" data-shot-idx="${shotIdx}" data-sub-idx="${subIdx}" value="${escapeHtml(sub.file || "")}" title="Source filename" />
          <input class="input input-sm mono" type="number" step="0.1" min="0" data-sub-field="start" data-shot-idx="${shotIdx}" data-sub-idx="${subIdx}" value="${escapeHtml(startVal)}" title="In (sec)" />
          <input class="input input-sm mono" type="number" step="0.1" min="0.2" data-sub-field="end" data-shot-idx="${shotIdx}" data-sub-idx="${subIdx}" value="${escapeHtml(endVal)}" title="Out (sec)" />
          <select class="input input-sm" data-sub-field="speed_ramp" data-shot-idx="${shotIdx}" data-sub-idx="${subIdx}" title="Speed ramp">
            ${optionList(speedRamps, sub.speed_ramp || "", true)}
          </select>
          <div style="display:flex;gap:3px;">
            <button type="button" class="btn btn-secondary btn-xs" data-open-trim="${shotIdx}:${subIdx}" title="Scrub &amp; Trim video">✂</button>
            <button type="button" class="btn btn-ghost btn-xs" data-remove-sub="${shotIdx}:${subIdx}" title="Remove B-roll clip">✕</button>
          </div>
        </div>
      `;
    })
    .join("");

  return `
    <div class="subclips-wrap">
      <div class="shot-header-row">
        <span class="muted">Multi-Clip B-Roll Sequence (${clips.length} clips)</span>
        <button type="button" class="btn btn-secondary btn-xs" data-add-sub="${shotIdx}">+ Add Sub-Clip</button>
      </div>
      ${rows}
    </div>
  `;
}

export function renderStoryboard() {
  const listEl = document.getElementById("storyboard-list");
  if (!listEl) return;
  renderBeatTimeline();

  if (!state.recipe) {
    listEl.innerHTML = "";
    return;
  }

  const shots = Array.isArray(state.recipe.shots) ? state.recipe.shots : [];
  if (!shots.length) {
    listEl.innerHTML = `<div class="empty-hint">This recipe has no curated <code>shots</code> yet. Click <strong>+ Add Shot</strong> or pick clips from the <strong>Footage Picker</strong> tab on the left.</div>`;
    return;
  }

  const speedRamps = state.meta?.speed_ramps || [];
  const transitions = state.meta?.transitions || ["none", "dissolve", "dip_black", "whip_left", "whip_right"];
  const metricsByIdx = new Map((state.shotMetrics || []).map((m) => [m.index, m]));
  const beats = state.storyPlan?.beats || [];

  listEl.innerHTML = shots
    .map((shot, idx) => {
      const isMulti = Array.isArray(shot.clips) && shot.clips.length > 0;
      const primaryClip = isMulti ? shot.clips[0] : shot;
      const absPath = resolveClipAbsPath(primaryClip?.file);
      const startNum = Number(primaryClip?.start ?? 0);
      const endNum = primaryClip?.end !== undefined ? Number(primaryClip.end) : startNum + Number(primaryClip?.duration ?? 5);
      const thumbUrl = absPath ? api.thumbUrl(absPath, Math.max(0, startNum + 0.5)) : "";
      const metric = metricsByIdx.get(idx) || { visual_seconds: Math.max(0.5, endNum - startNum), word_count: 0, speech_seconds: 0, held_frame_risk: false };
      const role = beats[idx]?.role || "scene";
      const isSelected = state.selectedShotIdx === idx;

      const pacingClass = metric.held_frame_risk ? "pacing-risk" : "pacing-ok";
      const pacingText =
        metric.word_count > 0
          ? `${metric.word_count} words (~${metric.speech_seconds.toFixed(1)}s spoken) vs ${metric.visual_seconds.toFixed(1)}s visual${metric.held_frame_risk ? " ⚠ held-frame risk" : " ✓"}`
          : `No voiceover • ${metric.visual_seconds.toFixed(1)}s visual`;

      return `
        <article class="shot-card ${isSelected ? "selected" : ""}" data-shot-idx="${idx}" draggable="true">
          <div class="shot-drag-col">
            <span class="shot-index-num">#${String(idx + 1).padStart(2, "0")}</span>
            <span class="drag-handle" title="Drag to reorder">⋮⋮</span>
          </div>

          <div class="shot-media-col">
            <div class="shot-thumb-box">
              ${thumbUrl ? `<img src="${thumbUrl}" alt="" loading="lazy" />` : `<div class="empty-hint">No media</div>`}
              <div class="shot-thumb-overlay">
                <span class="tag-chip gold mono">${formatSec(metric.visual_seconds)}</span>
                <button type="button" class="btn btn-gold btn-xs" data-open-trim="${idx}:${isMulti ? 0 : -1}" ${absPath ? "" : "disabled"}>▶ Scrub / Trim</button>
              </div>
            </div>
            <div class="shot-file-label mono" title="${escapeHtml(primaryClip?.file || "")}">
              ${isMulti ? `${shot.clips.length} clips • ${escapeHtml(primaryClip?.file || "")}` : escapeHtml(primaryClip?.file || "(unset)")}
            </div>
            <div class="tag-row">
              <span class="tag-chip mood">${escapeHtml(role)}</span>
              ${shot.speed_ramp ? `<span class="tag-chip">${escapeHtml(shot.speed_ramp)}</span>` : ""}
              ${shot.transition && shot.transition !== "none" ? `<span class="tag-chip">${escapeHtml(shot.transition)}</span>` : ""}
            </div>
          </div>

          <div class="shot-fields-col">
            <div class="shot-header-row">
              <div class="shot-header-left">
                <input class="input input-sm" style="width:210px;font-weight:600;" placeholder="Location / Place stamp" data-shot-field="place" data-shot-idx="${idx}" value="${escapeHtml(shot.place || "")}" />
                <input class="input input-sm" style="width:240px;" placeholder="Caption / Chapter title" data-shot-field="caption" data-shot-idx="${idx}" value="${escapeHtml(shot.caption || "")}" />
              </div>
              <div class="shot-header-right">
                <button type="button" class="btn btn-ghost btn-xs" data-move-shot="${idx}:-1" title="Move Up" ${idx === 0 ? "disabled" : ""}>↑</button>
                <button type="button" class="btn btn-ghost btn-xs" data-move-shot="${idx}:1" title="Move Down" ${idx === shots.length - 1 ? "disabled" : ""}>↓</button>
                <button type="button" class="btn btn-ghost btn-xs" data-dup-shot="${idx}" title="Duplicate shot">⧉</button>
                <button type="button" class="btn btn-danger btn-xs" data-del-shot="${idx}" title="Delete shot">✕</button>
              </div>
            </div>

            ${
              isMulti
                ? renderSubclipsSection(shot, idx, speedRamps)
                : `<div class="shot-grid-4">
                    <label class="field-label">Clip File
                      <input class="input input-sm mono" data-shot-field="file" data-shot-idx="${idx}" value="${escapeHtml(shot.file || "")}" />
                    </label>
                    <label class="field-label">In (sec)
                      <input class="input input-sm mono" type="number" step="0.1" min="0" data-shot-field="start" data-shot-idx="${idx}" value="${escapeHtml(shot.start ?? 0)}" />
                    </label>
                    <label class="field-label">Out (sec)
                      <input class="input input-sm mono" type="number" step="0.1" min="0.2" data-shot-field="end" data-shot-idx="${idx}" value="${escapeHtml(shot.end ?? endNum)}" />
                    </label>
                    <label class="field-label">Speed Ramp
                      <select class="input input-sm" data-shot-field="speed_ramp" data-shot-idx="${idx}">
                        ${optionList(speedRamps, shot.speed_ramp || "", true)}
                      </select>
                    </label>
                  </div>`
            }

            <div class="shot-grid-2">
              <label class="field-label">Transition
                <select class="input input-sm" data-shot-field="transition" data-shot-idx="${idx}">
                  ${optionList(transitions, shot.transition || "none", false)}
                </select>
              </label>
              <label class="field-label">Kinetic Callout Badge (optional)
                <input class="input input-sm" placeholder="e.g. 400M DROP // NO GUARDRAILS" data-shot-field="callout" data-shot-idx="${idx}" value="${escapeHtml(typeof shot.callout === "object" && shot.callout !== null ? (shot.callout.text || "") : (shot.callout || ""))}" />
              </label>
            </div>

            <div class="voiceover-box">
              <div class="voiceover-meta">
                <span class="muted">First-Person Voiceover Line</span>
                <span class="${pacingClass} mono" data-pacing-badge="${idx}">${escapeHtml(pacingText)}</span>
              </div>
              <textarea rows="2" placeholder="Write spoken narration for this shot (supports [[phonetic]] and [pause 350ms])…" data-shot-field="voiceover" data-shot-idx="${idx}">${escapeHtml(shot.voiceover || "")}</textarea>
            </div>
          </div>
        </article>
      `;
    })
    .join("");

  bindStoryboardEvents(listEl);
}

function bindStoryboardEvents(listEl) {
  listEl.querySelectorAll(".shot-card").forEach((card) => {
    const idx = Number(card.dataset.shotIdx);
    card.addEventListener("click", () => {
      if (state.selectedShotIdx !== idx) {
        state.selectedShotIdx = idx;
        listEl.querySelectorAll(".shot-card").forEach((c) => c.classList.remove("selected"));
        card.classList.add("selected");
      }
    });

    card.addEventListener("dragstart", (e) => {
      if (e.target && ["INPUT", "TEXTAREA", "SELECT", "BUTTON"].includes(e.target.tagName)) {
        e.preventDefault();
        return;
      }
      dragSourceIdx = idx;
      card.classList.add("dragging");
      e.dataTransfer.effectAllowed = "move";
    });
    card.addEventListener("dragend", () => {
      card.classList.remove("dragging");
      listEl.querySelectorAll(".shot-card").forEach((c) => c.classList.remove("drag-over"));
      dragSourceIdx = null;
    });
    card.addEventListener("dragover", (e) => {
      e.preventDefault();
      if (dragSourceIdx !== null && dragSourceIdx !== idx) {
        card.classList.add("drag-over");
      }
    });
    card.addEventListener("dragleave", () => card.classList.remove("drag-over"));
    card.addEventListener("drop", (e) => {
      e.preventDefault();
      card.classList.remove("drag-over");
      if (dragSourceIdx === null || dragSourceIdx === idx) return;
      const from = dragSourceIdx;
      const to = idx;
      mutateRecipe((r) => {
        const [moved] = r.shots.splice(from, 1);
        r.shots.splice(to, 0, moved);
      });
      state.selectedShotIdx = to;
    });
  });

  // Shot field bindings
  listEl.querySelectorAll("[data-shot-field]").forEach((input) => {
    const field = input.dataset.shotField;
    const idx = Number(input.dataset.shotIdx);
    const ev = input.tagName === "SELECT" ? "change" : "input";
    input.addEventListener(ev, () => {
      mutateRecipe(
        (r) => {
          const shot = r.shots[idx];
          if (!shot) return;
          if (field === "start" || field === "end" || field === "transition_duration") {
            const num = parseFloat(input.value);
            if (Number.isFinite(num)) shot[field] = Number(num.toFixed(3));
          } else if (field === "speed_ramp" || field === "transition") {
            if (!input.value || input.value === "none") delete shot[field];
            else shot[field] = input.value;
          } else if (field === "callout") {
            const txt = input.value.trim();
            if (!txt) delete shot.callout;
            else if (typeof shot.callout === "object" && shot.callout !== null) shot.callout.text = txt;
            else shot.callout = txt;
          } else if (field === "voiceover" || field === "place" || field === "caption") {
            if (input.value) shot[field] = input.value;
            else delete shot[field];
          } else {
            shot[field] = input.value;
          }
        },
        { recordUndo: ev === "change", refreshStoryboard: false }
      );
    });
  });

  // Nested B-roll sub-clip field bindings
  listEl.querySelectorAll("[data-sub-field]").forEach((input) => {
    const field = input.dataset.subField;
    const shotIdx = Number(input.dataset.shotIdx);
    const subIdx = Number(input.dataset.subIdx);
    const ev = input.tagName === "SELECT" ? "change" : "input";
    input.addEventListener(ev, () => {
      mutateRecipe(
        (r) => {
          const sub = r.shots[shotIdx]?.clips?.[subIdx];
          if (!sub) return;
          if (field === "start" || field === "end") {
            const num = parseFloat(input.value);
            if (Number.isFinite(num)) sub[field] = Number(num.toFixed(3));
          } else if (field === "speed_ramp") {
            if (!input.value) delete sub.speed_ramp;
            else sub.speed_ramp = input.value;
          } else {
            sub[field] = input.value;
          }
        },
        { recordUndo: ev === "change", refreshStoryboard: false }
      );
    });
  });

  // Buttons: Move / Duplicate / Delete / Add sub-clip / Open Trim
  listEl.querySelectorAll("[data-move-shot]").forEach((btn) => {
    btn.addEventListener("click", (e) => {
      e.stopPropagation();
      const [iStr, dStr] = btn.dataset.moveShot.split(":");
      const i = Number(iStr);
      const next = i + Number(dStr);
      mutateRecipe((r) => {
        if (next < 0 || next >= r.shots.length) return;
        const [item] = r.shots.splice(i, 1);
        r.shots.splice(next, 0, item);
      });
      state.selectedShotIdx = next;
    });
  });

  listEl.querySelectorAll("[data-dup-shot]").forEach((btn) => {
    btn.addEventListener("click", (e) => {
      e.stopPropagation();
      const i = Number(btn.dataset.dupShot);
      mutateRecipe((r) => {
        const clone = JSON.parse(JSON.stringify(r.shots[i]));
        r.shots.splice(i + 1, 0, clone);
      });
      state.selectedShotIdx = i + 1;
    });
  });

  listEl.querySelectorAll("[data-del-shot]").forEach((btn) => {
    btn.addEventListener("click", (e) => {
      e.stopPropagation();
      const i = Number(btn.dataset.delShot);
      mutateRecipe((r) => {
        r.shots.splice(i, 1);
      });
      state.selectedShotIdx = Math.max(0, i - 1);
    });
  });

  listEl.querySelectorAll("[data-add-sub]").forEach((btn) => {
    btn.addEventListener("click", (e) => {
      e.stopPropagation();
      const shotIdx = Number(btn.dataset.addSub);
      const fallback = state.footageItems[0]?.rel_path || "CLIP.MP4";
      mutateRecipe((r) => {
        r.shots[shotIdx].clips.push({ file: fallback, start: 0.0, end: 4.5 });
      });
    });
  });

  listEl.querySelectorAll("[data-remove-sub]").forEach((btn) => {
    btn.addEventListener("click", (e) => {
      e.stopPropagation();
      const [sStr, cStr] = btn.dataset.removeSub.split(":");
      const shotIdx = Number(sStr);
      const subIdx = Number(cStr);
      mutateRecipe((r) => {
        const arr = r.shots[shotIdx]?.clips;
        if (!Array.isArray(arr) || arr.length <= 1) return;
        arr.splice(subIdx, 1);
      });
    });
  });

  listEl.querySelectorAll("[data-open-trim]").forEach((btn) => {
    btn.addEventListener("click", (e) => {
      e.stopPropagation();
      const [sStr, cStr] = btn.dataset.openTrim.split(":");
      openTrimModal(Number(sStr), Number(cStr));
    });
  });
}

export function updatePacingBadgesOnly() {
  const metricsByIdx = new Map((state.shotMetrics || []).map((m) => [m.index, m]));
  document.querySelectorAll("[data-pacing-badge]").forEach((badge) => {
    const idx = Number(badge.dataset.pacingBadge);
    const metric = metricsByIdx.get(idx);
    if (!metric) return;
    badge.className = `${metric.held_frame_risk ? "pacing-risk" : "pacing-ok"} mono`;
    badge.textContent =
      metric.word_count > 0
        ? `${metric.word_count} words (~${metric.speech_seconds.toFixed(1)}s spoken) vs ${metric.visual_seconds.toFixed(1)}s visual${metric.held_frame_risk ? " ⚠ held-frame risk" : " ✓"}`
        : `No voiceover • ${metric.visual_seconds.toFixed(1)}s visual`;
  });
}

// ── Interactive Clip Scrub & Trim Modal ──────────────────────────────────────
export function openRawClipPreviewModal({ absPath, relPath, start = 0, end = 5 }) {
  if (!absPath) return;
  trimTarget = { mode: "add-new", relPath, filePath: absPath };
  previewStopTime = null;
  const modal = document.getElementById("modal-trim");
  const video = document.getElementById("trim-video");
  const inInput = document.getElementById("trim-in-input");
  const outInput = document.getElementById("trim-out-input");
  const subTitle = document.getElementById("trim-modal-subtitle");
  const applyBtn = document.getElementById("btn-trim-apply");

  const startVal = Number(start || 0);
  const endVal = Math.max(startVal + 1.0, Number(end || startVal + 5));
  inInput.value = startVal.toFixed(2);
  outInput.value = endVal.toFixed(2);
  subTitle.textContent = `Footage Preview — ${relPath}`;
  applyBtn.textContent = "+ Add Trimmed Shot";
  updateTrimWindowReadout();

  video.src = api.streamUrl(absPath);
  video.onloadedmetadata = () => {
    video.currentTime = Math.min(startVal, Math.max(0, (video.duration || startVal) - 0.1));
  };
  modal.classList.remove("hidden");
}

export function openTrimModal(shotIdx, subIdx = -1) {
  const shot = state.recipe?.shots?.[shotIdx];
  if (!shot) return;
  const target = subIdx >= 0 ? shot.clips?.[subIdx] : shot;
  if (!target) return;
  const absPath = resolveClipAbsPath(target.file);
  if (!absPath) {
    showToast("Source clip path could not be resolved.", "err");
    return;
  }

  trimTarget = { mode: "edit-existing", shotIdx, subIdx, filePath: absPath };
  previewStopTime = null;
  const modal = document.getElementById("modal-trim");
  const video = document.getElementById("trim-video");
  const inInput = document.getElementById("trim-in-input");
  const outInput = document.getElementById("trim-out-input");
  const subTitle = document.getElementById("trim-modal-subtitle");
  const applyBtn = document.getElementById("btn-trim-apply");

  const startVal = Number(target.start ?? 0);
  const endVal = Number(target.end ?? startVal + 5);
  inInput.value = startVal.toFixed(2);
  outInput.value = endVal.toFixed(2);
  subTitle.textContent = `Shot #${shotIdx + 1}${subIdx >= 0 ? ` • B-Roll #${subIdx + 1}` : ""} — ${target.file}`;
  applyBtn.textContent = "Apply Trim";
  updateTrimWindowReadout();

  video.src = api.streamUrl(absPath);
  video.onloadedmetadata = () => {
    video.currentTime = Math.min(startVal, Math.max(0, (video.duration || startVal) - 0.1));
  };
  modal.classList.remove("hidden");
}

function updateTrimWindowReadout() {
  const s = parseFloat(document.getElementById("trim-in-input").value) || 0;
  const e = parseFloat(document.getElementById("trim-out-input").value) || 0;
  document.getElementById("trim-window-dur").textContent = `${Math.max(0, e - s).toFixed(2)}s`;
}

export function initTrimModal() {
  const video = document.getElementById("trim-video");
  const inInput = document.getElementById("trim-in-input");
  const outInput = document.getElementById("trim-out-input");
  const playheadEl = document.getElementById("trim-playhead");

  video.addEventListener("timeupdate", () => {
    playheadEl.textContent = `${video.currentTime.toFixed(2)}s`;
    if (previewStopTime !== null && video.currentTime >= previewStopTime) {
      video.pause();
      previewStopTime = null;
    }
  });

  inInput.addEventListener("input", updateTrimWindowReadout);
  outInput.addEventListener("input", updateTrimWindowReadout);

  document.getElementById("btn-set-in").addEventListener("click", () => {
    inInput.value = video.currentTime.toFixed(2);
    if (parseFloat(outInput.value) <= video.currentTime) {
      outInput.value = (video.currentTime + 3.0).toFixed(2);
    }
    updateTrimWindowReadout();
  });

  document.getElementById("btn-set-out").addEventListener("click", () => {
    outInput.value = Math.max(parseFloat(inInput.value) + 0.3, video.currentTime).toFixed(2);
    updateTrimWindowReadout();
  });

  document.getElementById("btn-preview-window").addEventListener("click", () => {
    const s = Math.max(0, parseFloat(inInput.value) || 0);
    const e = Math.max(s + 0.3, parseFloat(outInput.value) || s + 3);
    previewStopTime = e;
    video.currentTime = s;
    video.play().catch(() => {});
  });

  document.getElementById("btn-trim-apply").addEventListener("click", () => {
    if (!trimTarget) return;
    const s = Math.max(0, Number((parseFloat(inInput.value) || 0).toFixed(3)));
    const e = Math.max(s + 0.3, Number((parseFloat(outInput.value) || s + 3).toFixed(3)));
    if (trimTarget.mode === "add-new") {
      const rel = trimTarget.relPath;
      mutateRecipe((r) => {
        r.shots = Array.isArray(r.shots) ? r.shots : [];
        r.shots.push({
          file: rel,
          start: s,
          end: e,
          caption: rel.replace(/\.[^.]+$/, ""),
        });
      });
      state.selectedShotIdx = (state.recipe.shots?.length || 1) - 1;
      video.pause();
      document.getElementById("modal-trim").classList.add("hidden");
      showToast(`Added ${rel} [${s.toFixed(2)}s .. ${e.toFixed(2)}s] to Storyboard.`, "ok");
      return;
    }
    const { shotIdx, subIdx } = trimTarget;
    mutateRecipe((r) => {
      const target = subIdx >= 0 ? r.shots[shotIdx]?.clips?.[subIdx] : r.shots[shotIdx];
      if (!target) return;
      target.start = s;
      target.end = e;
    });
    video.pause();
    document.getElementById("modal-trim").classList.add("hidden");
    showToast(`Updated trim window to [${s.toFixed(2)}s .. ${e.toFixed(2)}s]`, "ok");
    notify("recipe");
  });
}

export function handleTrimHotkeys(e) {
  const modal = document.getElementById("modal-trim");
  if (!modal || modal.classList.contains("hidden")) return false;
  if (["INPUT", "TEXTAREA"].includes(e.target?.tagName)) return false;
  const video = document.getElementById("trim-video");
  if (e.code === "Space") {
    e.preventDefault();
    if (video.paused) video.play().catch(() => {});
    else video.pause();
    return true;
  }
  if (e.key.toLowerCase() === "i") {
    e.preventDefault();
    document.getElementById("btn-set-in").click();
    return true;
  }
  if (e.key.toLowerCase() === "o") {
    e.preventDefault();
    document.getElementById("btn-set-out").click();
    return true;
  }
  return false;
}
