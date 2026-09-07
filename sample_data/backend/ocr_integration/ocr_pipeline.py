"""
QarzSaathi OCR + Structuring Pipeline
----------------------------------------
Converts photos of khata books, utility bills, mandi receipts into
structured transaction-like data: {date, amount, type, counterparty, source}.

DESIGN NOTE - OCR PROVIDER SWAP POINT:
This module uses Tesseract OCR (via pytesseract) as a FUNCTIONAL STAND-IN
for Alibaba Cloud OCR, because Alibaba Cloud's API is not reachable from
this build sandbox (network allowlist restriction) and Tesseract IS
actually installed and working here, so this is REAL OCR, not a mock.

To switch to Alibaba Cloud OCR in production: only `_extract_raw_text()`
needs to change to call the Alibaba OCR API instead of pytesseract.
Nothing else in this file, or anything that imports OCRPipeline, changes.

Alibaba Cloud OCR is expected to perform meaningfully better on Urdu
handwriting specifically - Tesseract's Urdu/handwriting support is weak,
so this stand-in is best demonstrated on PRINTED/typed sample documents
(e.g. printed utility bills) rather than real handwritten khata, and the
low-confidence fallback path below is what would trigger on genuine
handwritten khata images until the Alibaba OCR swap is made.
"""

import re
from dataclasses import dataclass
from typing import Optional

try:
    import pytesseract
    from PIL import Image
    # Tesseract is installed at a non-default path on this Windows machine.
    pytesseract.pytesseract.tesseract_cmd = r"C:\Program Files\Tesseract-OCR\tesseract.exe"
    TESSERACT_AVAILABLE = True
except ImportError:
    TESSERACT_AVAILABLE = False


@dataclass
class OCRResult:
    raw_text: str
    confidence: float          # 0.0 - 1.0, estimated
    structured_entries: list
    needs_user_confirmation: bool
    source_type: str


class OCRPipeline:
    LOW_CONFIDENCE_THRESHOLD = 0.55

    def __init__(self):
        self.available = TESSERACT_AVAILABLE

    def process_image(self, image_path: str, source_type: str = "utility_bill") -> OCRResult:
        """
        source_type: "khata" | "utility_bill" | "mandi_receipt" | "recharge"
        """
        if not self.available:
            return OCRResult(
                raw_text="", confidence=0.0, structured_entries=[],
                needs_user_confirmation=True, source_type=source_type,
            )

        raw_text, confidence = self._extract_raw_text(image_path)
        entries = self._structure_text(raw_text, source_type)

        return OCRResult(
            raw_text=raw_text,
            confidence=confidence,
            structured_entries=entries,
            needs_user_confirmation=(confidence < self.LOW_CONFIDENCE_THRESHOLD or len(entries) == 0),
            source_type=source_type,
        )

    # ------------------------------------------------------------------
    # SWAP POINT: replace this method's internals to call Alibaba Cloud
    # OCR instead of Tesseract. Everything else stays the same.
    # ------------------------------------------------------------------
    def _extract_raw_text(self, image_path: str) -> tuple[str, float]:
        img = Image.open(image_path)
        data = pytesseract.image_to_data(img, output_type=pytesseract.Output.DICT)

        words, confidences = [], []
        for i, word in enumerate(data["text"]):
            if word.strip():
                words.append(word)
                conf = data["conf"][i]
                if isinstance(conf, (int, float)) and conf >= 0:
                    confidences.append(conf)

        raw_text = " ".join(words)
        avg_confidence = (sum(confidences) / len(confidences) / 100) if confidences else 0.0
        return raw_text, avg_confidence

    # ------------------------------------------------------------------
    def _structure_text(self, raw_text: str, source_type: str) -> list:
        """
        Extracts amount-like numbers and dates from raw OCR text using
        pattern matching. This is intentionally simple for the MVP -
        production would use Alibaba OCR's structured/table-extraction
        mode rather than regex on raw text.
        """
        entries = []
        # NOTE: negative lookbehind/lookahead (?<!\d)...(?!\d) ensures we capture the
        # FULL digit run as one number, not a partial prefix (e.g. "2100" not "210").
        # Also exclude date-like tokens (handled separately below) from amount matches.
        date_pattern = r'\d{1,2}[/-]\d{1,2}[/-]\d{2,4}'
        dates = re.findall(date_pattern, raw_text)
        text_without_dates = re.sub(date_pattern, ' ', raw_text)

        amounts = re.findall(r'(?<!\d)\d{2,3}(?:,\d{3})*(?!\d)|(?<!\d)\d{4,7}(?!\d)', text_without_dates)

        for i, amt in enumerate(amounts):
            clean_amt = amt.replace(",", "")
            if not clean_amt.isdigit():
                continue
            value = int(clean_amt)
            if value < 50:  # filter out noise (page numbers, small OCR artifacts)
                continue
            raw_date = dates[i] if i < len(dates) else None
            entries.append({
                "amount": value,
                "date": self._normalize_date(raw_date),
                "source": source_type,
                "raw_fragment": amt,
            })

        return entries

    @staticmethod
    def _normalize_date(raw_date: str) -> Optional[str]:
        """OCR text typically yields DD/MM/YYYY or DD-MM-YYYY. Normalize to
        ISO YYYY-MM-DD so downstream modules (Trust Score engine, DB) always
        receive a consistent format. Returns None if unparseable, rather than
        silently passing through a bad string that would break scoring."""
        if not raw_date:
            return None
        parts = re.split(r'[/-]', raw_date)
        if len(parts) != 3:
            return None
        day, month, year = parts
        if len(year) == 2:
            year = "20" + year
        try:
            day, month, year = int(day), int(month), int(year)
            if not (1 <= day <= 31 and 1 <= month <= 12):
                return None
            return f"{year:04d}-{month:02d}-{day:02d}"
        except ValueError:
            return None


def check_environment() -> dict:
    """Diagnostic helper - reports what's actually available in this build."""
    status = {"tesseract_available": TESSERACT_AVAILABLE}
    if TESSERACT_AVAILABLE:
        try:
            status["tesseract_version"] = str(pytesseract.get_tesseract_version())
        except Exception as e:
            status["tesseract_version"] = f"error: {e}"
    return status
