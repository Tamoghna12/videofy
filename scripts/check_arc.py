"""Fail fast unless Intel XPU compute and FFmpeg QSV encoding work locally."""
import json
import subprocess

import torch


def main():
    if not torch.xpu.is_available():
        raise SystemExit("Intel XPU unavailable. Use .venv-arc and check the Intel graphics driver.")
    matrix = torch.eye(16, device="xpu")
    result = matrix @ matrix
    torch.xpu.synchronize()
    if not torch.equal(result.cpu(), torch.eye(16)):
        raise SystemExit("XPU matrix multiplication failed validation.")
    subprocess.run(
        ["ffmpeg", "-v", "error", "-f", "lavfi", "-i", "color=size=128x128:rate=24",
         "-frames:v", "2", "-pix_fmt", "nv12", "-c:v", "h264_qsv", "-f", "null", "-"],
        check=True, timeout=60,
    )
    print(json.dumps({"torch": torch.__version__, "device": torch.xpu.get_device_name(0),
                      "xpu_compute": "passed", "h264_qsv": "passed"}))


if __name__ == "__main__":
    main()
