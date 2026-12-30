"""
Document Service – Handles document ingestion and text extraction.

Supports: PDF (with OCR fallback), DOCX, PPTX, TXT, CSV, MD, HTML, HTM, JSON
Uses Tesseract OCR for scanned/image-based PDF pages.
"""

import csv
import hashlib
import json
import logging
import os
import re
import tempfile
import uuid
from dataclasses import dataclass, field
from datetime import datetime
from html.parser import HTMLParser
from pathlib import Path

from app.config import get_settings

logger = logging.getLogger(__name__)

# Supported file extensions (legacy binary .doc/.ppt are not supported by python-docx/python-pptx)
SUPPORTED_EXTENSIONS = {".pdf", ".docx", ".pptx", ".txt", ".csv", ".md", ".html", ".htm", ".json"}


class _HTMLTextExtractor(HTMLParser):
    """Pure-stdlib HTML text extractor that strips <script>/<style>/<noscript> blocks."""

    _SKIP_TAGS = {"script", "style", "noscript"}
    _BLOCK_TAGS = {
        "p", "div", "br", "li", "tr", "h1", "h2", "h3", "h4", "h5", "h6",
        "section", "article", "header", "footer", "blockquote", "pre",
    }

    def __init__(self):
        super().__init__(convert_charrefs=True)
        self._skip_depth = 0
        self._parts: list[str] = []

    def handle_starttag(self, tag: str, attrs) -> None:
        tag_l = tag.lower()
        if tag_l in self._SKIP_TAGS:
            self._skip_depth += 1
        elif self._skip_depth == 0 and tag_l in self._BLOCK_TAGS:
            self._parts.append("\n")

    def handle_endtag(self, tag: str) -> None:
        tag_l = tag.lower()
        if tag_l in self._SKIP_TAGS and self._skip_depth > 0:
            self._skip_depth -= 1
        elif self._skip_depth == 0 and tag_l in self._BLOCK_TAGS:
            self._parts.append("\n")

    def handle_data(self, data: str) -> None:
        if self._skip_depth == 0 and data:
            self._parts.append(data)

    def get_text(self) -> str:
        raw = "".join(self._parts)
        lines = [re.sub(r"[ \t]+", " ", line).strip() for line in raw.splitlines()]
        return "\n".join(line for line in lines if line)

# Bounded streaming read chunk size (1 MiB) — avoids buffering arbitrarily large uploads in memory
DEFAULT_UPLOAD_CHUNK_SIZE = 1024 * 1024
_INVALID_FILENAME_CHARS_RE = re.compile(r'[<>:"/\\|?*\x00-\x1f]')


class FileTooLargeError(ValueError):
    """Raised when an uploaded file exceeds the configured maximum size."""


class ChecksumMismatchError(ValueError):
    """Raised when an uploaded file's SHA-256 digest does not match X-Checksum-SHA256."""


def _sanitize_upload_filename(raw_filename: str | None) -> str:
    """Return a safe basename free of traversal segments, null bytes, and control chars."""
    if not raw_filename or "\x00" in raw_filename:
        raise ValueError("Filename is required")
    name = Path(raw_filename.replace("\\", "/")).name
    name = _INVALID_FILENAME_CHARS_RE.sub("_", name).strip().rstrip(".")
    if not name or name in (".", ".."):
        raise ValueError("Invalid filename")
    return name


async def stream_upload_to_file(
    file,
    dest_dir: Path,
    *,
    max_bytes: int,
    prefix: str = ".upload_",
    suffix: str = ".part",
    chunk_size: int = DEFAULT_UPLOAD_CHUNK_SIZE,
    expected_sha256: str | None = None,
) -> tuple[Path, int, str]:
    """
    Stream an UploadFile directly to a temporary file inside dest_dir in bounded chunks.

    Reads at most `max_bytes + 1` bytes across the stream and deletes the partial
    temp file immediately on size overflow, checksum mismatch, or any I/O/stream error.

    Returns:
        (temp_path, total_bytes, sha256_hex)
    """
    if max_bytes < 0:
        raise ValueError("max_bytes must be non-negative")
    if chunk_size <= 0:
        raise ValueError("chunk_size must be positive")

    base_dir = dest_dir.resolve()
    base_dir.mkdir(parents=True, exist_ok=True)

    hasher = hashlib.sha256()
    total_bytes = 0
    tmp_path: Path | None = None
    tmp_file = None

    try:
        tmp_file = tempfile.NamedTemporaryFile(
            mode="wb",
            dir=base_dir,
            prefix=prefix,
            suffix=suffix,
            delete=False,
        )
        tmp_path = Path(tmp_file.name).resolve()
        tmp_path.relative_to(base_dir)

        while True:
            remaining = max_bytes - total_bytes
            to_read = min(chunk_size, remaining + 1)
            chunk = await file.read(to_read)
            if not chunk:
                break
            total_bytes += len(chunk)
            if total_bytes > max_bytes:
                max_mb = max_bytes / (1024 * 1024)
                raise FileTooLargeError(
                    f"File too large (exceeds max allowed {max_mb:.2f} MB)"
                )
            tmp_file.write(chunk)
            hasher.update(chunk)

        tmp_file.flush()
        tmp_file.close()
        tmp_file = None

        digest = hasher.hexdigest()
        if expected_sha256 and digest.lower() != expected_sha256.strip().lower():
            raise ChecksumMismatchError("Checksum mismatch. Transfer may be corrupted.")

        return tmp_path, total_bytes, digest
    except BaseException:
        if tmp_file is not None:
            try:
                tmp_file.close()
            except Exception:
                pass
        if tmp_path is not None:
            tmp_path.unlink(missing_ok=True)
        raise


@dataclass
class DocumentResult:
    """Result of document text extraction."""
    doc_id: str
    filename: str
    text: str
    page_count: int
    file_type: str
    file_size_bytes: int
    extracted_at: datetime = field(default_factory=datetime.now)
    metadata: dict = field(default_factory=dict)


class DocumentService:
    """Service for extracting text from various document formats."""

    def __init__(self):
        settings = get_settings()
        self.upload_dir = Path(settings.UPLOAD_DIR)
        self.upload_dir.mkdir(parents=True, exist_ok=True)
        self.tesseract_cmd = settings.TESSERACT_CMD
        self.max_file_size = settings.MAX_FILE_SIZE_MB * 1024 * 1024  # bytes
        self._paddle_ocr = None

    async def process_file(self, file, *, expected_sha256: str | None = None) -> DocumentResult:
        """
        Process an uploaded file using bounded chunked streaming and extract text.

        Args:
            file: FastAPI UploadFile object
            expected_sha256: Optional SHA-256 hex digest verified incrementally during streaming.

        Returns:
            DocumentResult with extracted text and metadata.

        Raises:
            FileTooLargeError: If upload exceeds the configured maximum size.
            ChecksumMismatchError: If incremental SHA-256 does not match expected_sha256.
            ValueError: If filename or file type is unsupported.
        """
        filename = _sanitize_upload_filename(getattr(file, "filename", None))
        ext = Path(filename).suffix.lower()

        if ext not in SUPPORTED_EXTENSIONS:
            raise ValueError(
                f"Unsupported file type: '{ext}'. "
                f"Supported: {', '.join(sorted(SUPPORTED_EXTENSIONS))}"
            )

        doc_id = str(uuid.uuid4())
        base_dir = self.upload_dir.resolve()
        save_path = (base_dir / f"{doc_id}_{filename}").resolve()
        save_path.relative_to(base_dir)

        tmp_path: Path | None = None
        try:
            tmp_path, file_size, sha256_hex = await stream_upload_to_file(
                file,
                base_dir,
                max_bytes=self.max_file_size,
                prefix=f".{doc_id}_",
                suffix=".part",
                chunk_size=DEFAULT_UPLOAD_CHUNK_SIZE,
                expected_sha256=expected_sha256,
            )
            os.replace(tmp_path, save_path)
            tmp_path = None
        finally:
            if tmp_path is not None:
                tmp_path.unlink(missing_ok=True)

        logger.info(f"Processing document: {filename} ({file_size} bytes, type={ext})")

        # Extract text from disk based on file type (avoids duplicating full file bytes in RAM)
        try:
            if ext == ".pdf":
                text, page_count = self._extract_pdf(save_path)
            elif ext in (".docx", ".doc"):
                text, page_count = self._extract_docx(save_path)
            elif ext in (".pptx", ".ppt"):
                text, page_count = self._extract_pptx(save_path)
            elif ext in (".txt", ".md"):
                text, page_count = self._extract_txt(save_path)
            elif ext == ".csv":
                text, page_count = self._extract_csv(save_path)
            elif ext in (".html", ".htm"):
                text, page_count = self._extract_html(save_path)
            elif ext == ".json":
                text, page_count = self._extract_json(save_path)
            else:
                raise ValueError(f"No handler for extension: {ext}")
        except Exception as e:
            # Clean up saved file on extraction failure
            save_path.unlink(missing_ok=True)
            logger.error(f"Text extraction failed for {filename}: {e}")
            raise RuntimeError(f"Failed to extract text from {filename}: {str(e)}")

        if not text.strip():
            logger.warning(f"No text extracted from {filename}")

        logger.info(
            f"Extracted {len(text)} chars, {page_count} pages from {filename}"
        )

        return DocumentResult(
            doc_id=doc_id,
            filename=filename,
            text=text,
            page_count=page_count,
            file_type=ext,
            file_size_bytes=file_size,
            metadata={
                "saved_path": str(save_path),
                "original_filename": filename,
                "sha256": sha256_hex,
            }
        )

    # ──────────────────────────────────────────────
    # Format-Specific Extractors
    # ──────────────────────────────────────────────

    def _extract_pdf(self, file_path: Path) -> tuple[str, int]:
        """Extract text from PDF on disk, with OCR fallback for scanned pages."""
        from PyPDF2 import PdfReader

        with open(file_path, "rb") as f:
            reader = PdfReader(f)
            pages_text = []
            ocr_used = False

            for i, page in enumerate(reader.pages):
                text = page.extract_text() or ""

                # If very little text extracted, try OCR
                if len(text.strip()) < 50:
                    ocr_text = self._ocr_pdf_page(file_path, i)
                    if ocr_text and len(ocr_text.strip()) > len(text.strip()):
                        text = ocr_text
                        ocr_used = True

                pages_text.append(f"[Page {i+1}]\n{text}")

            total_pages = len(reader.pages)

        if ocr_used:
            logger.info("OCR was used for some pages")

        return "\n\n".join(pages_text), total_pages

    def _ocr_pdf_page(self, file_path: Path, page_number: int) -> str:
        """OCR a single PDF page from disk using PaddleOCR, then Tesseract."""
        try:
            from pdf2image import convert_from_path

            images = convert_from_path(
                str(file_path),
                first_page=page_number + 1,
                last_page=page_number + 1,
                dpi=300
            )
            if not images:
                return ""

            image = images[0]

            try:
                from paddleocr import PaddleOCR
                import numpy as np

                if self._paddle_ocr is None:
                    self._paddle_ocr = PaddleOCR(use_angle_cls=True, lang="en", show_log=False)
                result = self._paddle_ocr.ocr(np.array(image.convert("RGB")), cls=True)
                if result and result[0]:
                    lines = []
                    for line in result[0]:
                        if line and len(line) >= 2 and line[1]:
                            word_info = line[1]
                            if isinstance(word_info, (list, tuple)) and word_info:
                                lines.append(str(word_info[0]))
                    text = "\n".join(lines).strip()
                    if text:
                        return text
            except ImportError:
                logger.info("PaddleOCR not installed, trying Tesseract for PDF OCR")
            except Exception as e:
                logger.warning(f"PaddleOCR PDF page failed: {e}")

            try:
                import pytesseract

                pytesseract.pytesseract.tesseract_cmd = self.tesseract_cmd
                return pytesseract.image_to_string(image)
            except ImportError:
                logger.warning("pytesseract not available for OCR")
            except Exception as e:
                logger.warning(f"OCR failed for page {page_number}: {e}")

        except ImportError:
            logger.warning("pdf2image not available for OCR")
        except Exception as e:
            logger.warning(f"OCR failed for page {page_number}: {e}")

        return ""

    def _extract_docx(self, file_path: Path) -> tuple[str, int]:
        """Extract text from DOCX files including tables."""
        from docx import Document

        doc = Document(str(file_path))
        parts = []

        # Extract paragraphs
        for para in doc.paragraphs:
            if para.text.strip():
                parts.append(para.text)

        # Extract tables
        for table in doc.tables:
            table_text = []
            for row in table.rows:
                row_text = [cell.text.strip() for cell in row.cells]
                table_text.append(" | ".join(row_text))
            if table_text:
                parts.append("\n".join(table_text))

        # Approximate page count (roughly 3000 chars per page)
        full_text = "\n\n".join(parts)
        page_count = max(1, len(full_text) // 3000)

        return full_text, page_count

    def _extract_pptx(self, file_path: Path) -> tuple[str, int]:
        """Extract text from PowerPoint presentations."""
        from pptx import Presentation

        prs = Presentation(str(file_path))
        slides_text = []

        for i, slide in enumerate(prs.slides):
            slide_parts = [f"[Slide {i+1}]"]
            for shape in slide.shapes:
                if hasattr(shape, "text") and shape.text.strip():
                    slide_parts.append(shape.text)
            slides_text.append("\n".join(slide_parts))

        return "\n\n".join(slides_text), len(prs.slides)

    def _extract_txt(self, file_path: Path) -> tuple[str, int]:
        """Extract text from plain text files on disk."""
        try:
            text = file_path.read_text(encoding="utf-8")
        except UnicodeDecodeError:
            text = file_path.read_text(encoding="latin-1")

        page_count = max(1, len(text) // 3000)
        return text, page_count

    def _extract_csv(self, file_path: Path) -> tuple[str, int]:
        """Extract text from CSV files on disk as structured text."""
        try:
            with open(file_path, "r", encoding="utf-8", newline="") as f:
                rows = [" | ".join(row) for row in csv.reader(f)]
        except UnicodeDecodeError:
            with open(file_path, "r", encoding="latin-1", newline="") as f:
                rows = [" | ".join(row) for row in csv.reader(f)]

        full_text = "\n".join(rows)
        page_count = max(1, len(rows) // 50)

        return full_text, page_count

    def _extract_html(self, file_path: Path) -> tuple[str, int]:
        """Extract visible text from HTML files on disk, stripping script/style tags."""
        try:
            raw_html = file_path.read_text(encoding="utf-8")
        except UnicodeDecodeError:
            raw_html = file_path.read_text(encoding="latin-1")

        parser = _HTMLTextExtractor()
        parser.feed(raw_html)
        parser.close()
        text = parser.get_text()
        page_count = max(1, len(text) // 3000)
        return text, page_count

    def _extract_json(self, file_path: Path) -> tuple[str, int]:
        """Extract bounded pretty-printed text from JSON files on disk."""
        file_size = file_path.stat().st_size
        if file_size > self.max_file_size:
            max_mb = self.max_file_size / (1024 * 1024)
            raise FileTooLargeError(f"JSON file exceeds max allowed {max_mb:.2f} MB")

        try:
            with open(file_path, "r", encoding="utf-8") as f:
                data = json.load(f)
        except UnicodeDecodeError:
            with open(file_path, "r", encoding="latin-1") as f:
                data = json.load(f)

        text = json.dumps(data, indent=2, ensure_ascii=False)
        page_count = max(1, len(text) // 3000)
        return text, page_count

    def delete_file(self, doc_id: str) -> bool:
        """Delete the uploaded file (and any leftover temp part file) matching doc_id from disk."""
        deleted = False
        if not self.upload_dir.exists():
            return False
        for f in self.upload_dir.iterdir():
            if f.name.startswith(f"{doc_id}_") or f.name.startswith(f".{doc_id}_"):
                f.unlink(missing_ok=True)
                logger.info(f"Deleted file: {f.name}")
                deleted = True
        return deleted


# Singleton instance
document_service = DocumentService()
