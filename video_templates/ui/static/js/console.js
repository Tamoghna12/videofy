// Collapsible SSE Render Console & Deliverable / QC Review Deck

import { api, showToast } from "./api.js";
import { escapeHtml, state } from "./state.js";

let currentEventSource = null;
let selectedDelivKind = "preview";

export function setConsoleCollapsed(collapsed) {
  const drawer = document.getElementById("console-drawer");
  const btn = document.getElementById("btn-console-collapse");
  if (!drawer || !btn) return;
  drawer.classList.toggle("collapsed", collapsed);
  btn.textContent = collapsed ? "▴" : "▾";
}

export async function startStudioJob(action, { onComplete = null } = {}) {
  if (!state.currentPath) {
    showToast("Open a project recipe first.", "err");
    return;
  }
  try {
    const res = await api.enqueueJob(action, state.currentPath);
    const job = res.job;
    state.activeJob = job;
    setConsoleCollapsed(false);

    const outEl = document.getElementById("console-output");
    const lblEl = document.getElementById("console-job-label");
    const pillEl = document.getElementById("console-progress-pill");
    const cancelBtn = document.getElementById("btn-job-cancel");

    outEl.textContent = `[Studio] Enqueued: ${job.label}\n`;
    lblEl.textContent = `${job.label} (${job.status})`;
    pillEl.classList.add("hidden");
    cancelBtn.classList.remove("hidden");
    cancelBtn.onclick = async () => {
      await api.cancelJob(job.id);
      showToast("Cancellation requested.", "info");
    };

    if (currentEventSource) currentEventSource.close();
    currentEventSource = api.subscribeJob(job.id, {
      onStatus: (snap) => {
        state.activeJob = snap;
        lblEl.textContent = `${snap.label} (${snap.status})`;
        const p = snap.progress || {};
        if (p.stage && p.total) {
          pillEl.textContent = `${p.stage.toUpperCase()} ${p.done}/${p.total}`;
          pillEl.classList.remove("hidden");
        } else if (p.audio_qc_score !== undefined) {
          pillEl.textContent = `Audio QC ${p.audio_qc_score}/100`;
          pillEl.classList.remove("hidden");
        }
      },
      onLog: (line) => {
        outEl.textContent += `${line}\n`;
        outEl.scrollTop = outEl.scrollHeight;
      },
      onDone: (snap) => {
        state.activeJob = snap;
        lblEl.textContent = `${snap.label} — ${snap.status.toUpperCase()}`;
        cancelBtn.classList.add("hidden");
        if (snap.status === "succeeded") {
          showToast(`Completed: ${snap.label}`, "ok", 4500);
        } else if (snap.status === "failed") {
          showToast(`Failed: ${snap.label} (see Studio Console)`, "err", 5500);
        }
        onComplete?.(snap);
      },
    });
  } catch (err) {
    showToast(`Could not start job: ${err.message}`, "err");
  }
}

export function renderDeliverablesView() {
  const root = document.getElementById("deliverables-view");
  if (!root) return;
  if (!state.currentPath || !state.deliverables) {
    root.innerHTML = `<div class="empty-hint">Open a project to inspect rendered previews, final masters, 12-frame Visual QC sheets, and Audio QC spectrograms.</div>`;
    return;
  }

  const d = state.deliverables;
  const hasPreview = Boolean(d.preview_video);
  const hasFinal = Boolean(d.final_video);
  if (selectedDelivKind === "preview" && !hasPreview && hasFinal) selectedDelivKind = "final";
  if (selectedDelivKind === "final" && !hasFinal && hasPreview) selectedDelivKind = "preview";
  const activeVideo = selectedDelivKind === "final" ? d.final_video : d.preview_video;

  root.innerHTML = `
    <div class="studio-card deliv-player-card">
      <div class="studio-card-head">
        <h3>Deliverable Playback</h3>
        <div class="or-actions-row">
          <button type="button" class="btn ${selectedDelivKind === "preview" ? "btn-gold" : "btn-secondary"} btn-xs" id="btn-deliv-preview" ${hasPreview ? "" : "disabled"}>
            Preview 540p ${hasPreview ? `(${d.preview_video.size_mb} MB)` : "(none)"}
          </button>
          <button type="button" class="btn ${selectedDelivKind === "final" ? "btn-gold" : "btn-secondary"} btn-xs" id="btn-deliv-final" ${hasFinal ? "" : "disabled"}>
            Final Master ${hasFinal ? `(${d.final_video.size_mb} MB)` : "(none)"}
          </button>
        </div>
      </div>
      ${
        activeVideo
          ? `<video controls preload="metadata" src="${api.streamUrl(activeVideo.path)}&v=${activeVideo.mtime}"></video>
             <div class="muted mono">${escapeHtml(activeVideo.path)}</div>`
          : `<div class="empty-hint">No rendered MP4 found yet. Click <strong>▶ Preview</strong> or <strong>★ Master</strong> in the top bar to render.</div>`
      }
    </div>

    <div class="qc-grid">
      <div class="studio-card">
        <div class="studio-card-head"><h3>12-Frame Visual QC Sheet</h3></div>
        ${
          d.qc_sheet
            ? `<img class="qc-img" src="${api.streamUrl(d.qc_sheet.path)}&v=${d.qc_sheet.mtime}" alt="Visual QC Contact Sheet" />`
            : `<div class="empty-hint">No visual QC contact sheet generated yet.</div>`
        }
      </div>
      <div class="studio-card">
        <div class="studio-card-head"><h3>Audio QC Spectrogram &amp; Loudness</h3></div>
        ${
          d.audio_qc_sheet
            ? `<img class="qc-img" src="${api.streamUrl(d.audio_qc_sheet.path)}&v=${d.audio_qc_sheet.mtime}" alt="Audio QC Spectrogram" />`
            : `<div class="empty-hint">No audio QC chart generated yet.</div>`
        }
      </div>
    </div>
  `;

  root.querySelector("#btn-deliv-preview")?.addEventListener("click", () => {
    selectedDelivKind = "preview";
    renderDeliverablesView();
  });
  root.querySelector("#btn-deliv-final")?.addEventListener("click", () => {
    selectedDelivKind = "final";
    renderDeliverablesView();
  });
}
