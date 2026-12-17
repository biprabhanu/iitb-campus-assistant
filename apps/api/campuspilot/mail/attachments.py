"""PDF attachments in a mail: find them and read their text, locally (CONTRACT §11.4).

A PDF from a mail is untrusted data, like the mail itself. It is opened only by PyMuPDF in this
process, with caps on size, pages and characters, and its text never reaches any model: the
deadline rules in `pdf_events.py` read it. Nothing here logs. When PyMuPDF is not installed
(the hosted image, where mail is off anyway), every PDF simply has no text.
"""

from __future__ import annotations

from dataclasses import dataclass
from email.message import EmailMessage

MAX_PDFS_PER_MAIL = 3
MAX_PDF_BYTES = 5_000_000  # larger attachments are skipped, not read in part
MAX_PDF_PAGES = 10
MAX_PDF_CHARS = 30_000


@dataclass(frozen=True)
class PdfAttachment:
    name: str
    data: bytes  # the decoded file; may be cut short when the IMAP fetch was capped


def _is_pdf(part: EmailMessage) -> bool:
    if part.get_content_type() == "application/pdf":
        return True
    name = (part.get_filename() or "").lower()
    return part.get_content_type() == "application/octet-stream" and name.endswith(".pdf")


def pdf_attachments(msg: EmailMessage) -> list[PdfAttachment]:
    """At most MAX_PDFS_PER_MAIL PDF attachments, in mail order. Broken parts are skipped."""
    found: list[PdfAttachment] = []
    for part in msg.iter_attachments():
        if len(found) >= MAX_PDFS_PER_MAIL:
            break
        if not isinstance(part, EmailMessage) or not _is_pdf(part):
            continue
        try:
            data = part.get_content()
        except (LookupError, ValueError, AssertionError, TypeError):
            continue  # e.g. base64 cut off by the fetch cap
        if not isinstance(data, bytes) or not data or len(data) > MAX_PDF_BYTES:
            continue
        name = " ".join((part.get_filename() or "attachment.pdf").split())[:200]
        found.append(PdfAttachment(name=name, data=data))
    return found


def pdf_text(data: bytes) -> str | None:
    """The text of the first MAX_PDF_PAGES pages, or None (not a PDF, broken, cut short, a scan
    with no text layer, or PyMuPDF missing). Never raises."""
    if b"%PDF-" not in data[:1024]:
        return None
    try:
        import pymupdf  # optional dependency, see pyproject [pdf]
    except ImportError:
        return None
    try:
        with pymupdf.open(stream=data, filetype="pdf") as pdf:
            if pdf.needs_pass:
                return None
            pages: list[str] = []
            size = 0
            for page in pdf.pages(0, min(MAX_PDF_PAGES, pdf.page_count)):
                text = page.get_text("text")
                pages.append(text)
                size += len(text)
                if size >= MAX_PDF_CHARS:
                    break
    except Exception:  # PyMuPDF raises several types for damaged or truncated files
        return None
    text = "\n\n".join(pages)[:MAX_PDF_CHARS].strip()
    return text or None
