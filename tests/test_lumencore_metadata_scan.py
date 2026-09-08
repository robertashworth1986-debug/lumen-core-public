from __future__ import annotations

import builtins
import importlib.util
import json
import os
import sqlite3
import stat
import shutil
from contextlib import contextmanager
from pathlib import Path
from types import SimpleNamespace

import pytest

MODULE_PATH = Path(__file__).resolve().parents[1] / "code" / "ops" / "lumencore_metadata_scan.py"
SPEC = importlib.util.spec_from_file_location("lumencore_metadata_scan", MODULE_PATH)
assert SPEC and SPEC.loader
MODULE = importlib.util.module_from_spec(SPEC)
SPEC.loader.exec_module(MODULE)


def test_files_empty_directories_overlapping_roots_and_private_aggregate(tmp_path):
    root = tmp_path / "private-project"
    child = root / "empty"
    child.mkdir(parents=True)
    (root / "secret-name.txt").write_text("not read", encoding="utf-8")
    connection = sqlite3.connect(":memory:")
    result = MODULE.scan_metadata_roots(connection, [root, child, root])
    assert result["status"] == "COMPLETE"
    assert result["entry_count"] == 3
    assert result["directory_count"] == 2
    assert result["file_count"] == 1
    assert result["root_count"] == 2
    assert result["logical_bytes_observed"] == 8
    assert result["deletions_inferred"] is False
    assert str(tmp_path) not in json.dumps(result)
    assert "secret-name" not in json.dumps(result)
    assert connection.execute("SELECT COUNT(*) FROM metadata_scan_queue WHERE status='complete'").fetchone()[0] == 2
    assert connection.execute("SELECT COUNT(*) FROM metadata_scan_roots WHERE covered_by_root_key IS NOT NULL").fetchone()[0] == 1


def test_no_file_content_reads_including_credentials_and_archives(tmp_path, monkeypatch):
    root = tmp_path / "root"
    (root / ".ssh").mkdir(parents=True)
    (root / ".ssh" / "key").write_text("never read")
    (root / "archive.zip").write_bytes(b"not an archive")
    (root / ".env").write_text("do not read")
    connection = sqlite3.connect(":memory:")

    def forbidden(*args, **kwargs):
        raise AssertionError("file contents must not be opened")

    with monkeypatch.context() as patch:
        patch.setattr(builtins, "open", forbidden)
        patch.setattr(Path, "open", forbidden)
        patch.setattr(os, "open", forbidden)
        result = MODULE.scan_metadata_roots(connection, [root])
    assert result["status"] == "COMPLETE_WITH_EXCLUSIONS"
    assert result["file_count"] == 2
    assert result["excluded_entry_count"] == 1
    assert result["file_contents_opened"] is False
    assert connection.execute("SELECT COUNT(*) FROM metadata_entries WHERE absolute_path LIKE '%key'").fetchone()[0] == 0


def test_partial_scan_resumes_directory_without_losing_tail(tmp_path):
    root = tmp_path / "root"
    root.mkdir()
    for index in range(9):
        (root / f"file-{index}").write_text("x")
    connection = sqlite3.connect(":memory:")
    summaries = []
    for _ in range(10):
        result = MODULE.scan_metadata_roots(connection, [root], max_entries=2, progress_callback=summaries.append)
        assert result["entries_added_this_invocation"] <= 2
        if result["status"] != "PARTIAL":
            break
    assert result["status"] == "COMPLETE"
    assert result["entry_count"] == 10
    assert result["file_count"] == 9
    assert connection.execute("SELECT COUNT(*) FROM metadata_scan_runs").fetchone()[0] == 1
    assert result["invocation_count"] == 5
    assert all(str(root) not in json.dumps(item) for item in summaries)


def test_changed_policy_rejected_while_partial_then_completed_run_retained(tmp_path):
    root = tmp_path / "root"
    root.mkdir()
    (root / "file").write_text("x")
    connection = sqlite3.connect(":memory:")
    first = MODULE.scan_metadata_roots(connection, [root], max_entries=1)
    assert first["status"] == "PARTIAL"
    with pytest.raises(ValueError, match="different policy"):
        MODULE.scan_metadata_roots(connection, [root], excluded_roots=[root / "other"])
    complete = MODULE.scan_metadata_roots(connection, [root])
    later = MODULE.scan_metadata_roots(connection, [root])
    assert complete["scan_id"] == first["scan_id"]
    assert later["scan_id"] != complete["scan_id"]
    assert connection.execute("SELECT COUNT(*) FROM metadata_scan_runs").fetchone()[0] == 2


def test_excluded_output_tree_is_recorded_but_not_enumerated(tmp_path):
    root = tmp_path / "root"
    output = root / "private-index-output"
    output.mkdir(parents=True)
    (output / "state.sqlite3").write_text("not included")
    connection = sqlite3.connect(":memory:")
    result = MODULE.scan_metadata_roots(connection, [root], excluded_roots=[output])
    assert result["entry_count"] == 2
    assert result["excluded_entry_count"] == 1
    assert result["file_count"] == 0
    assert result["coverage_complete_without_exclusions"] is False


def _fake_info(real, *, attributes=0, tag=0, mode=None):
    return SimpleNamespace(st_mode=real.st_mode if mode is None else mode,
                           st_size=real.st_size, st_mtime_ns=real.st_mtime_ns,
                           st_file_attributes=attributes, st_reparse_tag=tag)


def _patch_metadata(monkeypatch, provider):
    """Inject both direct-path and cached-entry metadata at their actual hooks."""
    def entry_metadata(entry):
        path = entry.path
        if os.name == "nt" and path.startswith("\\\\?\\UNC\\"):
            path = "\\\\" + path[8:]
        elif os.name == "nt" and path.startswith("\\\\?\\"):
            path = path[4:]
        return provider(path, follow_symlinks=False)

    monkeypatch.setattr(MODULE, "_namespace_stat", provider)
    monkeypatch.setattr(MODULE, "_entry_stat", entry_metadata)


@pytest.mark.parametrize("tag", [0xA0000003, 0xA000000C, 0x900000FE])
def test_junction_symlink_unknown_reparse_not_traversed(tmp_path, monkeypatch, tag):
    root = tmp_path / "root"
    boundary = root / "link"
    boundary.mkdir(parents=True)
    (boundary / "must-not-see").write_text("outside")
    original = os.stat

    def metadata(path, *args, **kwargs):
        value = original(path, *args, **kwargs)
        if os.fspath(path) == str(boundary):
            return _fake_info(value, attributes=MODULE.REPARSE, tag=tag)
        return value

    _patch_metadata(monkeypatch, metadata)
    connection = sqlite3.connect(":memory:")
    result = MODULE.scan_metadata_roots(connection, [root])
    assert result["entry_count"] == 2
    assert result["reparse_boundary_count"] == 1
    assert result["file_count"] == 0


@pytest.mark.parametrize("tag", [0x9000001A, 0x9000101A, 0x9000F01A])
def test_known_cloud_namespace_metadata_without_hydration(tmp_path, monkeypatch, tag):
    root = tmp_path / "cloud"
    root.mkdir()
    placeholder = root / "online-only.bin"
    placeholder.write_bytes(b"placeholder")
    original = os.stat

    def metadata(path, *args, **kwargs):
        value = original(path, *args, **kwargs)
        if os.fspath(path) in {str(root), str(placeholder)}:
            return _fake_info(value, attributes=MODULE.REPARSE | 0x00400000, tag=tag)
        return value

    _patch_metadata(monkeypatch, metadata)
    connection = sqlite3.connect(":memory:")
    result = MODULE.scan_metadata_roots(connection, [root])
    assert result["status"] == "COMPLETE"
    assert result["placeholder_count"] == 2
    assert result["file_count"] == 1
    assert result["cloud_hydration_requested"] is False


def test_missing_and_denied_roots_private_errors_public_counts(tmp_path, monkeypatch):
    denied = tmp_path / "denied-private-name"
    denied.mkdir()
    missing = tmp_path / "missing"
    original = os.scandir

    def scandir(path):
        if os.fspath(path) in {str(denied), MODULE._native_path(str(denied))}:
            raise PermissionError(13, "private pathname " + str(denied))
        return original(path)

    monkeypatch.setattr(MODULE.os, "scandir", scandir)
    connection = sqlite3.connect(":memory:")
    result = MODULE.scan_metadata_roots(connection, [missing, denied])
    assert result["status"] == "COMPLETE_WITH_GAPS"
    assert result["error_count"] == 2
    assert result["coverage_complete_without_exclusions"] is False
    assert result["pending_directory_count"] == 0
    assert "private-name" not in json.dumps(result)
    assert connection.execute("SELECT COUNT(*) FROM metadata_scan_errors").fetchone()[0] == 2


def test_parent_partial_does_not_claim_overlapping_child_complete(tmp_path):
    root = tmp_path / "root"
    child = root / "child"
    child.mkdir(parents=True)
    (child / "item").write_text("x")
    connection = sqlite3.connect(":memory:")
    result = MODULE.scan_metadata_roots(connection, [root, child], max_entries=1)
    assert result["status"] == "PARTIAL"
    assert set(row[0] for row in connection.execute("SELECT status FROM metadata_scan_roots")) == {"PARTIAL"}


def test_time_cap_and_callback_interrupt_preserve_queue(tmp_path, monkeypatch):
    root = tmp_path / "root"
    root.mkdir()
    connection = sqlite3.connect(":memory:")
    values = iter([0.0, 2.0])
    with monkeypatch.context() as patch:
        patch.setattr(MODULE.time, "monotonic", lambda: next(values))
        result = MODULE.scan_metadata_roots(connection, [root], max_seconds=1)
    assert result["status"] == "PARTIAL"
    assert result["entry_count"] == 0
    assert MODULE.scan_metadata_roots(connection, [root])["status"] == "COMPLETE"


def test_existing_unrelated_tables_are_not_modified(tmp_path):
    connection = sqlite3.connect(":memory:")
    connection.execute("CREATE TABLE assets(sentinel TEXT)")
    connection.execute("INSERT INTO assets VALUES ('unchanged')")
    MODULE.scan_metadata_roots(connection, [tmp_path])
    assert connection.execute("SELECT sentinel FROM assets").fetchone() == ("unchanged",)


def test_nested_declared_root_under_exclusion_is_not_complete(tmp_path):
    root = tmp_path / "root"
    excluded = root / "output"
    child = excluded / "child"
    child.mkdir(parents=True)
    connection = sqlite3.connect(":memory:")
    MODULE.scan_metadata_roots(connection, [root, child], excluded_roots=[excluded])
    _, key = MODULE._locator(child)
    status, excluded_count = connection.execute("SELECT status,excluded_entries FROM metadata_scan_roots WHERE path_key=?", (key,)).fetchone()
    assert status == "COMPLETE_WITH_EXCLUSIONS"
    assert excluded_count == 1


def test_root_inside_junction_is_not_traversed(tmp_path, monkeypatch):
    parent = tmp_path / "junction"
    root = parent / "root"
    root.mkdir(parents=True)
    (root / "private").write_text("x")
    original = os.stat

    def metadata(path, *args, **kwargs):
        value = original(path, *args, **kwargs)
        if os.fspath(path) == str(parent):
            return _fake_info(value, attributes=MODULE.REPARSE, tag=0xA0000003)
        return value

    _patch_metadata(monkeypatch, metadata)
    connection = sqlite3.connect(":memory:")
    result = MODULE.scan_metadata_roots(connection, [root])
    assert result["file_count"] == 0
    assert result["reparse_boundary_count"] == 1
    assert result["status"] == "COMPLETE_WITH_EXCLUSIONS"


def test_directory_becoming_junction_before_resume_is_not_traversed(tmp_path, monkeypatch):
    root = tmp_path / "root"
    root.mkdir()
    (root / "file").write_text("x")
    connection = sqlite3.connect(":memory:")
    assert MODULE.scan_metadata_roots(connection, [root], max_entries=1)["status"] == "PARTIAL"
    original = os.stat

    def metadata(path, *args, **kwargs):
        value = original(path, *args, **kwargs)
        if os.fspath(path) == str(root):
            return _fake_info(value, attributes=MODULE.REPARSE, tag=0xA0000003)
        return value

    _patch_metadata(monkeypatch, metadata)
    result = MODULE.scan_metadata_roots(connection, [root])
    assert result["status"] == "COMPLETE_WITH_EXCLUSIONS"
    assert result["file_count"] == 0


def test_dependency_git_and_cache_directories_are_not_silently_skipped(tmp_path):
    for directory in (".git", "node_modules", "__pycache__", ".cache"):
        target = tmp_path / directory
        target.mkdir()
        (target / "entry").write_text("x")
    connection = sqlite3.connect(":memory:")
    result = MODULE.scan_metadata_roots(connection, [tmp_path])
    assert result["status"] == "COMPLETE"
    assert result["file_count"] == 4
    assert result["directory_count"] == 5


def test_vanishing_child_is_a_metadata_gap_not_an_empty_file(tmp_path, monkeypatch):
    target = tmp_path / "vanished"
    target.write_text("x")
    original = os.stat

    def metadata(path, *args, **kwargs):
        if os.fspath(path) == str(target):
            raise FileNotFoundError(2, "vanished after enumeration")
        return original(path, *args, **kwargs)

    _patch_metadata(monkeypatch, metadata)
    connection = sqlite3.connect(":memory:")
    result = MODULE.scan_metadata_roots(connection, [tmp_path])
    assert result["status"] == "COMPLETE_WITH_GAPS"
    assert result["file_count"] == 0
    assert result["error_count"] == 1
    assert connection.execute("SELECT size_bytes FROM metadata_entries WHERE status='missing'").fetchone()[0] is None


def test_callback_interruption_keeps_committed_pending_work(tmp_path):
    child = tmp_path / "child"
    child.mkdir()
    (child / "file").write_text("x")
    connection = sqlite3.connect(":memory:")

    def interrupted(summary):
        raise KeyboardInterrupt()

    with pytest.raises(KeyboardInterrupt):
        MODULE.scan_metadata_roots(connection, [tmp_path], progress_callback=interrupted)
    assert connection.execute("SELECT status FROM metadata_scan_runs").fetchone()[0] == "PARTIAL"
    result = MODULE.scan_metadata_roots(connection, [tmp_path])
    assert result["status"] == "COMPLETE"
    assert result["file_count"] == 1
    assert result["entry_count"] == 3


def test_symlink_mode_is_a_boundary_even_without_windows_attributes(tmp_path, monkeypatch):
    target = tmp_path / "link"
    target.mkdir()
    original = os.stat

    def metadata(path, *args, **kwargs):
        info = original(path, *args, **kwargs)
        if os.fspath(path) == str(target):
            return _fake_info(info, mode=stat.S_IFLNK | 0o777)
        return info

    _patch_metadata(monkeypatch, metadata)
    result = MODULE.scan_metadata_roots(sqlite3.connect(":memory:"), [tmp_path])
    assert result["reparse_boundary_count"] == 1
    assert result["directory_count"] == 1


def test_time_limited_resume_reports_stall_and_retains_tail(tmp_path, monkeypatch):
    for index in range(4):
        (tmp_path / f"item-{index}").write_text("x")
    connection = sqlite3.connect(":memory:")
    initial = MODULE.scan_metadata_roots(connection, [tmp_path], max_entries=2)
    assert initial["status"] == "PARTIAL"
    values = iter([0.0, 0.0, 3.0])
    with monkeypatch.context() as patch:
        patch.setattr(MODULE.time, "monotonic", lambda: next(values))
        stalled = MODULE.scan_metadata_roots(connection, [tmp_path], max_seconds=2)
    assert stalled["status"] == "PARTIAL"
    assert stalled["resume_progress_stalled"] is True
    assert stalled["pending_directory_count"] == 1
    final = MODULE.scan_metadata_roots(connection, [tmp_path])
    assert final["file_count"] == 4
    assert final["status"] == "COMPLETE"
    assert final["concurrent_path_replacement_race_eliminated"] is False


@pytest.mark.parametrize("tag", [0x9000001A, 0x9000301A, 0x9000701A, 0x9000F01A])
def test_native_find_data_preserves_cloud_tag_and_timestamp(tag):
    ticks = 116444736000000000 + 1234567
    native = SimpleNamespace(dwFileAttributes=MODULE.REPARSE | 0x10,
                             dwReserved0=tag, nFileSizeHigh=0, nFileSizeLow=0,
                             ftLastWriteTime=SimpleNamespace(dwHighDateTime=ticks >> 32,
                                                            dwLowDateTime=ticks & 0xFFFFFFFF))
    info = MODULE._find_data_stat(native)
    record = MODULE._metadata("cloud", info)
    assert info.st_mtime_ns == 123456700
    assert record["reparse_tag"] == tag
    assert record["cloud"] is True
    assert record["traverse"] is True
    assert record["boundary"] is False
    assert record["placeholder"] == 1


def test_native_find_data_ignores_undefined_tag_without_reparse_attribute():
    native = SimpleNamespace(dwFileAttributes=0x20, dwReserved0=0xA000000C,
                             nFileSizeHigh=1, nFileSizeLow=2,
                             ftLastWriteTime=SimpleNamespace(dwHighDateTime=0, dwLowDateTime=0))
    info = MODULE._find_data_stat(native)
    assert info.st_reparse_tag == 0
    assert info.st_size == (1 << 32) + 2
    assert stat.S_ISREG(info.st_mode)


@pytest.mark.parametrize("interruption", [RuntimeError, KeyboardInterrupt])
def test_thread_exposure_restores_prior_mode_on_exception(monkeypatch, interruption):
    calls = []

    def mode(value):
        calls.append(value)
        return 1 if len(calls) == 1 else 2

    monkeypatch.setattr(MODULE, "_IS_WINDOWS", True)
    monkeypatch.setattr(MODULE, "_windows_namespace_api", lambda: SimpleNamespace(mode=mode))
    with pytest.raises(interruption):
        with MODULE._placeholder_exposure():
            raise interruption()
    assert calls == [2, 1]


@pytest.mark.parametrize("return_code", [-1, -2, 7])
def test_thread_exposure_failure_prevents_scan_or_database_changes(tmp_path, monkeypatch, return_code):
    monkeypatch.setattr(MODULE, "_IS_WINDOWS", True)
    monkeypatch.setattr(MODULE, "_windows_namespace_api", lambda: SimpleNamespace(mode=lambda value: return_code))
    connection = sqlite3.connect(":memory:")
    with pytest.raises(OSError, match="Cannot expose"):
        MODULE.scan_metadata_roots(connection, [tmp_path])
    assert connection.execute("SELECT COUNT(*) FROM sqlite_master").fetchone()[0] == 0


def test_missing_windows_metadata_api_fails_closed(tmp_path, monkeypatch):
    def unavailable():
        raise OSError("API unavailable")

    monkeypatch.setattr(MODULE, "_IS_WINDOWS", True)
    monkeypatch.setattr(MODULE, "_windows_namespace_api", unavailable)
    with pytest.raises(OSError, match="unavailable"):
        MODULE.scan_metadata_roots(sqlite3.connect(":memory:"), [tmp_path])


def test_thread_restore_failure_is_not_reported_as_success(monkeypatch):
    values = iter([0, -1])
    monkeypatch.setattr(MODULE, "_IS_WINDOWS", True)
    monkeypatch.setattr(MODULE, "_windows_namespace_api", lambda: SimpleNamespace(mode=lambda value: next(values)))
    with pytest.raises(OSError, match="Cannot restore"):
        with MODULE._placeholder_exposure():
            pass


@pytest.mark.skipif(os.name != "nt", reason="Native Windows namespace metadata")
def test_native_fixture_and_cached_entry_semantics_match(tmp_path):
    (tmp_path / "folder").mkdir()
    (tmp_path / "normal.bin").write_bytes(b"metadata fixture")
    (tmp_path / "executable.cmd").write_bytes(b"not executed")
    with MODULE._placeholder_exposure():
        with os.scandir(tmp_path) as entries:
            for entry in entries:
                native = MODULE._metadata(entry.path, MODULE._namespace_stat(entry.path))
                cached = MODULE._metadata(entry.path, MODULE._entry_stat(entry))
                assert native == cached


@pytest.mark.skipif(os.name != "nt", reason="Native Windows volume-root syntax")
def test_drive_root_fallback_never_enumerates_root_wildcard(tmp_path, monkeypatch):
    requested = []

    def attributes(path):
        requested.append(path)
        return 0x10

    def forbidden(*args):
        raise AssertionError("A drive root must not use FindFirstFile or root/*")

    monkeypatch.setattr(MODULE, "_windows_namespace_api", lambda: SimpleNamespace(attributes=attributes, first=forbidden))
    info = MODULE._namespace_stat(Path(tmp_path).anchor)
    assert stat.S_ISDIR(info.st_mode)
    assert info.st_reparse_tag == 0
    assert info.st_mtime_ns is None
    assert MODULE._metadata(Path(tmp_path).anchor, info)["mtime_ns"] is None
    assert len(requested) == 1 and "*" not in requested[0]


def test_cached_entry_failure_is_recorded_per_entry_and_scan_continues(tmp_path, monkeypatch):
    (tmp_path / "one").write_text("x")
    (tmp_path / "two").write_text("x")
    original = MODULE._entry_stat

    def metadata(entry):
        if entry.name == "one":
            raise PermissionError(13, "metadata unavailable")
        return original(entry)

    monkeypatch.setattr(MODULE, "_entry_stat", metadata)
    connection = sqlite3.connect(":memory:")
    result = MODULE.scan_metadata_roots(connection, [tmp_path])
    assert result["status"] == "COMPLETE_WITH_GAPS"
    assert result["error_count"] == 1
    assert result["file_count"] == 1


@pytest.mark.parametrize("suffix", ["*", "name?.txt"])
def test_native_query_rejects_globbing_before_lookup(tmp_path, suffix):
    with pytest.raises(OSError, match="exact filesystem path"):
        MODULE._native_path(str(tmp_path / suffix))


# These regressions intentionally expose the current raw-scandir Windows bug.
# The scanner source is frozen during its live checkpoint and is patched later.
@pytest.mark.skipif(os.name != "nt", reason="Windows extended-length enumeration")
def test_windows_scandir_receives_extended_length_directory_path(tmp_path, monkeypatch):
    requested = []

    @contextmanager
    def enumerate_empty(path):
        requested.append(os.fspath(path))
        yield iter(())

    monkeypatch.setattr(MODULE.os, "scandir", enumerate_empty)
    result = MODULE.scan_metadata_roots(sqlite3.connect(":memory:"), [tmp_path])
    assert result["status"] == "COMPLETE"
    assert requested == [MODULE._native_path(str(tmp_path))]


@pytest.mark.skipif(os.name != "nt", reason="Windows extended-length enumeration")
def test_extended_entry_path_reconstructs_lexical_child_key_on_resume(tmp_path, monkeypatch):
    child = tmp_path / "child.txt"
    extended_child = MODULE._native_path(str(child))
    info = SimpleNamespace(st_mode=stat.S_IFREG, st_size=7, st_mtime_ns=123456700,
                           st_file_attributes=0x20, st_reparse_tag=0)
    entry = SimpleNamespace(name=child.name, path=extended_child,
                            stat=lambda *, follow_symlinks: info)

    @contextmanager
    def enumerate_child(path):
        yield iter([entry])

    monkeypatch.setattr(MODULE.os, "scandir", enumerate_child)
    connection = sqlite3.connect(":memory:")
    first = MODULE.scan_metadata_roots(connection, [tmp_path, child], max_entries=1)
    assert first["status"] == "PARTIAL"
    final = MODULE.scan_metadata_roots(connection, [tmp_path, child], max_entries=1)
    assert final["scan_id"] == first["scan_id"]
    assert final["status"] == "COMPLETE"
    assert final["file_count"] == 1
    _, root_key = MODULE._locator(tmp_path)
    _, child_key = MODULE._locator(child)
    rows = connection.execute("SELECT path_key,absolute_path,parent_key FROM metadata_entries WHERE scan_id=?",
                              (first["scan_id"],)).fetchall()
    assert {row[0] for row in rows} == {root_key, child_key}
    child_row = next(row for row in rows if row[0] == child_key)
    assert child_row[1] == str(child)
    assert child_row[2] == root_key
    assert not any(row[0].startswith("//?/") for row in rows)


@pytest.mark.skipif(os.name != "nt", reason="Actual Windows long-path fixture")
def test_windows_long_directory_is_enumerated_without_missing_gap(tmp_path):
    fixture_root = tmp_path / "namespace_long_fixture"
    directory = fixture_root
    for index in range(6):
        directory = directory / (f"segment-{index}-" + "x" * 40)
    assert len(str(directory)) > 260
    fixture_absolute = os.path.abspath(fixture_root)
    temporary_absolute = os.path.abspath(tmp_path)
    assert os.path.normcase(os.path.commonpath([fixture_absolute, temporary_absolute])) == os.path.normcase(temporary_absolute)
    assert fixture_absolute != temporary_absolute
    try:
        Path(MODULE._native_path(str(directory))).mkdir(parents=True)
        Path(MODULE._native_path(str(directory / "payload.txt"))).write_bytes(b"fixture")
        connection = sqlite3.connect(":memory:")
        result = MODULE.scan_metadata_roots(connection, [directory])
        assert result["status"] == "COMPLETE"
        assert result["file_count"] == 1
        assert result["error_count"] == 0
        _, child_key = MODULE._locator(directory / "payload.txt")
        keys = {row[0] for row in connection.execute("SELECT path_key FROM metadata_entries")}
        assert child_key in keys
        assert not any(key.startswith("//?/") for key in keys)
    finally:
        # This newly-created subtree was checked above to be strictly inside
        # pytest's private fixture root. Extended syntax also makes cleanup
        # reliable on Windows without shell deletion or traversing other roots.
        shutil.rmtree(MODULE._native_path(fixture_absolute))


def _missing_directory_error(code=3):
    error = FileNotFoundError(2, "fixture directory enumeration unavailable")
    error.winerror = code
    return error


def _switchable_scandir_failures(monkeypatch, failures):
    original = MODULE.os.scandir

    def scandir(path):
        for target, error in failures.items():
            candidates = {str(target)}
            if os.name == "nt":
                candidates.add(MODULE._native_path(str(target)))
            if os.fspath(path) in candidates:
                raise error
        return original(path)

    monkeypatch.setattr(MODULE.os, "scandir", scandir)


def test_explicit_retry_resumes_completed_scan_and_retains_resolved_error_history(tmp_path, monkeypatch):
    (tmp_path / "child.txt").write_text("x")
    failures = {tmp_path: _missing_directory_error()}
    _switchable_scandir_failures(monkeypatch, failures)
    connection = sqlite3.connect(":memory:")
    initial = MODULE.scan_metadata_roots(connection, [tmp_path])
    assert initial["status"] == "COMPLETE_WITH_GAPS"
    assert initial["error_count"] == 1
    failures.clear()
    retried = MODULE.scan_metadata_roots(connection, [tmp_path], retry_missing_directories=True)
    assert retried["scan_id"] == initial["scan_id"]
    assert retried["status"] == "COMPLETE"
    assert retried["file_count"] == 1
    assert retried["error_count"] == 0
    assert connection.execute("SELECT COUNT(*) FROM metadata_scan_runs").fetchone()[0] == 1
    assert connection.execute("SELECT COUNT(*) FROM metadata_scan_errors").fetchone()[0] == 0
    _, key = MODULE._locator(tmp_path)
    assert connection.execute("SELECT path_key,error_code,outcome FROM metadata_scan_error_history").fetchall() == [(key, 3, "resolved")]


def test_partial_retry_keeps_active_gap_until_no_flag_resume_exhausts_directory(tmp_path, monkeypatch):
    for index in range(3):
        (tmp_path / f"child-{index}.txt").write_text("x")
    failures = {tmp_path: _missing_directory_error()}
    _switchable_scandir_failures(monkeypatch, failures)
    connection = sqlite3.connect(":memory:")
    initial = MODULE.scan_metadata_roots(connection, [tmp_path])
    failures.clear()
    partial = MODULE.scan_metadata_roots(connection, [tmp_path], retry_missing_directories=True, max_entries=1)
    assert partial["scan_id"] == initial["scan_id"]
    assert partial["status"] == "PARTIAL"
    assert partial["error_count"] == 1
    assert connection.execute("SELECT COUNT(*) FROM metadata_scan_errors").fetchone()[0] == 1
    assert connection.execute("SELECT COUNT(*) FROM metadata_scan_error_history").fetchone()[0] == 1
    assert connection.execute("SELECT COUNT(*) FROM metadata_scan_error_history WHERE outcome='resolved'").fetchone()[0] == 0
    completed = MODULE.scan_metadata_roots(connection, [tmp_path])
    assert completed["scan_id"] == initial["scan_id"]
    assert completed["status"] == "COMPLETE"
    assert completed["error_count"] == 0
    assert completed["file_count"] == 3
    assert connection.execute("SELECT outcome FROM metadata_scan_error_history").fetchall() == [("resolved",)]


def test_failed_explicit_retry_retains_gap_and_records_each_attempt(tmp_path, monkeypatch):
    failures = {tmp_path: _missing_directory_error()}
    _switchable_scandir_failures(monkeypatch, failures)
    connection = sqlite3.connect(":memory:")
    initial = MODULE.scan_metadata_roots(connection, [tmp_path])
    original_error = connection.execute("SELECT operation,error_type,error_code,private_message,observed_utc FROM metadata_scan_errors").fetchone()
    for expected_attempts in (1, 2):
        result = MODULE.scan_metadata_roots(connection, [tmp_path], retry_missing_directories=True)
        assert result["scan_id"] == initial["scan_id"]
        assert result["status"] == "COMPLETE_WITH_GAPS"
        assert result["error_count"] == 1
        assert connection.execute("SELECT COUNT(*) FROM metadata_scan_errors").fetchone()[0] == 1
        assert connection.execute("SELECT operation,error_type,error_code,private_message,observed_utc FROM metadata_scan_errors").fetchone() == original_error
        assert connection.execute("SELECT COUNT(*) FROM metadata_scan_error_history").fetchone()[0] == expected_attempts
        assert connection.execute("SELECT COUNT(*) FROM metadata_scan_error_history WHERE outcome='resolved'").fetchone()[0] == 0
        archived = connection.execute("SELECT operation,error_type,error_code,private_message FROM metadata_scan_error_history").fetchall()
        assert all(row == original_error[:4] for row in archived)


def test_retry_selects_only_failed_scandir_windows_code_three(tmp_path, monkeypatch):
    missing, denied, code_two, stat_gap = [tmp_path / name for name in ("missing", "denied", "code-two", "stat-gap")]
    for root in (missing, denied, code_two, stat_gap):
        root.mkdir()
    (missing / "child").write_text("x")
    (stat_gap / "vanished-file").write_text("x")
    denied_error = PermissionError(13, "fixture denied")
    denied_error.winerror = 5
    failures = {missing: _missing_directory_error(), denied: denied_error, code_two: _missing_directory_error(2)}
    _switchable_scandir_failures(monkeypatch, failures)
    original_entry = MODULE._entry_stat

    def entry_info(entry):
        if entry.name == "vanished-file":
            raise _missing_directory_error()
        return original_entry(entry)

    monkeypatch.setattr(MODULE, "_entry_stat", entry_info)
    connection = sqlite3.connect(":memory:")
    roots = [missing, denied, code_two, stat_gap]
    initial = MODULE.scan_metadata_roots(connection, roots)
    assert initial["error_count"] == 4
    failures.pop(missing)
    retried = MODULE.scan_metadata_roots(connection, roots, retry_missing_directories=True)
    assert retried["scan_id"] == initial["scan_id"]
    assert retried["error_count"] == 3
    assert retried["status"] == "COMPLETE_WITH_GAPS"
    assert connection.execute("SELECT COUNT(*) FROM metadata_scan_error_history").fetchone()[0] == 1
    assert set(connection.execute("SELECT operation,error_code FROM metadata_scan_errors")) == {("scandir", 5), ("scandir", 2), ("stat", 3)}


@pytest.mark.parametrize("value", [0, 1, "true", None])
def test_retry_flag_requires_strict_boolean(tmp_path, value):
    connection = sqlite3.connect(":memory:")
    with pytest.raises(ValueError):
        MODULE.scan_metadata_roots(connection, [tmp_path], retry_missing_directories=value)
    assert connection.execute("SELECT COUNT(*) FROM sqlite_master").fetchone()[0] == 0


def test_retry_without_matching_prior_scan_does_not_start_new_run(tmp_path):
    connection = sqlite3.connect(":memory:")
    with pytest.raises(ValueError):
        MODULE.scan_metadata_roots(connection, [tmp_path], retry_missing_directories=True)
    table = connection.execute("SELECT name FROM sqlite_master WHERE name='metadata_scan_runs'").fetchone()
    if table:
        assert connection.execute("SELECT COUNT(*) FROM metadata_scan_runs").fetchone()[0] == 0


def test_retry_does_not_clear_other_error_operation_at_same_directory(tmp_path, monkeypatch):
    failures = {tmp_path: _missing_directory_error()}
    _switchable_scandir_failures(monkeypatch, failures)
    connection = sqlite3.connect(":memory:")
    initial = MODULE.scan_metadata_roots(connection, [tmp_path])
    _, key = MODULE._locator(tmp_path)
    connection.execute("INSERT INTO metadata_scan_errors VALUES (?,?,?,?,?,?,?)",
                       (initial["scan_id"], key, "stat", "FileNotFoundError", 3,
                        "separate retained metadata gap", MODULE._utc()))
    connection.commit()
    failures.clear()
    result = MODULE.scan_metadata_roots(connection, [tmp_path], retry_missing_directories=True)
    assert result["error_count"] == 1
    assert result["status"] == "COMPLETE_WITH_GAPS"
    assert connection.execute("SELECT operation,private_message FROM metadata_scan_errors").fetchall() == [("stat", "separate retained metadata gap")]
    assert connection.execute("SELECT operation,outcome FROM metadata_scan_error_history").fetchall() == [("scandir", "resolved")]


def test_reopened_completed_scan_reports_stalled_retry_without_new_entries(tmp_path, monkeypatch):
    failures = {tmp_path: _missing_directory_error()}
    _switchable_scandir_failures(monkeypatch, failures)
    connection = sqlite3.connect(":memory:")
    initial = MODULE.scan_metadata_roots(connection, [tmp_path])
    failures.clear()
    moments = iter([0.0, 2.0])
    with monkeypatch.context() as clock_patch:
        clock_patch.setattr(MODULE.time, "monotonic", lambda: next(moments))
        partial = MODULE.scan_metadata_roots(connection, [tmp_path], retry_missing_directories=True, max_seconds=1)
    assert partial["scan_id"] == initial["scan_id"]
    assert partial["status"] == "PARTIAL"
    assert partial["entries_added_this_invocation"] == 0
    assert partial["resume_progress_stalled"] is True
    assert partial["error_count"] == 1
    assert connection.execute("SELECT COUNT(*) FROM metadata_scan_error_history WHERE outcome='resolved'").fetchone()[0] == 0


def test_retry_never_jumps_back_past_latest_completed_matching_run(tmp_path, monkeypatch):
    failures = {tmp_path: _missing_directory_error()}
    _switchable_scandir_failures(monkeypatch, failures)
    connection = sqlite3.connect(":memory:")
    older = MODULE.scan_metadata_roots(connection, [tmp_path])
    failures.clear()
    latest = MODULE.scan_metadata_roots(connection, [tmp_path])
    assert latest["scan_id"] != older["scan_id"]
    assert latest["status"] == "COMPLETE"
    try:
        result = MODULE.scan_metadata_roots(connection, [tmp_path], retry_missing_directories=True)
    except ValueError:
        pass  # An explicit no-eligible-retry error is acceptable.
    else:
        assert result["scan_id"] == latest["scan_id"]  # A latest-run no-op is also safe.
    assert connection.execute("SELECT invocation_count FROM metadata_scan_runs WHERE scan_id=?", (older["scan_id"],)).fetchone()[0] == 1
    assert connection.execute("SELECT COUNT(*) FROM metadata_scan_runs").fetchone()[0] == 2
    assert connection.execute("SELECT status FROM metadata_scan_queue WHERE scan_id=?", (older["scan_id"],)).fetchone()[0] == "failed"


def test_retry_iterator_failure_keeps_original_error_until_exhaustion(tmp_path, monkeypatch):
    (tmp_path / "child.txt").write_text("x")
    original_scandir = MODULE.os.scandir
    state = {"phase": "initial"}

    @contextmanager
    def scandir(path):
        if state["phase"] == "initial":
            raise _missing_directory_error()
        with original_scandir(path) as entries:
            if state["phase"] == "interrupted":
                def interrupted_entries():
                    yield next(entries)
                    raise _missing_directory_error()
                yield interrupted_entries()
            else:
                yield entries

    monkeypatch.setattr(MODULE.os, "scandir", scandir)
    connection = sqlite3.connect(":memory:")
    initial = MODULE.scan_metadata_roots(connection, [tmp_path])
    original_error = connection.execute("SELECT operation,error_type,error_code,private_message,observed_utc FROM metadata_scan_errors").fetchone()
    state["phase"] = "interrupted"
    failed = MODULE.scan_metadata_roots(connection, [tmp_path], retry_missing_directories=True)
    assert failed["scan_id"] == initial["scan_id"]
    assert failed["error_count"] == 1
    assert failed["file_count"] == 1
    assert connection.execute("SELECT operation,error_type,error_code,private_message,observed_utc FROM metadata_scan_errors").fetchone() == original_error
    assert connection.execute("SELECT COUNT(*) FROM metadata_scan_error_history WHERE outcome='resolved'").fetchone()[0] == 0
    state["phase"] = "complete"
    resolved = MODULE.scan_metadata_roots(connection, [tmp_path], retry_missing_directories=True)
    assert resolved["scan_id"] == initial["scan_id"]
    assert resolved["status"] == "COMPLETE"
    assert resolved["error_count"] == 0
    assert connection.execute("SELECT COUNT(*) FROM metadata_scan_error_history").fetchone()[0] == 2
    assert connection.execute("SELECT COUNT(*) FROM metadata_scan_error_history WHERE outcome='resolved'").fetchone()[0] == 1


def test_retry_new_permission_error_is_preserved_separately_from_original(tmp_path, monkeypatch):
    failures = {tmp_path: _missing_directory_error()}
    _switchable_scandir_failures(monkeypatch, failures)
    connection = sqlite3.connect(":memory:")
    initial = MODULE.scan_metadata_roots(connection, [tmp_path])
    original = connection.execute("SELECT * FROM metadata_scan_errors").fetchone()
    denied = PermissionError(13, "new retry permission failure")
    denied.winerror = 5
    failures[tmp_path] = denied
    retried = MODULE.scan_metadata_roots(connection, [tmp_path], retry_missing_directories=True)
    assert retried["scan_id"] == initial["scan_id"]
    assert retried["error_count"] == 1
    assert connection.execute("SELECT * FROM metadata_scan_errors").fetchone() == original
    outcome, payload = connection.execute("SELECT outcome,attempt_error_json FROM metadata_scan_error_history").fetchone()
    detail = json.loads(payload)
    assert outcome == "failed"
    assert detail["operation"] == "scandir"
    assert detail["error_type"] == "PermissionError"
    assert detail["error_code"] == 5
    assert "new retry permission failure" in detail["private_message"]


def test_retry_new_reparse_boundary_preserves_original_gap_and_new_tag(tmp_path, monkeypatch):
    failures = {tmp_path: _missing_directory_error()}
    _switchable_scandir_failures(monkeypatch, failures)
    connection = sqlite3.connect(":memory:")
    MODULE.scan_metadata_roots(connection, [tmp_path])
    original_error = connection.execute("SELECT * FROM metadata_scan_errors").fetchone()
    original_stat = MODULE._namespace_stat

    def metadata(path):
        value = original_stat(path)
        if os.fspath(path) == str(tmp_path):
            return _fake_info(value, attributes=MODULE.REPARSE, tag=0xA0000003)
        return value

    monkeypatch.setattr(MODULE, "_namespace_stat", metadata)
    failures.clear()
    result = MODULE.scan_metadata_roots(connection, [tmp_path], retry_missing_directories=True)
    assert result["error_count"] == 1
    assert result["reparse_boundary_count"] == 1
    assert connection.execute("SELECT * FROM metadata_scan_errors").fetchone() == original_error
    outcome, payload = connection.execute("SELECT outcome,attempt_error_json FROM metadata_scan_error_history").fetchone()
    assert outcome == "excluded"
    assert json.loads(payload)["reparse_tag"] == 0xA0000003
    assert connection.execute("SELECT status FROM metadata_scan_queue").fetchone()[0] == "excluded"


def test_retry_close_failure_does_not_resolve_even_after_last_entry(tmp_path, monkeypatch):
    (tmp_path / "child").write_text("x")
    original_scandir = MODULE.os.scandir
    state = {"phase": "initial"}

    @contextmanager
    def scandir(path):
        if state["phase"] == "initial":
            raise _missing_directory_error()
        with original_scandir(path) as entries:
            yield entries
        if state["phase"] == "close-failed":
            error = PermissionError(13, "fixture close failure")
            error.winerror = 5
            raise error

    monkeypatch.setattr(MODULE.os, "scandir", scandir)
    connection = sqlite3.connect(":memory:")
    MODULE.scan_metadata_roots(connection, [tmp_path])
    original_error = connection.execute("SELECT * FROM metadata_scan_errors").fetchone()
    state["phase"] = "close-failed"
    failed = MODULE.scan_metadata_roots(connection, [tmp_path], retry_missing_directories=True)
    assert failed["file_count"] == 1
    assert failed["error_count"] == 1
    assert connection.execute("SELECT * FROM metadata_scan_errors").fetchone() == original_error
    outcome, payload = connection.execute("SELECT outcome,attempt_error_json FROM metadata_scan_error_history").fetchone()
    assert outcome == "failed"
    assert "close failure" in json.loads(payload)["private_message"]
    assert connection.execute("SELECT status FROM metadata_scan_queue").fetchone()[0] == "failed"


def test_retry_ancestor_failure_is_audited_and_can_be_retried_again(tmp_path, monkeypatch):
    failures = {tmp_path: _missing_directory_error()}
    _switchable_scandir_failures(monkeypatch, failures)
    connection = sqlite3.connect(":memory:")
    initial = MODULE.scan_metadata_roots(connection, [tmp_path])
    original_error = connection.execute("SELECT * FROM metadata_scan_errors").fetchone()
    original_stat = MODULE._namespace_stat
    state = {"deny_ancestor": True}

    def metadata(path):
        if state["deny_ancestor"] and os.fspath(path) == str(tmp_path.parent):
            error = PermissionError(13, "fixture ancestor failure")
            error.winerror = 5
            raise error
        return original_stat(path)

    monkeypatch.setattr(MODULE, "_namespace_stat", metadata)
    failures.clear()
    failed = MODULE.scan_metadata_roots(connection, [tmp_path], retry_missing_directories=True)
    assert failed["error_count"] == 1
    assert connection.execute("SELECT * FROM metadata_scan_errors").fetchone() == original_error
    detail = json.loads(connection.execute("SELECT attempt_error_json FROM metadata_scan_error_history").fetchone()[0])
    assert detail["operation"] == "ancestor_stat"
    assert detail["error_type"] == "PermissionError"
    state["deny_ancestor"] = False
    completed = MODULE.scan_metadata_roots(connection, [tmp_path], retry_missing_directories=True)
    assert completed["scan_id"] == initial["scan_id"]
    assert completed["status"] == "COMPLETE"
    assert completed["error_count"] == 0
    assert connection.execute("SELECT outcome FROM metadata_scan_error_history ORDER BY retry_invocation").fetchall() == [("failed",), ("resolved",)]


def test_retry_history_resolution_failure_rolls_back_active_error_and_queue(tmp_path, monkeypatch):
    failures = {tmp_path: _missing_directory_error()}
    _switchable_scandir_failures(monkeypatch, failures)
    connection = sqlite3.connect(":memory:")
    initial = MODULE.scan_metadata_roots(connection, [tmp_path])
    original_error = connection.execute("SELECT * FROM metadata_scan_errors").fetchone()
    connection.execute("""CREATE TRIGGER reject_resolution BEFORE UPDATE ON metadata_scan_error_history
        WHEN NEW.outcome='resolved' BEGIN SELECT RAISE(ABORT, 'injected history failure'); END""")
    connection.commit()
    failures.clear()
    with pytest.raises(sqlite3.IntegrityError, match="injected history failure"):
        MODULE.scan_metadata_roots(connection, [tmp_path], retry_missing_directories=True)
    assert connection.execute("SELECT * FROM metadata_scan_errors").fetchone() == original_error
    assert connection.execute("SELECT status FROM metadata_scan_queue").fetchone()[0] == "pending"
    assert connection.execute("SELECT outcome FROM metadata_scan_error_history").fetchone()[0] == "pending"
    assert connection.execute("SELECT status FROM metadata_scan_runs").fetchone()[0] == "PARTIAL"
    connection.execute("DROP TRIGGER reject_resolution")
    connection.commit()
    resumed = MODULE.scan_metadata_roots(connection, [tmp_path])
    assert resumed["scan_id"] == initial["scan_id"]
    assert resumed["status"] == "COMPLETE"
    assert resumed["error_count"] == 0


def test_retry_queue_failure_rolls_back_archive_and_invocation_increment(tmp_path, monkeypatch):
    failures = {tmp_path: _missing_directory_error()}
    _switchable_scandir_failures(monkeypatch, failures)
    connection = sqlite3.connect(":memory:")
    MODULE.scan_metadata_roots(connection, [tmp_path])
    original_error = connection.execute("SELECT * FROM metadata_scan_errors").fetchone()
    connection.execute("""CREATE TRIGGER reject_requeue BEFORE UPDATE ON metadata_scan_queue
        WHEN NEW.status='pending' BEGIN SELECT RAISE(ABORT, 'injected queue failure'); END""")
    connection.commit()
    with pytest.raises(sqlite3.IntegrityError, match="injected queue failure"):
        MODULE.scan_metadata_roots(connection, [tmp_path], retry_missing_directories=True)
    assert connection.execute("SELECT * FROM metadata_scan_errors").fetchone() == original_error
    assert connection.execute("SELECT status FROM metadata_scan_queue").fetchone()[0] == "failed"
    assert connection.execute("SELECT COUNT(*) FROM metadata_scan_error_history").fetchone()[0] == 0
    assert connection.execute("SELECT status,invocation_count FROM metadata_scan_runs").fetchone() == ("COMPLETE_WITH_GAPS", 1)
