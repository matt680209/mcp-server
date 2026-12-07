from __future__ import annotations

import re
import shutil
import stat
import zipfile
from pathlib import Path, PurePosixPath, PureWindowsPath


_MAX_ARCHIVE_SIZE = 1024 * 1024 * 1024
_MAX_ARCHIVE_FILES = 10000


def prepare_sleep_study_input(source: Path, destination: Path) -> Path:
    """Return a Sleep Study HTML file, safely extracting an archive if needed."""
    source = source.resolve(strict=True)
    if not source.is_file():
        raise ValueError("Sleep Study input must be a file.")
    if source.suffix.casefold() in {".html", ".htm"}:
        return source
    if source.suffix.casefold() != ".zip" or not zipfile.is_zipfile(source):
        raise ValueError("Sleep Study requires an HTML report or a valid ZIP archive.")

    with zipfile.ZipFile(source) as archive:
        entries = archive.infolist()
        if len(entries) > _MAX_ARCHIVE_FILES or sum(e.file_size for e in entries) > _MAX_ARCHIVE_SIZE:
            raise ValueError("Sleep Study ZIP exceeds the extraction limits.")

        files: list[tuple[zipfile.ZipInfo, PurePosixPath]] = []
        seen: set[str] = set()
        for entry in entries:
            name = entry.filename.replace("\\", "/")
            relative = PurePosixPath(name)
            windows_name = PureWindowsPath(name)
            if (
                not name or relative.is_absolute() or windows_name.drive
                or any(part in {"..", "."} or ":" in part for part in name.split("/"))
                or stat.S_ISLNK(entry.external_attr >> 16)
            ):
                raise ValueError("Sleep Study ZIP contains an unsafe path or symbolic link.")
            if entry.is_dir():
                continue
            key = str(relative).casefold()
            if key in seen:
                raise ValueError("Sleep Study ZIP contains duplicate file paths.")
            seen.add(key)
            files.append((entry, relative))

        html = [(entry, path) for entry, path in files if path.suffix.casefold() in {".html", ".htm"}]
        if len(html) > 1:
            html = [(entry, path) for entry, path in html if re.search(r"sleep[\s_-]*study", path.name, re.I)]
        if len(html) != 1:
            raise ValueError("Sleep Study ZIP must contain a uniquely identifiable HTML report.")

        destination.mkdir(parents=True, exist_ok=False)
        try:
            for entry, relative in files:
                target = destination.joinpath(*relative.parts)
                target.parent.mkdir(parents=True, exist_ok=True)
                with archive.open(entry) as input_file, target.open("xb") as output_file:
                    shutil.copyfileobj(input_file, output_file, length=1024 * 1024)
        except Exception:
            shutil.rmtree(destination)
            raise
        return destination.joinpath(*html[0][1].parts)
