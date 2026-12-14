"""Read-only fingerprints for explicitly selected external source files."""

import hashlib
import os
from dataclasses import dataclass
from pathlib import Path
from typing import Iterable, Tuple


@dataclass(frozen=True)
class SourceFile:
    relative_path: str
    size_bytes: int
    sha256: str


def inventory_sources(root: Path, paths: Iterable[str]) -> Tuple[SourceFile, ...]:
    """Return a deterministic content inventory without scanning the root."""
    root = root.resolve(strict=True)
    if not root.is_dir():
        raise ValueError("the source root must be a directory")
    if any(os.path.lexists(parent / ".git") for parent in (root, *root.parents)):
        raise ValueError("the source root must be outside Git working trees")

    inventory = []
    for name in sorted({Path(path).as_posix() for path in paths}):
        relative = Path(name)
        if relative.is_absolute() or ".." in relative.parts or not relative.parts:
            raise ValueError("source paths must be relative file paths within the source root")

        source = root / relative
        if source.resolve(strict=True) != source or not source.is_file():
            raise ValueError("source entries must be regular files reached without symlinks")
        nested_parents = (parent for parent in source.parents if root in parent.parents)
        if any(os.path.lexists(parent / ".git") for parent in nested_parents):
            raise ValueError("source entries must be outside Git working trees")

        checksum = hashlib.sha256()
        size = 0
        with source.open("rb") as stream:
            for chunk in iter(lambda: stream.read(1024 * 1024), b""):
                checksum.update(chunk)
                size += len(chunk)
        inventory.append(SourceFile(name, size, checksum.hexdigest()))

    return tuple(inventory)
