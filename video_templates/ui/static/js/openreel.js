// First-Class OpenReel Desktop Studio Integration (Status Pill, Launcher, Live Timeline & Diff Sync)

import { api, showToast } from "./api.js";
import { escapeHtml, notify, state } from "./state.js";

let launchPollTimer = null;

export function updateOpenReelHeaderPill() {
  const pill = document.getElementById("pill-openreel");
  const text = document.getElementById("pill-openreel-text");
  if (!pill || !text) return;

  const orState = state.openreel;
  if (!orState) {
    pill.className = "status-pill neutral";
    text.textContent = "OpenReel: Checking…";
    return;
  }
  if (orState.connected) {
    const projName = orState.project?.name || "Connected";
    pill.className = "status-pill cyan";
    text.textContent = `OpenReel: ${projName.slice(0, 28)}`;
  } else {
    pill.className = "status-pill warn";
    text.textContent = "OpenReel: Offline";
  }
}

export async function refreshOpenReelStatus({ silent = false } = {}) {
  try {
    state.openreel = await api.openreelStatus(state.currentPath);
    updateOpenReelHeaderPill();
    renderOpenReelWorkspace();
    if (!silent && state.openreel.connected) {
      showToast(`Connected to OpenReel Desktop (${state.openreel.project?.name || "Active project"})`, "ok");
    }
  } catch (err) {
    if (!silent) showToast(`OpenReel status probe failed: ${err.message}`, "err");
  }
}

function renderTimelineTracks(orState) {
  const tracks = orState.tracks || [];
  const total = Math.max(1, Number(orState.timeline_duration || 1));
  if (!tracks.length) {
    return `<div class="muted">No tracks reported by OpenReel Desktop yet. Push a rough cut to populate the timeline.</div>`;
  }
  return `<div class="or-tracks-box">${tracks
    .map((tr) => {
      const kind = tr.type === "audio" ? "audio" : "video";
      const bars = (tr.clips || [])
        .map((c) => {
          const leftPct = Math.max(0, (c.start_sec / total) * 100);
          const widthPct = Math.max(1.2, (c.duration_sec / total) * 100);
          const lbl = c.source_file || c.media_name;
          const tip = `${lbl} • ${c.start_sec.toFixed(2)}s–${c.end_sec.toFixed(2)}s (${c.duration_sec.toFixed(2)}s)${c.caption ? ` — ${c.caption}` : ""}`;
          return `<div class="or-clip-bar ${kind}" style="left:${leftPct.toFixed(2)}%;width:${widthPct.toFixed(2)}%;" title="${escapeHtml(tip)}">${escapeHtml(lbl)}</div>`;
        })
        .join("");
      return `
        <div class="or-track-row">
          <div class="or-track-label">${escapeHtml(tr.name)} <span class="muted">(${tr.clip_count})</span></div>
          <div class="or-track-lane">${bars}</div>
        </div>
      `;
    })
    .join("")}</div>`;
}

function renderSyncDiffTable(diff) {
  if (!diff) {
    return `<div class="muted">Click <strong>Inspect Live Sync Diff</strong> after trimming or reordering clips in OpenReel Desktop to preview exact changes before syncing back into Videofy.</div>`;
  }
  const s = diff.summary || {};
  const rowsHtml = (diff.rows || [])
    .map((row) => {
      const cls = String(row.status || "unchanged").replace("+", "-");
      const oldWin = row.old_start !== null ? `${row.old_start.toFixed(2)}s–${row.old_end.toFixed(2)}s` : "—";
      const newWin = row.new_start !== null ? `${row.new_start.toFixed(2)}s–${row.new_end.toFixed(2)}s` : "(removed)";
      const delta = Number(row.delta_seconds || 0);
      const deltaStr = `${delta >= 0 ? "+" : ""}${delta.toFixed(2)}s`;
      return `
        <tr>
          <td class="mono">${row.position >= 0 ? `#${row.position + 1}` : "—"}</td>
          <td class="mono">${escapeHtml(row.file)}</td>
          <td>${escapeHtml(row.place || row.caption || "")}</td>
          <td class="mono">${oldWin}</td>
          <td class="mono">${newWin}</td>
          <td class="mono">${deltaStr}</td>
          <td><span class="diff-badge ${escapeHtml(cls)}">${escapeHtml(row.status)}</span></td>
        </tr>
      `;
    })
    .join("");

  return `
    <div class="beat-kpis" style="margin-bottom:8px;">
      <div class="kpi-item"><span>OpenReel Clips</span><strong class="mono">${s.total_openreel_clips || 0}</strong></div>
      <div class="kpi-item"><span>Trimmed</span><strong class="mono gold">${s.trimmed || 0}</strong></div>
      <div class="kpi-item"><span>Reordered</span><strong class="mono">${s.reordered || 0}</strong></div>
      <div class="kpi-item"><span>Unchanged</span><strong class="mono">${s.unchanged || 0}</strong></div>
      <div class="kpi-item"><span>Removed</span><strong class="mono">${s.removed || 0}</strong></div>
    </div>
    <div style="overflow-x:auto;">
      <table class="diff-table">
        <thead>
          <tr><th>Pos</th><th>Source Clip</th><th>Scene</th><th>Videofy Window</th><th>OpenReel Window</th><th>Delta</th><th>Status</th></tr>
        </thead>
        <tbody>${rowsHtml}</tbody>
      </table>
    </div>
    <div class="or-actions-row" style="margin-top:10px;">
      <button type="button" class="btn btn-gold btn-sm" id="btn-or-apply-storyboard">↓ Pull into Storyboard (Preview &amp; Save)</button>
      <button type="button" class="btn btn-secondary btn-sm" id="btn-or-apply-synced">Save .synced.yaml</button>
      <button type="button" class="btn btn-cyan btn-sm" id="btn-or-apply-inplace">Overwrite Recipe In-Place (.bak)</button>
    </div>
  `;
}

export function renderOpenReelWorkspace(onEnqueueJob = null) {
  const root = document.getElementById("openreel-workspace");
  if (!root) return;
  if (!state.currentPath || !state.recipe) {
    root.innerHTML = `<div class="empty-hint">Open a project recipe on the left to manage OpenReel Desktop rough-cut staging, live timeline inspection, and round-trip sync.</div>`;
    return;
  }

  const orState = state.openreel || { connected: false, staged_manifest: { exists: false }, tracks: [] };
  const staged = orState.staged_manifest || { exists: false };
  const proj = orState.project || {};

  root.innerHTML = `
    <div class="or-grid-top">
      <div class="studio-card">
        <div class="studio-card-head">
          <h3>OpenReel Desktop MCP Connection</h3>
          <span class="status-pill ${orState.connected ? "cyan" : "warn"}">
            <span class="dot"></span>${orState.connected ? "LIVE" : "OFFLINE"}
          </span>
        </div>
        ${
          orState.connected
            ? `<div class="muted">Active Project: <strong style="color:var(--text-primary);">${escapeHtml(proj.name || "Untitled")}</strong> (${proj.width || 1920}×${proj.height || 1080} @ ${proj.fps || 24}fps • ${Number(orState.timeline_duration || 0).toFixed(1)}s)</div>`
            : `<div class="muted">${escapeHtml(orState.error || "OpenReel Desktop MCP listener not detected.")}</div>
               <div class="muted">Installed binary: <span class="mono">${escapeHtml(orState.executable || "Not detected")}</span></div>`
        }
        <div class="or-actions-row">
          <button type="button" class="btn btn-cyan btn-sm" id="btn-or-launch" ${orState.executable ? "" : "disabled"}>⚡ Launch OpenReel (Local Fetch Enabled)</button>
          <button type="button" class="btn btn-secondary btn-sm" id="btn-or-refresh">↻ Refresh MCP</button>
        </div>
      </div>

      <div class="studio-card">
        <div class="studio-card-head">
          <h3>Staged 1080p Rough-Cut Bundle</h3>
          <span class="status-pill ${staged.exists ? (staged.has_full_provenance ? "ok" : "warn") : "neutral"}">
            <span class="dot"></span>${staged.exists ? (staged.has_full_provenance ? "PROVENANCE READY" : "LEGACY MANIFEST") : "NOT STAGED"}
          </span>
        </div>
        ${
          staged.exists
            ? `<div class="muted">${staged.segment_count} clip(s) • ${Number(staged.duration_seconds || 0).toFixed(1)}s • Stems: ${escapeHtml((staged.stems || []).join(", ") || "none")} • SRT: ${staged.has_subtitles ? "yes" : "no"}</div>
               <div class="muted mono" style="font-size:11px;word-break:break-all;">${escapeHtml(staged.path)}</div>`
            : `<div class="muted">No staged <code>*_openreel/openreel_manifest.json</code> found for this recipe yet. Stage once to populate full 1:1 shot provenance.</div>`
        }
        <div class="or-actions-row">
          <button type="button" class="btn btn-secondary btn-sm" id="btn-or-stage">1. Stage 1080p Bundle</button>
          <button type="button" class="btn btn-cyan btn-sm" id="btn-or-push-staged" ${staged.exists && orState.connected ? "" : "disabled"}>2. Instant Push Staged (~2s)</button>
          <button type="button" class="btn btn-gold btn-sm" id="btn-or-stage-and-push" ${orState.connected ? "" : "disabled"}>Stage + Push to OpenReel</button>
        </div>
      </div>
    </div>

    <div class="studio-card">
      <div class="studio-card-head">
        <h3>Live OpenReel Multi-Track Timeline</h3>
        <span class="muted mono">${(orState.tracks || []).length} track(s) • ${Number(orState.timeline_duration || 0).toFixed(1)}s</span>
      </div>
      ${renderTimelineTracks(orState)}
    </div>

    <div class="studio-card">
      <div class="studio-card-head">
        <h3>Round-Trip Sync (OpenReel Desktop → Videofy Storyboard)</h3>
        <button type="button" class="btn btn-gold btn-sm" id="btn-or-diff" ${staged.exists && orState.connected ? "" : "disabled"}>⇄ Inspect Live Sync Diff</button>
      </div>
      ${renderSyncDiffTable(state.openreelDiff)}
    </div>
  `;

  root.querySelector("#btn-or-refresh")?.addEventListener("click", () => refreshOpenReelStatus({ silent: false }));

  root.querySelector("#btn-or-launch")?.addEventListener("click", async () => {
    try {
      const res = await api.openreelLaunch();
      showToast(`Launched OpenReel Desktop (PID ${res.pid}). Waiting for MCP…`, "ok", 5000);
      if (launchPollTimer) window.clearInterval(launchPollTimer);
      let attempts = 0;
      launchPollTimer = window.setInterval(async () => {
        attempts += 1;
        await refreshOpenReelStatus({ silent: true });
        if (state.openreel?.connected || attempts >= 15) {
          window.clearInterval(launchPollTimer);
          launchPollTimer = null;
          if (state.openreel?.connected) showToast("OpenReel Desktop MCP is online!", "ok");
        }
      }, 2000);
    } catch (err) {
      showToast(`Could not launch OpenReel: ${err.message}`, "err");
    }
  });

  root.querySelector("#btn-or-stage")?.addEventListener("click", () => {
    window.dispatchEvent(new CustomEvent("videofy:enqueue-job", { detail: { action: "openreel_stage" } }));
  });

  root.querySelector("#btn-or-stage-and-push")?.addEventListener("click", () => {
    window.dispatchEvent(new CustomEvent("videofy:enqueue-job", { detail: { action: "openreel" } }));
  });

  root.querySelector("#btn-or-push-staged")?.addEventListener("click", async (e) => {
    const btn = e.currentTarget;
    btn.disabled = true;
    btn.textContent = "Pushing…";
    try {
      const res = await api.openreelPushStaged(state.currentPath);
      const r = res.result || {};
      showToast(
        `Pushed '${r.project_name}' → ${r.video_clips} clips, ${r.audio_tracks} audio tracks, subtitles=${r.subtitles_imported}`,
        "ok",
        5000
      );
      await refreshOpenReelStatus({ silent: true });
    } catch (err) {
      showToast(`Push failed: ${err.message}`, "err", 5500);
    } finally {
      btn.disabled = false;
      renderOpenReelWorkspace(onEnqueueJob);
    }
  });

  root.querySelector("#btn-or-diff")?.addEventListener("click", async (e) => {
    const btn = e.currentTarget;
    btn.disabled = true;
    btn.textContent = "Comparing…";
    try {
      state.openreelDiff = await api.openreelSyncPreview(state.currentPath);
      renderOpenReelWorkspace(onEnqueueJob);
      showToast(
        `Diff ready: ${state.openreelDiff.summary.trimmed} trimmed, ${state.openreelDiff.summary.reordered} reordered`,
        "ok"
      );
    } catch (err) {
      showToast(`Sync diff failed: ${err.message}`, "err", 5500);
      btn.disabled = false;
      btn.textContent = "⇄ Inspect Live Sync Diff";
    }
  });

  async function doApplySync(mode) {
    try {
      const res = await api.openreelSyncApply(state.currentPath, mode);
      state.recipe = res.recipe;
      state.rawYaml = res.raw_yaml;
      state.validation = res.validation;
      state.storyPlan = res.story_plan;
      state.shotMetrics = res.shot_metrics || [];
      state.dirty = mode === "storyboard";
      notify("recipe");
      if (mode === "storyboard") {
        showToast("Pulled OpenReel edits into Storyboard! Review and press Ctrl+S to save.", "ok", 5000);
      } else if (mode === "synced_yaml") {
        showToast(`Saved synced recipe to ${res.project_yaml}`, "ok", 5000);
      } else {
        showToast(`Updated recipe in-place (backup: ${res.backup_yaml})`, "ok", 5000);
      }
    } catch (err) {
      showToast(`Sync apply failed: ${err.message}`, "err");
    }
  }

  root.querySelector("#btn-or-apply-storyboard")?.addEventListener("click", () => doApplySync("storyboard"));
  root.querySelector("#btn-or-apply-synced")?.addEventListener("click", () => doApplySync("synced_yaml"));
  root.querySelector("#btn-or-apply-inplace")?.addEventListener("click", () => doApplySync("in_place"));
}
