from __future__ import annotations

import argparse
import hashlib
import json
import os
import sys
import tempfile
from pathlib import Path

from pypdf import PdfReader
from reportlab.lib import colors
from reportlab.lib.units import inch
from reportlab.platypus import KeepTogether, SimpleDocTemplate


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
DEFAULT_CANDIDATE_OUTPUT = DEFAULT_OUTPUT.with_name(
    "LumenCore_DOE_Computing_Partnerships_RFI_0002_Approval_Candidate.pdf"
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


def validate_identity(organization: str | None, contact: str | None) -> bool:
    if organization is None and contact is None:
        return False
    for field, value in (("organization", organization), ("contact", contact)):
        if (not isinstance(value, str) or not value.strip() or value != value.strip()
                or len(value) > 200 or not value.isascii()
                or any(not char.isprintable() or char in "|`*[]" for char in value)):
            raise ReviewPdfError(f"Invalid or missing {field} for approval candidate")
    return True


def extract_response_markdown(source_text: str, *, organization: str | None = None,
                              contact: str | None = None) -> str:
    candidate = validate_identity(organization, contact)
    start_marker = "## Draft Response"
    end_marker = "## Submission Checklist"
    if (source_text.count(start_marker) != 1 or source_text.count(end_marker) != 1
            or source_text.index(start_marker) >= source_text.index(end_marker)):
        raise ReviewPdfError("Expected unique ordered response section markers")

    response = source_text.split(start_marker, 1)[1].split(end_marker, 1)[0].strip()
    if not response:
        raise ReviewPdfError("Draft response section is empty")

    return "\n\n".join(
        (
            "# A New Era of Partnership: Advancing America's Computing Capabilities",
            "## Evaluation-Criteria Response",
            ("**Response classification:** Non-confidential" if candidate else
             f"**Internal review status:** {WATERMARK}"),
            "| Respondent information | Value |\n"
            "|---|---|\n"
            f"| Organization | {organization if candidate else ORGANIZATION_PLACEHOLDER} |\n"
            f"| Point of contact | {contact if candidate else CONTACT_PLACEHOLDER} |\n"
            f"| RFI number | {RFI_NUMBER} |\n"
            "| Response scope | Evaluation Criteria only |",
            "This voluntary response proposes measurable evaluation criteria. It does not propose a capital-intensive computing partnership, claim a DOE relationship, or assert independent validation, commercial scale, scientific productivity gains, or Government savings.",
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


def draw_page_controls(canvas, doc, *, draft: bool = True) -> None:  # type: ignore[no-untyped-def]
    if draft:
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
    label = "Review Copy" if draft else "Non-confidential Response"
    canvas.drawString(0.55 * inch, 0.30 * inch, f"{label} | RFI {RFI_NUMBER}")
    canvas.drawRightString(7.95 * inch, 0.30 * inch, f"Page {doc.page}")
    canvas.restoreState()


def build_review_pdf(source_path: Path, output_path: Path, *,
                     organization: str | None = None,
                     contact: str | None = None) -> dict[str, object]:
    candidate = validate_identity(organization, contact)
    source_path = source_path.resolve()
    output_path = output_path.resolve()
    if not source_path.is_file():
        raise ReviewPdfError(f"Source draft not found: {source_path}")

    dependencies = (source_path, Path(__file__).resolve(), CODE_DIR / "render_nasa_data_center_rfi_response.py")
    if output_path in dependencies:
        raise ReviewPdfError("Output must not overwrite source or builder")
    source_bytes = source_path.read_bytes()
    source_hash = hashlib.sha256(source_bytes).hexdigest()
    dependency_hashes = {display_path(path): sha256(path) for path in dependencies[1:]}
    review_markdown = extract_response_markdown(source_bytes.decode("utf-8"),
                                                organization=organization, contact=contact)
    output_path.parent.mkdir(parents=True, exist_ok=True)
    with tempfile.NamedTemporaryFile(dir=output_path.parent, suffix=".pdf", delete=False) as handle:
        temporary = Path(handle.name)
    try:
        return _render_checked_pdf(source_path, output_path, temporary, review_markdown,
                                   source_hash, dependency_hashes, organization, contact, candidate)
    finally:
        temporary.unlink(missing_ok=True)


def _render_checked_pdf(source_path: Path, output_path: Path, temporary: Path,
                        review_markdown: str, source_hash: str,
                        dependency_hashes: dict[str, str], organization: str | None,
                        contact: str | None, candidate: bool) -> dict[str, object]:
    document = SimpleDocTemplate(
        str(temporary),
        pagesize=(8.5 * inch, 11 * inch),
        rightMargin=0.55 * inch,
        leftMargin=0.55 * inch,
        topMargin=0.50 * inch,
        bottomMargin=0.62 * inch,
        title=f"Response to DOE RFI {RFI_NUMBER}" if candidate else f"Draft Response to DOE RFI {RFI_NUMBER}",
        author=organization if candidate else "Internal review copy",
        subject="Evaluation criteria for public-private computing partnerships",
    )
    story = []
    # Unwrap the shared parser's heading-only containers so keepWithNext applies
    # to the following paragraph, not just the heading inside its own container.
    for item in markdown_story(review_markdown, compact_styles()):
        story.extend(item._content if isinstance(item, KeepTogether) else [item])
    document.build(
        story,
        onFirstPage=lambda canvas, doc: draw_page_controls(canvas, doc, draft=not candidate),
        onLaterPages=lambda canvas, doc: draw_page_controls(canvas, doc, draft=not candidate),
    )

    reader = PdfReader(str(temporary))
    page_count = len(reader.pages)
    extracted_text = " ".join(" ".join(page.extract_text() or "" for page in reader.pages).split())
    required_text = (
        RFI_NUMBER,
        "Scientific Productivity and Reproducibility",
        "Portability and Exit Readiness",
        "Security, Data Governance, and Human Authority",
        "Total Public Value and Financial Transparency",
        "Small-Business and Researcher Access",
        "Staged Evaluation and Independent Acceptance",
    )
    required_text += ((organization, contact, "Non-confidential") if candidate else
                      (WATERMARK, ORGANIZATION_PLACEHOLDER, CONTACT_PLACEHOLDER))
    missing = [value for value in required_text if value not in extracted_text]
    if missing:
        raise ReviewPdfError(f"Rendered PDF is missing required text: {missing}")
    if not 1 <= page_count <= MAX_PAGES:
        raise ReviewPdfError(
            f"Rendered PDF exceeds the {MAX_PAGES}-page RFI limit: {page_count} pages"
        )
    for forbidden in ("Submission Checklist", "Staged Email", "HumanUnlock"):
        if forbidden in extracted_text:
            raise ReviewPdfError(f"Internal workflow text leaked into PDF: {forbidden}")
    if candidate and any(value in extracted_text for value in
                         (WATERMARK, ORGANIZATION_PLACEHOLDER, CONTACT_PLACEHOLDER)):
        raise ReviewPdfError("Draft controls leaked into approval candidate")
    if sha256(source_path) != source_hash or any(
        sha256(ROOT / path) != expected for path, expected in dependency_hashes.items()
    ):
        raise ReviewPdfError("Source or renderer changed during PDF build")
    output_hash = sha256(temporary)
    os.replace(temporary, output_path)

    return {
        "status": "APPROVAL_CANDIDATE_BUILT" if candidate else "DRAFT_REVIEW_PDF_BUILT",
        "submission_ready": False,
        "external_action_authorized": False,
        "rfi_number": RFI_NUMBER,
        "watermark": None if candidate else WATERMARK,
        "page_count": page_count,
        "page_limit": MAX_PAGES,
        "page_limit_status": "PASS",
        "source": display_path(source_path),
        "source_sha256": source_hash,
        "renderer_hashes": dependency_hashes,
        "output": display_path(output_path),
        "output_sha256": output_hash,
        "blocking_placeholders": [] if candidate else [ORGANIZATION_PLACEHOLDER, CONTACT_PLACEHOLDER],
        "identity_confirmed_by_founder": False,
        "visual_review_completed": False,
        "current_official_attachment_verified": False,
        "fresh_exact_send_approval": False,
        "email_sent": False,
    }


def main() -> int:
    parser = argparse.ArgumentParser(
        description="Build a fail-closed internal review PDF for DOE RFI 892431-26-RFI-0002."
    )
    parser.add_argument("--source", type=Path, default=DEFAULT_SOURCE)
    parser.add_argument("--output", type=Path)
    parser.add_argument("--organization")
    parser.add_argument("--contact")
    args = parser.parse_args()
    candidate = validate_identity(args.organization, args.contact)
    output = args.output or (DEFAULT_CANDIDATE_OUTPUT if candidate else DEFAULT_OUTPUT)
    print(json.dumps(build_review_pdf(args.source, output,
                                      organization=args.organization, contact=args.contact), indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
