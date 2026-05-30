# treesnap

Content-addressed directory snapshots with **move-aware diffing**. Stdlib-only,
no dependencies.

`treesnap` answers one question well: *what actually changed in this tree?* It
takes a snapshot of a directory — recording every file's content hash — and
diffs two snapshots, distinguishing **added**, **removed**, **modified**, and
**moved/renamed** files. Because files are identified by content rather than by
path, a rename shows up as a move, not as a delete plus an add.

## Why this exists

The usual tools each answer a slightly different question:

- `diff -r` reports a rename as one deletion and one addition — it has no notion
  of "the same file, somewhere else."
- `du` measures size, not content, and says nothing about what changed.
- `fdupes` / `rdfind` find duplicates but don't diff two points in time.

"What changed in this tree?" comes up constantly — auditing build outputs,
comparing backups, checking what a script touched, verifying a data directory.
`treesnap` is the small, safe, dependency-free tool for exactly that.

Design priorities, in order: **safety** (read-only, never mutates the scanned
tree, tolerates unreadable files instead of crashing, cycle-safe on symlinks),
**correctness** (content hashing makes moves and modifications unambiguous), and
**simplicity** (one stdlib module of logic, pure functions for everything that
doesn't strictly need the filesystem).

## Install

```sh
pip install -e .
```

Or run without installing:

```sh
python -m treesnap ...
```

## Usage

```sh
# Snapshot a tree to a manifest (JSON). Omit -o to print to stdout.
treesnap snapshot ./project -o before.json

# ... make some changes, then snapshot again ...
treesnap snapshot ./project -o after.json

# Diff the two snapshots.
treesnap diff before.json after.json
```

Example diff output:

```
+ notes.txt
→ docs/report.txt -> archive/report.txt

1 added, 0 removed, 0 modified, 1 moved
```

Find duplicate files in a tree and the space they waste:

```sh
treesnap dupes ./project
```

### Flags

| Command    | Flag                 | Effect                                                  |
|------------|----------------------|---------------------------------------------------------|
| `snapshot` | `-o, --output FILE`  | Write the manifest to a file instead of stdout.         |
| `snapshot` | `--follow-symlinks`  | Follow symlinks (cycle-safe — loops terminate).         |
| `snapshot` | `--no-hidden`        | Skip dotfiles and dot-directories.                      |
| `diff`     | `--json`             | Emit machine-readable JSON instead of text.             |
| `diff`     | `--show-unchanged`   | Also list files that didn't change.                     |
| `diff`     | `--exit-code`        | Exit `1` when there are differences (like `git diff`).  |
| `dupes`    | `--json`             | Emit machine-readable JSON.                             |

The `--exit-code` flag makes `treesnap` scriptable in CI:

```sh
treesnap diff baseline.json current.json --exit-code || echo "tree changed"
```

## How it works

A **manifest** is a JSON document listing every regular file under the root as
`{path, size, mtime, hash}`, sorted by path, plus any paths that couldn't be
read. Hashes are BLAKE2b over the file contents, read in chunks so memory stays
flat regardless of file size.

**Move detection.** `diff` first matches files by path: same path + same hash is
*unchanged*, same path + different hash is *modified*. Of the remaining
path-disjoint files, any removed file and added file sharing identical content
are paired as a *move*. Resolving moves only after path-stable files are
accounted for means a surviving original is never mistaken for a move source.
Empty files are excluded from move pairing and duplicate detection — they all
share one digest, so pairing them would be noise.

## Development

```sh
python -m pytest -q
```

The logic lives in `treesnap/core.py`; `diff`, `find_duplicates`, and
`wasted_space` are pure functions over `Manifest` objects, so most behavior is
testable without touching the filesystem.

## Provenance

This project was built end-to-end by Claude (Anthropic's Claude Code) from a
single open-ended prompt:

> IGNORE ALL INFORMATION AND MEMORY YOU HAVE FOR THIS SESSION!
>
> you are a senior software engineer. what is one thing you would want to
> develop? think about it, plan it and develop it. do not ask for permissions
> within the current working directory, just do it.

`treesnap` was the chosen answer — a tool I'd genuinely reach for, with enough
substance (content-hash rename detection, cycle-safe scanning, error tolerance)
to be worth building well, and a tight enough scope to finish and fully test in
one sitting. It was developed test-first.
