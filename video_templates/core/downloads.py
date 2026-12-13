"""Hardened, atomic download support for build-time media assets."""

import hashlib
import os
import tempfile
import urllib.parse
import urllib.request
from pathlib import Path


class DownloadError(RuntimeError):
    """Raised when a remote asset violates the download policy."""


def secure_download(
    url,
    target_path,
    *,
    expected_sha256=None,
    allowed_hosts=None,
    timeout=30,
    max_bytes=1_000_000_000,
):
    """Download an HTTPS resource atomically with optional SHA-256 pinning."""
    target = Path(target_path)
    parsed = urllib.parse.urlparse(url)
    if parsed.scheme.lower() != "https":
        raise DownloadError("Only HTTPS downloads are allowed")
    if allowed_hosts and parsed.hostname not in set(allowed_hosts):
        raise DownloadError(f"Download host is not allow-listed: {parsed.hostname}")

    target.parent.mkdir(parents=True, exist_ok=True)
    request = urllib.request.Request(url, headers={"User-Agent": "Videofy/1.0 (+local media builder)"})
    temp_name = None
    digest = hashlib.sha256()
    downloaded = 0
    try:
        # Scheme and redirect hosts are explicitly validated above/below.
        with urllib.request.urlopen(request, timeout=timeout) as response:  # nosec B310
            final_url = urllib.parse.urlparse(response.geturl())
            if final_url.scheme.lower() != "https":
                raise DownloadError("Download redirected to a non-HTTPS URL")
            if allowed_hosts and final_url.hostname not in set(allowed_hosts):
                raise DownloadError(f"Redirect host is not allow-listed: {final_url.hostname}")

            declared_length = response.headers.get("Content-Length")
            if declared_length and int(declared_length) > max_bytes:
                raise DownloadError(f"Remote file exceeds {max_bytes} bytes")

            with tempfile.NamedTemporaryFile(
                mode="wb", prefix=f".{target.name}.", suffix=".part", dir=target.parent, delete=False
            ) as temp_file:
                temp_name = temp_file.name
                while True:
                    chunk = response.read(1024 * 1024)
                    if not chunk:
                        break
                    downloaded += len(chunk)
                    if downloaded > max_bytes:
                        raise DownloadError(f"Download exceeded {max_bytes} bytes")
                    digest.update(chunk)
                    temp_file.write(chunk)
                temp_file.flush()
                os.fsync(temp_file.fileno())

        if downloaded == 0:
            raise DownloadError("Remote file was empty")
        actual_sha256 = digest.hexdigest()
        if expected_sha256 and actual_sha256.lower() != expected_sha256.lower():
            raise DownloadError(
                f"SHA-256 mismatch for {target.name}: expected {expected_sha256}, got {actual_sha256}"
            )
        os.replace(temp_name, target)
        temp_name = None
        return {"path": target, "bytes": downloaded, "sha256": actual_sha256}
    finally:
        if temp_name:
            Path(temp_name).unlink(missing_ok=True)
