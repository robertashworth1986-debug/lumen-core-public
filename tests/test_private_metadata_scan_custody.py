"""Producer regression tests; all filesystem mutations are pytest fixtures.

Source drift is simulated through hashing, never by editing repository sources.
These tests prevent regressions in checkpoint publication and source custody.
"""
from __future__ import annotations

import json
import shutil
import sqlite3
from pathlib import Path

import pytest

from test_lumencore_private_universe_index import load_module, metadata_fixture


@pytest.fixture
def context(tmp_path, monkeypatch):
    # The existing fixture replaces shutil.disk_usage globally in this process.
    # Register its original value for restoration before invoking that fixture.
    monkeypatch.setattr(shutil, "disk_usage", shutil.disk_usage)
    return metadata_fixture(tmp_path)


def _outputs(config):
    return (config.database_path, config.private_receipt_path,
            config.public_receipt, config.dashboard_receipt)


def _hashes(module, config):
    return {path: module.sha256_file(path) for path in _outputs(config)}


def _seal(module, payload, field):
    payload.pop(field, None)
    payload[field] = module.stable_sha256(payload)
    return payload


def _reseal_fixture_database_identity(module, config):
    """Record a fixture's clean checkpoint before introducing WAL-only drift."""
    public = json.loads(config.public_receipt.read_text(encoding="utf-8"))
    private = json.loads(config.private_receipt_path.read_text(encoding="utf-8"))
    digest = module.sha256_file(config.database_path)
    size = config.database_path.stat().st_size
    public["private_index_custody"].update(database_sha256=digest, database_bytes=size)
    _seal(module, public, "receipt_sha256")
    private.update(database_sha256=digest, database_bytes=size,
                   public_receipt_sha256=public["receipt_sha256"], public_summary=public)
    _seal(module, private, "private_receipt_sha256")
    config.public_receipt.write_text(json.dumps(public), encoding="utf-8")
    config.dashboard_receipt.write_text(json.dumps(public), encoding="utf-8")
    config.private_receipt_path.write_text(json.dumps(private), encoding="utf-8")
    return digest


def test_active_wal_with_uncheckpointed_change_is_rejected(context):
    module, config, _, _ = context
    writer = sqlite3.connect(config.database_path)
    try:
        assert writer.execute("PRAGMA journal_mode=WAL").fetchone()[0].lower() == "wal"
        writer.execute("PRAGMA wal_autocheckpoint=0")
        writer.execute("PRAGMA wal_checkpoint(TRUNCATE)")
        baseline = _reseal_fixture_database_identity(module, config)
        writer.execute("INSERT INTO metadata(key,value) VALUES ('uncheckpointed_drift','not_in_main_file')")
        writer.commit()
        assert module.sha256_file(config.database_path) == baseline
        assert Path(str(config.database_path) + "-wal").stat().st_size > 0
        # Verification itself must fail; do not rely on a later Windows rename
        # failure while this connection still holds the database open.
        with pytest.raises((ValueError, RuntimeError), match=r"(?i)(wal|journal|sidecar)"):
            module._verified_prior_private_generation(config)
    finally:
        writer.close()


@pytest.mark.parametrize("changed_artifact", ["database", "private_receipt", "public_receipt"])
def test_prior_generation_drift_after_clone_blocks_publish(context, changed_artifact):
    module, config, _, _ = context
    initial = _hashes(module, config)
    changed = False
    mutated_path = {"database": config.database_path,
                    "private_receipt": config.private_receipt_path,
                    "public_receipt": config.public_receipt}[changed_artifact]
    mutated_hash = None

    def introduce_drift(_summary):
        nonlocal changed, mutated_hash
        if changed:
            return
        changed = True
        if changed_artifact == "database":
            writer = sqlite3.connect(mutated_path)
            try:
                writer.execute("INSERT INTO metadata(key,value) VALUES ('concurrent_fixture_change','preserve_me')")
                writer.commit()
            finally:
                writer.close()
        else:
            payload = json.loads(mutated_path.read_text(encoding="utf-8"))
            payload["concurrent_fixture_change"] = "preserve_me"
            field = "private_receipt_sha256" if changed_artifact == "private_receipt" else "receipt_sha256"
            _seal(module, payload, field)
            mutated_path.write_text(json.dumps(payload), encoding="utf-8")
        mutated_hash = module.sha256_file(mutated_path)

    with pytest.raises((ValueError, RuntimeError)):
        module.build_private_metadata_scan(config, progress_callback=introduce_drift)
    assert changed, "Fixture drift must happen after the producer has cloned prior state"
    assert module.sha256_file(mutated_path) == mutated_hash, "Do not overwrite a concurrent writer's change"
    for path in _outputs(config):
        if path != mutated_path:
            assert module.sha256_file(path) == initial[path]


@pytest.mark.parametrize("changed_artifact", [
    "database", "private_receipt", "public_receipt", "dashboard_receipt",
])
@pytest.mark.parametrize("phase", ["json_staging", "before_backup_clone", "after_backup_clone"])
def test_late_prior_drift_is_preserved_before_any_install(
    context, monkeypatch, changed_artifact, phase
):
    module, config, _, _ = context
    initial = _hashes(module, config)
    paths = dict(zip(
        ("database", "private_receipt", "public_receipt", "dashboard_receipt"),
        _outputs(config),
    ))
    changed_path = paths[changed_artifact]
    changed_hash = None
    installed = []
    original_stage = module.stage_json_artifact
    original_clone = module.clone_regular_file
    original_replace = module.atomic_replace

    def mutate_prior():
        nonlocal changed_hash
        if changed_hash is not None:
            return
        if changed_artifact == "database":
            writer = sqlite3.connect(changed_path)
            try:
                writer.execute("INSERT INTO metadata(key,value) VALUES ('late_concurrent_change','preserve_me')")
                writer.commit()
            finally:
                writer.close()
        else:
            payload = json.loads(changed_path.read_text(encoding="utf-8"))
            payload["late_concurrent_change"] = "preserve_me"
            hash_field = "private_receipt_sha256" if changed_artifact == "private_receipt" else "receipt_sha256"
            _seal(module, payload, hash_field)
            changed_path.write_text(json.dumps(payload), encoding="utf-8")
        changed_hash = module.sha256_file(changed_path)

    def stage_with_drift(path, payload):
        if phase == "json_staging":
            mutate_prior()
        return original_stage(path, payload)

    def clone_with_drift(source, destination):
        selected = source == changed_path and phase != "json_staging"
        if selected and phase == "before_backup_clone":
            mutate_prior()
        original_clone(source, destination)
        if selected and phase == "after_backup_clone":
            mutate_prior()

    def record_install(source, destination):
        installed.append(destination)
        return original_replace(source, destination)

    monkeypatch.setattr(module, "stage_json_artifact", stage_with_drift)
    monkeypatch.setattr(module, "clone_regular_file", clone_with_drift)
    monkeypatch.setattr(module, "atomic_replace", record_install)
    with pytest.raises((ValueError, RuntimeError)) as stopped:
        module.build_private_metadata_scan(config)

    assert changed_hash is not None
    assert not installed, "Reject changed prior state before replacing any final artifact"
    assert "restored" not in str(stopped.value).lower()
    assert module.sha256_file(changed_path) == changed_hash
    for key, path in paths.items():
        if key != changed_artifact:
            assert module.sha256_file(path) == initial[path]
    # A backup that no longer matches its preflight identity must not survive
    # under an archive filename that advertises the old digest.
    for archive in (config.private_output_dir / "history").glob("lumencore_private_universe_*"):
        role = "private_receipt" if "_receipt_" in archive.name else "database"
        assert module.sha256_file(archive) == initial[paths[role]]


def _publisher_fixture(tmp_path, absent_role=None):
    module = load_module()
    roles = ("database", "private_receipt", "public_receipt", "dashboard_receipt")
    final = {key: tmp_path / "final" / (key + ".bin") for key in roles}
    staged = {key: tmp_path / "staged" / (key + ".bin") for key in roles}
    for key in roles:
        final[key].parent.mkdir(parents=True, exist_ok=True)
        if key != absent_role:
            final[key].write_bytes(("prior:" + key).encode())
        staged[key].parent.mkdir(parents=True, exist_ok=True)
        staged[key].write_bytes(("staged:" + key).encode())
    custody = {
        "prior_database_archive_path": str(tmp_path / "history" / "database.backup"),
        "prior_private_receipt_archive_path": str(tmp_path / "history" / "private_receipt.backup"),
    }
    return module, final, staged, custody


@pytest.mark.parametrize("target", ["database", "private_receipt", "public_receipt", "dashboard_receipt"])
def test_backup_only_corruption_is_rejected_before_install(tmp_path, monkeypatch, target):
    module, final, staged, custody = _publisher_fixture(tmp_path)
    expected = {key: module.sha256_file(path) for key, path in final.items()}
    original_clone = module.clone_regular_file
    corrupted_backups = []
    installed = []

    def corrupt_successful_clone(source, destination):
        original_clone(source, destination)
        if source == final[target]:
            replacement = tmp_path / "bad_backup.bin"
            replacement.write_bytes(b"corrupt backup only; prior final stays unchanged")
            replacement.replace(destination)
            corrupted_backups.append(destination)

    monkeypatch.setattr(module, "clone_regular_file", corrupt_successful_clone)
    monkeypatch.setattr(module, "atomic_replace", lambda source, destination: installed.append(destination))
    with pytest.raises(RuntimeError, match="No staged artifacts were installed"):
        module.publish_staged_private_universe_artifacts(
            staged, final, custody, expected_prior_hashes=expected
        )
    assert not installed
    assert {key: module.sha256_file(path) for key, path in final.items()} == expected
    assert corrupted_backups and all(not path.exists() for path in corrupted_backups)


@pytest.mark.parametrize("target", ["database", "private_receipt", "public_receipt", "dashboard_receipt"])
@pytest.mark.parametrize("bind_prior", [True, False])
def test_staged_drift_during_backup_is_rejected_before_install(tmp_path, monkeypatch, target, bind_prior):
    module, final, staged, custody = _publisher_fixture(tmp_path)
    expected = {key: module.sha256_file(path) for key, path in final.items()}
    original_clone = module.clone_regular_file
    installed = []
    changed = []

    def change_staged_after_backups(source, destination):
        original_clone(source, destination)
        if source == final["dashboard_receipt"]:
            staged[target].write_bytes(b"changed staged bytes after identity capture")
            changed.append(target)

    monkeypatch.setattr(module, "clone_regular_file", change_staged_after_backups)
    monkeypatch.setattr(module, "atomic_replace", lambda source, destination: installed.append(destination))
    with pytest.raises(RuntimeError, match="No staged artifacts were installed"):
        module.publish_staged_private_universe_artifacts(
            staged, final, custody, expected_prior_hashes=expected if bind_prior else None
        )
    assert changed == [target]
    assert not installed
    assert {key: module.sha256_file(path) for key, path in final.items()} == expected


@pytest.mark.parametrize("target", ["database", "private_receipt", "public_receipt", "dashboard_receipt"])
def test_final_replaced_after_valid_backup_is_preserved(tmp_path, monkeypatch, target):
    module, final, staged, custody = _publisher_fixture(tmp_path)
    expected = {key: module.sha256_file(path) for key, path in final.items()}
    original_clone = module.clone_regular_file
    installed = []

    def replace_final_after_valid_backup(source, destination):
        original_clone(source, destination)
        if source == final[target]:
            replacement = tmp_path / "external_final.bin"
            replacement.write_bytes(b"external-new-final")
            replacement.replace(source)

    monkeypatch.setattr(module, "clone_regular_file", replace_final_after_valid_backup)
    monkeypatch.setattr(module, "atomic_replace", lambda source, destination: installed.append(destination))
    with pytest.raises(RuntimeError, match="No staged artifacts were installed"):
        module.publish_staged_private_universe_artifacts(
            staged, final, custody, expected_prior_hashes=expected
        )
    assert not installed
    assert final[target].read_bytes() == b"external-new-final"
    for key, path in final.items():
        if key != target:
            assert module.sha256_file(path) == expected[key]


@pytest.mark.parametrize("target", ["database", "dashboard_receipt"])
@pytest.mark.parametrize("originally_present", [True, False])
def test_rollback_preserves_external_replacement_after_partial_install(
    tmp_path, monkeypatch, target, originally_present
):
    module, final, staged, custody = _publisher_fixture(
        tmp_path, absent_role=None if originally_present else target
    )
    original_replace = module.atomic_replace
    failed = False

    def fail_with_external_replacement(source, destination):
        nonlocal failed
        if not failed and destination == final["dashboard_receipt"]:
            failed = True
            replacement = tmp_path / "external_third_generation.bin"
            replacement.write_bytes(b"external-third-generation")
            replacement.replace(final[target])
            raise OSError("synthetic late install failure")
        original_replace(source, destination)

    monkeypatch.setattr(module, "atomic_replace", fail_with_external_replacement)
    with pytest.raises(RuntimeError, match="conflicted/incomplete rollback") as stopped:
        # The optional metadata preflight binding is not required by legacy
        # publication, but rollback ownership protection applies to both paths.
        module.publish_staged_private_universe_artifacts(staged, final, custody)
    assert "Prior publish set was restored" not in str(stopped.value)
    assert final[target].read_bytes() == b"external-third-generation"
    for key, path in final.items():
        if key != target:
            assert path.read_bytes() == ("prior:" + key).encode()


@pytest.mark.parametrize("source_name", ["builder", "scanner"])
def test_executed_source_identity_drift_blocks_publish(context, monkeypatch, source_name):
    module, config, _, _ = context
    original_hash = module.sha256_file
    initial = _hashes(module, config)
    builder_path = Path(module.__file__)
    source_path = builder_path if source_name == "builder" else builder_path.with_name("lumencore_metadata_scan.py")
    changed = False
    before_calls = 0
    after_calls = 0

    def simulated_hash(path):
        nonlocal before_calls, after_calls
        digest = original_hash(path)
        if Path(path) == source_path:
            if changed:
                after_calls += 1
                return "f" * 64 if digest != "f" * 64 else "e" * 64
            before_calls += 1
        return digest

    def mark_source_changed(_summary):
        nonlocal changed
        changed = True

    monkeypatch.setattr(module, "sha256_file", simulated_hash)
    with pytest.raises((ValueError, RuntimeError)):
        module.build_private_metadata_scan(config, progress_callback=mark_source_changed)
    assert changed
    assert before_calls >= 1, "Pin each executed source before starting the scan"
    assert after_calls >= 1, "Recheck each executed source before publishing"
    assert {path: original_hash(path) for path in _outputs(config)} == initial


def test_legacy_federation_refuses_to_drop_existing_metadata_scan_tables(context):
    module, config, _, _ = context
    module.build_private_metadata_scan(config)
    initial = _hashes(module, config)
    # Isolate the persisted-state guard from a simpler mode-conflict guard.
    config.metadata_roots = ()
    with pytest.raises((ValueError, RuntimeError), match=r"(?i)(metadata|namespace)"):
        module.build_private_universe(config)
    assert _hashes(module, config) == initial
    with sqlite3.connect(config.database_path) as connection:
        assert connection.execute("SELECT COUNT(*) FROM metadata_entries").fetchone()[0] > 0


def test_unrelated_git_head_drift_does_not_discard_valid_metadata(context, monkeypatch):
    module, config, _, _ = context
    original = module.builder_git_identity
    started = original()
    changed = False

    def identity(*args, **kwargs):
        result = dict(started)
        if changed:
            result["builder_git_commit"] = "f" * 40
        return result

    def unrelated_commit(_):
        nonlocal changed
        changed = True

    monkeypatch.setattr(module, "builder_git_identity", identity)
    result = module.build_private_metadata_scan(config, progress_callback=unrelated_commit)
    assert changed
    assert result["transformation_identity"]["builder_git_commit"] == started["builder_git_commit"]
    assert result["metadata_scan"]["status"] == "COMPLETE"


@pytest.mark.parametrize("field,value", [
    ("metadata_max_seconds", -1),
    ("metadata_max_seconds", float("nan")),
    ("metadata_max_seconds", float("inf")),
    ("metadata_max_seconds", float("-inf")),
    ("metadata_max_entries", -1),
    ("metadata_max_entries", float("nan")),
    ("metadata_max_entries", float("inf")),
    ("metadata_retry_missing_directories", 1),
    ("metadata_retry_missing_directories", "true"),
])
def test_invalid_caps_fail_before_scanner_load_or_clone(context, monkeypatch, field, value):
    module, config, _, _ = context
    setattr(config, field, value)
    initial = _hashes(module, config)
    called = False

    def forbidden_load():
        nonlocal called
        called = True
        raise AssertionError("Invalid cap reached scanner loading / clone preparation")

    monkeypatch.setattr(module, "_load_metadata_scanner", forbidden_load)
    with pytest.raises(ValueError):
        module.build_private_metadata_scan(config)
    assert called is False
    assert _hashes(module, config) == initial


@pytest.mark.parametrize("argv", [
    ["--metadata-root", "fixture-root"],
    ["--metadata-exclude", "fixture-output"],
    ["--metadata-scope-file", "fixture-scope.json"],
    ["--metadata-max-entries", "1"],
    ["--metadata-max-seconds", "1"],
    ["--metadata-max-entries", "0"],
    ["--metadata-max-seconds", "0"],
    ["--metadata-retry-missing-directories"],
    ["--reconcile-stale-public-receipt"],
])
def test_metadata_only_flags_require_explicit_metadata_mode(argv):
    module = load_module()
    with pytest.raises(SystemExit) as stopped:
        module.parse_args(argv)
    assert stopped.value.code == 2


@pytest.mark.parametrize("argv", [
    ["--metadata-scan", "--private-universe"],
    ["--metadata-scan", "--explicit-file", "fixture-input"],
])
def test_metadata_mode_rejects_conflicting_hash_or_rebuild_mode_at_parse(argv):
    module = load_module()
    with pytest.raises(SystemExit) as stopped:
        module.parse_args(argv)
    assert stopped.value.code == 2


def test_metadata_retry_flag_is_explicit_and_forwarded(context, monkeypatch):
    module, config, _, _ = context
    args = module.parse_args(["--metadata-scan", "--metadata-retry-missing-directories"])
    assert args.metadata_retry_missing_directories is True
    assert module.parse_args(["--metadata-scan"]).metadata_retry_missing_directories is False
    config.metadata_retry_missing_directories = True
    scanner, scanner_path = module._load_metadata_scanner()
    original_scan = scanner.scan_metadata_roots
    seen = []

    def capture_flag(*args, **kwargs):
        seen.append(kwargs.pop("retry_missing_directories"))
        # This fixture only proves producer wiring. Recovery semantics are
        # exercised directly by scanner tests with failed-directory fixtures.
        return original_scan(*args, **kwargs)

    monkeypatch.setattr(scanner, "scan_metadata_roots", capture_flag)
    monkeypatch.setattr(module, "_load_metadata_scanner", lambda: (scanner, scanner_path))
    result = module.build_private_metadata_scan(config)
    assert seen == [True]
    assert result["metadata_scan"]["schema"] == "lumencore_metadata_scan_summary_v1"
