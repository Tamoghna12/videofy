// Left Rail Footage Picker — NLE Media Bin with Cards/Grid Toggle, Used Badges, Filter Chips & Raw Clip Preview

import { api, showToast } from "./api.js";
import { escapeHtml, mutateRecipe, state } from "./state.js";
import { openRawClipPreviewModal } from "./storyboard.js";

let activeFilter = "all"; // all | unused | video | image
let compactGrid = false;

function getUsedFilenames() {
  const used = new Set();
  for (const shot of state.recipe?.shots || []) {
    if (!shot || typeof shot !== "object") continue;
    if (Array.isArray(shot.clips)) {
      for (const sub of shot.clips) {
        if (sub?.file) used.add(String(sub.file).split(/[\\/]/).pop().toLowerCase());
      }
    } else if (shot.file) {
      used.add(String(shot.file).split(/[\\/]/).pop().toLowerCase());
    }
  }
  return used;
}

export function renderFootagePicker() {
  const grid = document.getElementById("footage-grid");
  const bar = document.getElementById("footage-meta-bar");
  const query = (document.getElementById("footage-search")?.value || "").trim().toLowerCase();
  if (!grid || !bar) return;

  grid.classList.toggle("compact-grid", compactGrid);

  if (!state.currentPath) {
    bar.textContent = "Select a project to inspect footage.";
    grid.innerHTML = `<div class="empty-hint">No footage loaded.</div>`;
    return;
  }

  const all = state.footageItems || [];
  const usedNames = getUsedFilenames();
  const usedCount = all.filter((i) => usedNames.has(i.name.toLowerCase())).length;

  const filtered = all.filter((item) => {
    const isUsed = usedNames.has(item.name.toLowerCase());
    if (activeFilter === "unused" && isUsed) return false;
    if (activeFilter === "video" && item.media_type !== "video") return false;
    if (activeFilter === "image" && item.media_type !== "image") return false;
    if (!query) return true;
    const hay = `${item.name} ${(item.notes || []).join(" ")} ${item.media_type}`.toLowerCase();
    return hay.includes(query);
  });

  bar.textContent = `${filtered.length}/${all.length} clips • ${usedCount} in timeline • ${state.footageCatalogedCount || 0} scored`;

  if (!filtered.length) {
    grid.innerHTML = `<div class="empty-hint">No matching clips for current filter.</div>`;
    return;
  }

  grid.innerHTML = filtered
    .slice(0, 120)
    .map((item) => {
      const isUsed = usedNames.has(item.name.toLowerCase());
      const thumbTs = item.recommended_start > 0 ? item.recommended_start + 0.5 : 0.5;
      const scoreHtml =
        item.selection_score !== null && item.selection_score !== undefined
          ? `<span class="footage-score-badge mono">${item.selection_score.toFixed(1)}</span>`
          : "";
      const usedHtml = isUsed ? `<span class="footage-inuse-badge">IN USE</span>` : "";
      const durHtml =
        item.duration_seconds > 0
          ? `<span class="footage-dur-badge mono">${item.duration_seconds.toFixed(1)}s</span>`
          : `<span class="footage-dur-badge">${escapeHtml(item.media_type.toUpperCase())}</span>`;
      const sizeHtml =
        !compactGrid && item.size_mb > 0
          ? `<span class="footage-size-badge mono">${item.size_mb >= 1000 ? `${(item.size_mb / 1024).toFixed(1)} GB` : `${item.size_mb.toFixed(0)} MB`}</span>`
          : "";
      const notesHtml = compactGrid
        ? ""
        : `<div class="tag-row">
            <span class="tag-chip mono">${item.recommended_start.toFixed(1)}s–${item.recommended_end.toFixed(1)}s</span>
            ${(item.notes || [])
              .slice(0, 3)
              .map((n) => `<span class="tag-chip mood">${escapeHtml(n)}</span>`)
              .join("")}
          </div>`;

      return `
        <div class="footage-card ${isUsed ? "in-use" : ""}">
          <div class="footage-thumb-wrap" data-preview-footage="${escapeHtml(item.path)}" data-rel="${escapeHtml(item.rel_path)}" data-rec-s="${item.recommended_start}" data-rec-e="${item.recommended_end}" title="Click to preview &amp; trim ${escapeHtml(item.name)}">
            <img src="${api.thumbUrl(item.path, thumbTs)}" alt="${escapeHtml(item.name)}" loading="lazy" />
            <div class="footage-thumb-play">▶</div>
            ${scoreHtml}
            ${usedHtml}
            ${sizeHtml}
            ${durHtml}
          </div>
          <div class="footage-card-body">
            <div class="footage-name mono" title="${escapeHtml(item.rel_path)}">${escapeHtml(item.name)}</div>
            ${notesHtml}
            <div class="footage-actions">
              <button type="button" class="btn btn-gold btn-xs" style="flex:1" data-add-footage-shot="${escapeHtml(item.rel_path)}" data-rec-s="${item.recommended_start}" data-rec-e="${item.recommended_end}">+ Shot</button>
              <button type="button" class="btn btn-secondary btn-xs" data-add-footage-broll="${escapeHtml(item.rel_path)}" data-rec-s="${item.recommended_start}" data-rec-e="${item.recommended_end}" title="Append as B-roll clip to selected shot">+ B-Roll</button>
            </div>
          </div>
        </div>
      `;
    })
    .join("");

  grid.querySelectorAll("[data-preview-footage]").forEach((wrap) => {
    wrap.addEventListener("click", () => {
      openRawClipPreviewModal({
        absPath: wrap.dataset.previewFootage,
        relPath: wrap.dataset.rel,
        start: Number(parseFloat(wrap.dataset.recS || "0").toFixed(2)),
        end: Number(parseFloat(wrap.dataset.recE || "5").toFixed(2)),
      });
    });
  });

  grid.querySelectorAll("[data-add-footage-shot]").forEach((btn) => {
    btn.addEventListener("click", () => {
      const rel = btn.dataset.addFootageShot;
      const start = Number(parseFloat(btn.dataset.recS || "0").toFixed(2));
      const end = Math.max(start + 1.5, Number(parseFloat(btn.dataset.recE || "5").toFixed(2)));
      mutateRecipe((r) => {
        r.shots = Array.isArray(r.shots) ? r.shots : [];
        r.shots.push({
          file: rel,
          start,
          end,
          caption: rel.replace(/\.[^.]+$/, ""),
        });
      });
      state.selectedShotIdx = (state.recipe.shots?.length || 1) - 1;
      showToast(`Added ${rel} [${start}s..${end}s] to Storyboard.`, "ok");
    });
  });

  grid.querySelectorAll("[data-add-footage-broll]").forEach((btn) => {
    btn.addEventListener("click", () => {
      const rel = btn.dataset.addFootageBroll;
      const start = Number(parseFloat(btn.dataset.recS || "0").toFixed(2));
      const end = Math.max(start + 1.2, Number(parseFloat(btn.dataset.recE || "4.5").toFixed(2)));
      mutateRecipe((r) => {
        r.shots = Array.isArray(r.shots) ? r.shots : [];
        if (!r.shots.length) {
          r.shots.push({ file: rel, start, end, caption: rel.replace(/\.[^.]+$/, "") });
          return;
        }
        const target = r.shots[state.selectedShotIdx] || r.shots[0];
        if (!Array.isArray(target.clips)) {
          const existing = { file: target.file, start: target.start ?? 0, end: target.end ?? 5 };
          if (target.speed_ramp) existing.speed_ramp = target.speed_ramp;
          delete target.file;
          delete target.start;
          delete target.end;
          delete target.speed_ramp;
          target.clips = [existing];
        }
        target.clips.push({ file: rel, start, end });
      });
      showToast(`Appended ${rel} as B-roll to Shot #${state.selectedShotIdx + 1}.`, "ok");
    });
  });
}

export function initFootagePickerControls() {
  document.getElementById("btn-footage-layout")?.addEventListener("click", (e) => {
    compactGrid = !compactGrid;
    e.currentTarget.textContent = compactGrid ? "▤" : "▦";
    e.currentTarget.title = compactGrid ? "Switch to Large Cards" : "Switch to 2-Col Grid";
    renderFootagePicker();
  });

  document.getElementById("btn-footage-refresh")?.addEventListener("click", async () => {
    await refreshFootage({ showFeedback: true });
  });

  document.querySelectorAll("[data-footage-filter]").forEach((chip) => {
    chip.addEventListener("click", () => {
      activeFilter = chip.dataset.footageFilter || "all";
      document.querySelectorAll("[data-footage-filter]").forEach((c) => c.classList.toggle("active", c === chip));
      renderFootagePicker();
    });
  });
}

export async function refreshFootage({ showFeedback = false } = {}) {
  if (!state.currentPath) return;
  try {
    const res = await api.listFootage(state.currentPath);
    state.footageItems = res.items || [];
    state.footageCatalogedCount = res.cataloged_count || 0;
    renderFootagePicker();
    if (showFeedback) showToast(`Refreshed ${state.footageItems.length} footage items.`, "ok");
  } catch (err) {
    if (showFeedback) showToast(`Footage refresh failed: ${err.message}`, "err");
    console.warn("Could not load footage:", err);
  }
}
