"""Content-addressed directory snapshots and diffing.

This module is the engine behind ``treesnap``. It is deliberately free of any
I/O beyond reading the tree being scanned: ``diff`` and ``find_duplicates``
operate on plain :class:`Manifest` objects so they can be tested and reasoned
about without touching the filesystem.

Design choices worth calling out:

* Files are identified by a BLAKE2b hash of their contents, so moves and
  renames are detectable (same content, different path) and modifications are
  detectable independently of mtime.
* Scanning is read-only and error-tolerant: an unreadable file becomes a
  recorded :class:`ScanError`, not a crashed run.
* Symlinks are never followed by default, which keeps scans cycle-safe.
"""

from __future__ import annotations

import hashlib
import os
from dataclasses import dataclass, field
from pathlib import Path

MANIFEST_VERSION = 1

# 1 MiB strikes a reasonable balance between syscall overhead and memory use.
_DEFAULT_CHUNK_SIZE = 1 << 20


@dataclass(frozen=True)
class Entry:
    """A single file recorded in a snapshot, keyed by its tree-relative path."""

    path: str
    size: int
    mtime: float
    hash: str


@dataclass(frozen=True)
class ScanError:
    """A path that could not be read during scanning, with the reason why."""

    path: str
    error: str


@dataclass
class Manifest:
    """An immutable-ish snapshot of a directory tree at one point in time."""

    version: int
    root: str
    entries: list[Entry]
    errors: list[ScanError] = field(default_factory=list)

    def to_dict(self) -> dict:
        return {
            "version": self.version,
            "root": self.root,
            "entries": [
                {"path": e.path, "size": e.size, "mtime": e.mtime, "hash": e.hash}
                for e in self.entries
            ],
            "errors": [{"path": e.path, "error": e.error} for e in self.errors],
        }

    @classmethod
    def from_dict(cls, data: dict) -> "Manifest":
        return cls(
            version=data["version"],
            root=data["root"],
            entries=[
                Entry(
                    path=e["path"],
                    size=e["size"],
                    mtime=e["mtime"],
                    hash=e["hash"],
                )
                for e in data.get("entries", [])
            ],
            errors=[
                ScanError(path=e["path"], error=e["error"])
                for e in data.get("errors", [])
            ],
        )


@dataclass
class DiffResult:
    """The difference between two manifests, partitioned into change classes."""

    added: list[str] = field(default_factory=list)
    removed: list[str] = field(default_factory=list)
    modified: list[str] = field(default_factory=list)
    moved: list[tuple[str, str]] = field(default_factory=list)
    unchanged: list[str] = field(default_factory=list)

    @property
    def has_changes(self) -> bool:
        return bool(self.added or self.removed or self.modified or self.moved)


def hash_file(path: os.PathLike | str, *, chunk_size: int = _DEFAULT_CHUNK_SIZE) -> str:
    """Return the BLAKE2b hex digest of a file's contents, read in chunks.

    Chunked reading keeps memory flat regardless of file size; the digest is
    identical to hashing the whole buffer at once.
    """
    digest = hashlib.blake2b()
    with open(path, "rb") as handle:
        for block in iter(lambda: handle.read(chunk_size), b""):
            digest.update(block)
    return digest.hexdigest()


def scan(
    root: os.PathLike | str,
    *,
    follow_symlinks: bool = False,
    include_hidden: bool = True,
) -> Manifest:
    """Walk ``root`` and produce a :class:`Manifest` of every regular file.

    Symlinks are skipped unless ``follow_symlinks`` is set. Dotfiles and
    dot-directories are included unless ``include_hidden`` is ``False``.
    Files that cannot be read are recorded in ``Manifest.errors``.
    """
    root_path = Path(root)
    entries: list[Entry] = []
    errors: list[ScanError] = []
    # When following symlinks, os.walk offers no cycle protection, so we track
    # resolved directory paths ourselves and refuse to descend one twice.
    visited_dirs: set[str] = set()

    for dirpath, dirnames, filenames in os.walk(root_path, followlinks=follow_symlinks):
        if follow_symlinks:
            real = os.path.realpath(dirpath)
            if real in visited_dirs:
                dirnames[:] = []
                continue
            visited_dirs.add(real)

        if not include_hidden:
            dirnames[:] = [d for d in dirnames if not d.startswith(".")]
            filenames = [f for f in filenames if not f.startswith(".")]

        for name in filenames:
            absolute = Path(dirpath) / name
            rel = absolute.relative_to(root_path).as_posix()

            if absolute.is_symlink() and not follow_symlinks:
                continue

            try:
                stat = absolute.stat()
                digest = hash_file(absolute)
            except OSError as exc:
                errors.append(ScanError(path=rel, error=f"{type(exc).__name__}: {exc}"))
                continue

            entries.append(
                Entry(path=rel, size=stat.st_size, mtime=stat.st_mtime, hash=digest)
            )

    entries.sort(key=lambda e: e.path)
    errors.sort(key=lambda e: e.path)
    return Manifest(
        version=MANIFEST_VERSION,
        root=str(root_path),
        entries=entries,
        errors=errors,
    )


def diff(old: Manifest, new: Manifest) -> DiffResult:
    """Compare two manifests, classifying each file as added/removed/modified/
    moved/unchanged.

    A *move* is a removed path and an added path that share identical content.
    Moves are resolved only after path-stable files (unchanged/modified) are
    accounted for, so a surviving original is never mistaken for a move source.
    """
    old_by_path = {e.path: e for e in old.entries}
    new_by_path = {e.path: e for e in new.entries}

    result = DiffResult()

    common = old_by_path.keys() & new_by_path.keys()
    for path in sorted(common):
        if old_by_path[path].hash == new_by_path[path].hash:
            result.unchanged.append(path)
        else:
            result.modified.append(path)

    removed_paths = sorted(old_by_path.keys() - new_by_path.keys())
    added_paths = sorted(new_by_path.keys() - old_by_path.keys())

    # Group the path-disjoint removals/additions by content hash so equal
    # content on both sides can be paired as a move. Empty files are excluded:
    # they all share one digest, so pairing them yields meaningless "moves".
    removed_by_hash: dict[str, list[str]] = {}
    for path in removed_paths:
        entry = old_by_path[path]
        if entry.size > 0:
            removed_by_hash.setdefault(entry.hash, []).append(path)
    added_by_hash: dict[str, list[str]] = {}
    for path in added_paths:
        entry = new_by_path[path]
        if entry.size > 0:
            added_by_hash.setdefault(entry.hash, []).append(path)

    consumed_removed: set[str] = set()
    consumed_added: set[str] = set()
    for digest, sources in removed_by_hash.items():
        targets = added_by_hash.get(digest)
        if not targets:
            continue
        for source, target in zip(sources, targets):
            result.moved.append((source, target))
            consumed_removed.add(source)
            consumed_added.add(target)

    result.moved.sort()
    result.removed = [p for p in removed_paths if p not in consumed_removed]
    result.added = [p for p in added_paths if p not in consumed_added]
    return result


def _duplicate_groups(manifest: Manifest) -> list[list[Entry]]:
    """Return groups of entries that share content (size > 0, count > 1)."""
    by_hash: dict[str, list[Entry]] = {}
    for entry in manifest.entries:
        if entry.size == 0:
            continue
        by_hash.setdefault(entry.hash, []).append(entry)

    groups = [sorted(g, key=lambda e: e.path) for g in by_hash.values() if len(g) > 1]
    groups.sort(key=lambda g: g[0].path)
    return groups


def find_duplicates(manifest: Manifest) -> list[list[str]]:
    """Return groups of paths whose contents are identical (ignoring empties)."""
    return [[e.path for e in group] for group in _duplicate_groups(manifest)]


def wasted_space(manifest: Manifest) -> int:
    """Bytes reclaimable if each duplicate group were collapsed to one copy."""
    return sum((len(group) - 1) * group[0].size for group in _duplicate_groups(manifest))
