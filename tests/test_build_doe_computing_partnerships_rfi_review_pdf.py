import importlib.util
import sys
from pathlib import Path

import pytest
from pypdf import PdfReader


REPO_ROOT = Path(__file__).resolve().parents[1]
MODULE_PATH = (
    REPO_ROOT / "code" / "ops" / "BUILD_DOE_COMPUTING_PARTNERSHIPS_RFI_REVIEW_PDF.py"
)
SPEC = importlib.util.spec_from_file_location("doe_rfi_review_pdf", MODULE_PATH)
MODULE = importlib.util.module_from_spec(SPEC)
assert SPEC and SPEC.loader
sys.modules[SPEC.name] = MODULE
SPEC.loader.exec_module(MODULE)


def test_extract_response_omits_internal_workflow_sections():
    source = MODULE.DEFAULT_SOURCE.read_text(encoding="utf-8")
    rendered = MODULE.extract_response_markdown(source)

    assert MODULE.ORGANIZATION_PLACEHOLDER in rendered
    assert MODULE.CONTACT_PLACEHOLDER in rendered
    assert "Scientific Productivity and Reproducibility" in rendered
    assert "Submission Checklist" not in rendered
    assert "Staged Email" not in rendered
    assert "HumanUnlock" not in rendered


def test_build_review_pdf_is_watermarked_bounded_and_fail_closed(tmp_path):
    output = tmp_path / "doe-rfi-review.pdf"
    result = MODULE.build_review_pdf(MODULE.DEFAULT_SOURCE, output)

    assert result["status"] == "DRAFT_REVIEW_PDF_BUILT"
    assert result["submission_ready"] is False
    assert result["external_action_authorized"] is False
    assert result["page_limit_status"] == "PASS"
    assert result["page_count"] <= MODULE.MAX_PAGES
    assert result["source_sha256"] == MODULE.sha256(MODULE.DEFAULT_SOURCE)
    assert result["output_sha256"] == MODULE.sha256(output)

    reader = PdfReader(str(output))
    assert len(reader.pages) == result["page_count"]
    all_text = "\n".join(page.extract_text() or "" for page in reader.pages)
    assert MODULE.ORGANIZATION_PLACEHOLDER in all_text
    assert MODULE.CONTACT_PLACEHOLDER in all_text
    assert MODULE.RFI_NUMBER in all_text
    assert "Submission Checklist" not in all_text
    for page in reader.pages:
        assert MODULE.WATERMARK in (page.extract_text() or "")


def test_named_candidate_is_clean_but_does_not_authorize_send(tmp_path):
    output = tmp_path / "candidate.pdf"
    result = MODULE.build_review_pdf(MODULE.DEFAULT_SOURCE, output,
                                     organization="Example Research",
                                     contact="Example Person; contact@example.test")
    assert result["status"] == "APPROVAL_CANDIDATE_BUILT"
    assert result["blocking_placeholders"] == []
    assert result["watermark"] is None
    assert result["source_sha256"] == MODULE.sha256(MODULE.DEFAULT_SOURCE)
    assert len(result["renderer_hashes"]) == 2
    for key in ("submission_ready", "external_action_authorized", "identity_confirmed_by_founder",
                "visual_review_completed", "current_official_attachment_verified",
                "fresh_exact_send_approval", "email_sent"):
        assert result[key] is False
    text = " ".join(" ".join(page.extract_text() for page in PdfReader(output).pages).split())
    assert "Example Research" in text
    assert "Example Person; contact@example.test" in text
    assert MODULE.WATERMARK not in text
    assert MODULE.ORGANIZATION_PLACEHOLDER not in text
    assert "Non-confidential" in text


def test_section_headings_are_not_stranded_at_page_end(tmp_path):
    output = tmp_path / "candidate.pdf"
    MODULE.build_review_pdf(MODULE.DEFAULT_SOURCE, output,
                            organization="Example Research",
                            contact="Example Person; contact@example.test")
    headings = [line[4:] for line in MODULE.DEFAULT_SOURCE.read_text(encoding="utf-8").splitlines()
                if line.startswith("### ")]
    for page in PdfReader(output).pages:
        lines = [line.strip() for line in page.extract_text().splitlines() if line.strip()]
        assert lines[-1] not in headings


@pytest.mark.parametrize("organization,contact", [
    ("Company", None), (None, "Person"), ("", "Person"),
    ("Company", ""), (" Company", "Person"), ("Company\nInjected", "Person"),
    ("Company", "Name|Injected"), ("Company", "[placeholder]"),
    ("Company", "**Unreviewed**"), ("Company", "x" * 201), (12, "Person"),
])
def test_partial_or_structural_identity_is_rejected(tmp_path, organization, contact):
    output = tmp_path / "candidate.pdf"
    with pytest.raises(MODULE.ReviewPdfError, match="Invalid or missing"):
        MODULE.build_review_pdf(MODULE.DEFAULT_SOURCE, output,
                                organization=organization, contact=contact)
    assert not output.exists()


@pytest.mark.parametrize("text", [
    "## Draft Response\nbody",
    "## Submission Checklist\nend\n## Draft Response\nbody",
    "## Draft Response\none\n## Draft Response\ntwo\n## Submission Checklist\nend",
    "## Draft Response\n\n## Submission Checklist\nend",
])
def test_response_boundaries_are_not_ambiguous(text):
    with pytest.raises(MODULE.ReviewPdfError):
        MODULE.extract_response_markdown(text)


def test_failed_page_limit_does_not_replace_previous_artifact(monkeypatch, tmp_path):
    output = tmp_path / "candidate.pdf"
    output.write_bytes(b"previous reviewed artifact")
    monkeypatch.setattr(MODULE, "MAX_PAGES", 0)
    with pytest.raises(MODULE.ReviewPdfError, match="page RFI limit"):
        MODULE.build_review_pdf(MODULE.DEFAULT_SOURCE, output)
    assert output.read_bytes() == b"previous reviewed artifact"
    assert list(tmp_path.iterdir()) == [output]


def test_source_change_during_render_does_not_replace_previous_artifact(monkeypatch, tmp_path):
    source = tmp_path / "source.md"
    source.write_bytes(MODULE.DEFAULT_SOURCE.read_bytes())
    output = tmp_path / "candidate.pdf"
    output.write_bytes(b"previous reviewed artifact")
    draw = MODULE.draw_page_controls

    def changing_draw(canvas, doc, **kwargs):
        source.write_text(source.read_text() + "\nchanged source", encoding="utf-8")
        draw(canvas, doc, **kwargs)

    monkeypatch.setattr(MODULE, "draw_page_controls", changing_draw)
    with pytest.raises(MODULE.ReviewPdfError, match="changed during"):
        MODULE.build_review_pdf(source, output)
    assert output.read_bytes() == b"previous reviewed artifact"
    assert sorted(p.name for p in tmp_path.iterdir()) == ["candidate.pdf", "source.md"]


def test_output_cannot_replace_source(tmp_path):
    source = tmp_path / "source.md"
    original = MODULE.DEFAULT_SOURCE.read_bytes()
    source.write_bytes(original)
    with pytest.raises(MODULE.ReviewPdfError, match="overwrite"):
        MODULE.build_review_pdf(source, source)
    assert source.read_bytes() == original
