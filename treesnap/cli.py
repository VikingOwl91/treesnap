"""Command-line interface for treesnap.

Subcommands:

* ``snapshot DIR``   — write a content-addressed manifest of a directory tree.
* ``diff OLD NEW``   — compare two manifests, with move/rename detection.
* ``dupes DIR``      — find duplicate files in a tree and the space they waste.
"""

from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

from treesnap import core

_EXIT_OK = 0
_EXIT_CHANGES = 1
_EXIT_ERROR = 2


def _build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="treesnap",
        description="Content-addressed directory snapshots with move-aware diffing.",
    )
    sub = parser.add_subparsers(dest="command", required=True)

    snap = sub.add_parser("snapshot", help="write a manifest of a directory tree")
    snap.add_argument("directory", type=Path)
    snap.add_argument(
        "-o", "--output", type=Path, help="write to FILE instead of stdout"
    )
    snap.add_argument(
        "--follow-symlinks", action="store_true", help="follow symlinks while scanning"
    )
    snap.add_argument(
        "--no-hidden", action="store_true", help="skip dotfiles and dot-directories"
    )

    diff = sub.add_parser("diff", help="compare two manifests")
    diff.add_argument("old", type=Path)
    diff.add_argument("new", type=Path)
    diff.add_argument("--json", action="store_true", help="emit machine-readable JSON")
    diff.add_argument(
        "--show-unchanged", action="store_true", help="also list unchanged files"
    )
    diff.add_argument(
        "--exit-code",
        action="store_true",
        help="exit 1 when differences are found (like 'git diff')",
    )

    dupes = sub.add_parser("dupes", help="find duplicate files in a tree")
    dupes.add_argument("directory", type=Path)
    dupes.add_argument("--json", action="store_true", help="emit machine-readable JSON")

    return parser


def _human_size(num: int) -> str:
    value = float(num)
    for unit in ("B", "KiB", "MiB", "GiB", "TiB"):
        if value < 1024 or unit == "TiB":
            return f"{value:.0f} {unit}" if unit == "B" else f"{value:.1f} {unit}"
        value /= 1024
    return f"{value:.1f} TiB"


def _load_manifest(path: Path) -> core.Manifest:
    with open(path, "r", encoding="utf-8") as handle:
        return core.Manifest.from_dict(json.load(handle))


def _cmd_snapshot(args: argparse.Namespace) -> int:
    if not args.directory.is_dir():
        print(f"treesnap: not a directory: {args.directory}", file=sys.stderr)
        return _EXIT_ERROR
    manifest = core.scan(
        args.directory,
        follow_symlinks=args.follow_symlinks,
        include_hidden=not args.no_hidden,
    )
    payload = json.dumps(manifest.to_dict(), indent=2, sort_keys=True)
    if args.output:
        args.output.write_text(payload + "\n", encoding="utf-8")
    else:
        print(payload)
    if manifest.errors:
        print(
            f"treesnap: {len(manifest.errors)} path(s) unreadable; recorded in manifest",
            file=sys.stderr,
        )
    return _EXIT_OK


def _cmd_diff(args: argparse.Namespace) -> int:
    try:
        old = _load_manifest(args.old)
        new = _load_manifest(args.new)
    except OSError as exc:
        print(f"treesnap: {exc}", file=sys.stderr)
        return _EXIT_ERROR
    except (json.JSONDecodeError, KeyError) as exc:
        print(f"treesnap: malformed manifest: {exc}", file=sys.stderr)
        return _EXIT_ERROR

    result = core.diff(old, new)

    if args.json:
        out = {
            "added": result.added,
            "removed": result.removed,
            "modified": result.modified,
            "moved": [list(pair) for pair in result.moved],
        }
        if args.show_unchanged:
            out["unchanged"] = result.unchanged
        print(json.dumps(out, indent=2, sort_keys=True))
    else:
        _print_diff_human(result, show_unchanged=args.show_unchanged)

    if args.exit_code and result.has_changes:
        return _EXIT_CHANGES
    return _EXIT_OK


def _print_diff_human(result: core.DiffResult, *, show_unchanged: bool) -> None:
    if not result.has_changes:
        print("No changes.")
        if show_unchanged:
            for path in result.unchanged:
                print(f"  = {path}")
        return

    for path in result.added:
        print(f"+ {path}")
    for path in result.removed:
        print(f"- {path}")
    for path in result.modified:
        print(f"~ {path}")
    for source, target in result.moved:
        print(f"→ {source} -> {target}")
    if show_unchanged:
        for path in result.unchanged:
            print(f"= {path}")

    print(
        f"\n{len(result.added)} added, {len(result.removed)} removed, "
        f"{len(result.modified)} modified, {len(result.moved)} moved"
    )


def _cmd_dupes(args: argparse.Namespace) -> int:
    if not args.directory.is_dir():
        print(f"treesnap: not a directory: {args.directory}", file=sys.stderr)
        return _EXIT_ERROR
    manifest = core.scan(args.directory)
    groups = core.find_duplicates(manifest)
    wasted = core.wasted_space(manifest)

    if args.json:
        print(json.dumps({"groups": groups, "wasted_bytes": wasted}, indent=2))
        return _EXIT_OK

    if not groups:
        print("No duplicates found.")
        return _EXIT_OK

    for group in groups:
        print("duplicate group:")
        for path in group:
            print(f"  {path}")
    print(f"\n{len(groups)} group(s); {_human_size(wasted)} reclaimable")
    return _EXIT_OK


def main(argv: list[str] | None = None) -> int:
    parser = _build_parser()
    args = parser.parse_args(argv)
    if args.command == "snapshot":
        return _cmd_snapshot(args)
    if args.command == "diff":
        return _cmd_diff(args)
    if args.command == "dupes":
        return _cmd_dupes(args)
    parser.error(f"unknown command: {args.command}")  # pragma: no cover
    return _EXIT_ERROR  # pragma: no cover


if __name__ == "__main__":
    sys.exit(main())
