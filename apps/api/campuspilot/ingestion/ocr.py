"""OCR for scanned PDF pages (roadmap C2).

Some official PDFs (the hostel rules) are page images with no text layer, so PyMuPDF finds no
text and the document cannot be cited. During ingestion such pages are rendered to an image and
read with the Tesseract command-line tool. Text read this way can contain mistakes, so every
document with OCR text gets the parser name `pymupdf+ocr`, and search results, evidence blocks
and source cards from it carry the note "From a scan, verify against the PDF".

OCR runs only during ingestion and reindexing (local setup, the index build), never in the
hosted API, and only when the `tesseract` binary is on PATH and `CAMPUSPILOT_OCR` is not false.
"""

from __future__ import annotations

import re
import shutil
import subprocess
from collections.abc import Callable

from campuspilot.config import get_settings

OcrFn = Callable[[bytes], str]  # PNG bytes of one page -> text

OCR_PARSER_SUFFIX = "+ocr"
SCAN_NOTE = "From a scan, verify against the PDF"
OCR_DPI = 300
OCR_LANG = "eng"
OCR_TIMEOUT_S = 120

# A bullet that Tesseract read as a letter or symbol at the start of a line, before a capital.
_BULLET = re.compile(r"^[ \t]*[e¢©•][ \t]+(?=[A-Z])", re.MULTILINE)


class OcrError(RuntimeError):
    """Tesseract failed on one page (the page is skipped)."""


def tesseract_path() -> str | None:
    return shutil.which("tesseract")


def clean_ocr_text(text: str) -> str:
    """Tidy Tesseract output: bullets, form feeds, trailing spaces and runs of blank lines."""
    text = text.replace("\f", "\n")
    text = _BULLET.sub("• ", text)
    text = re.sub(r"[ \t]+\n", "\n", text)
    text = re.sub(r"\n{3,}", "\n\n", text)
    return text.strip()


def tesseract_ocr(png: bytes) -> str:
    """Read one page image with the Tesseract CLI (stdin -> stdout, no temp files)."""
    exe = tesseract_path()
    if exe is None:
        raise OcrError("tesseract is not installed")
    try:
        out = subprocess.run(  # noqa: S603 - fixed argument list, no shell
            [exe, "stdin", "stdout", "-l", OCR_LANG, "--psm", "3"],
            input=png,
            capture_output=True,
            timeout=OCR_TIMEOUT_S,
            check=False,
        )
    except (OSError, subprocess.TimeoutExpired) as exc:
        raise OcrError(type(exc).__name__) from exc
    if out.returncode != 0:
        raise OcrError(f"tesseract exited with {out.returncode}")
    return clean_ocr_text(out.stdout.decode("utf-8", errors="replace"))


def default_ocr() -> OcrFn | None:
    """The OCR function ingestion should use, or None when OCR is off or unavailable."""
    if not get_settings().campuspilot_ocr or tesseract_path() is None:
        return None
    return tesseract_ocr


def is_scan_parser(parser: str | None) -> bool:
    """True for documents whose text (in part) came from OCR."""
    return bool(parser) and str(parser).endswith(OCR_PARSER_SUFFIX)
