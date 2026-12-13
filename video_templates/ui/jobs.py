"""Subprocess-isolated studio job runner with FIFO queuing and SSE log streaming."""

from __future__ import annotations

import asyncio
import os
import re
import subprocess  # nosec B404
import sys
import threading
import time
import uuid
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, AsyncIterator


_CATALOG_RE = re.compile(r"\[Catalog\s+(\d+)/(\d+)\]\s*(.*)")
_VOICEOVER_RE = re.compile(r"\[Voiceover\s+(\d+)/(\d+)\]\s*(.*)")
_CACHE_RE = re.compile(r"Segment reuse\s*:\s*(\d+)\s*hit\(s\),\s*(\d+)\s*regenerated")
_AUDIO_QC_RE = re.compile(r"\[Audio QC\]\s*Score:\s*(\d+)/100\s*\(([^)]+)\)")


@dataclass
class StudioJob:
    id: str
    kind: str
    label: str
    command: list[str]
    project_path: str | None = None
    status: str = "queued"  # queued | running | succeeded | failed | cancelled
    created_at: float = field(default_factory=time.time)
    started_at: float | None = None
    finished_at: float | None = None
    exit_code: int | None = None
    logs: list[str] = field(default_factory=list)
    progress: dict[str, Any] = field(default_factory=dict)

    def as_dict(self, *, include_logs: bool = False) -> dict[str, Any]:
        payload: dict[str, Any] = {
            "id": self.id,
            "kind": self.kind,
            "label": self.label,
            "project_path": self.project_path,
            "status": self.status,
            "created_at": self.created_at,
            "started_at": self.started_at,
            "finished_at": self.finished_at,
            "exit_code": self.exit_code,
            "progress": dict(self.progress),
            "log_count": len(self.logs),
        }
        if include_logs:
            payload["logs"] = list(self.logs[-400:])
        return payload


def _parse_progress_line(line: str, progress: dict[str, Any]) -> None:
    m_cat = _CATALOG_RE.search(line)
    if m_cat:
        done, total, item = int(m_cat.group(1)), int(m_cat.group(2)), m_cat.group(3).strip()
        progress.update({"stage": "catalog", "done": done, "total": total, "detail": item})
        return
    m_vox = _VOICEOVER_RE.search(line)
    if m_vox:
        done, total, item = int(m_vox.group(1)), int(m_vox.group(2)), m_vox.group(3).strip()
        progress.update({"stage": "voiceover", "done": done, "total": total, "detail": item})
        return
    m_cache = _CACHE_RE.search(line)
    if m_cache:
        progress.update({"cache_hits": int(m_cache.group(1)), "cache_misses": int(m_cache.group(2))})
        return
    m_aqc = _AUDIO_QC_RE.search(line)
    if m_aqc:
        progress.update({"audio_qc_score": int(m_aqc.group(1)), "audio_qc_verdict": m_aqc.group(2)})


class JobManager:
    """Runs studio CLI actions sequentially in isolated subprocesses and streams logs via SSE."""

    def __init__(self, *, cwd: Path, max_history: int = 40) -> None:
        self.cwd = Path(cwd).resolve()
        self.max_history = max_history
        self._lock = threading.Lock()
        self._jobs: dict[str, StudioJob] = {}
        self._order: list[str] = []
        self._queue: list[str] = []
        self._active_proc: subprocess.Popen[str] | None = None
        self._active_job_id: str | None = None
        self._worker_running = False
        self._cond = threading.Condition(self._lock)

    def list_jobs(self) -> list[dict[str, Any]]:
        with self._lock:
            return [self._jobs[jid].as_dict(include_logs=False) for jid in reversed(self._order)]

    def get_job(self, job_id: str) -> StudioJob | None:
        with self._lock:
            return self._jobs.get(job_id)

    def enqueue(
        self,
        *,
        kind: str,
        label: str,
        cli_args: list[str],
        project_path: str | None = None,
        command_override: list[str] | None = None,
    ) -> StudioJob:
        cmd = list(command_override) if command_override is not None else [sys.executable, "-m", "video_templates", *cli_args]
        job = StudioJob(
            id=uuid.uuid4().hex[:12],
            kind=kind,
            label=label,
            command=cmd,
            project_path=project_path,
        )
        with self._lock:
            self._jobs[job.id] = job
            self._order.append(job.id)
            while len(self._order) > self.max_history:
                old_id = self._order.pop(0)
                if old_id != self._active_job_id and old_id not in self._queue:
                    self._jobs.pop(old_id, None)
            self._queue.append(job.id)
            if not self._worker_running:
                self._worker_running = True
                t = threading.Thread(target=self._worker_loop, name="videofy-ui-job-worker", daemon=True)
                t.start()
            self._cond.notify_all()
        return job

    def cancel(self, job_id: str) -> StudioJob | None:
        with self._lock:
            job = self._jobs.get(job_id)
            if job is None:
                return None
            if job.status == "queued":
                if job_id in self._queue:
                    self._queue.remove(job_id)
                job.status = "cancelled"
                job.finished_at = time.time()
                job.logs.append("[Studio] Job cancelled before start.")
                self._cond.notify_all()
                return job
            if job.status == "running" and self._active_job_id == job_id and self._active_proc is not None:
                job.status = "cancelled"
                job.logs.append("[Studio] Cancelling active subprocess...")
                try:
                    self._active_proc.terminate()
                except Exception:
                    pass
                self._cond.notify_all()
                return job
            return job

    def _worker_loop(self) -> None:
        while True:
            with self._lock:
                if not self._queue:
                    self._worker_running = False
                    self._active_job_id = None
                    self._active_proc = None
                    self._cond.notify_all()
                    return
                next_id = self._queue.pop(0)
                job = self._jobs.get(next_id)
                if job is None or job.status == "cancelled":
                    continue
                job.status = "running"
                job.started_at = time.time()
                self._active_job_id = job.id
                self._cond.notify_all()

            env = os.environ.copy()
            env["PYTHONUNBUFFERED"] = "1"
            env["PYTHONIOENCODING"] = "utf-8"

            try:
                proc = subprocess.Popen(
                    job.command,
                    cwd=str(self.cwd),
                    stdout=subprocess.PIPE,
                    stderr=subprocess.STDOUT,
                    text=True,
                    encoding="utf-8",
                    errors="replace",
                    bufsize=1,
                    env=env,
                )
                with self._lock:
                    self._active_proc = proc
                    self._cond.notify_all()

                assert proc.stdout is not None
                for raw_line in proc.stdout:
                    clean = raw_line.rstrip("\r\n")
                    with self._lock:
                        job.logs.append(clean)
                        if len(job.logs) > 2000:
                            del job.logs[:400]
                        _parse_progress_line(clean, job.progress)
                        self._cond.notify_all()

                rc = proc.wait()
                with self._lock:
                    job.exit_code = rc
                    job.finished_at = time.time()
                    if job.status != "cancelled":
                        job.status = "succeeded" if rc == 0 else "failed"
                    self._active_proc = None
                    self._active_job_id = None
                    self._cond.notify_all()
            except Exception as exc:
                with self._lock:
                    job.logs.append(f"[Studio] Subprocess execution error: {exc}")
                    job.exit_code = 1
                    job.finished_at = time.time()
                    if job.status != "cancelled":
                        job.status = "failed"
                    self._active_proc = None
                    self._active_job_id = None
                    self._cond.notify_all()

    async def stream_events(self, job_id: str) -> AsyncIterator[dict[str, Any]]:
        """Yield structured status/log updates until the job reaches a terminal state."""
        cursor = 0
        last_status = None
        last_progress: dict[str, Any] = {}
        while True:
            job = self.get_job(job_id)
            if job is None:
                yield {"event": "error", "data": {"message": f"Unknown job: {job_id}"}}
                return

            with self._lock:
                status = job.status
                progress = dict(job.progress)
                new_lines = job.logs[cursor:]
                cursor = len(job.logs)
                snapshot = job.as_dict(include_logs=False)

            if status != last_status or progress != last_progress:
                last_status = status
                last_progress = progress
                yield {"event": "status", "data": snapshot}

            for line in new_lines:
                yield {"event": "log", "data": {"line": line}}

            if status in {"succeeded", "failed", "cancelled"}:
                yield {"event": "done", "data": snapshot}
                return

            await asyncio.sleep(0.15)
