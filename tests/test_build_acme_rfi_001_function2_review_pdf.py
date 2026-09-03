import importlib.util
import re
import sys
from pathlib import Path

from pypdf import PdfReader


REPO_ROOT = Path(__file__).resolve().parents[1]
MODULE_PATH = REPO_ROOT / "code" / "ops" / "BUILD_ACME_RFI_001_FUNCTION2_REVIEW_PDF.py"
SPEC = importlib.util.spec_from_file_location("acme_function2_review_pdf", MODULE_PATH)
MODULE = importlib.util.module_from_spec(SPEC)
assert SPEC and SPEC.loader
sys.modules[SPEC.name] = MODULE
SPEC.loader.exec_module(MODULE)


def test_extract_narrative_omits_internal_workflow_sections():
    source = MODULE.DEFAULT_SOURCE.read_text(encoding="utf-8")
    narrative = MODULE.extract_narrative_markdown(source)

    assert "Bounded Function 2 Capability" in narrative
    assert "Acquisition Recommendation" in narrative
    assert "Submission Conformance Checklist" not in narrative
    assert "Staged Email" not in narrative
    assert "HumanUnlock" not in narrative


def test_review_pdf_is_searchable_watermarked_and_within_three_pages(tmp_path):
    output = tmp_path / "acme-function2-review.pdf"
    result = MODULE.build_review_pdf(MODULE.DEFAULT_SOURCE, output)

    assert result["status"] == "DRAFT_REVIEW_PDF_BUILT"
    assert result["submission_ready"] is False
    assert result["external_action_authorized"] is False
    assert result["page_count"] <= MODULE.MAX_PAGES
    assert result["page_limit_status"] == "PASS"
    assert result["source_sha256"] == MODULE.sha256(MODULE.DEFAULT_SOURCE)
    assert result["output_sha256"] == MODULE.sha256(output)

    reader = PdfReader(str(output))
    assert len(reader.pages) == result["page_count"]
    for page in reader.pages:
        assert float(page.mediabox.width) == 612.0
        assert float(page.mediabox.height) == 792.0
        assert MODULE.WATERMARK in (page.extract_text() or "")
    combined = re.sub(
        r"\s+", " ", " ".join(page.extract_text() or "" for page in reader.pages)
    )
    assert "Function 2 Internal Review Copy" in combined
    assert "does not represent Function 1 enterprise-integrator capability" in combined
    assert "Submission Conformance Checklist" not in combined
