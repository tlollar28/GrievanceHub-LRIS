"""Bounded remote transport and ZIP extraction into a private staging directory."""
from pathlib import Path, PurePosixPath
import stat
import time
from urllib.parse import urlsplit
from app.services.source_http import open_source_url as urlopen
from dataclasses import dataclass
import hashlib
from zipfile import ZipFile

MAX_DOWNLOAD_BYTES = 64 * 1024 * 1024
MAX_EXTRACTED_BYTES = 128 * 1024 * 1024
MAX_ARCHIVE_MEMBERS = 256
SOCKET_TIMEOUT_SECONDS = 15
TOTAL_TIMEOUT_SECONDS = 120
CHUNK_BYTES = 64 * 1024


@dataclass(frozen=True)
class DownloadedSource:
    sha256: str
    content_type: str | None
    final_url: str


def download_source(url: str, destination: Path) -> DownloadedSource:
    parts = urlsplit(url)
    if parts.scheme != "https" or not parts.hostname or parts.username or parts.password:
        raise ValueError("Source downloads require an HTTPS URL without credentials.")
    deadline = time.monotonic() + TOTAL_TIMEOUT_SECONDS
    total = 0
    digest = hashlib.sha256()
    created = False
    try:
        with urlopen(url, timeout=SOCKET_TIMEOUT_SECONDS) as response:
            if urlsplit(response.geturl()).scheme != "https":
                raise ValueError("Source redirect must remain HTTPS.")
            declared = response.headers.get("content-length")
            expected = int(declared) if declared is not None else None
            if expected is not None and (expected < 0 or expected > MAX_DOWNLOAD_BYTES):
                raise ValueError("Source download exceeds its size budget.")
            with destination.open("xb") as output:
                created = True
                while True:
                    if time.monotonic() >= deadline:
                        raise TimeoutError("Source download exceeded its time budget.")
                    chunk = response.read1(CHUNK_BYTES)
                    if time.monotonic() >= deadline:
                        raise TimeoutError("Source download exceeded its time budget.")
                    if not chunk:
                        break
                    total += len(chunk)
                    if total > MAX_DOWNLOAD_BYTES:
                        raise ValueError("Source download exceeds its size budget.")
                    output.write(chunk)
                    digest.update(chunk)
        if not total:
            raise ValueError("Source download is empty.")
        if expected is not None and total != expected:
            raise ValueError("Source download ended before its declared length.")
        return DownloadedSource(digest.hexdigest(), response.headers.get("content-type"), response.geturl())
    except BaseException:
        if created:
            destination.unlink(missing_ok=True)
        raise


def extract_source_archive(archive: Path, directory: Path) -> None:
    root = directory.resolve()
    with ZipFile(archive) as source:
        members = source.infolist()
        if len(members) > MAX_ARCHIVE_MEMBERS:
            raise ValueError("Source archive has too many members.")
        total = 0
        seen = set()
        for member in members:
            name = member.orig_filename
            path = PurePosixPath(name)
            mode = member.external_attr >> 16
            if (not name or "\x00" in name or "\\" in name or ":" in name or path.is_absolute()
                    or ".." in path.parts or member.flag_bits & 1
                    or stat.S_ISLNK(mode)
                    or (stat.S_IFMT(mode) not in {0, stat.S_IFREG, stat.S_IFDIR})
                    or any(part.split(".")[0].upper() in {
                        "CON", "PRN", "AUX", "NUL", *[f"COM{i}" for i in range(1, 10)],
                        *[f"LPT{i}" for i in range(1, 10)]} for part in path.parts)
                    or any(part.endswith((".", " ")) for part in path.parts)):
                raise ValueError("Unsafe source archive member.")
            target = (root / name).resolve()
            if not target.is_relative_to(root) or target == root:
                raise ValueError("Source archive escapes staging.")
            normalized = str(target).casefold()
            if normalized in seen:
                raise ValueError("Duplicate source archive member.")
            seen.add(normalized)
            total += member.file_size
            if total > MAX_EXTRACTED_BYTES:
                raise ValueError("Source archive exceeds its expansion budget.")
        # Validate the entire index before creating any member.
        actual = 0
        for member in members:
            target = root / member.filename
            if member.is_dir():
                target.mkdir(parents=True, exist_ok=True)
                continue
            target.parent.mkdir(parents=True, exist_ok=True)
            with source.open(member) as incoming, target.open("xb") as outgoing:
                while chunk := incoming.read(CHUNK_BYTES):
                    actual += len(chunk)
                    if actual > MAX_EXTRACTED_BYTES:
                        raise ValueError("Source archive exceeds its expansion budget.")
                    outgoing.write(chunk)
