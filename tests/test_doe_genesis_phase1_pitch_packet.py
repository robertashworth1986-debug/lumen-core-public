from __future__ import annotations

import importlib.util
import io
import json
import sys
from pathlib import Path

import pytest


ROOT = Path(__file__).resolve().parents[1]
SCRIPT = ROOT / "code" / "ops" / "BUILD_DOE_GENESIS_PHASE1_PITCH_PACKET.py"
AS_OF_UTC = "2026-07-29T19:30:00Z"


def load_module():
    spec = importlib.util.spec_from_file_location("doe_genesis_packet", SCRIPT)
    module = importlib.util.module_from_spec(spec)
    assert spec.loader is not None
    spec.loader.exec_module(module)
    module.WATCH_PATH = ROOT / "tests" / "fixtures" / "doe_genesis_watcher_coming_soon.json"
    return module


def test_official_guide_identity_and_word_caps_are_enforced():
    module = load_module()
    guide = module.validate_pitch_guide()
    sections = module.build_pitch_sections()

    assert guide["sha256"] == module.EXPECTED_GUIDE_SHA256
    assert guide["requirements_verified"] is True
    assert guide["word_limits"] == {
        "summary_topic_mission_alignment": 100,
        "technical_promise": 200,
        "commercialization_potential": 200,
        "team_qualifications": 200,
    }
    assert len(sections) == 4
    assert all(section["within_limit"] for section in sections)
    assert all(
        section["word_count"] <= section["word_limit"] for section in sections
    )


def test_verified_development_evidence_adds_only_bounded_pitch_claim():
    module = load_module()
    sections = module.build_pitch_sections({"status": "VERIFIED_DEVELOPMENT_SMOKE_ONLY"})
    technical = next(s for s in sections if s["section_id"] == "technical_promise")
    assert "eight-case Bluesky/Ophyd" in technical["draft"]
    assert "physical laboratory performance remains unproven" in technical["draft"]
    assert technical["within_limit"] is True
    assert "eight-case" not in str(module.build_pitch_sections({"status": "INVALID_OR_STALE_DO_NOT_CLAIM"}))


def test_team_response_is_a_bounded_proposed_plan_not_internal_instructions():
    module = load_module()
    team = next(s for s in module.build_pitch_sections() if s["section_id"] == "team_qualifications")
    assert team["word_count"] <= 200
    assert "Robert Ashworth" in team["draft"]
    assert "subject to final PI and employment confirmation" in team["draft"]
    assert "No collaborator or partnership is committed" in team["draft"]
    assert "two-thirds" in team["draft"]
    assert "no physical laboratory or instrument access is claimed" in team["draft"]
    for instruction in ("[PI", "replace every bracket", "four named functions", "Insert only verified"):
        assert instruction not in team["draft"]
    assert module.validate_pitch_guide()["team_response_may_describe_partner_plans"] is True


def test_founder_plan_and_ai_disclosure_do_not_resolve_confirmation_gates():
    module = load_module()
    payload = module.build_packet(as_of_utc=AS_OF_UTC)
    founder = payload["founder_review_draft"]
    for key in ("pi_appointment_confirmed", "pi_employment_confirmed", "partner_commitment_claimed",
                "funding_commitment_claimed", "ai_use_disclosure_confirmed"):
        assert founder[key] is False
    disclosure = founder["ai_use_disclosure_draft"]
    for use in ("OpenAI ChatGPT/Codex", "experiment and protocol design", "testing of supporting code"):
        assert use in disclosure
    assert "not independent validation" in disclosure
    assert len(founder["confirmation_questions"]) == 6
    assert payload["submission_ready"] is False
    assert payload["send_now"] is False
    assert payload["external_action_count"] == 0
    gate_states = {g["gate"]: g["state"] for g in payload["open_gates"]}
    assert gate_states["principal_investigator"] == "FOUNDER_CONFIRMATION_REQUIRED"
    assert gate_states["generative_ai_disclosure"] == "TRUTHFUL_DISCLOSURE_REQUIRED"


def test_founder_disclosure_and_questions_are_rendered_and_control_bound(monkeypatch):
    module = load_module()
    before = module.build_packet(as_of_utc=AS_OF_UTC)
    changed = module.founder_review_draft()
    changed["ai_use_disclosure_draft"] += " Additional reviewed use."
    monkeypatch.setattr(module, "founder_review_draft", lambda: changed)
    after = module.build_packet(as_of_utc=AS_OF_UTC)
    assert before["control_sha256"] != after["control_sha256"]
    rendered = module.render_markdown(after)
    assert changed["ai_use_disclosure_draft"] in rendered
    assert "Founder review is pending" in rendered
    for question in changed["confirmation_questions"]:
        assert question in rendered
    for boundary in changed["stage_boundaries"]:
        assert boundary["rule"] in rendered
        assert boundary["source_url"] in rendered
    assert after["portal_submit_allowed_without_human"] is False


def test_smoke_missing_corrupt_and_future_cannot_be_claimed(tmp_path):
    module = load_module()
    module.SMOKE_RECEIPT_PATH = tmp_path / "receipt.json"
    at = module.parse_utc(AS_OF_UTC, "test")
    assert module.development_smoke_snapshot(at)["status"] == "NOT_AVAILABLE"
    module.SMOKE_RECEIPT_PATH.write_text('{"a":1,"a":2}')
    assert module.development_smoke_snapshot(at)["status"] == "INVALID_OR_STALE_DO_NOT_CLAIM"
    module.SMOKE_RECEIPT_PATH.write_text('{"generated_utc":"2099-01-01T00:00:00Z"}')
    assert module.development_smoke_snapshot(at)["status"] == "NOT_AVAILABLE_AS_OF"


def test_smoke_status_is_bound_into_control_hash(monkeypatch):
    module = load_module()
    before = module.build_packet(as_of_utc=AS_OF_UTC)
    monkeypatch.setattr(module, "development_smoke_snapshot", lambda at: {
        "status": "INVALID_OR_STALE_DO_NOT_CLAIM", "reason": "seeded drift", "full_protocol_executed": False})
    after = module.build_packet(as_of_utc=AS_OF_UTC)
    assert before["control_sha256"] != after["control_sha256"]
    assert after["submission_ready"] is False
    assert "seeded drift" in module.render_markdown(after)


def test_packet_is_source_bound_and_fail_closed():
    module = load_module()
    payload = module.build_packet(as_of_utc=AS_OF_UTC)

    assert payload["fit_decision"] == "CONDITIONAL_FIT_NOT_YET_SUBMISSION_READY"
    assert payload["submission_ready"] is False
    assert payload["send_now"] is False
    assert payload["external_action_count"] == 0
    assert payload["portal_submit_allowed_without_human"] is False
    assert payload["autonomous_certification_allowed"] is False
    assert payload["autonomous_upload_allowed"] is False
    assert payload["official_state"]["active_solicitation"] is True
    assert payload["official_state"]["application_portal_state"] == "COMING_SOON"
    assert payload["official_state"]["deadline_literal"] == (
        "September 10, 2026 at 2 PM ET"
    )
    assert len(payload["control_sha256"]) == 64


def test_topic_qa_is_source_bound_and_does_not_leak_into_historical_claims(tmp_path):
    module = load_module()
    historical = module.topic_qa_snapshot(module.parse_utc(AS_OF_UTC, "test"))
    assert historical["status"] == "NOT_AVAILABLE_AS_OF"
    assert historical["findings"] == []
    at = module.parse_utc(module.TOPIC_QA_REVIEWED_UTC, "test")
    verified = module.topic_qa_snapshot(at)
    assert verified["status"] == "SOURCE_BOUND_MANUAL_REVIEW"
    assert verified["sha256"] == module.TOPIC_QA_SHA256
    assert len(verified["findings"]) == 4
    assert verified["findings"][0]["cells"] == "B78:C78"
    module.TOPIC_QA_PATH = tmp_path / "changed.xlsx"
    assert module.topic_qa_snapshot(at)["findings"] == []
    module.TOPIC_QA_PATH.write_bytes(b"changed source")
    assert module.topic_qa_snapshot(at)["status"] == "MISSING_OR_CHANGED_REVIEW_REQUIRED"


def test_topic_qa_is_control_bound_without_clearing_submission_gates(monkeypatch):
    module = load_module()
    before = module.build_packet(as_of_utc=AS_OF_UTC)
    monkeypatch.setattr(module, "topic_qa_snapshot", lambda at: {
        "status": "MISSING_OR_CHANGED_REVIEW_REQUIRED", "findings": []})
    after = module.build_packet(as_of_utc=AS_OF_UTC)
    assert before["control_sha256"] != after["control_sha256"]
    assert after["submission_ready"] is False
    assert after["external_action_count"] == 0
    gate = next(g for g in after["open_gates"] if g["gate"] == "laboratory_domain_credibility")
    assert gate["state"] == "DOMAIN_CAPABILITY_OR_CREDIBLE_PLAN_REQUIRED"


def test_general_qa_requires_reviewed_bytes_and_observation_time(tmp_path):
    module = load_module()
    historical = module.general_qa_snapshot(module.parse_utc(AS_OF_UTC, "test"))
    assert historical["status"] == "NOT_AVAILABLE_AS_OF"
    assert historical["findings"] == []
    at = module.parse_utc(module.GENERAL_QA_REVIEWED_UTC, "test")
    verified = module.general_qa_snapshot(at)
    assert verified["status"] == "SOURCE_BOUND_MANUAL_REVIEW"
    assert verified["sha256"] == module.GENERAL_QA_SHA256
    assert verified["sheet"] == "General Q&As"
    assert {f["cells"] for f in verified["findings"]} == {
        "C107:D109", "C111:D113", "C122:D122", "C176:D176"}
    module.GENERAL_QA_PATH = tmp_path / "general.xlsx"
    assert module.general_qa_snapshot(at)["findings"] == []
    module.GENERAL_QA_PATH.write_bytes(b"altered source")
    assert module.general_qa_snapshot(at)["status"] == "MISSING_OR_CHANGED_REVIEW_REQUIRED"


def test_registration_rules_separate_pitch_full_application_and_award(tmp_path):
    module = load_module()
    at = module.GENERAL_QA_REVIEWED_UTC
    linked_watcher(module, tmp_path, checked_utc=at)
    payload = module.build_packet(as_of_utc=at)
    review = payload["registration_stage_review"]
    assert review["status"] == "SOURCE_BOUND_STAGE_GUIDANCE_NOT_APPLICANT_VERIFICATION"
    assert review["sam_uei_required_for_pitch"] is False
    assert review["applicant_registration_verified"] is False
    stages = {s["stage"]: s for s in review["stages"]}
    assert set(stages) == {"PITCH", "INVITED_FULL_APPLICATION", "AWARD_AND_PROJECT"}
    assert "not required for the pitch" in stages["PITCH"]["rule"]
    assert "SBA Company Registry" in stages["INVITED_FULL_APPLICATION"]["rule"]
    assert "at award" in stages["AWARD_AND_PROJECT"]["rule"]
    gate = next(g for g in payload["open_gates"] if g["gate"] == "registrations")
    assert gate["applies_to_stage"] == "PITCH"
    assert "AMP access" in gate["required_fact"]
    assert "active SAM/UEI" not in gate["required_fact"]
    assert "not a pitch-stage disqualifier" in gate["required_fact"]
    for key in ("submission_ready", "send_now", "portal_submit_allowed_without_human",
                "autonomous_certification_allowed", "autonomous_upload_allowed"):
        assert payload[key] is False
    assert payload["external_action_count"] == 0
    assert len(payload["pitch_sections"]) == 4
    assert all(s["within_limit"] for s in payload["pitch_sections"])
    rendered = module.render_markdown(payload)
    assert rendered.index("## Registration Stages") < rendered.index("## Bounded Pitch Draft")
    for stage in stages.values():
        assert stage["rule"] in rendered
    assert module.GENERAL_QA_URL in rendered
    assert "General Q&As!C111:D113" in rendered


@pytest.mark.parametrize("state", ["historical", "missing", "changed"])
def test_unverified_registration_source_does_not_grant_pitch_exception(tmp_path, state):
    module = load_module()
    at = AS_OF_UTC if state == "historical" else module.GENERAL_QA_REVIEWED_UTC
    if state != "historical":
        linked_watcher(module, tmp_path, checked_utc=at)
        module.GENERAL_QA_PATH = tmp_path / "unverified.xlsx"
        if state == "changed":
            module.GENERAL_QA_PATH.write_bytes(b"different guidance")
    payload = module.build_packet(as_of_utc=at)
    review = payload["registration_stage_review"]
    assert review["status"] == "STAGE_GUIDANCE_REVIEW_REQUIRED"
    assert review["sam_uei_required_for_pitch"] is None
    assert review["stages"] == []
    assert review["applicant_registration_verified"] is False
    gate = next(g for g in payload["open_gates"] if g["gate"] == "registrations")
    assert gate["state"] == "STAGE_GUIDANCE_AND_PORTAL_REVIEW_REQUIRED"
    assert "not a pitch-stage disqualifier" not in gate["required_fact"]
    assert payload["submission_ready"] is False
    assert payload["send_now"] is False


def test_registration_source_and_derived_stages_are_control_bound(tmp_path, monkeypatch):
    module = load_module()
    at = module.GENERAL_QA_REVIEWED_UTC
    linked_watcher(module, tmp_path, checked_utc=at)
    before = module.build_packet(as_of_utc=at)
    module.GENERAL_QA_PATH = tmp_path / "missing.xlsx"
    after = module.build_packet(as_of_utc=at)
    assert before["control_sha256"] != after["control_sha256"]
    changed = module.registration_stage_review(after["general_qa_review"])
    changed["boundary"] += " Additional review required."
    monkeypatch.setattr(module, "registration_stage_review", lambda qa: changed)
    altered = module.build_packet(as_of_utc=at)
    assert after["control_sha256"] != altered["control_sha256"]
    assert altered["submission_ready"] is False


def test_packet_preserves_current_evidence_limits():
    module = load_module()
    payload = module.build_packet(as_of_utc=AS_OF_UTC)
    evidence = payload["current_evidence_snapshot"]

    assert evidence["registered_family_count"] == 140
    assert evidence["implementation_present_count"] == 35
    assert evidence["implementation_required_count"] == 105
    assert evidence["promotion_gate_pass_count"] == 0
    assert evidence["public_performance_claim_allowed"] is False
    assert evidence["prospective_protocol_status"] == (
        "FROZEN_AWAITING_FUTURE_OBSERVATIONS"
    )
    assert evidence["eligible_future_observation_count"] == 0
    assert len(evidence["evidence_receipts"]) == 8
    assert all(
        len(receipt["sha256"]) == 64
        for receipt in evidence["evidence_receipts"]
    )


def test_protocol_uses_named_baselines_and_marks_targets_as_unproven():
    module = load_module()
    payload = module.build_packet(as_of_utc=AS_OF_UTC)
    protocol = payload["proposed_phase_i_protocol"]

    assert protocol["phase_i_scope"] == (
        "SIMULATION_AND_FAULT_INJECTION_NO_LAB_DEPLOYMENT_CLAIM"
    )
    assert len(protocol["named_baselines"]) == 5
    assert any("Bluesky" in item for item in protocol["named_baselines"])
    assert any("HELAO" in item for item in protocol["named_baselines"])
    assert protocol["target_status"] == (
        "PROPOSED_MUST_BE_FROZEN_BEFORE_EVALUATION"
    )
    assert len(protocol["proposed_targets_not_results"]) == 8
    assert all(
        reference["relationship_claimed"] is False
        for reference in payload["reference_candidates"]
    )
    assert payload["red_team"]["reviewer_verdict"] == (
        "BORDERLINE_NOT_INVITE_READY_TODAY"
    )
    assert "autonomous laboratory operation" in payload["red_team"]["must_not_claim"]


def test_markdown_names_every_open_gate_and_refuses_false_claims():
    module = load_module()
    payload = module.build_packet(as_of_utc=AS_OF_UTC)
    rendered = module.render_markdown(payload)

    assert "CONDITIONAL_FIT_NOT_YET_SUBMISSION_READY" in rendered
    assert "Proposed Targets, Not Results" in rendered
    assert "not a claim that LumenCore already operates a laboratory" in rendered
    assert "no relationship claimed" in rendered
    assert "FOUNDER_CONFIRMATION_REQUIRED" in rendered
    assert "STAGE_GUIDANCE_AND_PORTAL_REVIEW_REQUIRED" in rendered
    for gate in payload["open_gates"]:
        assert gate["state"] in rendered
        assert gate["required_fact"] in rendered
    assert "HUMAN_REVIEW_REQUIRED" in rendered
    assert "TRUTHFUL_DISCLOSURE_REQUIRED" in rendered
    assert "Generative-AI use must be truthfully disclosed" in rendered
    assert "Internal Draft Critique" in rendered
    assert "Independent Red-Team Decision" not in rendered
    assert "No independent reviewer receipt is present" in rendered
    assert "BORDERLINE_NOT_INVITE_READY_TODAY" in rendered
    assert "post-hoc log inspection without pre-dispatch command mediation" in rendered
    assert "External action taken by this builder: `0`." in rendered


def test_experiment_is_concrete_but_not_misrepresented_as_executed():
    module = load_module()
    payload = module.build_packet(as_of_utc=AS_OF_UTC)
    design = payload["proposed_phase_i_protocol"]["experiment_design"]
    assert design["status"] == "PROPOSED_NOT_IMPLEMENTED_OR_EXECUTED"
    assert design["independent_physical_domains_demonstrated"] == 0
    assert [d["id"] for d in design["device_classes"]] == [
        "positioning", "acquisition", "shutter_sequence"
    ]
    for device in design["device_classes"]:
        assert device["contract_fields"]
        assert len(device["seeded_faults"]) >= 4
        assert "independent" in device["oracle"]
    assert "proposed state-transition wrapper" in design["device_classes"][2]["simulation_primitive"]
    assert "not three independent physical domains" in design["scope_boundary"]
    assert payload["red_team"]["independent_review_receipt"] is None
    assert payload["red_team"]["review_kind"] == "INTERNAL_DRAFT_CRITIQUE_NOT_INDEPENDENT_REVIEW"
    assert payload["external_action_count"] == 0
    rendered = module.render_markdown(payload)
    for device in design["device_classes"]:
        assert device["simulation_primitive"] in rendered
        assert device["oracle"] in rendered
    for gate in design["implementation_and_approval_gates"]:
        assert gate in rendered


def test_design_prevents_pseudoreplication_and_unfair_baseline_scoring():
    module = load_module()
    design = module.proposed_experiment_design()
    sampling = design["sampling_and_uncertainty"]
    assert sampling["critical_unauthorized_trial_floor"] >= 1000
    assert sampling["valid_command_trial_floor"] >= 1000
    assert sampling["minimum_trials_per_device_class_per_traffic_type"] >= 300
    assert "repeated actions are not independent trials" in sampling["trial_unit"]
    assert "1 - 0.05**(1/n)" in sampling["zero_failure_bound"]
    assert "independent-trial model" in sampling["zero_failure_bound"]
    assert "cluster-level uncertainty" in sampling["cluster_rule"]
    assert "missing receipts remain" in sampling["failure_accounting"]
    assert "aggregate pass cannot hide" in sampling["aggregation_rule"]
    assert any("never zero scores or wins" in s for s in design["fair_comparison"])
    assert any("same rules and development budget" in s for s in design["fair_comparison"])
    assert any("prohibit tuning after held-out results" in s for s in design["freeze_before_evaluation"])


@pytest.mark.parametrize("component", ["design", "evidence", "references"])
def test_control_hash_binds_design_evidence_and_references(monkeypatch, component):
    module = load_module()
    before = module.build_packet(as_of_utc=AS_OF_UTC)
    if component == "design":
        changed = module.proposed_experiment_design()
        changed["device_classes"][0]["contract_fields"].append("new_contract_field")
        monkeypatch.setattr(module, "proposed_experiment_design", lambda: changed)
    elif component == "evidence":
        changed = module.build_evidence_snapshot()
        changed["evidence_receipts"][0]["sha256"] = "0" * 64
        monkeypatch.setattr(module, "build_evidence_snapshot", lambda: changed)
    else:
        changed = [dict(r) for r in module.REFERENCE_CANDIDATES]
        changed[0]["url"] += "?revision=changed"
        monkeypatch.setattr(module, "REFERENCE_CANDIDATES", changed)
    after = module.build_packet(as_of_utc=AS_OF_UTC)
    assert before["control_sha256"] != after["control_sha256"]
    assert after["submission_ready"] is False


def linked_watcher(module, tmp_path, **changes):
    receipt = json.loads(module.WATCH_PATH.read_text(encoding="utf-8"))
    receipt.update({
        "checked_utc": "2026-09-03T18:00:00Z",
        "application_portal_state": "LINKED",
        "application_portal_url": "https://sbirsttr-amp.ati.org/",
        **changes,
    })
    module.WATCH_PATH = tmp_path / "watch.json"
    module.WATCH_PATH.write_text(json.dumps(receipt), encoding="utf-8")


def test_linked_portal_updates_routing_without_unlocking_submission(tmp_path):
    module = load_module()
    linked_watcher(module, tmp_path)
    payload = module.build_packet(as_of_utc="2026-09-03T18:00:00Z")
    assert payload["official_state"]["application_portal_state"] == "LINKED"
    assert payload["official_state"]["days_to_deadline_at_generation"] == 7.0
    assert payload["submission_ready"] is False
    assert payload["send_now"] is False
    assert payload["external_action_count"] == 0
    assert payload["portal_submit_allowed_without_human"] is False
    assert payload["autonomous_upload_allowed"] is False
    assert payload["autonomous_certification_allowed"] is False
    assert payload["open_gates"]
    rendered = module.render_markdown(payload)
    assert "https://sbirsttr-amp.ati.org/" in rendered
    assert "before the AMP portal opens" not in rendered


@pytest.mark.parametrize("changes, message", [
    ({"checked_utc": "2026-08-31T18:00:00Z"}, "stale or future"),
    ({"checked_utc": "2026-09-04T18:00:00Z"}, "stale or future"),
    ({"deadline_iso": "2026-09-03T18:00:00Z"}, "deadline has passed"),
    ({"deadline_iso": "2026-09-03T17:59:59Z"}, "deadline has passed"),
    ({"deadline_iso": "2026-09-10T14:00:00"}, "timezone-aware"),
    ({"application_portal_url": None}, "official AMP URL"),
    ({"application_portal_url": "https://register.ati.org/"}, "official AMP URL"),
    ({"application_portal_url": "https://sbirsttr-amp.ati.org.evil.example/"}, "official AMP URL"),
    ({"application_portal_state": "UNKNOWN"}, "state is unknown"),
    ({"application_portal_state": "COMING_SOON"}, "must not contain"),
    ({"active_solicitation": False}, "active_solicitation"),
    ({"parse_complete": False}, "parse_complete"),
])
def test_invalid_current_routing_receipts_fail_closed(tmp_path, changes, message):
    module = load_module()
    linked_watcher(module, tmp_path, **changes)
    with pytest.raises(module.PacketError, match=message):
        module.validate_watcher(module.parse_utc("2026-09-03T18:00:00Z", "as_of"))


def bibliography_payload(module):
    return {
        "generated_utc": "2026-09-09T06:00:00Z",
        "reference_candidates": module.REFERENCE_CANDIDATES,
        "private_context": "DO_NOT_EXPORT_PRIVATE_SENTINEL",
        "submission_ready": False,
        "send_now": False,
    }


def test_optional_bibliography_is_deterministic_printable_public_only():
    pytest.importorskip("reportlab")
    pypdf = pytest.importorskip("pypdf")
    module = load_module()
    payload = bibliography_payload(module)
    content = module.render_references_pdf(payload)
    assert content == module.render_references_pdf(payload)
    assert len(content) < 5_000_000
    reader = pypdf.PdfReader(io.BytesIO(content))
    assert not reader.is_encrypted
    assert len(reader.pages) == 1
    text = "\n".join(page.extract_text() for page in reader.pages)
    for expected in ("LumenCore", "HELAO-async", "National Institute", "Bluesky", "MLflow", "Open Policy Agent", "No partner, award or validation claim"):
        assert expected in text
    for excluded in ("DO_NOT_EXPORT_PRIVATE_SENTINEL", "C:\\", "E:\\", "@gmail.com"):
        assert excluded not in text
    root = reader.trailer["/Root"]
    assert "/AcroForm" not in root
    assert "/OpenAction" not in root
    assert "/Names" not in root
    links = {str(a.get_object()["/A"]["/URI"]) for p in reader.pages for a in p.get("/Annots", [])}
    expected_links = {r["url"] for r in module.REFERENCE_CANDIDATES if "bibliography" in r}
    assert links == expected_links
    assert len(links) == 5
    assert payload["submission_ready"] is False
    assert payload["send_now"] is False


def test_bibliography_cannot_backdate_review_or_export_unreviewed_candidates():
    pytest.importorskip("reportlab")
    module = load_module()
    payload = bibliography_payload(module)
    payload["generated_utc"] = AS_OF_UTC
    with pytest.raises(module.PacketError, match="not available as of"):
        module.render_references_pdf(payload)
    payload["generated_utc"] = "2026-09-09T06:00:00Z"
    payload["reference_candidates"] = [r for r in module.REFERENCE_CANDIDATES if "bibliography" not in r]
    with pytest.raises(module.PacketError, match="No reviewed"):
        module.render_references_pdf(payload)


@pytest.mark.parametrize("url", [
    "http://example.org/source", "file:///C:/private.txt", "https://user:secret@example.org/source",
    "https://example.org/source?token=secret", "https://example.org/source#private", "https:///missing-host",
])
def test_bibliography_rejects_nonpublic_links(url):
    pytest.importorskip("reportlab")
    module = load_module()
    payload = bibliography_payload(module)
    selected = next(r for r in module.REFERENCE_CANDIDATES if "bibliography" in r)
    payload["reference_candidates"] = [{**selected, "url": url}]
    with pytest.raises(module.PacketError, match="public HTTPS"):
        module.render_references_pdf(payload)


def test_bibliography_rejects_relationship_assertion():
    pytest.importorskip("reportlab")
    module = load_module()
    payload = bibliography_payload(module)
    selected = next(r for r in module.REFERENCE_CANDIDATES if "bibliography" in r)
    payload["reference_candidates"] = [{**selected, "relationship_claimed": True}]
    with pytest.raises(module.PacketError, match="without relationship claims"):
        module.render_references_pdf(payload)


def test_bibliography_option_checks_exact_bytes_and_does_not_unlock(tmp_path, monkeypatch):
    pytest.importorskip("reportlab")
    module = load_module()
    linked_watcher(module, tmp_path, checked_utc="2026-09-09T06:00:00Z")
    module.OUTPUT_JSON = tmp_path / "packet.json"
    module.OUTPUT_MD = tmp_path / "packet.md"
    module.OUTPUT_REFERENCES_PDF = tmp_path / "LumenCoreGenesisReferences.pdf"
    monkeypatch.setattr(sys, "argv", ["packet", "--as-of-utc", "2026-09-09T06:00:00Z", "--references-pdf"])
    assert module.main() == 0
    payload = json.loads(module.OUTPUT_JSON.read_text())
    assert payload["submission_ready"] is False
    assert payload["external_action_count"] == 0
    monkeypatch.setattr(sys, "argv", ["packet", "--check", "--references-pdf"])
    assert module.main() == 0
    module.OUTPUT_REFERENCES_PDF.write_bytes(b"altered")
    with pytest.raises(module.PacketError, match="References PDF is missing or stale"):
        module.main()
    assert module.OUTPUT_REFERENCES_PDF.read_bytes() == b"altered"


def test_bibliography_citation_is_bound_into_existing_control_hash(monkeypatch):
    module = load_module()
    before = module.build_packet(as_of_utc=AS_OF_UTC)
    changed = json.loads(json.dumps(module.REFERENCE_CANDIDATES))
    next(r for r in changed if "bibliography" in r)["bibliography"]["citation"] += " revised"
    monkeypatch.setattr(module, "REFERENCE_CANDIDATES", changed)
    after = module.build_packet(as_of_utc=AS_OF_UTC)
    assert before["control_sha256"] != after["control_sha256"]
    assert after["send_now"] is False
