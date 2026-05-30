"""Tests for the treesnap command-line interface."""

from __future__ import annotations

import json

from treesnap import cli


def _snapshot(tmp_path, target, out):
    code = cli.main(["snapshot", str(target), "-o", str(out)])
    assert code == 0
    return json.loads(out.read_text())


def test_snapshot_writes_manifest_json(tmp_path):
    (tmp_path / "a.txt").write_bytes(b"alpha")
    out = tmp_path / "snap.json"
    manifest = _snapshot(tmp_path, tmp_path, out)
    assert manifest["version"] == 1
    assert [e["path"] for e in manifest["entries"]] == ["a.txt"]


def test_snapshot_to_stdout_when_no_output_given(tmp_path, capsys):
    (tmp_path / "a.txt").write_bytes(b"alpha")
    code = cli.main(["snapshot", str(tmp_path)])
    assert code == 0
    payload = json.loads(capsys.readouterr().out)
    assert payload["entries"][0]["path"] == "a.txt"


def test_diff_human_output_lists_changes(tmp_path, capsys):
    src = tmp_path / "src"
    src.mkdir()
    (src / "keep.txt").write_bytes(b"keep")
    (src / "old.txt").write_bytes(b"old")
    old_snap = tmp_path / "old.json"
    _snapshot(tmp_path, src, old_snap)

    (src / "old.txt").unlink()
    (src / "new.txt").write_bytes(b"new")
    new_snap = tmp_path / "new.json"
    _snapshot(tmp_path, src, new_snap)

    code = cli.main(["diff", str(old_snap), str(new_snap)])
    out = capsys.readouterr().out
    assert code == 0
    assert "new.txt" in out
    assert "old.txt" in out


def test_diff_detects_move_in_output(tmp_path, capsys):
    src = tmp_path / "src"
    src.mkdir()
    (src / "here.txt").write_bytes(b"movable content")
    old_snap = tmp_path / "old.json"
    _snapshot(tmp_path, src, old_snap)

    (src / "here.txt").rename(src / "there.txt")
    new_snap = tmp_path / "new.json"
    _snapshot(tmp_path, src, new_snap)

    code = cli.main(["diff", str(old_snap), str(new_snap)])
    out = capsys.readouterr().out
    assert code == 0
    assert "here.txt" in out and "there.txt" in out
    assert "->" in out or "→" in out


def test_diff_json_output_is_machine_readable(tmp_path, capsys):
    src = tmp_path / "src"
    src.mkdir()
    (src / "f.txt").write_bytes(b"one")
    old_snap = tmp_path / "old.json"
    _snapshot(tmp_path, src, old_snap)

    (src / "f.txt").write_bytes(b"two")
    new_snap = tmp_path / "new.json"
    _snapshot(tmp_path, src, new_snap)

    code = cli.main(["diff", str(old_snap), str(new_snap), "--json"])
    payload = json.loads(capsys.readouterr().out)
    assert code == 0
    assert payload["modified"] == ["f.txt"]


def test_diff_exit_code_flag_signals_changes(tmp_path):
    src = tmp_path / "src"
    src.mkdir()
    (src / "f.txt").write_bytes(b"one")
    old_snap = tmp_path / "old.json"
    _snapshot(tmp_path, src, old_snap)
    (src / "f.txt").write_bytes(b"two")
    new_snap = tmp_path / "new.json"
    _snapshot(tmp_path, src, new_snap)

    assert cli.main(["diff", str(old_snap), str(new_snap), "--exit-code"]) == 1


def test_diff_exit_code_flag_zero_when_identical(tmp_path):
    src = tmp_path / "src"
    src.mkdir()
    (src / "f.txt").write_bytes(b"one")
    snap = tmp_path / "snap.json"
    _snapshot(tmp_path, src, snap)
    assert cli.main(["diff", str(snap), str(snap), "--exit-code"]) == 0


def test_dupes_reports_duplicate_groups(tmp_path, capsys):
    (tmp_path / "a.txt").write_bytes(b"same")
    (tmp_path / "b.txt").write_bytes(b"same")
    (tmp_path / "c.txt").write_bytes(b"unique")
    code = cli.main(["dupes", str(tmp_path)])
    out = capsys.readouterr().out
    assert code == 0
    assert "a.txt" in out and "b.txt" in out
    assert "c.txt" not in out


def test_missing_manifest_file_errors_cleanly(tmp_path, capsys):
    code = cli.main(["diff", str(tmp_path / "nope.json"), str(tmp_path / "nada.json")])
    assert code == 2
    assert "nope.json" in capsys.readouterr().err
