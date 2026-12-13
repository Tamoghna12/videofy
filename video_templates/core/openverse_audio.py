"""Openverse public REST API client for curated CC0/CC-BY real-world audio & SFX.

Fetches genuine recorded sound effects and ambient field audio via the official
Openverse Audio Search API (``https://api.openverse.org/v1/audio/``), screens
candidates with ``audio_qc.analyze_audio_track`` so broken/clipping/muddy files
are rejected automatically, and emits structured attribution metadata.
"""

from __future__ import annotations

import json
import os
import shutil
import subprocess
import tempfile
import urllib.parse
import urllib.request
from pathlib import Path
from typing import Any, Callable

from video_templates.core.audio_qc import analyze_audio_track
from video_templates.core.downloads import secure_download

OPENVERSE_AUDIO_ENDPOINT = "https://api.openverse.org/v1/audio/"
DEFAULT_USER_AGENT = "Videofy/1.0 (+local video audio engine)"

ALLOWED_OPENVERSE_AUDIO_HOSTS = frozenset(
    {
        "api.openverse.org",
        "cdn.freesound.org",
        "freesound.org",
        "upload.wikimedia.org",
        "archive.org",
        "ia800100.us.archive.org",
        "ia600100.us.archive.org",
    }
)


def _format_attribution(item: dict[str, Any]) -> str:
    """Build clean attribution string matching CC requirements."""
    if item.get("attribution"):
        return str(item["attribution"]).strip()
    title = str(item.get("title") or "Untitled Audio").strip()
    creator = str(item.get("creator") or "Unknown Creator").strip()
    lic = str(item.get("license") or "cc0").upper()
    ver = str(item.get("license_version") or "").strip()
    lic_label = f"{lic} {ver}".strip()
    return f'"{title}" by {creator} ({lic_label}) via Openverse'


def _normalize_candidate(raw: dict[str, Any]) -> dict[str, Any]:
    """Convert raw Openverse JSON record to a normalized Videofy candidate dict."""
    duration_ms = raw.get("duration")
    duration_s = float(duration_ms) / 1000.0 if isinstance(duration_ms, (int, float)) and duration_ms > 0 else 0.0
    tags = []
    for tag in raw.get("tags") or []:
        if isinstance(tag, dict) and tag.get("name"):
            tags.append(str(tag["name"]))
        elif isinstance(tag, str):
            tags.append(tag)
    return {
        "id": str(raw.get("id") or ""),
        "title": str(raw.get("title") or "Untitled"),
        "url": str(raw.get("url") or ""),
        "duration_s": round(duration_s, 3),
        "license": str(raw.get("license") or "").lower(),
        "license_version": str(raw.get("license_version") or ""),
        "creator": str(raw.get("creator") or "Unknown"),
        "creator_url": str(raw.get("creator_url") or ""),
        "foreign_landing_url": str(raw.get("foreign_landing_url") or ""),
        "source": str(raw.get("source") or "openverse"),
        "category": str(raw.get("category") or ""),
        "filesize": int(raw.get("filesize") or 0),
        "bit_rate": int(raw.get("bit_rate") or 0),
        "sample_rate": int(raw.get("sample_rate") or 0),
        "tags": tags,
        "attribution": _format_attribution(raw),
    }


def search_openverse_audio(
    query: str,
    *,
    license: str = "cc0,by",
    category: str | None = None,
    page_size: int = 8,
    timeout: float = 20.0,
    bearer_token: str | None = None,
    opener: Callable[..., Any] | None = None,
) -> list[dict[str, Any]]:
    """Query Openverse Audio Search API and return normalized audio candidates."""
    params: dict[str, Any] = {
        "q": str(query).strip(),
        "license": str(license).strip(),
        "page_size": max(1, min(20, int(page_size))),
        "mature": "false",
    }
    if category:
        params["category"] = str(category).strip()

    url = f"{OPENVERSE_AUDIO_ENDPOINT}?{urllib.parse.urlencode(params)}"
    headers = {
        "User-Agent": os.environ.get("VIDEOFY_HTTP_USER_AGENT", DEFAULT_USER_AGENT),
        "Accept": "application/json",
    }
    token = bearer_token or os.environ.get("OPENVERSE_ACCESS_TOKEN")
    if token:
        headers["Authorization"] = f"Bearer {token}"

    req = urllib.request.Request(url, headers=headers)
    open_fn = opener or urllib.request.urlopen
    with open_fn(req, timeout=timeout) as resp:
        payload = json.loads(resp.read().decode("utf-8"))

    results = payload.get("results") or []
    candidates = [_normalize_candidate(item) for item in results if isinstance(item, dict) and item.get("url")]
    return candidates


def rank_openverse_candidates(
    candidates: list[dict[str, Any]],
    *,
    target_duration_s: float | None = None,
    min_duration_s: float | None = None,
    max_duration_s: float | None = None,
    prefer_cc0: bool = True,
) -> list[dict[str, Any]]:
    """Filter and score Openverse candidates for duration fit, license openness, and CDN trust."""
    scored: list[tuple[float, dict[str, Any]]] = []
    for cand in candidates:
        url = cand.get("url", "")
        parsed = urllib.parse.urlparse(url)
        host = (parsed.hostname or "").lower()
        if parsed.scheme != "https" or not host:
            continue

        dur = float(cand.get("duration_s") or 0.0)
        if min_duration_s is not None and dur > 0.0 and dur < float(min_duration_s):
            continue
        if max_duration_s is not None and dur > 0.0 and dur > float(max_duration_s):
            continue

        score = 0.0
        lic = str(cand.get("license") or "").lower()
        if prefer_cc0 and lic == "cc0":
            score += 35.0
        elif lic == "by":
            score += 18.0

        if any(host == h or host.endswith(f".{h}") for h in ALLOWED_OPENVERSE_AUDIO_HOSTS):
            score += 20.0

        if target_duration_s is not None and dur > 0.0:
            diff = abs(dur - float(target_duration_s))
            score += max(0.0, 25.0 - min(25.0, diff * 4.0))

        sr = int(cand.get("sample_rate") or 0)
        if sr >= 44100:
            score += 8.0

        scored.append((score, cand))

    scored.sort(key=lambda item: item[0], reverse=True)
    return [cand for _, cand in scored]


def _transcode_audio_to_target(src_path: Path, dst_path: Path, *, max_trim_s: float | None = None) -> None:
    """Conform downloaded recording to clean 48 kHz stereo MP3/WAV with sub-bass rumble removed."""
    dst_path.parent.mkdir(parents=True, exist_ok=True)
    tmp_out = dst_path.with_suffix(f".partial{dst_path.suffix}")
    af_parts = ["highpass=f=45", "aresample=48000", "aformat=channel_layouts=stereo"]
    cmd = ["ffmpeg", "-y", "-nostdin", "-v", "error", "-i", str(src_path)]
    if max_trim_s is not None and float(max_trim_s) > 0.2:
        cmd.extend(["-t", f"{float(max_trim_s):.3f}"])
    cmd.extend(["-af", ",".join(af_parts)])
    if dst_path.suffix.lower() == ".mp3":
        cmd.extend(["-c:a", "libmp3lame", "-b:a", "320k"])
    else:
        cmd.extend(["-c:a", "pcm_s16le"])
    cmd.append(str(tmp_out))

    try:
        res = subprocess.run(cmd, capture_output=True, text=True, encoding="utf-8", errors="replace", timeout=90)
        if res.returncode != 0:
            raise RuntimeError(f"FFmpeg audio conform failed ({res.returncode}): {res.stderr.strip()}")
        tmp_out.replace(dst_path)
    finally:
        tmp_out.unlink(missing_ok=True)


def fetch_verified_openverse_audio(
    query: str,
    output_path: str | Path,
    *,
    license: str = "cc0,by",
    target_duration_s: float | None = None,
    min_duration_s: float | None = None,
    max_duration_s: float | None = None,
    max_trim_s: float | None = None,
    page_size: int = 8,
    require_clean_qc: bool = True,
    allowed_hosts: frozenset[str] | set[str] | None = None,
    search_fn: Callable[..., list[dict[str, Any]]] | None = None,
    download_fn: Callable[..., Path] | None = None,
) -> dict[str, Any]:
    """Search Openverse, download top viable candidate, transcode to 48 kHz, and QC-screen it.

    Raises ``RuntimeError`` if no candidate satisfies the criteria and QC thresholds.
    """
    out = Path(output_path)
    search_impl = search_fn or search_openverse_audio
    download_impl = download_fn or secure_download
    host_allowlist = allowed_hosts if allowed_hosts is not None else ALLOWED_OPENVERSE_AUDIO_HOSTS

    raw_candidates = search_impl(query, license=license, page_size=page_size)
    ranked = rank_openverse_candidates(
        raw_candidates,
        target_duration_s=target_duration_s,
        min_duration_s=min_duration_s,
        max_duration_s=max_duration_s,
        prefer_cc0=("cc0" in license.lower()),
    )
    if not ranked:
        raise RuntimeError(f"No Openverse candidates matched query={query!r} (license={license})")

    errors: list[str] = []
    with tempfile.TemporaryDirectory(prefix="videofy_openverse_") as tmpdir:
        tmp_dir = Path(tmpdir)
        for idx, cand in enumerate(ranked[:5]):
            url = cand["url"]
            ext = Path(urllib.parse.urlparse(url).path).suffix or ".mp3"
            raw_dl = tmp_dir / f"cand_{idx}{ext}"
            staged_out = tmp_dir / f"staged_{idx}{out.suffix or '.mp3'}"
            try:
                download_impl(url, raw_dl, allowed_hosts=host_allowlist, timeout=45, max_bytes=100_000_000)
                _transcode_audio_to_target(raw_dl, staged_out, max_trim_s=max_trim_s)
                metrics = analyze_audio_track(staged_out)
                if require_clean_qc:
                    if metrics.get("duration_s", 0.0) < 0.08:
                        raise ValueError("decoded audio shorter than 80ms")
                    lufs_val = metrics.get("integrated_lufs")
                    if lufs_val is None or float(lufs_val) < -55.0:
                        raise ValueError(f"near-silent candidate ({lufs_val} LUFS)")
                    if float(metrics.get("true_peak_dbtp") or 0.0) > 0.25:
                        raise ValueError(f"clipped peak ({metrics.get('true_peak_dbtp')} dBTP)")
                    sub_pct = float((metrics.get("bands_pct") or {}).get("sub_20_60", 0.0))
                    if sub_pct > 78.0:
                        raise ValueError(f"excessive sub-bass rumble ({sub_pct:.1f}%)")

                out.parent.mkdir(parents=True, exist_ok=True)
                dest_partial = out.with_suffix(f".partial{out.suffix or '.mp3'}")
                shutil.copyfile(staged_out, dest_partial)
                dest_partial.replace(out)
                return {
                    "path": str(out),
                    "openverse_id": cand["id"],
                    "title": cand["title"],
                    "creator": cand["creator"],
                    "license": f"{cand['license'].upper()} {cand['license_version']}".strip(),
                    "source_url": cand["url"],
                    "landing_url": cand["foreign_landing_url"],
                    "attribution": cand["attribution"],
                    "duration_s": metrics.get("duration_s", cand["duration_s"]),
                    "qc_metrics": metrics,
                }
            except Exception as exc:
                errors.append(f"{cand.get('id') or url}: {exc}")
                continue

    raise RuntimeError(f"Openverse download/QC failed for {query!r}: {'; '.join(errors)}")
