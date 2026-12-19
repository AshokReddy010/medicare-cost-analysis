"""Small, dependency-free HTTP helpers: retries with backoff, resumable downloads, streaming checksums.

Source files are up to ~9 GB, so a dropped connection resumes from the last byte with an HTTP Range request
instead of starting over, and the final size is checked against the server's Content-Length.
"""

from __future__ import annotations

import hashlib
import logging
import time
import urllib.error
import urllib.request
from dataclasses import dataclass
from pathlib import Path

log = logging.getLogger("rxsentinel")
UA = "rxsentinel/2.0 (+https://github.com/AshokReddy010/medicare-cost-analysis)"
CHUNK = 8 * 1024 * 1024


@dataclass(frozen=True)
class Downloaded:
    path: Path
    bytes: int
    sha256: str
    truncated: bool  # True when only a sample (first N bytes, cut at a line end) was fetched


def _request(url: str, start: int = 0, end: int | None = None) -> urllib.request.Request:
    headers = {"User-Agent": UA}
    if start or end is not None:
        headers["Range"] = f"bytes={start}-{'' if end is None else end}"
    return urllib.request.Request(url, headers=headers)


def get_bytes(url: str, retries: int = 4, timeout: int = 120) -> bytes:
    for attempt in range(1, retries + 1):
        try:
            with urllib.request.urlopen(_request(url), timeout=timeout) as r:
                return bytes(r.read())
        except (urllib.error.URLError, TimeoutError, ConnectionError) as e:
            if attempt == retries:
                raise
            wait = 2**attempt
            log.warning("GET %s failed (%s); retry %d/%d in %ds", url, e, attempt, retries, wait)
            time.sleep(wait)
    raise AssertionError("unreachable")


def _total_size(url: str, timeout: int = 60) -> int | None:
    """Size from a 1-byte Range request (some CMS hosts omit Content-Length on HEAD)."""
    with urllib.request.urlopen(_request(url, 0, 0), timeout=timeout) as r:
        cr = r.headers.get("Content-Range", "")
        if "/" in cr and cr.rsplit("/", 1)[1].isdigit():
            return int(cr.rsplit("/", 1)[1])
        cl = r.headers.get("Content-Length")
        return int(cl) if cl and r.status == 200 else None


def download(url: str, dest: Path, sample_bytes: int | None = None, retries: int = 6, timeout: int = 300) -> Downloaded:
    """Download ``url`` to ``dest``, resuming after failures. With ``sample_bytes``, fetch only the head of the
    file and cut it at the last complete line, which is how test fixtures and local runs stay small."""
    dest.parent.mkdir(parents=True, exist_ok=True)
    part = dest.with_suffix(dest.suffix + ".part")
    total = None if sample_bytes else _total_size(url)
    want = sample_bytes - 1 if sample_bytes else None
    if part.exists() and sample_bytes:
        part.unlink()

    for attempt in range(1, retries + 1):
        have = part.stat().st_size if part.exists() else 0
        if total is not None and have >= total:
            break
        try:
            with urllib.request.urlopen(_request(url, have, want), timeout=timeout) as r, part.open("ab") as f:
                if have and r.status != 206:
                    raise ConnectionError("server ignored the Range request; cannot resume safely")
                written = 0
                while chunk := r.read(CHUNK):
                    if sample_bytes and written + len(chunk) >= sample_bytes:
                        f.write(chunk[: sample_bytes - written])  # server ignored Range: stop at the limit
                        break
                    f.write(chunk)
                    written += len(chunk)
            if total is None or part.stat().st_size >= total:
                break
        except (urllib.error.URLError, TimeoutError, ConnectionError) as e:
            if attempt == retries:
                raise
            wait = min(2**attempt, 60)
            log.warning("download %s stopped at %d bytes (%s); resuming in %ds", url, have, e, wait)
            time.sleep(wait)

    size = part.stat().st_size
    if total is not None and size != total:
        raise OSError(f"{url}: got {size} bytes, server reported {total}")
    if sample_bytes:
        data = part.read_bytes()
        cut = data.rfind(b"\n")
        part.write_bytes(data[: cut + 1] if cut >= 0 else data)

    h = hashlib.sha256()
    with part.open("rb") as f:
        while chunk := f.read(CHUNK):
            h.update(chunk)
    part.replace(dest)
    return Downloaded(dest, dest.stat().st_size, h.hexdigest(), truncated=bool(sample_bytes))
