"""Tests for treesnap.core — scanning, hashing, diffing, duplicate detection."""

from __future__ import annotations

import os

import pytest

from treesnap import core


# --------------------------------------------------------------------------
# hash_file
# --------------------------------------------------------------------------

def test_hash_file_is_stable_for_same_content(tmp_path):
    a = tmp_path / "a.txt"
    b = tmp_path / "b.txt"
    a.write_bytes(b"hello world")
    b.write_bytes(b"hello world")
    assert core.hash_file(a) == core.hash_file(b)


def test_hash_file_differs_for_different_content(tmp_path):
    a = tmp_path / "a.txt"
    b = tmp_path / "b.txt"
    a.write_bytes(b"hello world")
    b.write_bytes(b"goodbye world")
    assert core.hash_file(a) != core.hash_file(b)


def test_hash_file_handles_empty_file(tmp_path):
    empty = tmp_path / "empty"
    empty.write_bytes(b"")
    # Should not raise and should be deterministic.
    assert core.hash_file(empty) == core.hash_file(empty)


def test_hash_file_handles_large_content_via_chunking(tmp_path):
    big = tmp_path / "big.bin"
    payload = os.urandom(1_000_000)
    big.write_bytes(payload)
    # Hashing with a tiny chunk size must equal hashing the whole buffer.
    import hashlib

    expected = hashlib.blake2b(payload).hexdigest()
    assert core.hash_file(big, chunk_size=7) == expected


# --------------------------------------------------------------------------
# scan
# --------------------------------------------------------------------------

def _make_tree(root):
    (root / "sub").mkdir()
    (root / "sub" / "nested.txt").write_bytes(b"nested")
    (root / "top.txt").write_bytes(b"top")
    (root / "empty").write_bytes(b"")


def test_scan_records_all_files_with_relative_posix_paths(tmp_path):
    _make_tree(tmp_path)
    manifest = core.scan(tmp_path)
    paths = {e.path for e in manifest.entries}
    assert paths == {"sub/nested.txt", "top.txt", "empty"}


def test_scan_entries_are_sorted_by_path(tmp_path):
    _make_tree(tmp_path)
    manifest = core.scan(tmp_path)
    paths = [e.path for e in manifest.entries]
    assert paths == sorted(paths)


def test_scan_records_size_and_hash(tmp_path):
    _make_tree(tmp_path)
    manifest = core.scan(tmp_path)
    top = next(e for e in manifest.entries if e.path == "top.txt")
    assert top.size == 3
    assert top.hash == core.hash_file(tmp_path / "top.txt")


def test_scan_does_not_follow_symlinks_by_default(tmp_path):
    target = tmp_path / "real.txt"
    target.write_bytes(b"data")
    link = tmp_path / "link.txt"
    link.symlink_to(target)
    manifest = core.scan(tmp_path)
    paths = {e.path for e in manifest.entries}
    # The symlink itself is skipped (not followed, not recorded as a file).
    assert "real.txt" in paths
    assert "link.txt" not in paths


def test_scan_does_not_recurse_into_symlinked_dirs_avoiding_cycles(tmp_path):
    (tmp_path / "d").mkdir()
    (tmp_path / "d" / "f.txt").write_bytes(b"x")
    # A self-referential symlink would cause infinite recursion if followed.
    (tmp_path / "d" / "loop").symlink_to(tmp_path / "d")
    manifest = core.scan(tmp_path)  # must terminate
    paths = {e.path for e in manifest.entries}
    assert paths == {"d/f.txt"}


def test_scan_excludes_hidden_files_and_dirs_when_requested(tmp_path):
    (tmp_path / "visible.txt").write_bytes(b"v")
    (tmp_path / ".dotfile").write_bytes(b"d")
    (tmp_path / ".hidden_dir").mkdir()
    (tmp_path / ".hidden_dir" / "buried.txt").write_bytes(b"b")
    manifest = core.scan(tmp_path, include_hidden=False)
    paths = {e.path for e in manifest.entries}
    assert paths == {"visible.txt"}


def test_scan_following_symlinks_records_target_and_terminates_on_cycle(tmp_path):
    (tmp_path / "d").mkdir()
    (tmp_path / "d" / "f.txt").write_bytes(b"x")
    (tmp_path / "d" / "loop").symlink_to(tmp_path / "d")
    # With following enabled this must still terminate despite the cycle.
    manifest = core.scan(tmp_path, follow_symlinks=True)
    # The real file is recorded exactly once (not duplicated via the loop).
    file_paths = [e.path for e in manifest.entries if e.path.endswith("f.txt")]
    assert file_paths == ["d/f.txt"]


def test_scan_following_symlink_to_file_records_it(tmp_path):
    target = tmp_path / "real.txt"
    target.write_bytes(b"data")
    (tmp_path / "link.txt").symlink_to(target)
    manifest = core.scan(tmp_path, follow_symlinks=True)
    paths = {e.path for e in manifest.entries}
    assert paths == {"real.txt", "link.txt"}


def test_scan_records_unreadable_files_as_errors_without_crashing(tmp_path):
    if os.geteuid() == 0:
        pytest.skip("root bypasses permission bits")
    secret = tmp_path / "secret.bin"
    secret.write_bytes(b"classified")
    secret.chmod(0o000)
    try:
        manifest = core.scan(tmp_path)
    finally:
        secret.chmod(0o644)
    assert any("secret.bin" in err.path for err in manifest.errors)
    assert all(e.path != "secret.bin" for e in manifest.entries)


# --------------------------------------------------------------------------
# Manifest serialization round-trip
# --------------------------------------------------------------------------

def test_manifest_round_trips_through_dict(tmp_path):
    _make_tree(tmp_path)
    manifest = core.scan(tmp_path)
    restored = core.Manifest.from_dict(manifest.to_dict())
    assert restored == manifest


# --------------------------------------------------------------------------
# diff
# --------------------------------------------------------------------------

def _manifest(entries, errors=None):
    return core.Manifest(
        version=core.MANIFEST_VERSION,
        root="/x",
        entries=[core.Entry(path=p, size=s, mtime=0.0, hash=h) for p, s, h in entries],
        errors=errors or [],
    )


def test_diff_detects_added_and_removed():
    old = _manifest([("keep.txt", 1, "h_keep"), ("gone.txt", 1, "h_gone")])
    new = _manifest([("keep.txt", 1, "h_keep"), ("fresh.txt", 1, "h_fresh")])
    result = core.diff(old, new)
    assert result.added == ["fresh.txt"]
    assert result.removed == ["gone.txt"]
    assert result.modified == []
    assert result.moved == []


def test_diff_detects_modified_by_hash_at_same_path():
    old = _manifest([("f.txt", 1, "h_old")])
    new = _manifest([("f.txt", 2, "h_new")])
    result = core.diff(old, new)
    assert result.modified == ["f.txt"]
    assert result.added == []
    assert result.removed == []


def test_diff_detects_move_via_identical_hash():
    old = _manifest([("old/place.txt", 5, "h_same")])
    new = _manifest([("new/place.txt", 5, "h_same")])
    result = core.diff(old, new)
    assert result.moved == [("old/place.txt", "new/place.txt")]
    assert result.added == []
    assert result.removed == []


def test_diff_move_does_not_consume_unchanged_copy():
    # Content exists unchanged at one path AND a brand new copy appears.
    # The new copy is "added", not a move, because the original path persists.
    old = _manifest([("orig.txt", 5, "h")])
    new = _manifest([("orig.txt", 5, "h"), ("copy.txt", 5, "h")])
    result = core.diff(old, new)
    assert result.added == ["copy.txt"]
    assert result.moved == []
    assert result.removed == []


def test_diff_pairs_moves_deterministically_when_ambiguous():
    # Two removed and two added paths all share one hash: pair greedily by sort.
    old = _manifest([("a", 1, "h"), ("b", 1, "h")])
    new = _manifest([("c", 1, "h"), ("d", 1, "h")])
    result = core.diff(old, new)
    assert result.moved == [("a", "c"), ("b", "d")]
    assert result.added == []
    assert result.removed == []


def test_diff_does_not_pair_empty_files_as_moves():
    # Empty files share a hash; removing some and adding others must not be
    # reported as moves between them.
    old = _manifest([("gone1", 0, "h_empty"), ("gone2", 0, "h_empty")])
    new = _manifest([("new1", 0, "h_empty")])
    result = core.diff(old, new)
    assert result.moved == []
    assert result.added == ["new1"]
    assert sorted(result.removed) == ["gone1", "gone2"]


def test_diff_reports_unchanged():
    old = _manifest([("f.txt", 1, "h")])
    new = _manifest([("f.txt", 1, "h")])
    result = core.diff(old, new)
    assert result.unchanged == ["f.txt"]


def test_diff_has_changes_flag():
    same = _manifest([("f.txt", 1, "h")])
    assert core.diff(same, same).has_changes is False
    changed = _manifest([("f.txt", 1, "h2")])
    assert core.diff(same, changed).has_changes is True


# --------------------------------------------------------------------------
# find_duplicates
# --------------------------------------------------------------------------

def test_find_duplicates_groups_identical_content():
    manifest = _manifest(
        [("a.txt", 4, "h1"), ("b.txt", 4, "h1"), ("c.txt", 9, "h2")]
    )
    groups = core.find_duplicates(manifest)
    assert groups == [["a.txt", "b.txt"]]


def test_find_duplicates_ignores_empty_files():
    # Zero-byte files all share a hash but are not meaningful duplicates.
    manifest = _manifest([("e1", 0, "h_empty"), ("e2", 0, "h_empty")])
    assert core.find_duplicates(manifest) == []


def test_wasted_space_counts_redundant_copies():
    manifest = _manifest(
        [("a", 100, "h1"), ("b", 100, "h1"), ("c", 100, "h1"), ("d", 50, "h2")]
    )
    # Three copies of a 100-byte file => 200 bytes wasted (keep one).
    assert core.wasted_space(manifest) == 200
