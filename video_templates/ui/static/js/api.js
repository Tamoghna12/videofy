// Videofy Studio API & SSE Client

const bootEl = document.getElementById("videofy-boot");
export const BOOT = bootEl ? JSON.parse(bootEl.textContent || "{}") : {};

async function request(url, { method = "GET", body = undefined } = {}) {
  const headers = {};
  if (method !== "GET" && method !== "HEAD") {
    headers["X-Videofy-Token"] = BOOT.token || "";
  }
  if (body !== undefined) {
    headers["Content-Type"] = "application/json";
  }
  const resp = await fetch(url, {
    method,
    headers,
    body: body !== undefined ? JSON.stringify(body) : undefined,
  });
  const text = await resp.text();
  let data = null;
  try {
    data = text ? JSON.parse(text) : null;
  } catch {
    data = { detail: text };
  }
  if (!resp.ok) {
    throw new Error((data && data.detail) || `HTTP ${resp.status}`);
  }
  return data;
}

export const api = {
  getMeta: () => request("/api/meta"),
  getDoctor: () => request("/api/doctor"),
  listProjects: () => request("/api/projects"),
  loadProject: (path) => request(`/api/projects/load?path=${encodeURIComponent(path)}`),
  createProject: (payload) => request("/api/projects/create", { method: "POST", body: payload }),
  validateProject: (payload) => request("/api/projects/validate", { method: "POST", body: payload }),
  saveProject: (payload) => request("/api/projects/save", { method: "POST", body: payload }),
  listFootage: (projectPath) => request(`/api/footage/list?project=${encodeURIComponent(projectPath)}`),

  listJobs: () => request("/api/jobs"),
  enqueueJob: (action, project, extra = {}) =>
    request("/api/jobs", { method: "POST", body: { action, project, ...extra } }),
  cancelJob: (jobId) => request(`/api/jobs/${encodeURIComponent(jobId)}/cancel`, { method: "POST" }),

  openreelStatus: (projectPath) =>
    request(projectPath ? `/api/openreel/status?project=${encodeURIComponent(projectPath)}` : "/api/openreel/status"),
  openreelLaunch: () => request("/api/openreel/launch", { method: "POST" }),
  openreelPushStaged: (projectPath, projectName = null) =>
    request("/api/openreel/push-staged", {
      method: "POST",
      body: { project: projectPath, project_name: projectName },
    }),
  openreelSyncPreview: (projectPath) =>
    request("/api/openreel/sync-preview", { method: "POST", body: { project: projectPath } }),
  openreelSyncApply: (projectPath, mode = "storyboard") =>
    request("/api/openreel/sync-apply", { method: "POST", body: { project: projectPath, mode } }),

  thumbUrl: (path, t = 0.5) =>
    `/api/media/thumb?path=${encodeURIComponent(path)}&t=${encodeURIComponent(String(t))}`,
  streamUrl: (path) => `/api/media/stream?path=${encodeURIComponent(path)}`,

  subscribeJob: (jobId, handlers) => {
    const es = new EventSource(`/api/jobs/${encodeURIComponent(jobId)}/stream`);
    es.addEventListener("status", (e) => handlers.onStatus?.(JSON.parse(e.data)));
    es.addEventListener("log", (e) => handlers.onLog?.(JSON.parse(e.data).line));
    es.addEventListener("done", (e) => {
      handlers.onDone?.(JSON.parse(e.data));
      es.close();
    });
    es.addEventListener("error", () => {
      handlers.onError?.();
      es.close();
    });
    return es;
  },
};

export function showToast(message, kind = "info", durationMs = 3600) {
  const stack = document.getElementById("toast-stack");
  if (!stack) return;
  const el = document.createElement("div");
  el.className = `toast ${kind}`;
  el.textContent = message;
  stack.appendChild(el);
  window.setTimeout(() => el.remove(), durationMs);
}
