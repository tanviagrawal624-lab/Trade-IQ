"""
Universal Document Ingestion Layer
Routes any file type through Docling (local), Gemini Flash-Lite (fallback), or pandas (Excel).
Added as part of multimodal file support integration.
"""

import os
import sys
import base64
import mimetypes
import tempfile

from dotenv import load_dotenv
load_dotenv()

# ── Supported extensions ──
SUPPORTED_EXTENSIONS = {
    ".pdf", ".docx", ".pptx", ".xlsx", ".xls", ".csv",
    ".png", ".jpg", ".jpeg", ".tiff", ".webp", ".txt", ".md",
}

EXCEL_EXTENSIONS = {".xlsx", ".xls", ".csv"}
DOCX_PPTX_EXTENSIONS = {".docx", ".pptx"}
IMAGE_EXTENSIONS = {".png", ".jpg", ".jpeg", ".tiff", ".webp"}
PLAIN_TEXT_EXTENSIONS = {".txt", ".md"}


def _get_extension(file_path: str) -> str:
    """Get the file extension in lowercase."""
    _, ext = os.path.splitext(file_path.lower())
    return ext


def _get_mime_type(file_path: str) -> str:
    """Detect MIME type using python-magic."""
    try:
        import magic
        return magic.from_file(file_path, mime=True)
    except Exception:
        mime, _ = mimetypes.guess_type(file_path)
        return mime or "application/octet-stream"


# ═══════════════════════════════════════════
#  ROUTE 1 — Excel / CSV → pandas
# ═══════════════════════════════════════════

def _extract_excel_csv(file_path: str) -> dict:
    """Extract text from Excel/CSV files using pandas."""
    import pandas as pd

    ext = _get_extension(file_path)
    lines = []

    try:
        if ext == ".csv":
            for enc in ("utf-8-sig", "utf-8", "latin-1"):
                try:
                    df = pd.read_csv(file_path, encoding=enc)
                    lines.append("[Sheet: CSV Data]")
                    lines.append(df.to_markdown(index=False))
                    break
                except Exception:
                    continue
        else:
            sheets = pd.read_excel(file_path, sheet_name=None, engine="openpyxl" if ext == ".xlsx" else None)
            for sheet_name, df in sheets.items():
                lines.append(f"[Sheet: {sheet_name}]")
                lines.append(df.to_markdown(index=False))

        text = "\n\n".join(lines)
        if not text.strip():
            return {"success": False, "error": "No readable data found in spreadsheet."}

        return {
            "success": True,
            "extracted_text": text,
            "extraction_method": "pandas",
            "confidence": "high",
            "warnings": [],
            "file_type": ext,
        }
    except Exception as e:
        return {"success": False, "error": f"pandas extraction failed: {str(e)}"}


# ═══════════════════════════════════════════
#  ROUTE 2 — PDF, DOCX, PPTX, Images → Docling
# ═══════════════════════════════════════════

# Global singleton for Docling converter to avoid heavy initialization on every request
_DOCLING_CONVERTER = None

def _get_docling_converter():
    global _DOCLING_CONVERTER
    if _DOCLING_CONVERTER is None:
        try:
            from docling.document_converter import DocumentConverter
            _DOCLING_CONVERTER = DocumentConverter()
            print("[Docling] Model initialized and cached.")
        except Exception as e:
            print(f"[Docling] Failed to init: {e}")
            return None
    return _DOCLING_CONVERTER

def _extract_docling(file_path: str) -> dict:
    """Extract text using Docling (local document converter)."""
    converter = _get_docling_converter()
    if converter is None:
        return {"success": False, "error": "Docling converter not available."}

    try:
        result = converter.convert(file_path)
        text = result.document.export_to_markdown() if hasattr(result, "document") else str(result)
        text = text.strip() if text else ""

        if len(text) < 50:
            return {
                "success": False,
                "error": "Docling returned too little text (less than 50 chars). Falling through to Gemini.",
            }

        ext = _get_extension(file_path)
        return {
            "success": True,
            "extracted_text": text,
            "extraction_method": "docling",
            "confidence": "high",
            "warnings": [],
            "file_type": ext,
        }
    except Exception as e:
        return {"success": False, "error": f"Docling extraction failed: {str(e)}"}


# ═══════════════════════════════════════════
#  ROUTE 3 — Gemini Fallback
# ═══════════════════════════════════════════

GEMINI_PROMPT = (
    "You are a trade finance document analyst. Extract ALL text from this "
    "document exactly as it appears, preserving table structures using "
    "markdown format. Include all field names, values, dates, amounts, "
    "and handwritten annotations. Do not summarise or omit anything."
)


def _extract_gemini(file_path: str) -> dict:
    """Extract text using Google Gemini 2.0 Flash-Lite as fallback."""
    api_key = os.getenv("GEMINI_API_KEY", "").strip()
    if not api_key:
        return {"success": False, "error": "GEMINI_API_KEY not set in environment."}

    try:
        import google.generativeai as genai
        genai.configure(api_key=api_key)
    except ImportError:
        return {"success": False, "error": "google-generativeai not installed."}

    ext = _get_extension(file_path)
    mime_type = _get_mime_type(file_path)

    try:
        # Read file as base64
        with open(file_path, "rb") as f:
            file_data = f.read()

        model = genai.GenerativeModel("gemini-2.5-flash-lite")

        # For images and PDFs, send as inline data
        if ext in IMAGE_EXTENSIONS or ext == ".pdf" or mime_type.startswith("image/"):
            import google.generativeai.types as genai_types
            image_part = genai_types.Part.from_bytes(data=file_data, mime_type=mime_type)
            response = model.generate_content([GEMINI_PROMPT, image_part])
        else:
            # For docx/pptx/txt, upload as file and extract
            with tempfile.NamedTemporaryFile(delete=False, suffix=ext) as tmp:
                tmp.write(file_data)
                tmp_path = tmp.name
            try:
                uploaded = genai.upload_file(path=tmp_path, mime_type=mime_type)
                response = model.generate_content([GEMINI_PROMPT, uploaded])
            finally:
                if os.path.exists(tmp_path):
                    os.remove(tmp_path)

        text = response.text.strip() if response.text else ""

        if not text:
            return {"success": False, "error": "Gemini returned empty response."}

        return {
            "success": True,
            "extracted_text": text,
            "extraction_method": "gemini",
            "confidence": "medium",
            "warnings": ["Gemini fallback used — confidence is medium."],
            "file_type": ext,
        }
    except Exception as e:
        return {"success": False, "error": f"Gemini extraction failed: {str(e)}"}


# ═══════════════════════════════════════════
#  ROUTE 4 — Plain text / markdown
# ═══════════════════════════════════════════

def _extract_plaintext(file_path: str) -> dict:
    """Read plain text / markdown files directly."""
    ext = _get_extension(file_path)
    try:
        for enc in ("utf-8", "utf-8-sig", "latin-1"):
            try:
                with open(file_path, "r", encoding=enc) as f:
                    text = f.read()
                return {
                    "success": True,
                    "extracted_text": text,
                    "extraction_method": "plaintext",
                    "confidence": "high",
                    "warnings": [],
                    "file_type": ext,
                }
            except UnicodeDecodeError:
                continue
        return {"success": False, "error": "Could not decode plain text file with any supported encoding."}
    except Exception as e:
        return {"success": False, "error": f"Plaintext extraction failed: {str(e)}"}


# ═══════════════════════════════════════════
#  MAIN ROUTER
# ═══════════════════════════════════════════

def route_document(file_path: str) -> dict:
    """
    Routes any file through the correct parser and returns:
    {
        "success": bool,
        "extracted_text": str,
        "extraction_method": str,  # "docling" | "gemini" | "pandas" | "plaintext"
        "confidence": str,         # "high" | "medium" | "low"
        "warnings": list[str],
        "file_type": str
    }
    """
    if not os.path.exists(file_path):
        return {
            "success": False,
            "extracted_text": "",
            "extraction_method": "none",
            "confidence": "low",
            "warnings": [],
            "file_type": "",
            "error": f"File not found: {file_path}",
        }

    ext = _get_extension(file_path)
    warnings = []

    if ext not in SUPPORTED_EXTENSIONS:
        warnings.append(f"Extension '{ext}' is not in the supported list. Attempting best-effort extraction.")

    # ── ROUTE 1: Excel / CSV → pandas ──
    if ext in EXCEL_EXTENSIONS:
        result = _extract_excel_csv(file_path)
        if result["success"]:
            return result
        warnings.append(result.get("error", "pandas failed"))

    # ── ROUTE 2: PDF, DOCX, PPTX, Images → Docling ──
    if ext in {".pdf", ".docx", ".pptx"} or ext in IMAGE_EXTENSIONS:
        result = _extract_docling(file_path)
        if result["success"]:
            return result
        warnings.append(result.get("error", "Docling failed"))

    # ── ROUTE 3: Gemini Fallback ──
    result = _extract_gemini(file_path)
    if result["success"]:
        result["warnings"] = warnings + result.get("warnings", [])
        return result
    warnings.append(result.get("error", "Gemini failed"))

    # ── ROUTE 4: Plain text / markdown ──
    if ext in PLAIN_TEXT_EXTENSIONS:
        result = _extract_plaintext(file_path)
        if result["success"]:
            return result
        warnings.append(result.get("error", "Plaintext failed"))

    # ── All routes failed ──
    return {
        "success": False,
        "extracted_text": "",
        "extraction_method": "none",
        "confidence": "low",
        "warnings": warnings,
        "file_type": ext,
        "error": f"All extraction routes failed for {os.path.basename(file_path)}. Attempted: pandas, docling, gemini, plaintext.",
    }
