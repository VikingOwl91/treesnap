"""treesnap — content-addressed directory snapshots with move-aware diffing."""

from __future__ import annotations

from treesnap.core import (
    DiffResult,
    Entry,
    Manifest,
    ScanError,
    diff,
    find_duplicates,
    hash_file,
    scan,
    wasted_space,
)

__all__ = [
    "DiffResult",
    "Entry",
    "Manifest",
    "ScanError",
    "diff",
    "find_duplicates",
    "hash_file",
    "scan",
    "wasted_space",
]

__version__ = "0.1.0"
