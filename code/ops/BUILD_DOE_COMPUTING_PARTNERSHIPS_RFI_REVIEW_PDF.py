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
    / "DOE_COMPUTING_PARTNERSHIPS_RFI_0002"
    / "DOE_COMPUTING_PARTNERSHIPS_EVALUATION_CRITERIA_RESPONSE_DRAFT_2026-09-03.md"
)
DEFAULT_OUTPUT = (
    ROOT
    / "output"
    / "pdf"
    / "doe_computing_partnerships_rfi_0002"
    / "LumenCore_DOE_Computing_Partnerships_RFI_0002_DRAFT_NOT_FOR_SUBMISSION.pdf"
)
RFI_NUMBER = "892431-26-RFI-0002"
WATERMARK = "DRAFT - NOT FOR SUBMISSION"
ORGANIZATION_PLACEHOLDER = "[ORGANIZATION NAME - REQUIRED BEFORE SUBMISSION]"
CONTACT_PLACEHOLDER = "[POINT OF CONTACT - REQUIRED BEFORE SUBMISSION]"
MAX_PAGES = 5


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


def extract_response_markdown(source_text: str) -> str:
    start_marker = "## Draft Response"
    end_marker = "## Submission Checklist"
    if start_marker not in source_text or end_marker not in source_text:
        raise ReviewPdfError("Expected response section markers were not found")

    response = source_text.split(start_marker, 1)[1].split(end_marker, 1)[0].strip()
    if not response:
        raise ReviewPdfError("Draft response section is empty")

    return "\n\n".join(
        (
            "# A New Era of Partnership: Advancing America's Computing Capabilities",
            "## Evaluation-Criteria Response",
            f"**Internal review status:** {WATERMARK}",
            "| Required submission field | Review-copy value |\n"
            "|---|---|\n"
            f"| Organization | {ORGANIZATION_PLACEHOLDER} |\n"
            f"| Point of contact | {CONTACT_PLACEHOLDER} |\n"
            f"| RFI number | {RFI_NUMBER} |\n"
            "| Response scope | Evaluation Criteria only |",
            "This public-safe draft proposes measurable evaluation criteria. It does not propose a capital-intensive computing partnership, claim a DOE relationship, or assert independent validation, commercial scale, scientific productivity gains, or Government savings.",
            response,
        )
    )


def compact_styles():
    styles = build_styles()
    styles["title"].fontSize = 17
    styles["title"].leading = 20
    styles["subtitle"].fontSize = 12.5
    styles["subtitle"].leading = 15
    styles["subtitle"].spaceAfter = 8
    styles["h2"].fontSize = 11.5
    styles["h2"].leading = 14
    styles["h3"].fontSize = 10.5
    styles["h3"].leading = 13
    styles["h3"].spaceBefore = 5
    styles["body"].fontSize = 10
    styles["body"].leading = 12.5
    styles["body"].spaceAfter = 4
    styles["bullet"].fontSize = 10
    styles["bullet"].leading = 12.5
    styles["table_body"].fontSize = 8.8
    styles["table_body"].leading = 10.8
    styles["table_header"].fontSize = 8.8
    styles["table_header"].leading = 10.8
    return styles


def draw_review_controls(canvas, doc) -> None:  # type: ignore[no-untyped-def]
    canvas.saveState()
    canvas.setFillColor(colors.HexColor("#D9DEE3"))
    canvas.setFont("Helvetica-Bold", 34)
    canvas.translate(4.25 * inch, 4.1 * inch)
    canvas.rotate(38)
    canvas.drawCentredString(0, 0, WATERMARK)
    canvas.restoreState()

    canvas.saveState()
    canvas.setStrokeColor(colors.HexColor("#AAB7C4"))
    canvas.setLineWidth(0.5)
    canvas.line(0.55 * inch, 0.48 * inch, 7.95 * inch, 0.48 * inch)
    canvas.setFont("Helvetica", 8)
    canvas.setFillColor(colors.HexColor("#526473"))
    canvas.drawString(0.55 * inch, 0.30 * inch, f"Evaluation-Criteria Review Copy | RFI {RFI_NUMBER}")
    canvas.drawRightString(7.95 * inch, 0.30 * inch, f"Page {doc.page}")
    canvas.restoreState()


def build_review_pdf(source_path: Path, output_path: Path) -> dict[str, object]:
    source_path = source_path.resolve()
    output_path = output_path.resolve()
    if not source_path.is_file():
        raise ReviewPdfError(f"Source draft not found: {source_path}")

    source_text = source_path.read_text(encoding="utf-8")
    review_markdown = extract_response_markdown(source_text)
    output_path.parent.mkdir(parents=True, exist_ok=True)

    document = SimpleDocTemplate(
        str(output_path),
        pagesize=(8.5 * inch, 11 * inch),
        rightMargin=0.55 * inch,
        leftMargin=0.55 * inch,
        topMargin=0.50 * inch,
        bottomMargin=0.62 * inch,
        title=f"Draft Response to DOE RFI {RFI_NUMBER}",
        author="Internal review copy",
        subject="Evaluation criteria for public-private computing partnerships",
    )
    document.build(
        markdown_story(review_markdown, compact_styles()),
        onFirstPage=draw_review_controls,
        onLaterPages=draw_review_controls,
    )

    reader = PdfReader(str(output_path))
    page_count = len(reader.pages)
    extracted_text = "\n".join(page.extract_text() or "" for page in reader.pages)
    required_text = (
        WATERMARK,
        ORGANIZATION_PLACEHOLDER,
        CONTACT_PLACEHOLDER,
        RFI_NUMBER,
        "Scientific Productivity and Reproducibility",
        "Portability and Exit Readiness",
        "Security, Data Governance, and Human Authority",
        "Staged Evaluation and Independent Acceptance",
    )
    missing = [value for value in required_text if value not in extracted_text]
    if missing:
        raise ReviewPdfError(f"Rendered PDF is missing required text: {missing}")
    if page_count > MAX_PAGES:
        raise ReviewPdfError(
            f"Rendered PDF exceeds the {MAX_PAGES}-page RFI limit: {page_count} pages"
        )
    for forbidden in ("Submission Checklist", "Staged Email", "HumanUnlock"):
        if forbidden in extracted_text:
            raise ReviewPdfError(f"Internal workflow text leaked into PDF: {forbidden}")

    return {
        "status": "DRAFT_REVIEW_PDF_BUILT",
        "submission_ready": False,
        "external_action_authorized": False,
        "rfi_number": RFI_NUMBER,
        "watermark": WATERMARK,
        "page_count": page_count,
        "page_limit": MAX_PAGES,
        "page_limit_status": "PASS",
        "source": display_path(source_path),
        "source_sha256": sha256(source_path),
        "output": display_path(output_path),
        "output_sha256": sha256(output_path),
        "blocking_placeholders": [ORGANIZATION_PLACEHOLDER, CONTACT_PLACEHOLDER],
    }


def main() -> int:
    parser = argparse.ArgumentParser(
        description="Build a fail-closed internal review PDF for DOE RFI 892431-26-RFI-0002."
    )
    parser.add_argument("--source", type=Path, default=DEFAULT_SOURCE)
    parser.add_argument("--output", type=Path, default=DEFAULT_OUTPUT)
    args = parser.parse_args()
    print(json.dumps(build_review_pdf(args.source, args.output), indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
