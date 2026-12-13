"""Cached, deterministic footage inspection and pre-selection assistance."""

from __future__ import annotations

import hashlib
import io
import json
import re
import subprocess
from concurrent.futures import ThreadPoolExecutor, as_completed
from dataclasses import asdict, dataclass, replace
from pathlib import Path
from typing import Any, Iterable, Mapping, Sequence

import numpy as np
from PIL import Image, ImageOps

from ..mcp_bridge import probe_clip_metadata
from .smart_crop import get_face_cascade


CATALOG_VERSION = 4
WINDOW_CACHE_VERSION = 1
VIDEO_EXTENSIONS = {".mp4", ".mov", ".mkv", ".avi", ".webm"}
IMAGE_EXTENSIONS = {".jpg", ".jpeg", ".png", ".webp"}
TOKEN_RE = re.compile(r"[A-Za-z0-9]+")


@dataclass(frozen=True)
class ClipWindow:
    """Optimal intra-clip [start, end] time window selected by visual & motion scoring."""

    start: float
    end: float
    duration: float
    score: float
    sharpness: float
    brightness: float
    contrast: float
    motion: float
    stability: float
    subject_score: float
    notes: tuple[str, ...] = ()

    def as_dict(self) -> dict[str, Any]:
        data = asdict(self)
        data["notes"] = list(self.notes)
        return data


@dataclass(frozen=True)
class FootageItem:
    path: str
    media_type: str
    width: int
    height: int
    duration_seconds: float
    brightness: float
    contrast: float
    sharpness: float
    motion: float
    technical_score: float
    relevance_score: float
    selection_score: float
    duplicate_of: str | None
    notes: tuple[str, ...]
    fingerprint: str
    recommended_start: float = 0.0
    recommended_end: float = 0.0

    def as_dict(self) -> dict[str, Any]:
        data = asdict(self)
        data["notes"] = list(self.notes)
        return data


def _tokens(text: str) -> set[str]:
    stop = {"a", "and", "for", "in", "of", "the", "to", "with"}
    return {token.casefold() for token in TOKEN_RE.findall(text) if token.casefold() not in stop}


def _frame_from_image(path: Path) -> tuple[np.ndarray, int, int]:
    with Image.open(path) as image:
        fixed = ImageOps.exif_transpose(image).convert("RGB")
        width, height = fixed.size
        fixed.thumbnail((384, 384))
        return np.asarray(fixed, dtype=np.float32) / 255.0, width, height


def _frame_from_video(path: Path, timestamp: float) -> np.ndarray:
    command = [
        "ffmpeg", "-hide_banner", "-loglevel", "error", "-ss", f"{max(0.0, timestamp):.3f}",
        "-i", str(path), "-frames:v", "1", "-vf", "scale=384:-2", "-f", "image2pipe",
        "-vcodec", "png", "pipe:1",
    ]
    try:
        completed = subprocess.run(command, capture_output=True, check=True, timeout=45)
        if completed.stdout and len(completed.stdout) > 64:
            with Image.open(io.BytesIO(completed.stdout)) as image:
                return np.asarray(image.convert("RGB"), dtype=np.float32) / 255.0
    except Exception:
        pass

    # Fallback to frame at 0.0s if timestamp seek was out of bounds
    if timestamp > 0.05:
        fallback_cmd = [
            "ffmpeg", "-hide_banner", "-loglevel", "error", "-ss", "0.000",
            "-i", str(path), "-frames:v", "1", "-vf", "scale=384:-2", "-f", "image2pipe",
            "-vcodec", "png", "pipe:1",
        ]
        try:
            completed = subprocess.run(fallback_cmd, capture_output=True, check=True, timeout=45)
            if completed.stdout and len(completed.stdout) > 64:
                with Image.open(io.BytesIO(completed.stdout)) as image:
                    return np.asarray(image.convert("RGB"), dtype=np.float32) / 255.0
        except Exception:
            pass

    return np.full((216, 384, 3), 0.50, dtype=np.float32)


def _visual_metrics(frame: np.ndarray) -> tuple[float, float, float, str]:
    gray = frame[..., :3].mean(axis=2)
    brightness = float(gray.mean())
    contrast = float(gray.std())
    gradients = np.concatenate((np.diff(gray, axis=0).ravel(), np.diff(gray, axis=1).ravel()))
    sharpness = float(np.mean(np.abs(gradients))) if gradients.size else 0.0
    small = Image.fromarray(np.uint8(np.clip(gray * 255.0, 0, 255))).resize((9, 8))
    pixels = np.asarray(small, dtype=np.int16)
    bits = (pixels[:, 1:] > pixels[:, :-1]).flatten()
    fingerprint = "".join("1" if bit else "0" for bit in bits)
    return brightness, contrast, sharpness, fingerprint


def _hamming(left: str, right: str) -> int:
    return sum(a != b for a, b in zip(left, right))


def _frame_subject_score(frame: np.ndarray) -> float:
    """Estimate subject presence (0..1) via central gradient concentration + optional Haar face detection."""
    gray = frame[..., :3].mean(axis=2)
    h, w = gray.shape
    if h < 8 or w < 8:
        return 0.5

    dy = np.abs(np.diff(gray, axis=0, prepend=gray[:1, :]))
    dx = np.abs(np.diff(gray, axis=1, prepend=gray[:, :1]))
    grad = 0.5 * (dy + dx)

    y0, y1 = int(h * 0.18), max(int(h * 0.18) + 1, int(h * 0.82))
    x0, x1 = int(w * 0.18), max(int(w * 0.18) + 1, int(w * 0.82))
    center_grad = float(grad[y0:y1, x0:x1].mean()) if (y1 > y0 and x1 > x0) else float(grad.mean())
    total_grad = float(grad.mean()) + 1e-6

    concentration = min(1.0, (center_grad / total_grad) / 1.35)
    richness = min(1.0, center_grad / 0.065)
    score = 0.55 * richness + 0.45 * concentration

    cascade = get_face_cascade()
    if cascade is not None:
        try:
            gray_u8 = np.uint8(np.clip(gray * 255.0, 0, 255))
            min_side = max(16, int(min(h, w) * 0.08))
            faces = cascade.detectMultiScale(
                gray_u8,
                scaleFactor=1.15,
                minNeighbors=4,
                minSize=(min_side, min_side),
            )
            if len(faces) > 0:
                score = min(1.0, score + 0.25)
        except Exception:
            pass

    return float(np.clip(score, 0.0, 1.0))


def _optical_flow_motion_metrics(prev_f: np.ndarray, curr_f: np.ndarray) -> tuple[float, float]:
    """Compute (normalized_motion, directional_coherence) between two grayscale frames.

    Uses dense Farneback optical flow when OpenCV is available to distinguish
    smooth intentional camera pans/push-ins (high directional coherence) from
    erratic camera shake, rotational wobble, or gimbal resets (low coherence).
    """
    raw_diff = float(np.mean(np.abs(curr_f - prev_f)))
    fallback_motion = min(1.0, raw_diff / 0.18)

    try:
        import cv2
        p_u8 = cv2.resize(np.uint8(np.clip(prev_f * 255.0, 0, 255)), (160, 90), interpolation=cv2.INTER_AREA)
        c_u8 = cv2.resize(np.uint8(np.clip(curr_f * 255.0, 0, 255)), (160, 90), interpolation=cv2.INTER_AREA)
        flow = cv2.calcOpticalFlowFarneback(p_u8, c_u8, None, 0.5, 2, 13, 2, 5, 1.1, 0)
        vx = flow[..., 0]
        vy = flow[..., 1]
        mag = np.hypot(vx, vy)
        mean_mag = float(np.mean(mag))
        if mean_mag < 0.35:
            # Nearly static tripod or locked-off frame: inherently stable
            return fallback_motion, 0.92
        net_vec = float(np.hypot(np.mean(vx), np.mean(vy)))
        coherence = float(np.clip(net_vec / (mean_mag + 1e-4), 0.0, 1.0))
        flow_motion = min(1.0, (0.55 * fallback_motion) + 0.45 * min(1.0, mean_mag / 12.0))
        return flow_motion, coherence
    except Exception:
        return fallback_motion, 0.80


def is_auto_window_shot(shot: Mapping[str, Any] | Sequence[Any]) -> bool:
    """Return True when a shot requests automatic intra-clip [start, end] selection."""
    if not isinstance(shot, Mapping):
        return False
    if shot.get("auto_window") is True:
        return True
    start_val = shot.get("start")
    if isinstance(start_val, str) and start_val.strip().casefold() == "auto":
        return True
    if "start" not in shot and "end" not in shot:
        return True
    return False


def _window_cache_entry(
    path: Path,
    target_duration: float,
    step: float,
    edge_margin: float,
    cache_dir: Path,
) -> tuple[Path, str]:
    stat = path.stat()
    signature = (
        f"v{WINDOW_CACHE_VERSION}:{path.resolve()}:{stat.st_size}:{stat.st_mtime_ns}:"
        f"{target_duration:.2f}:{step:.2f}:{edge_margin:.2f}"
    )
    digest = hashlib.sha256(signature.encode("utf-8")).hexdigest()[:24]
    return cache_dir.resolve() / "windows" / f"{digest}.json", signature


def select_best_window(
    path: Path | str,
    target_duration: float = 5.0,
    *,
    step: float = 1.5,
    edge_margin: float = 0.6,
    cache_dir: Path | str | None = None,
    clip_duration: float | None = None,
) -> ClipWindow:
    """Select the highest-scoring [start, end] window of `target_duration` inside a video clip.

    Evaluates candidate sliding windows across the clip on:
    - Visual sharpness (Laplacian/Sobel gradient density; avoids motion blur)
    - Gimbal/handheld stability (penalizes whip-pans, erratic velocity jitter, and mid-window blur dips)
    - Cinematic motion bell-curve (prefers smooth pan/walk motion over dead static or chaotic shake)
    - Exposure & contrast balance (avoids blown-out highlights or underexposed frames)
    - Subject saliency (central gradient energy + optional OpenCV Haar face presence)
    """
    clip_path = Path(path).resolve()
    req_dur = max(0.5, float(target_duration))
    step_sec = max(0.5, float(step))
    margin_sec = max(0.0, float(edge_margin))

    cache_file: Path | None = None
    cache_sig = ""
    if cache_dir is not None and clip_path.is_file():
        try:
            cache_file, cache_sig = _window_cache_entry(
                clip_path, req_dur, step_sec, margin_sec, Path(cache_dir)
            )
            if cache_file.is_file():
                doc = json.loads(cache_file.read_text(encoding="utf-8"))
                if doc.get("version") == WINDOW_CACHE_VERSION and doc.get("signature") == cache_sig:
                    item = dict(doc["window"])
                    item["notes"] = tuple(item.get("notes", ()))
                    return ClipWindow(**item)
        except (OSError, ValueError, KeyError, TypeError):
            cache_file = None

    try:
        duration = float(clip_duration) if clip_duration is not None else float(probe_clip_metadata(clip_path)["duration"])
    except Exception:
        duration = req_dur

    if duration <= 0.1:
        duration = req_dur

    # Determine usable search range and sample timestamps
    if duration <= req_dur + 0.15:
        usable_start = 0.0
        usable_end = round(max(0.1, duration), 2)
        win_dur = round(max(0.1, usable_end - usable_start), 2)
        sample_times = np.array([max(0.0, duration * 0.30), max(0.0, duration * 0.65)], dtype=np.float64)
        candidate_starts = np.array([0.0], dtype=np.float64)
    else:
        win_dur = req_dur
        trim = min(margin_sec, max(0.0, (duration - win_dur) * 0.35))
        usable_start = trim
        usable_end = max(usable_start + win_dur, duration - trim)
        span = max(win_dur, usable_end - usable_start)
        sample_step = max(0.75, min(step_sec, win_dur * 0.5))
        num_samples = min(14, max(4, int(round(span / sample_step)) + 1))
        sample_times = np.linspace(usable_start, usable_end, num_samples)

        max_start = max(usable_start, usable_end - win_dur)
        if max_start <= usable_start + 1e-3:
            candidate_starts = np.array([usable_start], dtype=np.float64)
        else:
            num_cands = max(2, int(np.ceil((max_start - usable_start) / step_sec)) + 1)
            candidate_starts = np.linspace(usable_start, max_start, num_cands)

    # Extract frames and per-timestamp visual metrics
    frames: list[np.ndarray] = []
    brightness_arr: list[float] = []
    contrast_arr: list[float] = []
    sharpness_arr: list[float] = []
    subject_arr: list[float] = []
    valid_times: list[float] = []

    for ts in sample_times:
        try:
            frame = _frame_from_video(clip_path, float(ts))
            b, c, s, _ = _visual_metrics(frame)
            subj = _frame_subject_score(frame)
            frames.append(frame)
            brightness_arr.append(b)
            contrast_arr.append(c)
            sharpness_arr.append(s)
            subject_arr.append(subj)
            valid_times.append(float(ts))
        except Exception:
            continue

    if not frames:
        fallback = ClipWindow(
            start=0.0,
            end=round(win_dur, 2),
            duration=round(win_dur, 2),
            score=50.0,
            sharpness=0.04,
            brightness=0.5,
            contrast=0.15,
            motion=0.25,
            stability=0.8,
            subject_score=0.5,
            notes=("fallback_window",),
        )
        return fallback

    # Compute normalized inter-sample motion & optical-flow directional coherence
    inter_motions: list[float] = []
    inter_coherences: list[float] = []
    for idx in range(1, len(frames)):
        prev_f = frames[idx - 1]
        curr_f = frames[idx]
        if prev_f.shape != curr_f.shape:
            resized = Image.fromarray(np.uint8(np.clip(curr_f * 255.0, 0, 255))).resize(
                (prev_f.shape[1], prev_f.shape[0])
            )
            curr_f = np.asarray(resized, dtype=np.float32) / 255.0
        mot_val, coh_val = _optical_flow_motion_metrics(prev_f, curr_f)
        inter_motions.append(mot_val)
        inter_coherences.append(coh_val)

    if not inter_motions:
        inter_motions = [0.25]
        inter_coherences = [0.85]

    ts_np = np.asarray(valid_times, dtype=np.float64)
    b_np = np.asarray(brightness_arr, dtype=np.float64)
    c_np = np.asarray(contrast_arr, dtype=np.float64)
    s_np = np.asarray(sharpness_arr, dtype=np.float64)
    subj_np = np.asarray(subject_arr, dtype=np.float64)
    sample_dt = float(ts_np[1] - ts_np[0]) if len(ts_np) > 1 else win_dur

    best_window: ClipWindow | None = None

    for w_start_raw in candidate_starts:
        w_start = float(w_start_raw)
        w_end = min(duration, w_start + win_dur)
        mask = (ts_np >= w_start - 0.55 * sample_dt) & (ts_np <= w_end + 0.55 * sample_dt)
        indices = np.where(mask)[0]
        if len(indices) == 0:
            mid = 0.5 * (w_start + w_end)
            nearest = np.argsort(np.abs(ts_np - mid))[: min(2, len(ts_np))]
            indices = np.sort(nearest)

        w_brightness = float(np.mean(b_np[indices]))
        w_contrast = float(np.mean(c_np[indices]))
        w_sharpness = float(np.mean(s_np[indices]))
        w_subject = float(np.mean(subj_np[indices]))

        motion_indices = [i - 1 for i in indices if i > 0 and (i - 1) < len(inter_motions)]
        if not motion_indices:
            motion_indices = [min(int(indices[0]), len(inter_motions) - 1)]
        w_motions = [inter_motions[m_i] for m_i in motion_indices]
        w_cohs = [inter_coherences[m_i] for m_i in motion_indices]
        w_motion = float(np.mean(w_motions))
        w_coherence = float(np.mean(w_cohs))
        w_jitter = float(np.std(w_motions)) if len(w_motions) > 1 else 0.0
        s_drop = float(np.max(s_np[indices]) - np.min(s_np[indices])) if len(indices) > 1 else 0.0

        sharpness_score = min(1.0, w_sharpness / 0.075)
        exposure_score = max(0.0, 1.0 - abs(w_brightness - 0.50) / 0.45)
        contrast_score = min(1.0, w_contrast / 0.24)

        # Bell-curve cinematic motion quality (sweet spot: 0.10 .. 0.60)
        if w_motion < 0.08:
            motion_quality = 0.35 + (w_motion / 0.08) * 0.50
        elif w_motion <= 0.62:
            motion_quality = 1.0 - 0.20 * abs(w_motion - 0.30) / 0.32
        else:
            motion_quality = max(0.05, 0.80 - ((w_motion - 0.62) / 0.38) * 0.75)

        jitter_pen = min(1.0, w_jitter / 0.18)
        blur_dip_pen = min(1.0, s_drop / 0.05)
        whip_pen = max(0.0, (w_motion - 0.62) / 0.38)
        incoherent_pen = max(0.0, (0.65 - w_coherence) / 0.65) if w_motion >= 0.08 else 0.0
        stability = float(
            np.clip(
                1.0 - 0.38 * jitter_pen - 0.25 * blur_dip_pen - 0.40 * whip_pen - 0.28 * incoherent_pen,
                0.0,
                1.0,
            )
        )

        mid_t = 0.5 * (w_start + w_end)
        center_bias = max(0.0, 1.0 - abs(mid_t - 0.5 * duration) / max(0.5 * duration, 1e-3))

        raw_score = 100.0 * (
            0.28 * sharpness_score
            + 0.22 * stability
            + 0.18 * motion_quality
            + 0.16 * exposure_score
            + 0.08 * contrast_score
            + 0.08 * w_subject
        ) + 1.2 * center_bias
        total_score = round(min(100.0, raw_score), 1)

        notes: list[str] = []
        if 0.10 <= w_motion <= 0.58 and stability >= 0.72:
            notes.append("smooth_motion")
        elif w_motion < 0.08:
            notes.append("low_motion")
        if stability < 0.50 or w_motion > 0.68:
            notes.append("camera_shake")
        if w_subject >= 0.65:
            notes.append("subject_focus")
        if sharpness_score < 0.28:
            notes.append("soft")
        if w_brightness < 0.20:
            notes.append("dark")
        elif w_brightness > 0.82:
            notes.append("bright")

        candidate = ClipWindow(
            start=round(w_start, 2),
            end=round(w_end, 2),
            duration=round(max(0.1, w_end - w_start), 2),
            score=total_score,
            sharpness=round(w_sharpness, 4),
            brightness=round(w_brightness, 3),
            contrast=round(w_contrast, 3),
            motion=round(w_motion, 3),
            stability=round(stability, 3),
            subject_score=round(w_subject, 3),
            notes=tuple(notes),
        )
        if best_window is None or candidate.score > best_window.score:
            best_window = candidate

    assert best_window is not None
    if cache_file is not None:
        try:
            cache_file.parent.mkdir(parents=True, exist_ok=True)
            cache_file.write_text(
                json.dumps(
                    {
                        "version": WINDOW_CACHE_VERSION,
                        "signature": cache_sig,
                        "window": best_window.as_dict(),
                    },
                    indent=2,
                ),
                encoding="utf-8",
            )
        except OSError:
            pass

    return best_window


def classify_frame_mood(
    frame: np.ndarray,
    *,
    media_type: str = "image",
    path: Path | None = None,
) -> list[str]:
    """Derive lightweight deterministic visual/lighting descriptors for catalog picking."""
    tags: list[str] = []
    if frame.size > 0 and frame.ndim == 3 and frame.shape[2] >= 3:
        r_mean = float(frame[..., 0].mean())
        g_mean = float(frame[..., 1].mean())
        b_mean = float(frame[..., 2].mean())
        luma = 0.2126 * r_mean + 0.7152 * g_mean + 0.0722 * b_mean
        if luma < 0.24:
            tags.append("night_lowlight")
        elif r_mean > b_mean * 1.18:
            tags.append("warm_golden")
        elif b_mean > r_mean * 1.12 and b_mean >= g_mean * 0.96:
            tags.append("coastal_sky")
        elif g_mean > r_mean * 1.08 and g_mean > b_mean * 1.10:
            tags.append("lush_greenery")

        cascade = get_face_cascade()
        if cascade is not None:
            try:
                gray_u8 = np.uint8(np.clip(frame[..., :3].mean(axis=2) * 255.0, 0, 255))
                min_side = max(18, int(min(gray_u8.shape) * 0.08))
                faces = cascade.detectMultiScale(
                    gray_u8,
                    scaleFactor=1.15,
                    minNeighbors=4,
                    minSize=(min_side, min_side),
                )
                if len(faces) > 0:
                    tags.append("people_subject")
            except Exception:
                pass

    if media_type == "video" and path is not None:
        try:
            from .conformer import HDR_TRANSFER_FUNCTIONS, probe_clip_color_transfer

            if probe_clip_color_transfer(path) in HDR_TRANSFER_FUNCTIONS:
                tags.append("hdr_hlg")
        except Exception:
            pass
    return tags


def _score_item(
    path: Path,
    *,
    target_aspect: str,
    query_tokens: set[str],
    target_clip_duration: float = 5.0,
    cache_dir: Path | None = None,
) -> FootageItem:
    suffix = path.suffix.casefold()
    media_type = "image" if suffix in IMAGE_EXTENSIONS else "video"
    if media_type == "image":
        first, width, height = _frame_from_image(path)
        duration = 0.0
        motion = 0.5
        stability = 1.0
        rec_start, rec_end = 0.0, 0.0
        brightness, contrast, sharpness, fingerprint = _visual_metrics(first)
    else:
        metadata = probe_clip_metadata(path)
        width, height = int(metadata["width"]), int(metadata["height"])
        duration = float(metadata["duration"])
        win = select_best_window(
            path,
            target_duration=target_clip_duration,
            cache_dir=cache_dir,
            clip_duration=duration,
        )
        rec_start, rec_end = win.start, win.end
        mid_ts = max(0.0, 0.5 * (rec_start + rec_end))
        first = _frame_from_video(path, mid_ts)
        _, _, _, fingerprint = _visual_metrics(first)
        brightness = win.brightness
        contrast = win.contrast
        sharpness = win.sharpness
        motion = win.motion
        stability = win.stability

    exposure_score = max(0.0, 1.0 - abs(brightness - 0.50) / 0.50)
    contrast_score = min(1.0, contrast / 0.24)
    sharpness_score = min(1.0, sharpness / 0.075)
    resolution_score = min(1.0, (width * height) / (1920 * 1080))
    wants_portrait = target_aspect in {"9:16", "4:5", "portrait"}
    orientation_match = (height >= width) if wants_portrait else (width >= height)
    orientation_score = 1.0 if orientation_match else 0.62
    motion_stability_score = 0.55 * motion + 0.45 * stability if media_type == "video" else motion
    technical = 100.0 * (
        0.28 * sharpness_score
        + 0.22 * exposure_score
        + 0.14 * contrast_score
        + 0.16 * resolution_score
        + 0.10 * orientation_score
        + 0.10 * motion_stability_score
    )

    name_tokens = _tokens(path.stem.replace("_", " ").replace("-", " "))
    relevance = 0.0 if not query_tokens else 100.0 * len(name_tokens & query_tokens) / len(query_tokens)
    selection = 0.88 * technical + 0.12 * relevance
    notes: list[str] = []
    if brightness < 0.20:
        notes.append("dark")
    elif brightness > 0.82:
        notes.append("bright")
    if sharpness_score < 0.28:
        notes.append("soft")
    if resolution_score < 0.60:
        notes.append("low_resolution")
    if not orientation_match:
        notes.append("requires_reframing")
    if media_type == "video":
        if motion < 0.08:
            notes.append("low_motion")
        elif stability < 0.50:
            notes.append("camera_shake")
        elif 0.10 <= motion <= 0.58 and stability >= 0.72:
            notes.append("smooth_motion")
    for mood_tag in classify_frame_mood(first, media_type=media_type, path=path):
        if mood_tag not in notes:
            notes.append(mood_tag)

    return FootageItem(
        path=str(path.resolve()),
        media_type=media_type,
        width=width,
        height=height,
        duration_seconds=round(duration, 2),
        brightness=round(brightness, 3),
        contrast=round(contrast, 3),
        sharpness=round(sharpness, 4),
        motion=round(motion, 3),
        technical_score=round(technical, 1),
        relevance_score=round(relevance, 1),
        selection_score=round(selection, 1),
        duplicate_of=None,
        notes=tuple(notes),
        fingerprint=fingerprint,
        recommended_start=round(rec_start, 2),
        recommended_end=round(rec_end, 2),
    )


def _query_from_recipe(cfg: Mapping[str, Any]) -> str:
    editorial = cfg.get("editorial") if isinstance(cfg.get("editorial"), Mapping) else {}
    hook = editorial.get("hook") if isinstance(editorial.get("hook"), Mapping) else {}
    value = editorial.get("viewer_value") if isinstance(editorial.get("viewer_value"), Mapping) else {}
    shot_text = " ".join(
        str(shot.get("caption", ""))
        for shot in (cfg.get("shots") or [])
        if isinstance(shot, Mapping)
    )
    return " ".join(
        str(part)
        for part in (
            cfg.get("title", ""),
            editorial.get("viewer_promise", ""),
            hook.get("primary", ""),
            value.get("takeaway", ""),
            shot_text,
        )
    )


def _catalog_cache_path(footage_dir: Path, cache_dir: Path) -> Path:
    digest = hashlib.sha256(str(footage_dir.resolve()).encode("utf-8")).hexdigest()[:20]
    return cache_dir / "catalogs" / f"{digest}.json"


_IGNORED_CATALOG_DIRS = frozenset({
    "output",
    "edit",
    "qc",
    "__pycache__",
    "node_modules",
    ".videofy_cache",
})


def _is_ignored_catalog_path(path: Path, root: Path, *, cache_dir: Path | None = None) -> bool:
    """Return True for generated outputs, hidden folders, temp workspaces, and partial renders."""
    try:
        rel_parts = path.relative_to(root).parts
    except ValueError:
        rel_parts = path.parts

    name_lower = path.name.casefold()
    if (
        path.name.startswith(".")
        or ".partial." in name_lower
        or name_lower.endswith(".preview.mp4")
    ):
        return True

    for parent in rel_parts[:-1]:
        p_low = parent.casefold()
        if parent.startswith(".") or p_low.startswith("_tmp_") or p_low in _IGNORED_CATALOG_DIRS:
            return True

    if cache_dir is not None:
        try:
            if path.resolve().is_relative_to(cache_dir.resolve()):
                return True
        except (OSError, ValueError):
            pass

    return False


def catalog_footage(
    footage_dir: Path,
    *,
    cfg: Mapping[str, Any] | None = None,
    cache_dir: Path | None = None,
    workers: int = 4,
    progress_callback=None,
) -> list[FootageItem]:
    """Inspect and rank footage, reusing cached metrics for unchanged files."""

    footage_dir = footage_dir.resolve()
    resolved_cache_dir = cache_dir.resolve() if cache_dir else None
    files = sorted(
        path for path in footage_dir.rglob("*")
        if path.is_file()
        and path.suffix.casefold() in VIDEO_EXTENSIONS | IMAGE_EXTENSIONS
        and not _is_ignored_catalog_path(path, footage_dir, cache_dir=resolved_cache_dir)
    )
    if not files:
        return []
    cfg = cfg or {}
    target_aspect = str(cfg.get("aspect", "9:16"))
    target_clip_duration = float(cfg.get("clip_duration", 5.0))
    query_tokens = _tokens(_query_from_recipe(cfg))
    cache_file = _catalog_cache_path(footage_dir, resolved_cache_dir) if resolved_cache_dir else None
    cached_items: dict[str, dict[str, Any]] = {}
    if cache_file and cache_file.is_file():
        try:
            document = json.loads(cache_file.read_text(encoding="utf-8"))
            if document.get("version") == CATALOG_VERSION:
                cached_items = {item["path"]: item for item in document.get("items", [])}
        except (OSError, ValueError, KeyError, TypeError):
            cached_items = {}

    results: list[FootageItem] = []
    pending: list[Path] = []
    for path in files:
        signature = (
            f"{path.stat().st_size}:{path.stat().st_mtime_ns}:{target_aspect}:"
            f"{target_clip_duration:.2f}:{' '.join(sorted(query_tokens))}"
        )
        cached = cached_items.get(str(path.resolve()))
        if cached and cached.get("cache_signature") == signature:
            payload = {key: value for key, value in cached.items() if key != "cache_signature"}
            payload["notes"] = tuple(payload.get("notes", []))
            results.append(FootageItem(**payload))
        else:
            pending.append(path)

    if pending:
        completed = len(results)
        total_items = len(files)
        with ThreadPoolExecutor(max_workers=max(1, min(workers, 8))) as pool:
            futures = {
                pool.submit(
                    _score_item,
                    path,
                    target_aspect=target_aspect,
                    query_tokens=query_tokens,
                    target_clip_duration=target_clip_duration,
                    cache_dir=resolved_cache_dir,
                ): path
                for path in pending
            }
            for future in as_completed(futures):
                item = future.result()
                results.append(item)
                completed += 1
                if progress_callback is not None:
                    progress_callback(completed, total_items, Path(item.path))

    raw_by_path = {item.path: item for item in results}
    ordered = sorted(results, key=lambda item: (-item.selection_score, item.path.casefold()))
    unique: list[FootageItem] = []
    fingerprints: list[tuple[str, str]] = []
    for item in ordered:
        duplicate_of = next((path for fingerprint, path in fingerprints if _hamming(fingerprint, item.fingerprint) <= 5), None)
        if duplicate_of:
            item = replace(
                item,
                duplicate_of=duplicate_of,
                selection_score=round(max(0.0, item.selection_score - 18.0), 1),
                notes=tuple((*item.notes, "near_duplicate")),
            )
        else:
            fingerprints.append((item.fingerprint, item.path))
        unique.append(item)
    unique.sort(key=lambda item: (-item.selection_score, item.path.casefold()))

    if cache_file:
        cache_file.parent.mkdir(parents=True, exist_ok=True)
        serialised = []
        for item in unique:
            # Cache the unpenalised analysis. Duplicate relationships depend on
            # the complete candidate set and must be recomputed on every run.
            data = raw_by_path[item.path].as_dict()
            source = Path(item.path)
            data["cache_signature"] = (
                f"{source.stat().st_size}:{source.stat().st_mtime_ns}:{target_aspect}:"
                f"{target_clip_duration:.2f}:{' '.join(sorted(query_tokens))}"
            )
            serialised.append(data)
        cache_file.write_text(
            json.dumps({"version": CATALOG_VERSION, "items": serialised}, indent=2),
            encoding="utf-8",
        )
    return unique


def format_catalog(items: Iterable[FootageItem], *, limit: int = 20, root: Path | None = None) -> str:
    rows = list(items)[: max(1, limit)]
    lines = ["Ranked footage", "score  tech  rel   media   window          file / notes"]
    for item in rows:
        path = Path(item.path)
        display = str(path.relative_to(root)) if root and path.is_relative_to(root) else path.name
        notes = f" [{', '.join(item.notes)}]" if item.notes else ""
        if item.media_type == "video" and item.recommended_end > item.recommended_start:
            win_str = f"{item.recommended_start:>5.2f}s..{item.recommended_end:>5.2f}s"
        else:
            win_str = "     --       "
        lines.append(
            f"{item.selection_score:>5.1f}  {item.technical_score:>4.1f}  {item.relevance_score:>4.1f}  "
            f"{item.media_type:<6}  {win_str:<14}  {display}{notes}"
        )
    return "\n".join(lines)


def write_catalog(items: Iterable[FootageItem], output: Path) -> Path:
    output.parent.mkdir(parents=True, exist_ok=True)
    output.write_text(
        json.dumps({"version": CATALOG_VERSION, "items": [item.as_dict() for item in items]}, indent=2),
        encoding="utf-8",
    )
    return output


def export_catalog_sheet(
    items: Iterable[FootageItem],
    output_png: Path,
    *,
    limit: int = 16,
    root: Path | None = None,
) -> Path | None:
    """Render an annotated visual contact sheet of top-ranked footage items."""
    from PIL import ImageDraw, ImageFont

    rows = [item for item in items if not item.duplicate_of][: max(1, limit)]
    if not rows:
        return None

    tw, th = 420, 260
    cols = 4
    num_rows = (len(rows) + cols - 1) // cols
    sheet = Image.new("RGB", (cols * tw, num_rows * th), (16, 18, 22))
    draw = ImageDraw.Draw(sheet)
    font = ImageFont.load_default()

    for idx, item in enumerate(rows):
        r = idx // cols
        c = idx % cols
        x0, y0 = c * tw, r * th
        p = Path(item.path)
        try:
            if item.media_type == "video":
                ts = max(0.0, (item.recommended_start + item.recommended_end) * 0.5)
                arr = _frame_from_video(p, ts)
                thumb = Image.fromarray((np.clip(arr, 0.0, 1.0) * 255).astype(np.uint8))
            else:
                arr, _, _ = _frame_from_image(p)
                thumb = Image.fromarray((np.clip(arr, 0.0, 1.0) * 255).astype(np.uint8))
            fitted = ImageOps.pad(thumb, (tw, th - 46), color=(22, 24, 28))
            sheet.paste(fitted, (x0, y0))
        except Exception:
            draw.rectangle([x0, y0, x0 + tw, y0 + th - 46], fill=(35, 35, 40))

        draw.rectangle([x0, y0 + th - 46, x0 + tw, y0 + th], fill=(18, 20, 26))
        rel_name = str(p.relative_to(root)) if root and p.is_relative_to(root) else p.name
        if len(rel_name) > 36:
            rel_name = "..." + rel_name[-33:]
        win = (
            f"[{item.recommended_start:.1f}s..{item.recommended_end:.1f}s]"
            if item.media_type == "video" and item.recommended_end > item.recommended_start
            else f"{item.width}x{item.height}"
        )
        note_str = ", ".join(item.notes[:3]) if item.notes else f"{item.width}x{item.height}"
        if len(note_str) > 34:
            note_str = note_str[:31] + "..."
        draw.text((x0 + 8, y0 + th - 40), f"#{idx+1} {item.selection_score:.1f} | {rel_name}", fill=(245, 245, 245), font=font)
        draw.text((x0 + 8, y0 + th - 22), f"{win} | {note_str}", fill=(230, 185, 80), font=font)

    output_png = Path(output_png)
    output_png.parent.mkdir(parents=True, exist_ok=True)
    sheet.save(output_png, quality=92)
    return output_png
