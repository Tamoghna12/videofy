"""
smart_crop.py - AI Subject Tracking & Dynamic Auto-Framing Engine.
Detects faces and visual saliency in source video to dynamically calculate
optimal crop windows when reframing 16:9 landscape footage into 9:16 portrait.
"""

from pathlib import Path
import numpy as np

try:
    import cv2
except (ImportError, OSError):  # Optional native dependency.
    cv2 = None


_FACE_CASCADE = None
_PROFILE_CASCADE = None
_UPPERBODY_CASCADE = None


def get_face_cascade():
    """Lazily load the OpenCV frontal face cascade classifier."""
    global _FACE_CASCADE
    if cv2 is None or not all(hasattr(cv2, name) for name in ("CascadeClassifier", "data")):
        return None
    if _FACE_CASCADE is None:
        cascade_path = cv2.data.haarcascades + "haarcascade_frontalface_default.xml"
        _FACE_CASCADE = cv2.CascadeClassifier(cascade_path)
        if hasattr(_FACE_CASCADE, "empty") and _FACE_CASCADE.empty():
            _FACE_CASCADE = None
    return _FACE_CASCADE


def _get_auxiliary_cascades():
    """Lazily load profile-face and upper-body cascades for non-frontal subjects."""
    global _PROFILE_CASCADE, _UPPERBODY_CASCADE
    if cv2 is None or not all(hasattr(cv2, name) for name in ("CascadeClassifier", "data")):
        return []
    if _PROFILE_CASCADE is None:
        p_path = cv2.data.haarcascades + "haarcascade_profileface.xml"
        c = cv2.CascadeClassifier(p_path)
        _PROFILE_CASCADE = None if (hasattr(c, "empty") and c.empty()) else c
    if _UPPERBODY_CASCADE is None:
        u_path = cv2.data.haarcascades + "haarcascade_upperbody.xml"
        c = cv2.CascadeClassifier(u_path)
        _UPPERBODY_CASCADE = None if (hasattr(c, "empty") and c.empty()) else c
    return [c for c in (_PROFILE_CASCADE, _UPPERBODY_CASCADE) if c is not None]


def analyze_frame_focal_point(frame) -> tuple[float, float]:
    """
    Analyze a BGR video frame to find the primary subject focal point `(focal_x, focal_y)`
    normalized to `[0.0..1.0]`. Prioritizes faces/upper-bodies, then Sobel visual saliency.
    """
    h, w = frame.shape[:2]
    gray = cv2.cvtColor(frame, cv2.COLOR_BGR2GRAY)

    # 1. Frontal Face Detection Priority
    face_cascade = get_face_cascade()
    faces = []
    if face_cascade is not None:
        faces = face_cascade.detectMultiScale(
            gray,
            scaleFactor=1.15,
            minNeighbors=4,
            minSize=(int(h * 0.08), int(h * 0.08)),
        )

    # 1b. Profile Face & Upper-Body Detection when subject is turned sideways
    if len(faces) == 0:
        for aux_cascade in _get_auxiliary_cascades():
            try:
                det = aux_cascade.detectMultiScale(
                    gray,
                    scaleFactor=1.15,
                    minNeighbors=3,
                    minSize=(int(h * 0.10), int(h * 0.10)),
                )
                if len(det) > 0:
                    faces = det
                    break
            except Exception:
                continue

    if len(faces) > 0:
        total_weight = 0.0
        weighted_cx = 0.0
        weighted_cy = 0.0
        for (fx, fy, fw, fh) in faces:
            area = float(fw * fh)
            weighted_cx += (fx + fw / 2.0) * area
            # Slight headroom bias toward upper-third of face/body box
            weighted_cy += (fy + fh * 0.40) * area
            total_weight += area
        if total_weight > 0:
            return float((weighted_cx / total_weight) / w), float((weighted_cy / total_weight) / h)

    # 2. Spectral + Rule-of-Thirds Saliency (suppresses bottom gravel/ground and top uniform sky)
    small = cv2.resize(gray, (160, 90), interpolation=cv2.INTER_AREA)
    sobel_x = cv2.Sobel(small, cv2.CV_32F, 1, 0, ksize=3)
    sobel_y = cv2.Sobel(small, cv2.CV_32F, 0, 1, ksize=3)
    mag = np.sqrt(sobel_x**2 + sobel_y**2)

    y_coords = np.linspace(0.0, 1.0, small.shape[0])[:, None]
    x_indices = np.linspace(0.0, 1.0, small.shape[1])

    y_band_weight = np.exp(-((y_coords - 0.42) ** 2) / (2.0 * (0.26 ** 2)))
    col_weights = np.mean(mag * y_band_weight, axis=0) * (1.0 - 0.3 * np.abs(x_indices - 0.5))
    focal_x = 0.5
    if np.sum(col_weights) > 1e-5:
        focal_x = float(np.sum(x_indices * col_weights) / np.sum(col_weights))

    # Row weights favor upper-middle horizon/subject band slightly above dead center
    y_indices = y_coords[:, 0]
    row_weights = np.mean(mag, axis=1) * np.exp(-((y_indices - 0.44) ** 2) / (2.0 * (0.30 ** 2)))
    focal_y = 0.44
    if np.sum(row_weights) > 1e-5:
        focal_y = float(np.sum(y_indices * row_weights) / np.sum(row_weights))

    return focal_x, focal_y


def analyze_frame_focal_x(frame):
    """Analyze a single BGR frame to detect the primary horizontal subject center X (0.0 to 1.0)."""
    return analyze_frame_focal_point(frame)[0]


def calculate_smart_crop_2d(
    src_path,
    start,
    end,
    orig_w,
    orig_h,
    target_w,
    target_h,
    num_samples=6,
) -> tuple[str, float, float]:
    """Analyze a video segment along whichever axis requires cropping ('x', 'y', or 'none')."""
    orig_aspect = orig_w / float(max(1, orig_h))
    target_aspect = target_w / float(max(1, target_h))

    if orig_aspect > target_aspect + 0.05:
        axis = "x"
        default_center = 0.5
    elif orig_aspect < target_aspect - 0.05:
        axis = "y"
        default_center = 0.42
    else:
        return "none", 0.5, 0.5

    required_api = ("VideoCapture", "CAP_PROP_FPS", "CAP_PROP_POS_FRAMES")
    if cv2 is None or not all(hasattr(cv2, name) for name in required_api):
        return axis, default_center, default_center

    cap = cv2.VideoCapture(str(src_path))
    if not cap.isOpened():
        return axis, default_center, default_center

    fps = cap.get(cv2.CAP_PROP_FPS) or 24.0
    start_frame = int(start * fps)
    end_frame = int(end * fps)
    sample_indices = np.linspace(start_frame, max(start_frame, end_frame - 1), num_samples).astype(int)
    focal_points = []

    for idx in sample_indices:
        cap.set(cv2.CAP_PROP_POS_FRAMES, int(idx))
        ret, frame = cap.read()
        if ret and frame is not None:
            fx, fy = analyze_frame_focal_point(frame)
            focal_points.append(fx if axis == "x" else fy)

    cap.release()
    if not focal_points:
        return axis, default_center, default_center

    arr = np.array(focal_points)
    focal_start = float(np.mean(arr[: max(1, len(arr) // 2)]))
    focal_end = float(np.mean(arr[len(arr) // 2 :] if len(arr) > 1 else arr))

    max_pan_drift = 0.12
    if abs(focal_end - focal_start) > max_pan_drift:
        focal_end = focal_start + float(np.sign(focal_end - focal_start)) * max_pan_drift

    return axis, round(focal_start, 3), round(focal_end, 3)


def calculate_smart_crop(src_path, start, end, orig_w, orig_h, target_w, target_h, num_samples=6):
    """
    Analyze video segment to find the optimal horizontal crop offset `(focal_start, focal_end)`.
    Kept backward-compatible for wide->portrait smart-crop callers.
    """
    axis, f_start, f_end = calculate_smart_crop_2d(
        src_path, start, end, orig_w, orig_h, target_w, target_h, num_samples=num_samples
    )
    if axis != "x":
        return 0.5, 0.5
    return f_start, f_end


def get_crop_filter_expression(
    orig_w,
    orig_h,
    target_w,
    target_h,
    focal_start,
    focal_end,
    dur,
    axis: str | None = None,
):
    """Build an FFmpeg crop expression that tracks `(focal_start -> focal_end)` smoothly."""
    orig_aspect = orig_w / float(max(1, orig_h))
    target_aspect = target_w / float(max(1, target_h))

    resolved_axis = axis
    if resolved_axis is None:
        if orig_aspect > target_aspect + 0.01:
            resolved_axis = "x"
        elif orig_aspect < target_aspect - 0.01:
            resolved_axis = "y"
        else:
            resolved_axis = "none"

    if resolved_axis == "x" and orig_aspect > target_aspect:
        scaled_w = int(target_h * orig_aspect)
        max_x = max(0, scaled_w - target_w)
        x_start = int(np.clip(focal_start * scaled_w - target_w / 2.0, 0, max_x))
        x_end = int(np.clip(focal_end * scaled_w - target_w / 2.0, 0, max_x))
        if abs(x_end - x_start) <= 10 or dur <= 0.1:
            return f"crop={target_w}:{target_h}:{x_start}:(ih-oh)/2"
        pan_expr = f"{x_start}+({x_end}-{x_start})*(t/{dur:.3f})"
        return f"crop={target_w}:{target_h}:'min({max_x},max(0,{pan_expr}))':(ih-oh)/2"

    if resolved_axis == "y" and orig_aspect < target_aspect:
        scaled_h = int(target_w / max(1e-4, orig_aspect))
        max_y = max(0, scaled_h - target_h)
        y_start = int(np.clip(focal_start * scaled_h - target_h / 2.0, 0, max_y))
        y_end = int(np.clip(focal_end * scaled_h - target_h / 2.0, 0, max_y))
        if abs(y_end - y_start) <= 10 or dur <= 0.1:
            return f"crop={target_w}:{target_h}:(iw-ow)/2:{y_start}"
        pan_expr = f"{y_start}+({y_end}-{y_start})*(t/{dur:.3f})"
        return f"crop={target_w}:{target_h}:(iw-ow)/2:'min({max_y},max(0,{pan_expr}))'"

    return f"crop={target_w}:{target_h}:(iw-ow)/2:(ih-oh)/2"
