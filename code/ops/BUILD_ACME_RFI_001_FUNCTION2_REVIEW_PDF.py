from __future__ import annotations

import argparse
import hashlib
import json
import sys
from pathlib import Path

from pypdf import PdfReader
from reportlab.lib import colors
from reportlab.lib.units import inch
from reportlab.platypus import SimpleDocTemplate


ROOT = Path(__file__).resolve().parents[2]
CODE_DIR = ROOT / "code"
if str(CODE_DIR) not in sys.path:
    sys.path.insert(0, str(CODE_DIR))

from render_nasa_data_center_rfi_response import build_styles, markdown_story


DEFAULT_SOURCE = (
    ROOT
    / "grant_submissions"
    / "ACME_RFI_001"
    / "ACME_RFI_001_FUNCTION2_RESPONSE_PACKET_2026-09-03.md"
)
DEFAULT_OUTPUT = (
    ROOT
    / "output"
    / "pdf"
    / "acme_rfi_001"
    / "LumenCore_ACME_RFI_001_Function2_DRAFT_NOT_FOR_SUBMISSION.pdf"
)
NOTICE_ID = "ACME-RFI-001"
WATERMARK = "DRAFT - NOT FOR SUBMISSION"
MAX_PAGES = 3


class ReviewPdfError(RuntimeError):
    pass


def sha256(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as stream:
        for chunk in iter(lambda: stream.read(1024 * 1024), b""):
            digest.update(chunk)
    return digest.hexdigest()


def display_path(path: Path) -> str:
    try:
        return str(path.relative_to(ROOT))
    except ValueError:
        return str(path)


def extract_narrative_markdown(source_text: str) -> str:
    start_marker = "## Proposed Three-Page Narrative"
    end_marker = "## Submission Conformance Checklist"
    if start_marker not in source_text or end_marker not in source_text:
        raise ReviewPdfError("Expected narrative section markers were not found")
    narrative = source_text.split(start_marker, 1)[1].split(end_marker, 1)[0].strip()
    if not narrative:
        raise ReviewPdfError("Function 2 narrative is empty")
    return "\n\n".join(
        (
            f"# {NOTICE_ID} Function 2 Response",
            f"**Internal review copy:** {WATERMARK}",
            "This response is limited to a modular evidence-governance and decision-support concept under Function 2. It does not represent Function 1 enterprise-integrator capability.",
            narrative,
        )
    )


def compact_styles():
    styles = build_styles()
    styles["title"].fontSize = 16
    styles["title"].leading = 19
    styles["title"].spaceAfter = 5
    styles["h2"].fontSize = 11.5
    styles["h2"].leading = 13.5
    styles["h3"].fontSize = 10.6
    styles["h3"].leading = 12.8
    styles["h3"].spaceBefore = 4.5
    styles["h3"].spaceAfter = 2.5
    styles["body"].fontSize = 10
    styles["body"].leading = 12.2
    styles["body"].spaceAfter = 3.5
    styles["bullet"].fontSize = 10
    styles["bullet"].leading = 12.2
    styles["bullet"].spaceAfter = 1.5
    return styles


def draw_review_controls(canvas, doc) -> None:  # type: ignore[no-untyped-def]
    canvas.saveState()
    canvas.setFillColor(colors.HexColor("#D9DEE3"))
    canvas.setFont("Helvetica-Bold", 31)
    canvas.translate(4.25 * inch, 4.1 * inch)
    canvas.rotate(38)
    canvas.drawCentredString(0, 0, WATERMARK)
    canvas.restoreState()

    canvas.saveState()
    canvas.setStrokeColor(colors.HexColor("#AAB7C4"))
    canvas.setLineWidth(0.5)
    canvas.line(0.52 * inch, 0.47 * inch, 7.98 * inch, 0.47 * inch)
    canvas.setFont("Helvetica", 8)
    canvas.setFillColor(colors.HexColor("#526473"))
    canvas.drawString(0.52 * inch, 0.29 * inch, f"Function 2 Internal Review Copy | {NOTICE_ID}")
    canvas.drawRightString(7.98 * inch, 0.29 * inch, f"Page {doc.page}")
    canvas.restoreState()


def build_review_pdf(source_path: Path, output_path: Path) -> dict[str, object]:
    source_path = source_path.resolve()
    output_path = output_path.resolve()
    if not source_path.is_file():
        raise ReviewPdfError(f"Source packet not found: {source_path}")

    narrative = extract_narrative_markdown(source_path.read_text(encoding="utf-8"))
    output_path.parent.mkdir(parents=True, exist_ok=True)
    document = SimpleDocTemplate(
        str(output_path),
        pagesize=(8.5 * inch, 11 * inch),
        rightMargin=0.52 * inch,
        leftMargin=0.52 * inch,
        topMargin=0.48 * inch,
        bottomMargin=0.61 * inch,
        title=f"Draft Function 2 Response to {NOTICE_ID}",
        author="Internal review copy",
        subject="Bounded evidence-governance and decision-support concept",
    )
    document.build(
        markdown_story(narrative, compact_styles()),
        onFirstPage=draw_review_controls,
        onLaterPages=draw_review_controls,
    )

    reader = PdfReader(str(output_path))
    page_count = len(reader.pages)
    page_text = [page.extract_text() or "" for page in reader.pages]
    combined = "\n".join(page_text)
    required = (
        NOTICE_ID,
        "Bounded Function 2 Capability",
        "Data and Software Rights",
        "Information Assurance and Algorithmic Integrity",
        "Continuous Adversarial Validation",
        "Acquisition Recommendation",
    )
    missing = [value for value in required if value not in combined]
    if missing:
        raise ReviewPdfError(f"Rendered narrative is missing required text: {missing}")
    if page_count > MAX_PAGES:
        raise ReviewPdfError(
            f"Rendered narrative exceeds the {MAX_PAGES}-page limit: {page_count} pages"
        )
    for index, text in enumerate(page_text, start=1):
        if WATERMARK not in text:
            raise ReviewPdfError(f"Page {index} is missing the review watermark")
    for forbidden in (
        "Submission Conformance Checklist",
        "Staged Email",
        "HumanUnlock",
        "Company name | Founder confirmation required",
    ):
        if forbidden in combined:
            raise ReviewPdfError(f"Internal workflow text leaked into narrative: {forbidden}")

    return {
        "status": "DRAFT_REVIEW_PDF_BUILT",
        "submission_ready": False,
        "external_action_authorized": False,
        "notice_id": NOTICE_ID,
        "response_scope": "Function 2 only",
        "watermark": WATERMARK,
        "page_count": page_count,
        "page_limit": MAX_PAGES,
        "page_limit_status": "PASS",
        "source": display_path(source_path),
        "source_sha256": sha256(source_path),
        "output": display_path(output_path),
        "output_sha256": sha256(output_path),
    }


def main() -> int:
    parser = argparse.ArgumentParser(
        description="Build a fail-closed internal review PDF for ACME-RFI-001 Function 2."
    )
    parser.add_argument("--source", type=Path, default=DEFAULT_SOURCE)
    parser.add_argument("--output", type=Path, default=DEFAULT_OUTPUT)
    args = parser.parse_args()
    print(json.dumps(build_review_pdf(args.source, args.output), indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
