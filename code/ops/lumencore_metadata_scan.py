"""Resumable namespace-only scanning into the canonical private estate database.

No file contents are opened. Paths and error messages remain in the supplied
database; the return value and progress callbacks contain aggregate data only.
An unfinished scan resumes only with exactly the same normalized policy. A
changed policy raises ValueError; a completed policy normally starts a new
retained run. Explicit missing-directory retries can reopen the latest matching
run, retaining original errors in private history. Summary error counts describe
currently unresolved gap identities, not historical error occurrences.
Directory restart on resume is deliberate: existing entries are skipped by key,
so a capped directory never loses its unvisited tail. This is not an atomic
filesystem snapshot, a physical-byte inventory, or a deletion detector.
Path-based metadata APIs cannot eliminate concurrent directory-replacement races
between reparse checks and enumeration; callers must not claim atomic no-link
isolation. With very small time budgets, replaying an already-seen directory
prefix can exhaust an invocation. Such no-progress resumes are reported; increase
the time budget or use an entry cap with max_seconds=0 for that continuation.
"""
from __future__ import annotations

import hashlib
import ctypes
import json
import math
import os
import sqlite3
import stat
import time
import uuid
from datetime import datetime, timezone
from contextlib import contextmanager
from functools import lru_cache
from pathlib import Path
from types import SimpleNamespace
from typing import Callable

REPARSE = 0x00000400
PLACEHOLDER_ATTRIBUTES = 0x00001000 | 0x00040000 | 0x00400000
CLOUD_TAG = 0x9000001A
_IS_WINDOWS = os.name == "nt"
CREDENTIAL_DIRECTORY_NAMES = frozenset({".ssh", ".gnupg"})
CREDENTIAL_DIRECTORY_SUFFIXES = (
    "/appdata/local/microsoft/credentials",
    "/appdata/roaming/microsoft/credentials",
    "/appdata/local/microsoft/vault",
    "/appdata/roaming/microsoft/vault",
    "/appdata/roaming/microsoft/protect",
)


@lru_cache(maxsize=1)
def _windows_namespace_api():
    """Load only metadata-enumeration APIs; never acquire a file-data handle."""
    from ctypes import wintypes as w

    class FindData(ctypes.Structure):
        _fields_ = [
            ("dwFileAttributes", w.DWORD), ("ftCreationTime", w.FILETIME),
            ("ftLastAccessTime", w.FILETIME), ("ftLastWriteTime", w.FILETIME),
            ("nFileSizeHigh", w.DWORD), ("nFileSizeLow", w.DWORD),
            ("dwReserved0", w.DWORD), ("dwReserved1", w.DWORD),
            ("cFileName", w.WCHAR * 260), ("cAlternateFileName", w.WCHAR * 14),
            ("dwFileType", w.DWORD), ("dwCreatorType", w.DWORD),
            ("wFinderFlags", w.WORD),
        ]

    try:
        kernel = ctypes.WinDLL("kernel32", use_last_error=True)
        ntdll = ctypes.WinDLL("ntdll", use_last_error=True)
        first = kernel.FindFirstFileW
        first.argtypes = [w.LPCWSTR, ctypes.POINTER(FindData)]
        first.restype = w.HANDLE
        close = kernel.FindClose
        close.argtypes = [w.HANDLE]
        close.restype = w.BOOL
        attributes = kernel.GetFileAttributesW
        attributes.argtypes = [w.LPCWSTR]
        attributes.restype = w.DWORD
        mode = ntdll.RtlSetThreadPlaceholderCompatibilityMode
        mode.argtypes = [ctypes.c_byte]
        mode.restype = ctypes.c_byte
    except (AttributeError, OSError) as exc:
        raise OSError("Required Windows namespace/placeholder API unavailable") from exc
    return SimpleNamespace(data_type=FindData, first=first, close=close,
                           attributes=attributes, mode=mode,
                           invalid_handle=w.HANDLE(-1).value)


@contextmanager
def _placeholder_exposure():
    """Expose cloud metadata on this thread only, restoring it on every exit.

    Windows can disguise cloud attributes from Python. Exposure alone is not
    sufficient: CPython path stat can still discard the cloud reparse tag.
    Direct paths therefore use FindFirstFileW; children use enumeration data.
    """
    if not _IS_WINDOWS:
        yield
        return
    api = _windows_namespace_api()
    previous = api.mode(2)  # PHCM_EXPOSE_PLACEHOLDERS; CHAR return is signed.
    if previous not in (0, 1, 2):
        raise OSError("Cannot expose Windows cloud placeholder metadata")
    try:
        yield
    finally:
        if api.mode(previous) < 0:
            raise OSError("Cannot restore Windows placeholder compatibility mode")


def _native_path(path: str) -> str:
    absolute = os.path.abspath(os.fspath(path))
    check = absolute[4:] if absolute.startswith("\\\\?\\") else absolute
    if "*" in check or "?" in check or absolute.startswith("\\\\.\\"):
        raise OSError(22, "Namespace metadata requires an exact filesystem path, not a wildcard or device path")
    if absolute.startswith("\\\\?\\"):
        return absolute
    if absolute.startswith("\\\\"):
        return "\\\\?\\UNC\\" + absolute[2:]
    return "\\\\?\\" + absolute


def _find_data_stat(data):
    """Translate only the fields used by this namespace index."""
    attributes = int(data.dwFileAttributes)
    tag = int(data.dwReserved0) if attributes & REPARSE else 0
    mode = stat.S_IFDIR if attributes & 0x10 else stat.S_IFREG
    if tag == 0xA000000C:
        mode = stat.S_IFLNK
    ticks = (int(data.ftLastWriteTime.dwHighDateTime) << 32) | int(data.ftLastWriteTime.dwLowDateTime)
    return SimpleNamespace(st_mode=mode, st_size=(int(data.nFileSizeHigh) << 32) | int(data.nFileSizeLow),
                           st_mtime_ns=(ticks - 116444736000000000) * 100,
                           st_file_attributes=attributes, st_reparse_tag=tag)


def _namespace_stat(path: str):
    """Metadata for the named entry, without following its final reparse tag."""
    if not _IS_WINDOWS:
        return os.stat(path, follow_symlinks=False)
    api = _windows_namespace_api()
    native = _native_path(path)
    absolute = Path(os.path.abspath(path))
    if absolute == absolute.parent:
        # FindFirstFileW cannot query a volume/share root. Do not use root/*:
        # GetFileAttributesW queries just that root. Root timestamps/sizes are
        # intentionally unknown; a reparse root with unknown tag is closed.
        attributes = int(api.attributes(native))
        if attributes == 0xFFFFFFFF:
            raise ctypes.WinError(ctypes.get_last_error())
        return SimpleNamespace(st_mode=stat.S_IFDIR if attributes & 0x10 else stat.S_IFREG,
                               st_size=0, st_mtime_ns=None,
                               st_file_attributes=attributes, st_reparse_tag=0)
    data = api.data_type()
    handle = api.first(native, ctypes.byref(data))
    if handle == api.invalid_handle:
        raise ctypes.WinError(ctypes.get_last_error())
    try:
        return _find_data_stat(data)
    finally:
        if not api.close(handle):
            raise ctypes.WinError(ctypes.get_last_error())


def _entry_stat(entry):
    # On Windows this preserves FindFirst/FindNext metadata (including cloud
    # tags under exposure). Directory size/executable permission-bit differences
    # from path stat do not affect this index's kind/size contract.
    return entry.stat(follow_symlinks=False)


def _utc() -> str:
    return datetime.now(timezone.utc).isoformat()


def _locator(path: Path | str) -> tuple[str, str]:
    # abspath/normpath are lexical: do not resolve symlinks or cloud targets.
    absolute = os.path.abspath(os.path.normpath(os.fspath(path)))
    key = os.path.normcase(absolute).replace("\\", "/")
    if len(key) > 1:
        key = key.rstrip("/")
    return absolute, key


def _within(path_key: str, root_key: str) -> bool:
    return path_key == root_key or path_key.startswith(root_key.rstrip("/") + "/")


def _cloud_tag(tag: int) -> bool:
    return (tag & 0xFFFF0FFF) == CLOUD_TAG


def _metadata(path: str, info: os.stat_result) -> dict:
    attributes = int(getattr(info, "st_file_attributes", 0))
    tag = int(getattr(info, "st_reparse_tag", 0))
    link = stat.S_ISLNK(info.st_mode)
    directory = stat.S_ISDIR(info.st_mode)
    reparse = bool(attributes & REPARSE or tag)
    known_cloud = bool(reparse and _cloud_tag(tag) and not link)
    return {
        "kind": "directory" if directory else "symlink" if link else "file" if stat.S_ISREG(info.st_mode) else "other",
        "size": int(info.st_size) if not directory else None,
        "mtime_ns": None if info.st_mtime_ns is None else int(info.st_mtime_ns),
        "attributes": attributes,
        "reparse_tag": tag,
        "placeholder": int(bool(attributes & PLACEHOLDER_ATTRIBUTES or known_cloud)),
        "traverse": directory and not link and (not reparse or known_cloud),
        "boundary": link or (reparse and not known_cloud),
        "cloud": known_cloud,
    }


def _schema(connection: sqlite3.Connection) -> None:
    # Do not use executescript: it implicitly commits a caller's transaction.
    statements = (
        """CREATE TABLE IF NOT EXISTS metadata_scan_runs (
            scan_id TEXT PRIMARY KEY, policy_sha256 TEXT NOT NULL,
            policy_json TEXT NOT NULL, started_utc TEXT NOT NULL,
            updated_utc TEXT NOT NULL, status TEXT NOT NULL,
            invocation_count INTEGER NOT NULL DEFAULT 0)""",
        """CREATE TABLE IF NOT EXISTS metadata_scan_roots (
            scan_id TEXT NOT NULL, path_key TEXT NOT NULL, absolute_path TEXT NOT NULL,
            covered_by_root_key TEXT, status TEXT NOT NULL,
            observed_entries INTEGER NOT NULL DEFAULT 0,
            observed_files INTEGER NOT NULL DEFAULT 0,
            observed_directories INTEGER NOT NULL DEFAULT 0,
            enumerated_directories INTEGER NOT NULL DEFAULT 0,
            pending_directories INTEGER NOT NULL DEFAULT 0,
            error_count INTEGER NOT NULL DEFAULT 0,
            excluded_entries INTEGER NOT NULL DEFAULT 0,
            PRIMARY KEY(scan_id,path_key))""",
        """CREATE TABLE IF NOT EXISTS metadata_entries (
            scan_id TEXT NOT NULL, path_key TEXT NOT NULL, absolute_path TEXT NOT NULL,
            parent_key TEXT NOT NULL, scan_root_key TEXT NOT NULL,
            entry_kind TEXT NOT NULL, is_requested_root INTEGER NOT NULL,
            size_bytes INTEGER, mtime_ns INTEGER, windows_attributes INTEGER NOT NULL,
            reparse_tag INTEGER NOT NULL, placeholder INTEGER NOT NULL,
            status TEXT NOT NULL, observed_utc TEXT NOT NULL,
            PRIMARY KEY(scan_id,path_key))""",
        """CREATE TABLE IF NOT EXISTS metadata_scan_queue (
            scan_id TEXT NOT NULL, path_key TEXT NOT NULL, absolute_path TEXT NOT NULL,
            scan_root_key TEXT NOT NULL, status TEXT NOT NULL,
            PRIMARY KEY(scan_id,path_key))""",
        """CREATE TABLE IF NOT EXISTS metadata_scan_errors (
            scan_id TEXT NOT NULL, path_key TEXT NOT NULL, operation TEXT NOT NULL,
            error_type TEXT NOT NULL, error_code INTEGER, private_message TEXT NOT NULL,
            observed_utc TEXT NOT NULL, PRIMARY KEY(scan_id,path_key,operation))""",
        """CREATE TABLE IF NOT EXISTS metadata_scan_error_history (
            retry_id TEXT PRIMARY KEY, scan_id TEXT NOT NULL, path_key TEXT NOT NULL,
            operation TEXT NOT NULL, error_type TEXT NOT NULL, error_code INTEGER,
            private_message TEXT NOT NULL, observed_utc TEXT NOT NULL,
            retry_invocation INTEGER NOT NULL, requested_utc TEXT NOT NULL,
            finished_utc TEXT, outcome TEXT NOT NULL, attempt_error_json TEXT)""",
        "CREATE UNIQUE INDEX IF NOT EXISTS metadata_retry_pending ON metadata_scan_error_history(scan_id,path_key,operation) WHERE outcome='pending'",
        "CREATE INDEX IF NOT EXISTS metadata_scan_queue_state ON metadata_scan_queue(scan_id,status,path_key)",
        "CREATE INDEX IF NOT EXISTS metadata_entries_kind ON metadata_entries(scan_id,entry_kind,status)",
    )
    for statement in statements:
        connection.execute(statement)


def _error(connection: sqlite3.Connection, scan_id: str, key: str, operation: str, exc: OSError) -> None:
    if _finish_retry(connection, scan_id, key, "failed", {
        "operation": operation, "error_type": type(exc).__name__,
        "error_code": getattr(exc, "winerror", None) or exc.errno,
        "private_message": str(exc), "observed_utc": _utc(),
    }):
        # The active row remains the exact original gap. New retry failures,
        # including permission/ancestor errors, belong to this attempt's history.
        return
    connection.execute(
        "INSERT OR REPLACE INTO metadata_scan_errors VALUES (?,?,?,?,?,?,?)",
        (scan_id, key, operation, type(exc).__name__, getattr(exc, "winerror", None) or exc.errno, str(exc), _utc()),
    )


def _finish_retry(connection: sqlite3.Connection, scan_id: str, key: str,
                  outcome: str, details: dict | None = None) -> bool:
    pending = connection.execute("""SELECT retry_id,operation,error_type,error_code,
        private_message,observed_utc FROM metadata_scan_error_history
        WHERE scan_id=? AND path_key=? AND outcome='pending'""", (scan_id, key)).fetchone()
    if not pending:
        return False
    retry_id, operation, error_type, error_code, message, observed_utc = pending
    if outcome == "resolved":
        # Resolve only the exact archived identity, never another operation or
        # a newer active error at this key. Called in the queue-complete txn.
        removed = connection.execute("""DELETE FROM metadata_scan_errors WHERE
            scan_id=? AND path_key=? AND operation=? AND error_type=?
            AND error_code IS ? AND private_message=? AND observed_utc=?""",
            (scan_id, key, operation, error_type, error_code, message, observed_utc)).rowcount
        if removed != 1:
            outcome = "superseded"
    connection.execute("""UPDATE metadata_scan_error_history SET outcome=?,
        finished_utc=?,attempt_error_json=? WHERE retry_id=?""",
        (outcome, _utc(), json.dumps(details, sort_keys=True) if details else None, retry_id))
    return True


def _retry_candidates(connection: sqlite3.Connection, scan_id: str) -> list:
    return connection.execute("""SELECT e.scan_id,e.path_key,e.operation,e.error_type,
        e.error_code,e.private_message,e.observed_utc FROM metadata_scan_errors e
        JOIN metadata_scan_queue q ON q.scan_id=e.scan_id AND q.path_key=e.path_key
        WHERE e.scan_id=? AND q.status='failed' AND e.operation='scandir'
        AND e.error_type='FileNotFoundError' AND e.error_code=3""", (scan_id,)).fetchall()


def _queue_retries(connection: sqlite3.Connection, scan_id: str, candidates: list) -> None:
    invocation = connection.execute("SELECT invocation_count FROM metadata_scan_runs WHERE scan_id=?", (scan_id,)).fetchone()[0]
    for original in candidates:
        connection.execute("""INSERT INTO metadata_scan_error_history
            (retry_id,scan_id,path_key,operation,error_type,error_code,private_message,
             observed_utc,retry_invocation,requested_utc,outcome)
            VALUES (?,?,?,?,?,?,?,?,?,?,'pending')""",
            (uuid.uuid4().hex, *original, invocation, _utc()))
        key = original[1]
        connection.execute("UPDATE metadata_scan_queue SET status='pending' WHERE scan_id=? AND path_key=?", (scan_id, key))
        # An earlier retry's ancestor failure can mark the retained directory
        # entry metadata_error. Fresh ancestor and direct metadata checks still
        # run before enumeration; restore only its eligibility to be checked.
        connection.execute("""UPDATE metadata_entries SET status='observed'
            WHERE scan_id=? AND path_key=? AND entry_kind='directory'
            AND status IN ('metadata_error','missing')""", (scan_id, key))


@contextmanager
def _atomic_checkpoint(connection: sqlite3.Connection):
    """Prevent the outer interruption checkpoint from committing half a step."""
    name = "metadata_step_" + uuid.uuid4().hex
    connection.execute("SAVEPOINT " + name)
    try:
        yield
    except BaseException:
        try:
            connection.execute("ROLLBACK TO " + name)
            connection.execute("RELEASE " + name)
        except sqlite3.Error:
            # A trigger can itself roll back the outer transaction. If the
            # savepoint no longer exists, discard any remaining uncommitted
            # step rather than let the exception handler commit partial state.
            connection.rollback()
        raise
    else:
        connection.execute("RELEASE " + name)


def _credential_directory(key: str) -> bool:
    lowered = key.lower()
    return lowered.rsplit("/", 1)[-1] in CREDENTIAL_DIRECTORY_NAMES or lowered.endswith(CREDENTIAL_DIRECTORY_SUFFIXES)


def _parent_boundary(path: str, exclusions: list[str]) -> str | None:
    """Inspect ancestor metadata from volume downward without resolving targets."""
    for parent in reversed(Path(path).parents):
        parent_path, parent_key = _locator(parent)
        if any(_within(parent_key, excluded) for excluded in exclusions):
            return "excluded_output_or_policy"
        if _credential_directory(parent_key):
            return "excluded_credential_store"
        try:
            info = _namespace_stat(parent_path)
        except FileNotFoundError:
            # The root's own stat records its missing-path gap.
            break
        if _metadata(parent_path, info)["boundary"]:
            return "reparse_boundary"
    return None


def _aggregate(connection: sqlite3.Connection, scan_id: str, *, refresh_roots: bool = True) -> dict:
    if refresh_roots:
        declared = connection.execute("SELECT path_key FROM metadata_scan_roots WHERE scan_id=?", (scan_id,)).fetchall()
        for (root_key,) in declared:
            prefix = root_key.rstrip("/") + "/"
            parameters = (scan_id, root_key, len(prefix), prefix)
            condition = "scan_id=? AND (path_key=? OR substr(path_key,1,?)=?)"
            entries, files, dirs, exclusions = connection.execute(
                f"SELECT COUNT(*),COALESCE(SUM(entry_kind='file'),0),COALESCE(SUM(entry_kind='directory'),0),COALESCE(SUM(status LIKE 'excluded_%' OR status='reparse_boundary'),0) FROM metadata_entries WHERE {condition}", parameters
            ).fetchone()
            completed = connection.execute(f"SELECT COUNT(*) FROM metadata_scan_queue WHERE {condition} AND status='complete'", parameters).fetchone()[0]
            # An unfinished ancestor also prevents claiming this child covered.
            pending = sum(1 for (key,) in connection.execute("SELECT path_key FROM metadata_scan_queue WHERE scan_id=? AND status='pending'", (scan_id,)) if _within(key, root_key) or _within(root_key, key))
            errors = connection.execute(f"SELECT COUNT(*) FROM metadata_scan_errors WHERE {condition}", parameters).fetchone()[0]
            # A skipped or failed ancestor is a real coverage gap for a nested
            # declared root even when no entry inside that root was reachable.
            ancestor_exclusions = sum(1 for (key,) in connection.execute("SELECT path_key FROM metadata_entries WHERE scan_id=? AND (status LIKE 'excluded_%' OR status='reparse_boundary')", (scan_id,)) if key != root_key and _within(root_key, key))
            ancestor_errors = sum(1 for (key,) in connection.execute("SELECT path_key FROM metadata_scan_errors WHERE scan_id=?", (scan_id,)) if key != root_key and _within(root_key, key))
            exclusions += ancestor_exclusions
            errors += ancestor_errors
            state = "PARTIAL" if pending else "COMPLETE_WITH_GAPS" if errors else "COMPLETE_WITH_EXCLUSIONS" if exclusions else "COMPLETE"
            connection.execute("UPDATE metadata_scan_roots SET status=?,observed_entries=?,observed_files=?,observed_directories=?,enumerated_directories=?,pending_directories=?,error_count=?,excluded_entries=? WHERE scan_id=? AND path_key=?", (state, entries, files, dirs, completed, pending, errors, exclusions, scan_id, root_key))
    run = connection.execute("SELECT status,invocation_count FROM metadata_scan_runs WHERE scan_id=?", (scan_id,)).fetchone()
    row = connection.execute("""SELECT COUNT(*),COALESCE(SUM(entry_kind='file'),0),
        COALESCE(SUM(entry_kind='directory'),0),COALESCE(SUM(size_bytes),0),
        COALESCE(SUM(placeholder),0),COALESCE(SUM(status LIKE 'excluded_%'),0),
        COALESCE(SUM(status='reparse_boundary'),0) FROM metadata_entries WHERE scan_id=?""", (scan_id,)).fetchone()
    pending = connection.execute("SELECT COUNT(*) FROM metadata_scan_queue WHERE scan_id=? AND status='pending'", (scan_id,)).fetchone()[0]
    errors = connection.execute("SELECT COUNT(*) FROM metadata_scan_errors WHERE scan_id=?", (scan_id,)).fetchone()[0]
    roots = connection.execute("SELECT COUNT(*) FROM metadata_scan_roots WHERE scan_id=?", (scan_id,)).fetchone()[0]
    return {
        "schema": "lumencore_metadata_scan_summary_v1", "scan_id": scan_id,
        "status": run[0], "invocation_count": run[1], "root_count": roots,
        "entry_count": row[0], "file_count": row[1], "directory_count": row[2],
        "logical_bytes_observed": row[3], "placeholder_count": row[4],
        "excluded_entry_count": row[5], "reparse_boundary_count": row[6],
        "pending_directory_count": pending, "error_count": errors,
        "enumeration_finished": pending == 0,
        "coverage_complete_without_exclusions": pending == 0 and errors == 0 and row[5] == 0 and row[6] == 0,
        "file_contents_opened": False, "content_hashes_computed": False,
        "cloud_hydration_requested": False, "deletions_inferred": False,
        "atomic_filesystem_snapshot": False, "physical_bytes_deduplicated": False,
        "concurrent_path_replacement_race_eliminated": False,
    }


def scan_metadata_roots(
    connection: sqlite3.Connection,
    roots: list[Path],
    *,
    excluded_roots: list[Path] | None = None,
    max_entries: int = 0,
    max_seconds: float = 0,
    progress_callback: Callable[[dict], None] | None = None,
    retry_missing_directories: bool = False,
) -> dict:
    """Run with reversible thread-local cloud metadata exposure on Windows."""
    if type(retry_missing_directories) is not bool:
        raise ValueError("retry_missing_directories must be a strict boolean")
    with _placeholder_exposure():
        return _scan_metadata_roots(connection, roots, excluded_roots=excluded_roots,
                                    max_entries=max_entries, max_seconds=max_seconds,
                                    progress_callback=progress_callback,
                                    retry_missing_directories=retry_missing_directories)


def _scan_metadata_roots(
    connection: sqlite3.Connection,
    roots: list[Path],
    *,
    excluded_roots: list[Path] | None = None,
    max_entries: int = 0,
    max_seconds: float = 0,
    progress_callback: Callable[[dict], None] | None = None,
    retry_missing_directories: bool = False,
) -> dict:
    """Observe namespace metadata, committing checkpoints into ``connection``.

    Zero caps mean no invocation cap. Caps never change the policy identity.
    An interrupted directory is restarted and already-observed keys are skipped.
    Caller must supply a private DB and exclude its output/staging directories.
    Explicit retries select failed scandir/FileNotFoundError/Windows-code-3
    queues only. A successful retry resolves its original active error after
    iterator exhaustion and close; partial retries resume without another flag.
    """
    if (type(max_entries) is not int or max_entries < 0
            or isinstance(max_seconds, bool) or not isinstance(max_seconds, (int, float))
            or not math.isfinite(max_seconds) or max_seconds < 0):
        raise ValueError("Scan limits must be finite and nonnegative; entry limit must be an integer")
    locators = {key: path for path, key in map(_locator, roots)}
    if not locators:
        raise ValueError("At least one explicit scan root is required")
    exclusions = sorted({key for _, key in map(_locator, excluded_roots or [])})
    policy = {"version": 1, "roots": sorted(locators), "exclusions": exclusions,
              "credential_names": sorted(CREDENTIAL_DIRECTORY_NAMES),
              "credential_suffixes": CREDENTIAL_DIRECTORY_SUFFIXES,
              "mode": "namespace_metadata_only_known_cloud_tags_no_content"}
    policy_json = json.dumps(policy, sort_keys=True, separators=(",", ":"))
    policy_hash = hashlib.sha256(policy_json.encode()).hexdigest()
    _schema(connection)
    unfinished = connection.execute("SELECT scan_id,policy_sha256 FROM metadata_scan_runs WHERE status IN ('RUNNING','PARTIAL') ORDER BY started_utc DESC LIMIT 1").fetchone()
    if unfinished and unfinished[1] != policy_hash:
        raise ValueError("An unfinished metadata scan has a different policy; resume it before changing roots or exclusions")
    selected = unfinished
    if retry_missing_directories and not selected:
        # Choose the latest matching run BEFORE testing retry eligibility.
        # Never jump back to an older failed run past a newer completed one.
        selected = connection.execute("""SELECT scan_id,policy_sha256 FROM
            metadata_scan_runs WHERE policy_sha256=?
            ORDER BY started_utc DESC,rowid DESC LIMIT 1""", (policy_hash,)).fetchone()
        if not selected:
            raise ValueError("No matching prior metadata scan exists for explicit retry")
    scan_id = selected[0] if selected else uuid.uuid4().hex
    candidates = _retry_candidates(connection, scan_id) if retry_missing_directories else []
    if retry_missing_directories and not unfinished and not candidates:
        raise ValueError("Latest matching metadata scan has no eligible failed directories")
    if not selected:
        connection.execute("INSERT INTO metadata_scan_runs VALUES (?,?,?,?,?,'RUNNING',0)", (scan_id, policy_hash, policy_json, _utc(), _utc()))
        effective: list[str] = []
        for key in sorted(locators, key=lambda item: (len(item), item)):
            ancestor = next((parent for parent in effective if _within(key, parent)), None)
            connection.execute("INSERT INTO metadata_scan_roots(scan_id,path_key,absolute_path,covered_by_root_key,status) VALUES (?,?,?,?,?)", (scan_id, key, locators[key], ancestor, "PENDING"))
            if ancestor is None:
                effective.append(key)
                connection.execute("INSERT INTO metadata_scan_queue VALUES (?,?,?,?,?)", (scan_id, key, locators[key], key, "pending"))
    with _atomic_checkpoint(connection):
        connection.execute("UPDATE metadata_scan_runs SET status='RUNNING',invocation_count=invocation_count+1,updated_utc=? WHERE scan_id=?", (_utc(), scan_id))
        if candidates:
            _queue_retries(connection, scan_id, candidates)
    connection.commit()
    started = time.monotonic()
    added = 0
    skipped_existing = 0
    initial = _aggregate(connection, scan_id, refresh_roots=False)
    progress_totals = {name: initial[name] for name in (
        "entry_count", "file_count", "directory_count", "logical_bytes_observed",
        "placeholder_count", "root_count", "invocation_count",
    )}

    def progress() -> None:
        if progress_callback:
            # Avoid repeatedly aggregating a million-row DB while scanning.
            progress_callback({"schema": "lumencore_metadata_scan_progress_v1",
                               "scan_id": scan_id, "status": "RUNNING",
                               **progress_totals,
                               "entries_added_this_invocation": added,
                               "existing_entries_skipped_this_invocation": skipped_existing,
                               "elapsed_seconds": round(time.monotonic() - started, 3),
                               "file_contents_opened": False})

    def limited() -> bool:
        return bool((max_entries and added >= max_entries) or (max_seconds and time.monotonic() - started >= max_seconds))

    def observe(path: str, key: str, owner: str, entry=None, forced_status: str | None = None) -> str:
        nonlocal added
        previous = connection.execute("SELECT status FROM metadata_entries WHERE scan_id=? AND path_key=?", (scan_id, key)).fetchone()
        if previous:
            if forced_status:
                connection.execute("UPDATE metadata_entries SET status=? WHERE scan_id=? AND path_key=?", (forced_status, scan_id, key))
                return forced_status
            return previous[0]
        try:
            if forced_status:
                # Do not even stat a descendant through a blocked ancestor.
                record = {"kind": "unknown", "size": None, "mtime_ns": None, "attributes": 0, "reparse_tag": 0, "placeholder": 0, "traverse": False}
            else:
                # Keep entry metadata errors inside the per-entry gap handler.
                info = _entry_stat(entry) if entry is not None else _namespace_stat(path)
                record = _metadata(path, info)
            status = forced_status or "observed"
            if not forced_status and any(_within(key, excluded) for excluded in exclusions):
                status = "excluded_output_or_policy"
            elif not forced_status and record["kind"] == "directory" and _credential_directory(key):
                status = "excluded_credential_store"
            elif not forced_status and record["boundary"]:
                status = "reparse_boundary"
        except OSError as exc:
            _error(connection, scan_id, key, "stat", exc)
            status = "missing" if isinstance(exc, FileNotFoundError) else "metadata_error"
            record = {"kind": "unknown", "size": None, "mtime_ns": None, "attributes": 0, "reparse_tag": 0, "placeholder": 0, "traverse": False}
        _, parent_key = _locator(os.path.dirname(path))
        connection.execute("INSERT INTO metadata_entries VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?)", (scan_id, key, path, parent_key, owner, record["kind"], int(key in locators), record["size"], record["mtime_ns"], record["attributes"], record["reparse_tag"], record["placeholder"], status, _utc()))
        if status == "observed" and record["traverse"]:
            connection.execute("INSERT OR IGNORE INTO metadata_scan_queue VALUES (?,?,?,?,?)", (scan_id, key, path, owner, "pending"))
        added += 1
        progress_totals["entry_count"] += 1
        progress_totals["file_count"] += int(record["kind"] == "file")
        progress_totals["directory_count"] += int(record["kind"] == "directory")
        progress_totals["logical_bytes_observed"] += record["size"] or 0
        progress_totals["placeholder_count"] += record["placeholder"]
        if added % 128 == 0:
            connection.commit()
            progress()
        return status

    try:
        while True:
            pending = connection.execute("SELECT path_key,absolute_path,scan_root_key FROM metadata_scan_queue WHERE scan_id=? AND status='pending' ORDER BY path_key LIMIT 1", (scan_id,)).fetchone()
            if not pending or limited():
                break
            key, path, owner = pending
            try:
                blocked = _parent_boundary(path, exclusions)
            except OSError as exc:
                _error(connection, scan_id, key, "ancestor_stat", exc)
                blocked = "metadata_error"
            entry_status = observe(path, key, owner, forced_status=blocked)
            kind = connection.execute("SELECT entry_kind FROM metadata_entries WHERE scan_id=? AND path_key=?", (scan_id, key)).fetchone()[0]
            if entry_status != "observed" or kind != "directory":
                with _atomic_checkpoint(connection):
                    connection.execute("UPDATE metadata_scan_queue SET status=? WHERE scan_id=? AND path_key=?", ("failed" if entry_status in {"missing", "metadata_error"} else "excluded", scan_id, key))
                    _finish_retry(connection, scan_id, key, "excluded" if entry_status not in {"missing", "metadata_error"} else "failed",
                                  {"operation": "entry_or_ancestor_boundary", "status": entry_status, "entry_kind": kind})
                connection.commit()
                continue
            completed = True
            try:
                # Recheck on every queue visit, particularly after resumption:
                # a directory may have become a junction since its observation.
                current_info = _namespace_stat(path)
                current = _metadata(path, current_info)
                if current["boundary"]:
                    with _atomic_checkpoint(connection):
                        connection.execute("UPDATE metadata_entries SET status='reparse_boundary',windows_attributes=?,reparse_tag=? WHERE scan_id=? AND path_key=?", (current["attributes"], current["reparse_tag"], scan_id, key))
                        connection.execute("UPDATE metadata_scan_queue SET status='excluded' WHERE scan_id=? AND path_key=?", (scan_id, key))
                        _finish_retry(connection, scan_id, key, "excluded",
                                      {"operation": "reparse_boundary", "attributes": current["attributes"], "reparse_tag": current["reparse_tag"]})
                    connection.commit()
                    continue
                if not current["traverse"]:
                    raise OSError("Observed directory is no longer traversable")
                with os.scandir(_native_path(path) if _IS_WINDOWS else path) as entries:
                    for entry in entries:
                        if max_seconds and time.monotonic() - started >= max_seconds:
                            completed = False
                            break
                        # Enumeration may return extended Windows paths. Keep
                        # database identity anchored to the original lexical root.
                        entry_path, entry_key = _locator(os.path.join(path, entry.name))
                        if connection.execute("SELECT 1 FROM metadata_entries WHERE scan_id=? AND path_key=?", (scan_id, entry_key)).fetchone():
                            skipped_existing += 1
                            continue
                        if limited():
                            completed = False
                            break
                        # Reuse non-following enumeration metadata; no data open.
                        observe(entry_path, entry_key, owner, entry=entry)
                if completed:
                    with _atomic_checkpoint(connection):
                        connection.execute("UPDATE metadata_scan_queue SET status='complete' WHERE scan_id=? AND path_key=?", (scan_id, key))
                        _finish_retry(connection, scan_id, key, "resolved")
            except OSError as exc:
                with _atomic_checkpoint(connection):
                    _error(connection, scan_id, key, "scandir", exc)
                    connection.execute("UPDATE metadata_scan_queue SET status='failed' WHERE scan_id=? AND path_key=?", (scan_id, key))
            connection.commit()
            progress()
            if not completed:
                break
    except BaseException:
        connection.execute("UPDATE metadata_scan_runs SET status='PARTIAL',updated_utc=? WHERE scan_id=?", (_utc(), scan_id))
        connection.commit()
        raise
    result = _aggregate(connection, scan_id)
    status = "PARTIAL" if result["pending_directory_count"] else "COMPLETE_WITH_GAPS" if result["error_count"] else "COMPLETE_WITH_EXCLUSIONS" if result["excluded_entry_count"] or result["reparse_boundary_count"] else "COMPLETE"
    connection.execute("UPDATE metadata_scan_runs SET status=?,updated_utc=? WHERE scan_id=?", (status, _utc(), scan_id))
    connection.commit()
    result["status"] = status
    result["entries_added_this_invocation"] = added
    result["existing_entries_skipped_this_invocation"] = skipped_existing
    result["resume_progress_stalled"] = bool(result["invocation_count"] > 1 and status == "PARTIAL" and added == 0)
    return result
