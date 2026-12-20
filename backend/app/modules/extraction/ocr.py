import shutil
import subprocess
import tempfile
from dataclasses import dataclass
from pathlib import Path
from typing import Protocol


@dataclass
class OcrPageResult:
    page_number: int
    text: str
    confidence: float


class OcrUnavailableError(Exception):
    """Raised when scanned-document OCR is needed but no OCR runtime is available."""


class OcrProvider(Protocol):
    provider_name: str
    provider_version: str

    def is_available(self) -> bool: ...

    def extract_pdf_pages(self, raw_bytes: bytes) -> list[OcrPageResult]: ...


class TesseractCliOcrProvider:
    """Optional local OCR provider backed by `pdftoppm` + `tesseract` CLI binaries."""

    provider_name = "tesseract_cli"
    provider_version = "system"

    def is_available(self) -> bool:
        return bool(shutil.which("tesseract") and shutil.which("pdftoppm"))

    def extract_pdf_pages(self, raw_bytes: bytes) -> list[OcrPageResult]:
        tesseract_bin = shutil.which("tesseract")
        pdftoppm_bin = shutil.which("pdftoppm")
        if not tesseract_bin or not pdftoppm_bin:
            raise OcrUnavailableError(
                "Scanned PDF requires OCR, but tesseract/pdftoppm binaries are not installed."
            )

        results: list[OcrPageResult] = []
        with tempfile.TemporaryDirectory(prefix="rolebridge_ocr_") as tmp_dir:
            tmp_path = Path(tmp_dir)
            pdf_path = tmp_path / "input.pdf"
            pdf_path.write_bytes(raw_bytes)
            img_prefix = tmp_path / "page"

            proc = subprocess.run(
                [pdftoppm_bin, "-png", "-r", "200", str(pdf_path), str(img_prefix)],
                capture_output=True,
                text=True,
                timeout=30,
                check=False,
            )
            if proc.returncode != 0:
                raise OcrUnavailableError("Failed to rasterize PDF pages for OCR.")

            page_images = sorted(tmp_path.glob("page-*.png"))
            for idx, img_path in enumerate(page_images, start=1):
                ocr_proc = subprocess.run(
                    [tesseract_bin, str(img_path), "stdout", "--psm", "6"],
                    capture_output=True,
                    text=True,
                    timeout=30,
                    check=False,
                )
                text = (ocr_proc.stdout or "").strip() if ocr_proc.returncode == 0 else ""
                results.append(
                    OcrPageResult(
                        page_number=idx,
                        text=text,
                        confidence=0.68 if text else 0.0,
                    )
                )
        return results


def get_ocr_provider() -> OcrProvider:
    return TesseractCliOcrProvider()
