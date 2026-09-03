import importlib.util
import json
import shutil
import sys
from pathlib import Path

import pytest


REPO_ROOT = Path(__file__).resolve().parents[1]
MODULE_PATH = REPO_ROOT / "code" / "ops" / "BUILD_ACME_RFI_001_READINESS_GATE.py"
SPEC = importlib.util.spec_from_file_location("acme_readiness_gate", MODULE_PATH)
MODULE = importlib.util.module_from_spec(SPEC)
assert SPEC and SPEC.loader
sys.modules[SPEC.name] = MODULE
SPEC.loader.exec_module(MODULE)


def test_gate_is_hash_bound_redacted_and_fail_closed():
    gate = MODULE.build_gate(MODULE.DEFAULT_RFI, MODULE.DEFAULT_WORKBOOK, MODULE.DEFAULT_PACKET)

    assert gate["status"] == "BLOCKED_NOT_SEND_READY"
    assert gate["official_workbook_schema"]["status"] == "PASS"
    assert gate["counts"] == {
        "ready_to_stage": 2,
        "private_value_action_time_recheck": 3,
        "unresolved": 7,
        "total": 12,
    }
    assert gate["submission_controls"]["external_action_count"] == 0
    assert gate["submission_controls"]["external_send_authorized"] is False
    serialized = json.dumps(gate)
    assert "SQY2" not in serialized
    assert "14TM" not in serialized
    assert "LumenCore Research, LLC" not in serialized


def test_gate_rejects_workbook_hash_drift(tmp_path):
    workbook = tmp_path / "vendor.xlsx"
    shutil.copyfile(MODULE.DEFAULT_WORKBOOK, workbook)
    with workbook.open("ab") as stream:
        stream.write(b"drift")

    with pytest.raises(MODULE.ReadinessError, match="workbook hash"):
        MODULE.build_gate(MODULE.DEFAULT_RFI, workbook, MODULE.DEFAULT_PACKET)


def test_written_markdown_does_not_promote_private_identifiers(tmp_path):
    gate = MODULE.build_gate(MODULE.DEFAULT_RFI, MODULE.DEFAULT_WORKBOOK, MODULE.DEFAULT_PACKET)
    json_path = tmp_path / "gate.json"
    markdown_path = tmp_path / "gate.md"
    MODULE.write_gate(gate, json_path, markdown_path)

    assert json.loads(json_path.read_text(encoding="utf-8"))["status"] == "BLOCKED_NOT_SEND_READY"
    markdown = markdown_path.read_text(encoding="utf-8")
    assert "Only 2 of 12" in markdown
    assert "WITHHELD_FROM_PUBLIC_GATE" in markdown
    assert "No workbook completion" in markdown
    assert "SQY2" not in markdown
    assert "14TM" not in markdown
