// Right Recipe Inspector (Format, Grading, Audio Audition, Titles, Editorial v2) & YAML Sync

import { api, showToast } from "./api.js";
import { escapeHtml, mutateRecipe, notify, state } from "./state.js";

let playingAuditionUrl = null;

function playAudition(filePath, btn) {
  const audio = document.getElementById("studio-audition-audio");
  if (!audio || !filePath) {
    showToast("Audio file is not available locally for auditioning.", "err");
    return;
  }
  const url = api.streamUrl(filePath);
  if (playingAuditionUrl === url && !audio.paused) {
    audio.pause();
    playingAuditionUrl = null;
    btn.textContent = "▶";
    return;
  }
  document.querySelectorAll(".btn-audition").forEach((b) => (b.textContent = "▶"));
  audio.src = url;
  playingAuditionUrl = url;
  btn.textContent = "■";
  audio.play().catch((err) => showToast(`Audio playback error: ${err.message}`, "err"));
  audio.onended = () => {
    playingAuditionUrl = null;
    btn.textContent = "▶";
  };
}

function makeSelectOptions(items, current, { emptyLabel = null, valueKey = null, labelFn = null } = {}) {
  const out = [];
  if (emptyLabel !== null) {
    out.push(`<option value="" ${!current ? "selected" : ""}>${escapeHtml(emptyLabel)}</option>`);
  }
  let matched = false;
  for (const item of items) {
    const val = valueKey ? item[valueKey] : item;
    const lbl = labelFn ? labelFn(item) : String(val);
    const isSel = String(current || "") === String(val) || (valueKey && String(current || "").replace(/\.\w+$/, "") === String(val));
    if (isSel) matched = true;
    out.push(`<option value="${escapeHtml(val)}" ${isSel ? "selected" : ""}>${escapeHtml(lbl)}</option>`);
  }
  if (current && !matched) {
    out.push(`<option value="${escapeHtml(current)}" selected>${escapeHtml(current)} (custom)</option>`);
  }
  return out.join("");
}

export function renderInspector() {
  const body = document.getElementById("inspector-body");
  if (!body) return;
  if (!state.recipe || !state.meta) {
    body.innerHTML = `<div class="empty-hint">Select a recipe to configure format, color grade, LUT, music, voiceover, and editorial fields.</div>`;
    return;
  }

  const r = state.recipe;
  const m = state.meta;
  const ed = r.editorial || {};
  const hook = ed.hook || {};
  const audience = ed.audience || {};
  const valObj = ed.viewer_value || {};
  const voxSpeed = (typeof r.voiceover === "object" && r.voiceover?.speed) || r.voiceover_speed || 0.93;

  body.innerHTML = `
    <div class="insp-section">
      <div class="insp-section-title">Format &amp; Framing</div>
      <label class="field-label">Preset
        <select class="input input-sm" data-insp="preset">
          ${makeSelectOptions(m.presets || [], r.preset || "cinematic_landscape", { valueKey: "id", labelFn: (p) => p.id })}
        </select>
      </label>
      <div class="form-row-2">
        <label class="field-label">Aspect
          <select class="input input-sm" data-insp="aspect">
            ${makeSelectOptions(["16:9", "9:16", "4:5", "1:1"], r.aspect || "16:9")}
          </select>
        </label>
        <label class="field-label">Max Dur (s)
          <input class="input input-sm mono" type="number" step="1" data-insp-num="max_duration" value="${escapeHtml(r.max_duration ?? 90)}" />
        </label>
      </div>
      <label class="checkbox-row"><input type="checkbox" data-insp-bool="black_bars" ${r.black_bars ? "checked" : ""} /> Cinematic letterbox bars</label>
      <label class="checkbox-row"><input type="checkbox" data-insp-bool="adaptive_color" ${r.adaptive_color !== false ? "checked" : ""} /> Adaptive cross-clip exposure match</label>
      <label class="field-label">Chapter Progress HUD
        <select class="input input-sm" data-insp="progress_hud">
          ${makeSelectOptions(
            ["slots", "counter"],
            typeof r.progress_hud === "object" && r.progress_hud !== null
              ? (r.progress_hud.enabled === false ? "" : (r.progress_hud.style || "slots"))
              : (r.progress_hud === true ? "slots" : (r.progress_hud || "")),
            { emptyLabel: "(Off)" }
          )}
        </select>
      </label>
    </div>

    <div class="insp-section">
      <div class="insp-section-title">Color Grade &amp; Finish</div>
      <label class="field-label">Film Grade
        <select class="input input-sm" data-insp="grade">
          ${makeSelectOptions(m.grades || [], r.grade || "clean_landscape")}
        </select>
      </label>
      <label class="field-label">3D LUT (.cube)
        <select class="input input-sm" data-insp="lut">
          ${makeSelectOptions(["auto", ...(m.luts || [])], r.lut || "", { emptyLabel: "(None — Rec.709 curve only)" })}
        </select>
      </label>
      <div class="form-row-2">
        <label class="field-label">Vignette (0–1)
          <input class="input input-sm mono" type="number" step="0.05" min="0" max="1" data-insp-num="vignette" value="${escapeHtml(r.vignette ?? 0)}" />
        </label>
        <label class="field-label">Film Grain (0–8)
          <input class="input input-sm mono" type="number" step="0.2" min="0" max="8" data-insp-num="film_grain" value="${escapeHtml(r.film_grain ?? 0)}" />
        </label>
      </div>
    </div>

    <div class="insp-section">
      <div class="insp-section-title">3-Layer Sound &amp; Voiceover</div>
      <div class="audition-row">
        <label class="field-label">Background Music
          <select class="input input-sm" id="insp-music-sel" data-insp="music">
            ${makeSelectOptions(m.music || [], r.music || "", { emptyLabel: "(None)", valueKey: "filename", labelFn: (x) => `${x.id} (${x.bpm || "--"} BPM)` })}
          </select>
        </label>
        <button type="button" class="btn btn-secondary btn-xs btn-audition" data-audition="music" title="Audition music track">▶</button>
      </div>
      <div class="audition-row">
        <label class="field-label">Ambient SFX Bed
          <select class="input input-sm" id="insp-sfx-sel" data-insp="sfx">
            ${makeSelectOptions(m.sfx || [], r.sfx || "", { emptyLabel: "(None)", valueKey: "filename", labelFn: (x) => x.id })}
          </select>
        </label>
        <button type="button" class="btn btn-secondary btn-xs btn-audition" data-audition="sfx" title="Audition SFX track">▶</button>
      </div>
      <div class="audition-row">
        <label class="field-label">Voice Reference Sample
          <select class="input input-sm" id="insp-voice-sel" data-insp="voice_sample">
            ${makeSelectOptions(m.voice_samples || [], r.voice_sample || "", { emptyLabel: "(Default voice)", valueKey: "id", labelFn: (x) => x.name })}
          </select>
        </label>
        <button type="button" class="btn btn-secondary btn-xs btn-audition" data-audition="voice" title="Audition voice sample">▶</button>
      </div>
      <label class="field-label">Voiceover Speed (<span id="vox-speed-val" class="mono">${Number(voxSpeed).toFixed(2)}x</span>)
        <input type="range" min="0.80" max="1.15" step="0.01" data-insp-vox-speed value="${Number(voxSpeed).toFixed(2)}" />
      </label>
    </div>

    <div class="insp-section">
      <div class="insp-section-title">Titles &amp; Paths</div>
      <label class="field-label">Title
        <input class="input input-sm" data-insp="title" value="${escapeHtml(r.title || "")}" />
      </label>
      <label class="field-label">Subtitle
        <input class="input input-sm" data-insp="subtitle" value="${escapeHtml(r.subtitle || "")}" />
      </label>
      <label class="field-label">Outro Title
        <input class="input input-sm" data-insp="outro_title" value="${escapeHtml(r.outro_title || "")}" />
      </label>
      <label class="field-label">Outro Subtitle
        <input class="input input-sm" data-insp="outro_subtitle" value="${escapeHtml(r.outro_subtitle || "")}" />
      </label>
      <label class="field-label">Creator Handle
        <input class="input input-sm" data-insp="handle" value="${escapeHtml(r.handle || "")}" placeholder="@your.handle" />
      </label>
      <label class="field-label">Footage Dir
        <input class="input input-sm mono" data-insp="footage_dir" value="${escapeHtml(r.footage_dir || "")}" />
      </label>
      <label class="field-label">Output MP4
        <input class="input input-sm mono" data-insp="output_file" value="${escapeHtml(r.output_file || "")}" />
      </label>
    </div>

    <details class="insp-section">
      <summary class="insp-section-title" style="cursor:pointer;">Editorial Contract (v2)</summary>
      <label class="field-label">Content Pillar
        <select class="input input-sm" data-ed="content_pillar">
          ${makeSelectOptions(m.content_pillars || [], ed.content_pillar || "reflective_local_travel")}
        </select>
      </label>
      <label class="field-label">Primary Audience
        <input class="input input-sm" data-ed="audience.primary" value="${escapeHtml(audience.primary || "")}" />
      </label>
      <label class="field-label">Primary Hook
        <textarea rows="2" data-ed="hook.primary">${escapeHtml(hook.primary || "")}</textarea>
      </label>
      <label class="field-label">Payoff
        <textarea rows="2" data-ed="payoff">${escapeHtml(ed.payoff || "")}</textarea>
      </label>
      <label class="field-label">Viewer Value Type
        <select class="input input-sm" data-ed="viewer_value.type">
          ${makeSelectOptions(m.viewer_value_types || [], valObj.type || "emotional_insight")}
        </select>
      </label>
      <label class="field-label">Target Duration (sec)
        <input class="input input-sm mono" type="number" data-ed-num="target_duration_seconds" value="${escapeHtml(ed.target_duration_seconds ?? 75)}" />
      </label>
    </details>
  `;

  // Bind inspector inputs
  body.querySelectorAll("[data-insp]").forEach((el) => {
    const key = el.dataset.insp;
    const ev = el.tagName === "SELECT" ? "change" : "input";
    el.addEventListener(ev, () => {
      mutateRecipe(
        (rec) => {
          if (key === "lut" && !el.value) rec.lut = null;
          else if (!el.value && ["music", "sfx", "voice_sample", "progress_hud"].includes(key)) delete rec[key];
          else rec[key] = el.value;
        },
        { recordUndo: ev === "change", refreshStoryboard: false }
      );
    });
  });

  body.querySelectorAll("[data-insp-num]").forEach((el) => {
    const key = el.dataset.inspNum;
    el.addEventListener("input", () => {
      const n = parseFloat(el.value);
      if (!Number.isFinite(n)) return;
      mutateRecipe((rec) => {
        rec[key] = n;
      }, { recordUndo: false, refreshStoryboard: false });
    });
  });

  body.querySelectorAll("[data-insp-bool]").forEach((el) => {
    const key = el.dataset.inspBool;
    el.addEventListener("change", () => {
      mutateRecipe((rec) => {
        rec[key] = el.checked;
      }, { refreshStoryboard: false });
    });
  });

  const speedEl = body.querySelector("[data-insp-vox-speed]");
  if (speedEl) {
    speedEl.addEventListener("input", () => {
      const val = Number(parseFloat(speedEl.value).toFixed(2));
      const lbl = document.getElementById("vox-speed-val");
      if (lbl) lbl.textContent = `${val.toFixed(2)}x`;
      mutateRecipe((rec) => {
        rec.voiceover_speed = val;
        if (typeof rec.voiceover === "object" && rec.voiceover !== null) {
          rec.voiceover.speed = val;
        }
      }, { recordUndo: false, refreshStoryboard: false });
    });
  }

  body.querySelectorAll("[data-ed]").forEach((el) => {
    const path = el.dataset.ed.split(".");
    const ev = el.tagName === "SELECT" ? "change" : "input";
    el.addEventListener(ev, () => {
      mutateRecipe((rec) => {
        rec.editorial = rec.editorial || {};
        let cur = rec.editorial;
        for (let i = 0; i < path.length - 1; i++) {
          cur[path[i]] = cur[path[i]] || {};
          cur = cur[path[i]];
        }
        cur[path[path.length - 1]] = el.value;
      }, { recordUndo: ev === "change", refreshStoryboard: false });
    });
  });

  body.querySelectorAll("[data-ed-num]").forEach((el) => {
    const key = el.dataset.edNum;
    el.addEventListener("input", () => {
      const n = parseInt(el.value, 10);
      if (!Number.isFinite(n)) return;
      mutateRecipe((rec) => {
        rec.editorial = rec.editorial || {};
        rec.editorial[key] = n;
      }, { recordUndo: false, refreshStoryboard: false });
    });
  });

  // Inline audio audition buttons
  body.querySelectorAll("[data-audition]").forEach((btn) => {
    btn.addEventListener("click", () => {
      const kind = btn.dataset.audition;
      if (kind === "music") {
        const val = document.getElementById("insp-music-sel").value;
        const found = (m.music || []).find((x) => x.filename === val || x.id === val);
        playAudition(found?.path, btn);
      } else if (kind === "sfx") {
        const val = document.getElementById("insp-sfx-sel").value;
        const found = (m.sfx || []).find((x) => x.filename === val || x.id === val);
        playAudition(found?.path, btn);
      } else if (kind === "voice") {
        const val = document.getElementById("insp-voice-sel").value;
        const found = (m.voice_samples || []).find((x) => x.id === val || x.name === val) || m.voice_samples?.[0];
        playAudition(found?.path, btn);
      }
    });
  });
}

export function syncYamlTextarea() {
  const editor = document.getElementById("yaml-editor");
  if (!editor || document.activeElement === editor) return;
  editor.value = state.rawYaml || "";
}

export function initYamlControls() {
  document.getElementById("btn-yaml-apply")?.addEventListener("click", async () => {
    const editor = document.getElementById("yaml-editor");
    if (!editor || !state.currentPath) return;
    try {
      const res = await api.validateProject({ path: state.currentPath, raw_yaml: editor.value });
      if (!res.recipe) {
        showToast(res.validation?.errors?.[0]?.message || "YAML syntax error", "err");
        state.validation = res.validation;
        notify("validation");
        return;
      }
      state.recipe = res.recipe;
      state.rawYaml = res.raw_yaml;
      state.validation = res.validation;
      state.storyPlan = res.story_plan;
      state.shotMetrics = res.shot_metrics || [];
      state.dirty = true;
      notify("recipe");
      showToast("Applied YAML changes to Storyboard (press Save to write disk).", "ok");
    } catch (err) {
      showToast(`YAML parse failed: ${err.message}`, "err");
    }
  });

  document.getElementById("btn-yaml-reset")?.addEventListener("click", () => {
    const editor = document.getElementById("yaml-editor");
    if (editor) editor.value = state.rawYaml || "";
  });
}
