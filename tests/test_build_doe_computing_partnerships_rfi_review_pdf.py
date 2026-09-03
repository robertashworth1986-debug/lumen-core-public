import importlib.util
import sys
from pathlib import Path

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
