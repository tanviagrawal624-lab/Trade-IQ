import sys
import os
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
try:
    from dotenv import load_dotenv
    load_dotenv(os.path.join(os.path.dirname(os.path.abspath(__file__)), ".env"))
except ImportError:
    pass
import asyncio
import base64
import csv
import io
import os
import tempfile
import zipfile
import xml.etree.ElementTree as ET

from fastapi import FastAPI, UploadFile, File, Request, Depends, Form
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import FileResponse, JSONResponse
from fastapi.staticfiles import StaticFiles
from typing import List, Optional
from datetime import datetime
import shutil
import json
import pdfplumber
import urllib.request
import urllib.error

from rapidfuzz import fuzz
from discrepancy_engine import run_comprehensive_discrepancy_detection
from llm_reasoning import llm_dynamic_discrepancy_filter, llm_available, run_groq
from support_chat import register_support_routes
from auth import register_user, authenticate_user, require_auth

# Universal document ingestion layer - routes any file type through
# Docling (local), Gemini Flash-Lite (fallback), or pandas (Excel).
# Added as part of multimodal file support integration.
from document_router import route_document
from extraction import find_text_coordinates, extract_document_total

from cryptography.fernet import Fernet

# Generates new key every boot for At-Rest encryption
_persisted_key_path = os.path.join(os.path.dirname(os.path.abspath(__file__)), ".vault_key")
FE_KEY = os.getenv("FERNET_KEY")
if FE_KEY:
    FE_KEY = FE_KEY.encode()
else:
    if os.path.exists(_persisted_key_path):
        with open(_persisted_key_path, "r") as _f:
            FE_KEY = _f.read().strip().encode()
        print("[INFO] Loaded persisted Fernet key from disk.")
    else:
        FE_KEY = Fernet.generate_key()
        with open(_persisted_key_path, "w") as _f:
            _f.write(FE_KEY.decode())
        print("[WARN] Generated new Fernet key. Set FERNET_KEY env var for production.")

FERNET_CIPHER = Fernet(FE_KEY)

# Email Triage Integration
from email_triage import run_triage
GLOBAL_TRANSACTION_STORE = []

BASE_DIR = os.path.dirname(os.path.abspath(__file__))
STATIC_DIR = os.path.join(BASE_DIR, "static")

app = FastAPI()
register_support_routes(app)
app.add_middleware(
    CORSMiddleware,
    allow_origins=os.getenv("CORS_ORIGINS", "http://localhost:8000,http://127.0.0.1:8000").split(","),
    allow_credentials=True,
    allow_methods=["*"],
    allow_headers=["*"],
)

if os.getenv("VERCEL"):
    UPLOAD_DIR = os.path.join("/tmp", "uploads")
else:
    UPLOAD_DIR = "uploads"
os.makedirs(UPLOAD_DIR, exist_ok=True)
app.mount("/static", StaticFiles(directory=STATIC_DIR), name="static")


@app.on_event("startup")
async def startup():
    pass

KEYWORDS = {
    "LC": ["letter of credit", "documentary credit", "issuing bank", "beneficiary", "l/c", "irrevocable",
           "applicant", "advising bank", "confirming bank", "expiry", "credit amount", "latest shipment",
           "place of expiry", "partial shipments"],
    "INVOICE": ["invoice", "invoice no", "amount due", "commercial invoice"],
    "BOL": ["bill of lading", "vessel", "shipped on board", "container", "carrier", "voyage", "b/l"],
    "PO": ["purchase order", "po no", "buyer", "supplier", "order confirmation", "po number"],
}

OLLAMA_MAX_CHARS = int(os.getenv("OLLAMA_MAX_CHARS", "6000"))
OLLAMA_MAX_LINES = int(os.getenv("OLLAMA_MAX_LINES", "120"))

DOC_FIELDS = {
    "LC": ["total", "currency", "ship_date", "port_loading", "port_discharge", "lc_expiry", "payment_due", "beneficiary", "doc_date"],
    "INVOICE": ["total", "currency", "description", "hs_code", "ship_date", "payment_due", "buyer", "supplier", "beneficiary", "doc_date", "port_loading", "port_discharge"],
    "BOL": ["ship_date", "port_loading", "port_discharge", "shipper", "consignee", "doc_date"],
    "PO": ["total", "currency", "description", "hs_code", "buyer", "supplier", "doc_date", "port_loading", "port_discharge"],
}


@app.get("/")
def index():
    return FileResponse(os.path.join(STATIC_DIR, "index.html"))


@app.get("/health")
def health():
    return {"status": "ok", "llm": llm_available()}


# ═══════════════════════════════════════════
#  AUTH ROUTES
# ═══════════════════════════════════════════

@app.get("/login")
def login_page():
    return FileResponse(os.path.join(STATIC_DIR, "login.html"))


@app.get("/agent")
def agent_page():
    return FileResponse(os.path.join(STATIC_DIR, "agent.html"))


@app.post("/api/login")
async def api_login(request: Request):
    body = await request.json()
    email = body.get("email", "").strip()
    password = body.get("password", "")
    if not email or not password:
        return JSONResponse(status_code=400, content={"error": "Email and password are required."})
    result = authenticate_user(email, password)
    if not result["success"]:
        return JSONResponse(status_code=401, content={"error": result["error"]})
    return result


@app.post("/api/register")
async def api_register(request: Request):
    body = await request.json()
    email = body.get("email", "").strip()
    password = body.get("password", "")
    name = body.get("name", "").strip()
    if not email or not password or not name:
        return JSONResponse(status_code=400, content={"error": "All fields are required."})
    if len(password) < 8:
        return JSONResponse(status_code=400, content={"error": "Password must be at least 8 characters."})
    result = register_user(email, password, name)
    if not result["success"]:
        return JSONResponse(status_code=409, content={"error": result["error"]})
    return result


@app.get("/api/me")
async def api_me(user: dict = Depends(require_auth)):
    return {"user": user}


@app.post("/process")
async def process_documents(
    user: dict = Depends(require_auth),
    enabled_checks: Optional[str] = Form(None),
    files: Optional[List[UploadFile]] = File(None),
    invoice_docs: Optional[List[UploadFile]] = File(None),
    po_docs: Optional[List[UploadFile]] = File(None),
    receipts: Optional[List[UploadFile]] = File(None),
    supporting_evidence: Optional[List[UploadFile]] = File(None),
):
    try:
        # Parse enabled_checks if provided as a JSON string
        checks_list = None
        if enabled_checks:
            try:
                checks_list = json.loads(enabled_checks)
            except:
                # Fallback for comma-separated or raw string
                checks_list = [c.strip() for c in enabled_checks.split(",") if c.strip()]
        all_files = []
        file_field_map = {}  # Track which form field each file came from
        
        field_groups = {
            "files": files,
            "INVOICE": invoice_docs,
            "PO": po_docs,
            "BOL": receipts,
            "supporting_evidence": supporting_evidence,
        }
        for field_name, group in field_groups.items():
            if group:
                for f in group:
                    all_files.append(f)
                    file_field_map[f.filename] = field_name
        if not all_files:
            return JSONResponse(status_code=400, content={"error": "No documents uploaded"})

        documents = []
        full_texts = []
        extracted_docs = []

        # Limit concurrent CPU/IO-heavy doc processing. Set to 2 for presentation stability/speed.
        doc_concurrency = int(os.getenv("DOC_PROCESS_CONCURRENCY", "2"))
        sem = asyncio.Semaphore(doc_concurrency)

        saved_files: list[tuple[str, str, str]] = []
        MAX_FILE_SIZE = int(os.getenv("MAX_FILE_SIZE_MB", "50")) * 1024 * 1024
        for file in all_files:
            safe_name = sanitize_filename(file.filename)
            file_path = os.path.join(UPLOAD_DIR, safe_name + ".enc")
            field_hint = file_field_map.get(file.filename, "")
            
            raw_data = await file.read()
            if len(raw_data) > MAX_FILE_SIZE:
                return JSONResponse(status_code=413, content={"error": f"File {file.filename} exceeds {MAX_FILE_SIZE // (1024*1024)}MB limit."})
            ciphertext = FERNET_CIPHER.encrypt(raw_data)
            
            with open(file_path, "wb") as buffer:
                buffer.write(ciphertext)
            saved_files.append((safe_name, file_path, field_hint))
            print(f"[TRANS-INFO] Uploaded & Encrypted: {safe_name} (field: {field_hint})")

        async def _process_one_doc(safe_name: str, file_path: str, field_hint: str = "") -> dict:
            async with sem:
                print(f"[TRANS-INFO] Analyzing document: {safe_name}")
                
                # ── 1. SECURE DECRYPTION (once) ──
                with open(file_path, "rb") as enc_f:
                    raw_data = FERNET_CIPHER.decrypt(enc_f.read())
                
                # Keep original extension for the router
                _, ext = os.path.splitext(safe_name)
                if not ext:
                    _, ext = os.path.splitext(file_path.replace(".enc", ""))
                
                tmp_path = None
                try:
                    with tempfile.NamedTemporaryFile(delete=False, suffix=ext) as tmp:
                        tmp.write(raw_data)
                        tmp_path = tmp.name

                    # ── 2. FAST TEXT EXTRACTION ──
                    # CORE EXTRACTION LOGIC: Uses extract_text_from_file which handles
                    # decryption, pdfplumber for PDFs, and format-specific routing.
                    text = ""
                    if ext.lower() in (".pdf", ".csv", ".xlsx", ".xls", ".png", ".jpg", ".jpeg", ".tiff", ".webp"):
                        try:
                            text = await asyncio.wait_for(
                                asyncio.to_thread(extract_text_from_file, file_path), timeout=12
                            )
                            if text and len(text.strip()) > 10:
                                print(f"[TRANS-INFO] Extraction success: {safe_name} ({len(text)} chars)")
                            else:
                                print(f"[TRANS-WARN] Extraction returned minimal text for {safe_name}, trying router...")
                                text = ""
                        except Exception as e:
                            print(f"[TRANS-WARN] Extraction failed for {safe_name}: {e}")

                    if not text:
                        # Fallback to universal router (Docling/Gemini)
                        print(f"[TRANS-INFO] Using multimodal router for: {safe_name}")
                        try:
                            route_result = await asyncio.wait_for(
                                asyncio.to_thread(route_document, tmp_path), timeout=15
                            )
                            text = route_result.get("extracted_text", "") if route_result.get("success") else ""
                        except Exception as e:
                            print(f"[TRANS-WARN] Router failed for {safe_name}: {e}")
                    
                    if not text:
                        print(f"[TRANS-ERROR] ALL extraction routes failed for {safe_name}")
                        text = "ERROR: Could not extract text from document."

                    doc_type = classify_document(text, safe_name, field_hint)
                    
                    # ── 3. FIELD EXTRACTION ──
                    print(f"[TRANS-INFO] Extracting fields for: {safe_name} ({doc_type})")
                    try:
                        extraction = await asyncio.wait_for(
                            asyncio.to_thread(extract_fields, text), timeout=12
                        )
                    except Exception as e:
                        print(f"[TRANS-WARN] Field extraction timeout/error: {e}")
                        extraction = {"values": {}, "locations": {}}
                    
                    fields = extraction.get("values", {})
                    locations = extraction.get("locations", {})
                    
                    # ── 4. COORDINATE MAPPING ──
                    priority_fields = {"total", "doc_date", "ship_date", "currency", "buyer", "supplier", "beneficiary", "consignee", "shipper"}
                    
                    async def _map_field(fname, fval):
                        if fname not in locations:
                            from extraction import find_text_coordinates
                            bbox = await asyncio.to_thread(find_text_coordinates, tmp_path, fval)
                            return fname, bbox
                        return fname, None

                    coord_tasks = []
                    for k, v in fields.items():
                        if k in priority_fields and v and len(str(v)) > 2:
                            coord_tasks.append(_map_field(k, v))
                    
                    if coord_tasks:
                        coord_results = await asyncio.gather(*coord_tasks)
                        for fname, bbox in coord_results:
                            if bbox:
                                locations[fname] = bbox

                    print(f"[TRANS-INFO] Done analyzing: {safe_name}")
                    return {
                        "filename": safe_name,
                        "type": doc_type,
                        "text": text,
                        "fields": fields,
                        "locations": locations,
                        "total": fields.get("total"),
                    }
                finally:
                    if tmp_path and os.path.exists(tmp_path):
                        try: os.remove(tmp_path)
                        except: pass

        # Scale timeout: 20s base + 12s per doc beyond the first (accounts for concurrency)
        num_docs = len(saved_files)
        batch_timeout = 20.0 + max(0, num_docs - 1) * 12.0
        print(f"[TRANS-INFO] Processing {num_docs} documents with {batch_timeout:.0f}s timeout")
        
        try:
            processed = await asyncio.wait_for(
                asyncio.gather(
                    *[_process_one_doc(safe_name, file_path, field_hint) for safe_name, file_path, field_hint in saved_files]
                ),
                timeout=batch_timeout
            )
        except asyncio.TimeoutError:
            return JSONResponse(
                status_code=504,
                content={"error": f"Document processing timed out after {batch_timeout:.0f}s. Please try fewer documents or simpler files."}
            )
        except Exception as e:
            print(f"[ERROR] Batch processing failed: {e}")
            return JSONResponse(status_code=500, content={"error": f"Internal process error: {str(e)}"})

        for r in processed:
            documents.append({
                "filename": r["filename"], 
                "type": r["type"], 
                "total": r["total"], 
                "fields": r["fields"],
                "locations": r["locations"]
            })
            full_texts.append(r["text"])
            extracted_docs.append({
                "filename": r["filename"], 
                "type": r["type"], 
                "text": r["text"], 
                "fields": r["fields"],
                "locations": r["locations"]
            })

        # Update global store for Email Triage matching
        global GLOBAL_TRANSACTION_STORE
        GLOBAL_TRANSACTION_STORE = extracted_docs

        single_file_mode = len(extracted_docs) == 1
        
        if single_file_mode:
            all_discrepancies = []
            if checks_list is None or "COMPLIANCE_VIOLATION" in checks_list:
                ucp_findings = await asyncio.to_thread(run_ucp600_compliance, extracted_docs)
                all_discrepancies.extend(ucp_findings)
        else:
            # ── Step 1: Comprehensive discrepancy detection ──
            all_discrepancies = await asyncio.to_thread(
                run_comprehensive_discrepancy_detection, extracted_docs, checks_list
            )

            # ── Step 2: UCP600 compliance checks ──
            if checks_list is None or "COMPLIANCE_VIOLATION" in checks_list:
                ucp_findings = await asyncio.to_thread(run_ucp600_compliance, extracted_docs)
                existing_msgs = {d.get("message", "").lower() for d in all_discrepancies}
                for f in ucp_findings:
                    if f["message"].lower() not in existing_msgs:
                        all_discrepancies.append(f)

        # ── Step 3: Batch LLM analysis (single API call) ──
        if llm_available():
            try:
                all_discrepancies = await asyncio.wait_for(
                    asyncio.to_thread(llm_dynamic_discrepancy_filter, all_discrepancies, extracted_docs, single_file_mode),
                    timeout=20
                )
            except Exception as e:
                print(f"[TRANS-WARN] LLM filtering failed/timed out: {e}")

        # ── Step 4: Risk scoring ──
        risk = await asyncio.to_thread(compute_risk, all_discrepancies)

        # ── Step 5: Semantic matching ──
        semantic_matches = []
        if len(full_texts) >= 2:
            try:
                semantic_matches = await asyncio.wait_for(
                    asyncio.to_thread(line_level_semantic_match, full_texts[0], full_texts[1]),
                    timeout=10
                )
            except Exception as e:
                print(f"[TRANS-WARN] Semantic matching timed out: {e}")

        # ── Step 6: SWIFT message generation ──
        mt707 = None
        mt799 = None
        if risk["lane"] in ("RED", "YELLOW"):
            try:
                mt707 = await asyncio.wait_for(
                    asyncio.to_thread(generate_mt707, extracted_docs, all_discrepancies),
                    timeout=8
                )
            except Exception as e:
                print(f"[TRANS-WARN] MT707 generation timed out: {e}")
        if all_discrepancies:
            try:
                mt799 = await asyncio.wait_for(
                    asyncio.to_thread(generate_mt799, extracted_docs, all_discrepancies, risk),
                    timeout=8
                )
            except Exception as e:
                print(f"[TRANS-WARN] MT799 generation timed out: {e}")

        # ── Summary stats ──
        summary = {
            "documents": len(documents),
            "total_findings": len(all_discrepancies),
            "critical": sum(1 for d in all_discrepancies if d.get("severity", "").upper() == "CRITICAL"),
            "high": sum(1 for d in all_discrepancies if d.get("severity", "").upper() == "HIGH"),
            "medium": sum(1 for d in all_discrepancies if d.get("severity", "").upper() == "MEDIUM"),
        }

        return {
            "lane": risk["lane"],
            "risk_score": round(risk["risk_score"], 2),
            "confidence_score": round(risk["confidence_score"], 2),
            "documents": documents,
            "discrepancies": [d["message"] for d in all_discrepancies],
            "discrepancies_detailed": all_discrepancies,
            "semantic_matches": semantic_matches,
            "mt707": mt707,
            "mt799": mt799,
            "summary": summary,
            "llm_enabled": llm_available(),
            "single_file_mode": single_file_mode,
            "encryption_audit": {
                "status": "Active",
                "cipher": "AES-128-CBC (Fernet)",
                "files_encrypted": len(documents)
            }
        }
    except Exception as e:
        print(f"[FATAL-ERROR] {str(e)}")
        import traceback
        traceback.print_exc()
        return JSONResponse(status_code=500, content={"error": f"Internal process crash: {str(e)}"})


# ═══════════════════════════════════════════
#  TEXT EXTRACTION & CLASSIFICATION
# ═══════════════════════════════════════════

def extract_text_from_pdf(file_path):
    try:
        with pdfplumber.open(file_path) as pdf:
            return "\n".join(p.extract_text() or "" for p in pdf.pages)
    except Exception:
        return ""


def extract_text_from_csv(file_path):
    for enc in ("utf-8-sig", "utf-8", "latin-1"):
        try:
            with open(file_path, "r", encoding=enc, newline="") as f:
                reader = csv.reader(f)
                rows = [" ".join(cell.strip() for cell in row if cell is not None) for row in reader]
                return "\n".join(r for r in rows if r.strip())
        except Exception:
            continue
    return ""


def extract_text_from_xlsx(file_path):
    try:
        from openpyxl import load_workbook
        wb = load_workbook(file_path, read_only=True, data_only=True)
        lines = []
        for ws in wb.worksheets:
            lines.append(f"[Sheet: {ws.title}]")
            for row in ws.iter_rows(values_only=True):
                cells = [str(v).strip() for v in row if v is not None and str(v).strip()]
                if cells:
                    lines.append(" | ".join(cells))
        return "\n".join(lines)
    except Exception:
        return ""


def extract_text_from_xls_xml_fallback(file_path):
    """
    Best-effort fallback for legacy .xls.
    If the file is actually OOXML-like zip content, try extracting sheet XML text.
    """
    try:
        with zipfile.ZipFile(file_path, "r") as zf:
            names = zf.namelist()
            shared_strings = {}
            if "xl/sharedStrings.xml" in names:
                shared_xml = zf.read("xl/sharedStrings.xml")
                root = ET.fromstring(shared_xml)
                idx = 0
                for si in root.findall(".//{*}si"):
                    text_parts = [t.text or "" for t in si.findall(".//{*}t")]
                    shared_strings[idx] = "".join(text_parts).strip()
                    idx += 1

            lines = []
            for name in names:
                if not name.startswith("xl/worksheets/") or not name.endswith(".xml"):
                    continue
                sheet_xml = zf.read(name)
                root = ET.fromstring(sheet_xml)
                lines.append(f"[Sheet: {os.path.basename(name)}]")
                for row in root.findall(".//{*}row"):
                    values = []
                    for c in row.findall("{*}c"):
                        cell_type = c.attrib.get("t")
                        v = c.find("{*}v")
                        if v is None or v.text is None:
                            continue
                        raw = v.text.strip()
                        if not raw:
                            continue
                        if cell_type == "s":
                            try:
                                values.append(shared_strings.get(int(raw), raw))
                            except Exception:
                                values.append(raw)
                        else:
                            values.append(raw)
                    if values:
                        lines.append(" | ".join(values))
            return "\n".join(lines)
    except Exception:
        return ""


def extract_text_from_image(file_path):
    """Extract text from images using pytesseract OCR with preprocessing."""
    try:
        from PIL import Image, ImageFilter, ImageEnhance
        import pytesseract

        with Image.open(file_path) as img:
            # Convert to RGB if needed (e.g., RGBA PNGs, palette images)
            if img.mode not in ("L", "RGB"):
                img = img.convert("RGB")
            
            # Upscale small images for better OCR accuracy
            w, h = img.size
            if w < 1000 or h < 1000:
                scale = max(1000 / w, 1000 / h, 1.5)
                img = img.resize((int(w * scale), int(h * scale)), Image.LANCZOS)
            
            # Convert to grayscale
            if img.mode != "L":
                gray = img.convert("L")
            else:
                gray = img.copy()
            
            # Enhance contrast
            enhancer = ImageEnhance.Contrast(gray)
            gray = enhancer.enhance(1.8)
            
            # Sharpen
            gray = gray.filter(ImageFilter.SHARPEN)
            
            # Binarize (threshold) for cleaner text
            threshold = 140
            gray = gray.point(lambda x: 255 if x > threshold else 0, "1")
            
            # Use both preprocessed and original — pick whichever gives more text
            text_processed = pytesseract.image_to_string(gray, config="--psm 6")
            text_original = pytesseract.image_to_string(img, config="--psm 6")
            
            # Return whichever produced more meaningful text
            text = text_processed if len(text_processed.strip()) >= len(text_original.strip()) else text_original
            return text.strip() or ""
    except Exception as e:
        print(f"[OCR ERROR] {e}")
        return ""


def extract_text_from_file(file_path):
    # Determine real extension by dropping .enc
    real_path = file_path.replace(".enc", "")
    _, ext = os.path.splitext(real_path.lower())

    # Read ciphertext from vault
    with open(file_path, "rb") as f:
        ciphertext = f.read()
        
    try:
        raw_data = FERNET_CIPHER.decrypt(ciphertext)
    except Exception:
        raw_data = b""

    # Write temporarily for parsing and delete immediately
    with tempfile.NamedTemporaryFile(delete=False, suffix=ext) as tmp:
        tmp.write(raw_data)
        tmp_path = tmp.name

    try:
        if ext == ".pdf":
            return extract_text_from_pdf(tmp_path)
        if ext == ".csv":
            return extract_text_from_csv(tmp_path)
        if ext == ".xlsx":
            return extract_text_from_xlsx(tmp_path)
        if ext == ".xls":
            text = extract_text_from_xlsx(tmp_path)
            return text or extract_text_from_xls_xml_fallback(tmp_path)
        if ext in (".jpg", ".jpeg", ".png"):
            return extract_text_from_image(tmp_path)
        return ""
    finally:
        if os.path.exists(tmp_path):
            os.remove(tmp_path)


def normalize_text(text):
    return " ".join(text.lower().split()) if text else ""


def sanitize_filename(name):
    if not name:
        return "document.pdf"
    name = name.replace("\\", "/").split("/")[-1]
    result = "".join(ch if ch.isalnum() or ch in "._-" else "_" for ch in name).strip("_")
    return result or "document.pdf"


def classify_document(text, filename="", field_hint=""):
    """
    Classify a document into LC, INVOICE, BOL, PO, or UNKNOWN.
    Uses: field_hint (strongest) > filename > header keywords > weighted keyword scoring.
    """
    # ── 1. FORM FIELD HINT (strongest signal — user explicitly categorized) ──
    if field_hint and field_hint in ("LC", "INVOICE", "BOL", "PO"):
        return field_hint
    
    t = normalize_text(text)
    
    # ── 2. Filename priority (strongest content-based hint) ──
    fname = filename.lower()
    if any(k in fname for k in ["purchase_order", "purchaseorder", "order-", "order_", "po_", "po-", "po "]):
        return "PO"
    if "invoice" in fname or "inv_" in fname or "inv-" in fname:
        return "INVOICE"
    if any(k in fname for k in ["bill_of_lading", "bol_", "bol-", "bol.", "bol "]):
        return "BOL"
    if any(k in fname for k in ["letter_of_credit", "lc_", "lc-", "lc "]):
        return "LC"
    # Catch bare "po" in filename (e.g., "PO.pdf", "PO_Scenario1.pdf")
    if fname.startswith("po") or fname.startswith("po_") or fname.startswith("po-") or "_po" in fname or "-po" in fname:
        return "PO"

    if not t:
        return "UNKNOWN"
        
    # ── 3. Strong primary heuristics in the top of the document ──
    header = t[:2000]  # Extended from 1000 to 2000 for better coverage
    
    if "purchase order" in header or "po number" in header or "po no" in header or "po #" in header or "p.o." in header:
        return "PO"
    if "commercial invoice" in header or "invoice number" in header or "invoice no" in header or header.startswith("invoice"):
        return "INVOICE"
    if "bill of lading" in header or "b/l" in header or "bill to lading" in header:
        return "BOL"
    if "letter of credit" in header or "documentary credit" in header:
        return "LC"
        
    # ── 4. WEIGHTED keyword frequency scoring ──
    # PO-specific terms get higher weight to avoid misclassification
    WEIGHTED_KEYWORDS = {
        "PO": [
            ("purchase order", 5), ("po number", 5), ("po no", 5), ("po #", 5),
            ("buyer", 3), ("supplier", 3), ("order confirmation", 4), ("po date", 4),
            ("delivery date", 2), ("payment terms", 2),
        ],
        "INVOICE": [
            ("invoice", 4), ("invoice no", 5), ("amount due", 4), ("commercial invoice", 5),
            ("payment due", 2), ("bill to", 2),
        ],
        "BOL": [
            ("bill of lading", 5), ("vessel", 3), ("shipped on board", 4), ("container", 2),
            ("carrier", 2), ("voyage", 3), ("b/l", 3), ("port of loading", 3),
            ("port of discharge", 3), ("consignee", 2),
        ],
        "LC": [
            ("letter of credit", 5), ("documentary credit", 5), ("issuing bank", 4),
            ("beneficiary", 3), ("l/c", 3), ("irrevocable", 4), ("applicant", 3),
            ("advising bank", 4), ("confirming bank", 4), ("expiry", 2),
            ("credit amount", 4), ("latest shipment", 3), ("partial shipments", 3),
        ],
    }
    
    scores = {}
    for dt, kws in WEIGHTED_KEYWORDS.items():
        score = 0
        for keyword, weight in kws:
            score += t.count(keyword) * weight
        scores[dt] = score
    
    best = max(scores, key=scores.get)
    return best if scores[best] > 0 else "UNKNOWN"


# ═══════════════════════════════════════════
#  FIELD EXTRACTION
# ═══════════════════════════════════════════

def clean_number(text):
    try:
        return float(text.replace(",", ""))
    except Exception:
        return None


def extract_numbers_from_text(text):
    tokens, current = [], []
    for ch in text:
        if ch.isdigit() or ch in ".,":
            current.append(ch)
        else:
            if current:
                tokens.append("".join(current))
                current = []
    if current:
        tokens.append("".join(current))
    return [n for t in tokens if (n := clean_number(t)) is not None]


def to_number(value):
    if isinstance(value, (int, float)):
        return float(value)
    if isinstance(value, str):
        return clean_number("".join(ch for ch in value if ch.isdigit() or ch in ".,"))
    return None


def find_total_candidates(text):
    if not text:
        return []
    candidates = []
    for line in text.splitlines():
        low = line.lower()
        if "total" not in low and "amount" not in low:
            continue
        if any(tag in low for tag in ("igst", "cgst", "sgst", "tax", "quant", "qty", "weight", "pieces", "units", "cartons", "pkgs")):
            continue
        nums = extract_numbers_from_text(line)
        if nums:
            candidates.append(max(nums))
    return candidates


def rule_extract_fields(text):
    """Basic rule-based extraction as fallback."""
    fields = {}
    doc_type = classify_document(text)
    # Only extract monetary total for docs that have one (not BOL)
    if doc_type != "BOL":
        tc = find_total_candidates(text)
        if tc:
            fields["total"] = round(max(tc), 2)
    # Basic currency detection
    import re
    currency_map = {
        r"\bUSD\b|US\$|\$": "USD", r"\bEUR\b|€": "EUR", r"\bGBP\b|£": "GBP",
        r"\bINR\b|₹": "INR", r"\bJPY\b|¥": "JPY", r"\bCNY\b|\bRMB\b": "CNY",
        r"\bAED\b": "AED",
    }
    for pattern, curr in currency_map.items():
        if re.search(pattern, text):
            fields["currency"] = curr
            break

    # ── Dynamic Port Extraction (especially for BOL/LC/PO/INVOICE) ──
    if doc_type in ("BOL", "LC", "PO", "INVOICE"):
        port_loading = _extract_port(text, _PORT_LOADING_PATTERNS)
        port_discharge = _extract_port(text, _PORT_DISCHARGE_PATTERNS)
        if port_loading:
            fields["port_loading"] = port_loading
        if port_discharge:
            fields["port_discharge"] = port_discharge

    # ── Document Date Extraction ──
    doc_date = _extract_doc_date_rule(text)
    if doc_date:
        fields["doc_date"] = doc_date

    return fields


# Flexible regex patterns for port of loading / origin
_PORT_LOADING_PATTERNS = [
    r"(?:port\s+of\s+load(?:ing)?|place\s+of\s+receipt|port\s+of\s+origin|"
    r"loading\s+port|place\s+of\s+loading|loaded?\s+at|shipped?\s+from|"
    r"origin\s+port|place\s+of\s+shipment|port\s+of\s+shipment|"
    r"departure\s+port|from\s+port)\s*[:\-–—]?\s*(.+)",
]

# Flexible regex patterns for port of discharge / destination
_PORT_DISCHARGE_PATTERNS = [
    r"(?:port\s+of\s+discharge|place\s+of\s+delivery|port\s+of\s+destination|"
    r"discharge\s+port|place\s+of\s+discharge|discharg(?:ed|ing)\s+at|"
    r"destination\s+port|final\s+destination|place\s+of\s+final\s+delivery|"
    r"to\s+port|port\s+of\s+unloading|port\s+of\s+arrival)\s*[:\-–—]?\s*(.+)",
]


def _extract_port(text: str, patterns: list) -> Optional[str]:
    """Dynamically extract a port name by scanning every line against
    a list of flexible regex patterns. Returns the first solid match."""
    import re
    for line in text.splitlines():
        stripped = line.strip()
        if not stripped or len(stripped) < 4:
            continue
        for pattern in patterns:
            m = re.search(pattern, stripped, re.IGNORECASE)
            if m:
                port_name = m.group(1).strip().strip(":").strip("-").strip()
                # Reject obviously bad captures (numbers only, too short, etc.)
                if port_name and len(port_name) >= 2 and not port_name.replace(" ", "").isdigit():
                    return port_name
    return None


def _extract_doc_date_rule(text: str) -> Optional[str]:
    """Extract the primary document date (issue date, PO date, invoice date) from text."""
    import re
    patterns = [
        r"(?:date\s+of\s+issue|issue\s+date|document\s+date|invoice\s+date)\s*[:\-–]?\s*(\d{4}[-/]\d{1,2}[-/]\d{1,2})",
        r"(?:^|\n)\s*date\s*[:\-–]?\s*(\d{4}[-/]\d{1,2}[-/]\d{1,2})",
        r"(?:date\s+of\s+issue|issue\s+date|document\s+date|invoice\s+date)\s*[:\-–]?\s*(\d{1,2}[-/]\d{1,2}[-/]\d{4})",
        r"(?:^|\n)\s*date\s*[:\-–]?\s*(\d{1,2}[-/]\d{1,2}[-/]\d{4})",
    ]
    for pattern in patterns:
        m = re.search(pattern, text, re.IGNORECASE | re.MULTILINE)
        if m:
            return m.group(1)
    return None


def extract_fields(text):
    """AI-first field extraction with rule-based fallback."""
    if not text:
        return {"values": {}, "locations": {}}

    # Always start with rule-based as baseline (fast, no API calls)
    fields = rule_extract_fields(text)
    locations = {}

    if llm_available():
        try:
            doc_type = classify_document(text)
            all_wanted = DOC_FIELDS.get(doc_type, ["total", "currency", "ship_date"])
            
            extraction = llm_extract_all_fields(text, doc_type, all_wanted)
            
            llm_values = extraction.get("values", {})
            llm_locations = extraction.get("locations", {})
            
            # LLM results take priority over rule-based
            for k, v in llm_values.items():
                if v not in (None, "", "null", "N/A"):
                    if k == "total" and isinstance(v, (int, float)):
                        fields[k] = round(float(v), 2)
                    else:
                        fields[k] = v
            
            locations.update(llm_locations)
        except Exception as e:
            print(f"[TRANS-WARN] LLM field extraction failed, using rule-based: {e}")

    return {"values": fields, "locations": locations}


def get_missing_fields(fields, text):
    doc_type = classify_document(text)
    wanted = DOC_FIELDS.get(doc_type, ["total", "currency", "ship_date"])
    return [f for f in wanted if f not in fields or fields.get(f) in ("", None)]


def llm_extract_all_fields(text, doc_type, fields_to_extract):
    """Comprehensive AI extraction with detailed prompting per doc type."""
    if not llm_available():
        return {}

    snippet = text[:12000]
    fields_list = ", ".join(fields_to_extract)

    field_descriptions = {
        "total": "The grand/overall monetary total or LC credit amount (a number, NOT weight or quantity)",
        "currency": "The 3-letter ISO currency code (e.g. USD, EUR, GBP, INR). Infer from symbols like $ = USD, € = EUR, £ = GBP, ₹ = INR, ¥ = JPY",
        "description": "Short description of the primary goods/items/product being shipped (e.g. 'Cotton Fabric, Grade A')",
        "hs_code": "The Harmonized System (HS) code for the goods, usually a numeric code (e.g. '5208.21.00')",
        "ship_date": "The shipment/shipping date in YYYY-MM-DD format",
        "port_loading": "Port of loading/origin",
        "port_discharge": "Port of discharge/destination",
        "lc_expiry": "Letter of Credit expiration date in YYYY-MM-DD format",
        "payment_due": "Payment due date in YYYY-MM-DD format",
        "beneficiary": "The beneficiary/seller/exporter company name",
        "buyer": "The buyer/applicant/importer company name",
        "supplier": "The supplier/seller/exporter company name",
        "shipper": "The shipper company name",
        "consignee": "The consignee/receiver company name",
        "doc_date": "The document issue date / creation date in YYYY-MM-DD format (look for 'Date:', 'Date of Issue:', 'Issue Date:')",
    }

    field_hints = "\n".join(
        f"  - {f}: {field_descriptions.get(f, 'Extract the value')}" 
        for f in fields_to_extract
    )

    prompt = f"""You are an expert Trade Finance document data extractor. You must extract structured fields AND their physical locations from this {doc_type} document.

DOCUMENT TEXT:
{snippet}

FIELDS TO EXTRACT:
{field_hints}

RULES:
1. Only extract values EXPLICITLY present in the text. Return null if truly not present.
2. For "total": extract the MONETARY grand total or credit amount. Do NOT confuse with weight, quantity, or counts.
3. For "currency": infer from symbols ($ = USD, € = EUR, £ = GBP, etc.) or explicit mentions.
4. For dates: use YYYY-MM-DD format.
5. For party names: use ONLY the company name, not addresses.
6. SPATIAL DATA: For every field you extract, also provide its [ymin, xmin, ymax, xmax] coordinates in normalized 0-1000 format based on the original document page.

Return ONLY a valid JSON object. Format:
{{
  "fields": {{ "total": 48900.00, "currency": "USD", ... }},
  "locations": {{ "total": [450, 200, 480, 500], "currency": [450, 510, 480, 580], ... }}
}}

JSON:"""

    output = run_groq(prompt, max_tokens=2048, force_json=True)
    data = parse_llm_json(output)
    if not isinstance(data, dict):
        return {}

    # Extract nested fields and locations
    raw_fields = data.get("fields", data)  # Fallback if LLM didn't nest
    raw_locs = data.get("locations", {})

    cleaned = {}
    cleaned_locs = {}
    
    for k in fields_to_extract:
        val = raw_fields.get(k)
        if val in (None, "", "null", "N/A", "n/a"):
            continue
        if k == "total":
            num = to_number(val)
            if num is not None and num > 0:
                cleaned[k] = num
        else:
            cleaned[k] = str(val).strip()
            
        # Capture location if present
        if k in raw_locs and isinstance(raw_locs[k], list) and len(raw_locs[k]) == 4:
            cleaned_locs[k] = raw_locs[k]

    # Return combined result
    return {"values": cleaned, "locations": cleaned_locs}


def llm_extract_fields_legacy(text, missing_fields):
    """Legacy extraction for when AI isn't available."""
    if not text or not missing_fields:
        return {}

    # Start from existing deterministic extraction.
    rule_fields = rule_extract_fields(text)
    cleaned: dict = {}
    for k in missing_fields:
        if k in rule_fields and rule_fields.get(k) not in (None, "", "null", "N/A"):
            cleaned[k] = rule_fields[k]

    # Fill a few additional fields with lightweight regex heuristics.
    import re
    from dateutil import parser as date_parser

    DATE_RE = r"(?:\d{4}[-/]\d{1,2}[-/]\d{1,2}|\d{1,2}[-/]\d{1,2}[-/]\d{2,4})"

    def _normalize_date(raw: str) -> Optional[str]:
        try:
            dt = date_parser.parse(raw, dayfirst=True, fuzzy=True)
            return dt.date().isoformat()
        except Exception:
            return None

    def _extract_date(label_patterns: list[str]) -> Optional[str]:
        for pat in label_patterns:
            m = re.search(pat, text, flags=re.IGNORECASE | re.MULTILINE)
            if m:
                raw = m.group(1) if m.lastindex else m.group(0)
                return _normalize_date(raw)
        return None

    def _extract_company(label_variants: list[str]) -> Optional[str]:
        for line in text.splitlines():
            low = line.lower()
            for lab in label_variants:
                lab_low = lab.lower()
                if lab_low in low:
                    idx = low.find(lab_low)
                    after = line[idx + len(lab_low) :].strip()
                    after = after.lstrip(":").lstrip("-").lstrip("–").lstrip("—").strip()
                    after = after.strip(",").strip()
                    if len(after) >= 2:
                        return after[:80]
        return None

    if "ship_date" in missing_fields and "ship_date" not in cleaned:
        cleaned_ship = _extract_date(
            [
                rf"(?:SHIP\s*DATE|SHIPMENT\s*DATE|DATE\s+OF\s+SHIPMENT)\s*[:\-–—]?\s*({DATE_RE})",
                rf"(?:SHIPPED\s+ON\s+BOARD)\s*[:\-–—]?\s*({DATE_RE})",
            ]
        )
        if cleaned_ship:
            cleaned["ship_date"] = cleaned_ship

    if "lc_expiry" in missing_fields and "lc_expiry" not in cleaned:
        cleaned_lc = _extract_date(
            [
                rf"(?:LC\s+EXPIR(?:Y|ATION)|LETTER\s+OF\s+CREDIT\s+EXPIR(?:Y|ATION)|CREDIT\s+EXPIR(?:Y|ATION))\s*[:\-–—]?\s*({DATE_RE})",
                rf"(?:EXPIR(?:Y|ATION)\s*DATE)\s*[:\-–—]?\s*({DATE_RE})",
            ]
        )
        if cleaned_lc:
            cleaned["lc_expiry"] = cleaned_lc

    if "payment_due" in missing_fields and "payment_due" not in cleaned:
        cleaned_due = _extract_date(
            [
                rf"(?:PAYMENT\s+DUE|DUE\s+DATE|PAYMENT\s+DATE)\s*[:\-–—]?\s*({DATE_RE})",
            ]
        )
        if cleaned_due:
            cleaned["payment_due"] = cleaned_due

    # Party fields (best-effort; deterministic extraction is hard without doc templates).
    if "beneficiary" in missing_fields and "beneficiary" not in cleaned:
        company = _extract_company(["BENEFICIARY", "SELLER", "EXPORTER"])
        if company:
            cleaned["beneficiary"] = company

    if "buyer" in missing_fields and "buyer" not in cleaned:
        company = _extract_company(["BUYER", "APPLICANT", "IMPORTER"])
        if company:
            cleaned["buyer"] = company

    if "supplier" in missing_fields and "supplier" not in cleaned:
        company = _extract_company(["SUPPLIER"])
        if company:
            cleaned["supplier"] = company

    if "shipper" in missing_fields and "shipper" not in cleaned:
        company = _extract_company(["SHIPPER"])
        if company:
            cleaned["shipper"] = company

    if "consignee" in missing_fields and "consignee" not in cleaned:
        company = _extract_company(["CONSIGNEE"])
        if company:
            cleaned["consignee"] = company

    if "doc_date" in missing_fields and "doc_date" not in cleaned:
        # rule_extract_fields already tried; but keep a tiny fallback.
        doc_date = cleaned.get("doc_date")
        if not doc_date:
            # Grab first date-like string and normalize.
            m = re.search(DATE_RE, text)
            if m:
                normalized = _normalize_date(m.group(0))
                if normalized:
                    cleaned["doc_date"] = normalized

    return cleaned


def build_context_snippet(text, missing_fields):
    if not text:
        return ""
    return text[:12000]


def parse_llm_json(text):
    if not text:
        return None
    # Prefer JSON object over array
    start, end = text.find("{"), text.rfind("}")
    if start != -1 and end > start:
        try:
            return json.loads(text[start:end + 1])
        except Exception:
            pass
    # Fallback: try array
    start, end = text.find("["), text.rfind("]")
    if start != -1 and end > start:
        try:
            return json.loads(text[start:end + 1])
        except Exception:
            pass
    return None


# ═══════════════════════════════════════════
#  SEMANTIC MATCHING
# ═══════════════════════════════════════════

def line_level_semantic_match(text1, text2, threshold=80):
    if not text1 or not text2:
        return []
    lines1 = [normalize_text(l) for l in text1.split("\n") if len(l.strip()) > 5][:100]
    lines2 = [normalize_text(l) for l in text2.split("\n") if len(l.strip()) > 5][:100]
    matches = []
    for l1 in lines1:
        best_score, best_match = 0, None
        for l2 in lines2:
            score = fuzz.token_set_ratio(l1, l2)
            if score > best_score:
                best_score, best_match = score, l2
        if best_score >= threshold:
            matches.append({
                "po_line": l1[:120],
                "invoice_line": (best_match or "")[:120],
                "similarity": best_score,
            })
    return matches[:10]


# ═══════════════════════════════════════════
#  UCP600 COMPLIANCE ENGINE
# ═══════════════════════════════════════════

def run_ucp600_compliance(extracted_docs):
    findings = []
    types = [d["type"] for d in extracted_docs]
    invoices = [d for d in extracted_docs if d["type"] == "INVOICE"]
    lcs = [d for d in extracted_docs if d["type"] == "LC"]
    bols = [d for d in extracted_docs if d["type"] == "BOL"]
    pos = [d for d in extracted_docs if d["type"] == "PO"]

    def _make_finding(severity, message, ucp_article, actions, doc_filenames=None, terms=None):
        """Helper to create a finding with source_documents and highlight_terms."""
        return {
            "type": "UCP600_COMPLIANCE",
            "severity": severity,
            "message": message,
            "ucp_article": ucp_article,
            "resolution": {"explanation": message, "actions": actions},
            "source_documents": doc_filenames or [d["filename"] for d in extracted_docs],
            "highlight_terms": terms or [],
        }

    # ── Article 14(a): Standard for Examination of Documents ──
    if len(types) > 1:
        if not lcs:
            findings.append(_make_finding(
                "CRITICAL",
                "Missing Letter of Credit — required for compliant presentation under UCP600 Art.14(a).",
                "Art. 14(a)", ["REQUEST_DOCUMENT"],
                doc_filenames=[d["filename"] for d in extracted_docs],
                terms=["Letter of Credit"]
            ))
        if not invoices:
            findings.append(_make_finding(
                "CRITICAL",
                "Missing Commercial Invoice — required under UCP600 Art.18.",
                "Art. 18", ["REQUEST_DOCUMENT"],
                doc_filenames=[d["filename"] for d in extracted_docs],
                terms=["Commercial Invoice"]
            ))
        if not bols:
            findings.append(_make_finding(
                "HIGH",
                "Missing Bill of Lading — transport document required under UCP600 Art.20.",
                "Art. 20", ["REQUEST_DOCUMENT"],
                doc_filenames=[d["filename"] for d in extracted_docs],
                terms=["Bill of Lading"]
            ))

    # ── Article 14(e): Unrequired documents ──
    for doc in extracted_docs:
        if doc["type"] == "UNKNOWN":
            findings.append(_make_finding(
                "MEDIUM",
                f"Document '{doc['filename']}' could not be classified. Per Art.14(e), unrequired documents are disregarded.",
                "Art. 14(e)", ["REQUEST_CLARIFICATION"],
                doc_filenames=[doc["filename"]],
                terms=[doc["filename"]]
            ))

    # ── Article 18: Commercial Invoice checks ──
    for inv in invoices:
        inv_fields = inv.get("fields", {})
        inv_total = to_number(inv_fields.get("total"))
        inv_currency = (inv_fields.get("currency") or "").upper()

        for lc in lcs:
            lc_fields = lc.get("fields", {})
            lc_total = to_number(lc_fields.get("total"))
            lc_currency = (lc_fields.get("currency") or "").upper()

            # Art 18(a)(iii): Invoice must be in same currency as credit
            if inv_currency and lc_currency and inv_currency != lc_currency:
                findings.append(_make_finding(
                    "CRITICAL",
                    f"Invoice currency ({inv_currency}) does not match LC currency ({lc_currency}) — violates Art.18(a)(iii).",
                    "Art. 18(a)(iii)", ["REQUEST_AMENDMENT", "REQUEST_RESUBMISSION"],
                    doc_filenames=[inv["filename"], lc["filename"]],
                    terms=[inv_currency, lc_currency]
                ))

            # Art 18(a)(iv)(b): Invoice total must not exceed LC amount
            if inv_total and lc_total and inv_total > lc_total:
                findings.append(_make_finding(
                    "CRITICAL",
                    f"Invoice total ({inv_total}) exceeds LC amount ({lc_total}) — violates Art.18(a)(iv)(b).",
                    "Art. 18(a)(iv)(b)", ["REQUEST_AMENDMENT"],
                    doc_filenames=[inv["filename"], lc["filename"]],
                    terms=[str(int(inv_total)), str(int(lc_total))]
                ))

    # ── Article 20: Bill of Lading ──
    for bol in bols:
        bol_text = bol.get("text", "").lower()

        # Art 20(a)(ii): Must indicate shipped on board
        if "on board" not in bol_text and "shipped" not in bol_text:
            findings.append(_make_finding(
                "HIGH",
                "Bill of Lading lacks 'shipped on board' notation — required by Art.20(a)(ii).",
                "Art. 20(a)(ii)", ["REQUEST_RESUBMISSION"],
                doc_filenames=[bol["filename"]],
                terms=["shipped", "on board"]
            ))

        # Art 20(a)(vi): Charter party B/L
        if "charter party" in bol_text or "charterparty" in bol_text:
            findings.append(_make_finding(
                "HIGH",
                "Bill of Lading contains charter party reference — Art.20 does not apply; Art.22 governs charter party B/Ls.",
                "Art. 22", ["REQUEST_CLARIFICATION"],
                doc_filenames=[bol["filename"]],
                terms=["charter party"]
            ))

    # ── Article 26: 'On Deck' / 'Clean' ──
    for bol in bols:
        bol_text = bol.get("text", "").lower()
        if "on deck" in bol_text:
            findings.append(_make_finding(
                "HIGH",
                "Bill of Lading indicates goods loaded 'on deck' — banks reject unless LC permits (Art.26(a)).",
                "Art. 26(a)", ["REQUEST_WAIVER", "REQUEST_RESUBMISSION"],
                doc_filenames=[bol["filename"]],
                terms=["on deck"]
            ))

    # ── Article 27: Clean Transport Document ──
    for bol in bols:
        bol_text = bol.get("text", "").lower()
        dirty_words = ["damaged", "defective", "broken", "leaking", "torn", "soiled", "claused", "dirty"]
        found = [w for w in dirty_words if w in bol_text]
        if found:
            findings.append(_make_finding(
                "CRITICAL",
                f"Transport document may be unclean — contains: {', '.join(found)}. Art.27 requires clean transport documents.",
                "Art. 27", ["REQUEST_RESUBMISSION"],
                doc_filenames=[bol["filename"]],
                terms=found
            ))

    # ── Article 28: Insurance ──
    if lcs:
        lc_text = " ".join(d.get("text", "") for d in lcs).lower()
        if "insurance" in lc_text:
            has_insurance = any("insurance" in d.get("text", "").lower() for d in extracted_docs if d["type"] not in ("LC",))
            if not has_insurance:
                findings.append(_make_finding(
                    "HIGH",
                    "LC references insurance but no insurance document provided — may violate Art.28.",
                    "Art. 28", ["REQUEST_DOCUMENT"],
                    doc_filenames=[d["filename"] for d in lcs],
                    terms=["insurance"]
                ))

    # ── Article 30: Tolerance (±5% on quantity, ±10% on amount with 'about') ──
    for inv in invoices:
        inv_total = to_number(inv.get("fields", {}).get("total"))
        for po in pos:
            po_total = to_number(po.get("fields", {}).get("total"))
            if inv_total and po_total and po_total > 0:
                variance = abs(inv_total - po_total) / po_total * 100
                if variance > 5:
                    findings.append(_make_finding(
                        "HIGH",
                        f"Invoice-PO amount variance is {variance:.1f}% — exceeds Art.30 tolerance of ±5%.",
                        "Art. 30(b)", ["REQUEST_AMENDMENT"],
                        doc_filenames=[inv["filename"], po["filename"]],
                        terms=[str(int(inv_total)), str(int(po_total))]
                    ))

    return findings


# ═══════════════════════════════════════════
#  RISK SCORING
# ═══════════════════════════════════════════

def compute_risk(all_discrepancies):
    score = 0
    for d in all_discrepancies:
        sev = (d.get("severity") or "").upper()
        if sev == "CRITICAL":
            score += 0.25
        elif sev == "HIGH":
            score += 0.15
        elif sev == "MEDIUM":
            score += 0.08

    score = min(score, 1.0)
    if score >= 0.6:
        lane = "RED"
    elif score >= 0.3:
        lane = "YELLOW"
    else:
        lane = "GREEN"

    return {
        "risk_score": round(score, 2),
        "lane": lane,
        "confidence_score": round(1 - score, 2),
    }


# ═══════════════════════════════════════════
#  SWIFT MESSAGE GENERATION
# ═══════════════════════════════════════════

def generate_mt707(extracted_docs, discrepancies):
    critical = [d for d in discrepancies if (d.get("severity") or "").upper() in ("CRITICAL", "HIGH")]
    if not critical:
        return None

    inv_total = get_total_for_type(extracted_docs, "INVOICE")
    lc_total = get_total_for_type(extracted_docs, "LC")
    now = datetime.utcnow().strftime("%y%m%d")

    lines = [
        "╔══════════════════════════════════════════╗",
        "║        MT707 — AMENDMENT TO LC           ║",
        "╚══════════════════════════════════════════╝",
        "",
        f":20:  AMEND-{now}-001",
        f":21:  LC-REF-{now}",
        f":23:  AMENDMENT",
        f":52a: /ISSUING-BANK",
        f":31C: {datetime.utcnow().strftime('%y%m%d')}",
        f":30:  {datetime.utcnow().strftime('%y%m%d')}",
        f":26E: 1/1",
        "",
        ":79: AMENDMENT DETAILS",
        "─" * 44,
    ]

    if lc_total:
        lines.append(f"  Original LC Amount  : {lc_total}")
    if inv_total:
        lines.append(f"  Invoice Amount      : {inv_total}")
    if inv_total and lc_total:
        lines.append(f"  Amended LC Amount   : {max(float(inv_total), float(lc_total))}")
    elif inv_total or lc_total:
        lines.append(f"  Amended LC Amount   : {float(inv_total or lc_total)}")

    lines.append("")
    lines.append("  DISCREPANCIES REQUIRING AMENDMENT:")
    for i, d in enumerate(critical, 1):
        msg = d.get("message", "Unknown discrepancy")
        article = d.get("ucp_article", "")
        article_str = f" [{article}]" if article else ""
        lines.append(f"  {i}. {msg}{article_str}")

    lines.extend([
        "",
        "─" * 44,
        ":77A: SPECIAL CONDITIONS",
        "  All other terms and conditions remain unchanged.",
        "  Amendment subject to beneficiary's acceptance.",
        "",
        "═" * 44,
        "  END OF MT707",
    ])

    return "\n".join(lines)


def generate_mt799(extracted_docs, discrepancies, risk):
    if not discrepancies:
        return None

    now = datetime.utcnow().strftime("%Y-%m-%d %H:%M UTC")
    doc_types = list({d["type"] for d in extracted_docs if d["type"] != "UNKNOWN"})

    lines = [
        "╔══════════════════════════════════════════╗",
        "║     MT799 — FREE FORMAT MESSAGE          ║",
        "╚══════════════════════════════════════════╝",
        "",
        f":20:  DISC-NOTICE-{datetime.utcnow().strftime('%y%m%d')}",
        f":79:",
        "",
        f"  Date        : {now}",
        f"  Risk Lane   : {risk['lane']}",
        f"  Risk Score  : {risk['risk_score']}",
        f"  Documents   : {', '.join(doc_types)}",
        "",
        "  DISCREPANCY NOTICE",
        "─" * 44,
    ]

    for i, d in enumerate(discrepancies, 1):
        sev = d.get("severity", "INFO")
        msg = d.get("message", "")
        article = d.get("ucp_article", "")
        article_str = f" [{article}]" if article else ""
        lines.append(f"  {i}. [{sev}] {msg}{article_str}")

    lines.extend([
        "",
        "─" * 44,
        "  ACTION REQUIRED:",
        "  Please review the above discrepancies and advise",
        "  whether you wish to:",
        "    a) Accept documents with discrepancies",
        "    b) Refuse documents per UCP600 Art.16",
        "    c) Request amendment per MT707",
        "",
        "  Response required within 5 banking days",
        "  per UCP600 Article 14(b).",
        "",
        "═" * 44,
        "  END OF MT799",
    ])

    return "\n".join(lines)



# ═══════════════════════════════════════════
#  DOCUMENT IMAGE SERVING
# ═══════════════════════════════════════════

@app.get("/api/document-image/{filename}")
async def get_document_image(filename: str, user: dict = Depends(require_auth)):
    """Serves a decrypted document as an image for UI highlighting.
    Converts PDF pages to images if necessary."""
    safe_name = sanitize_filename(filename)
    # Match the storage format safe_name + .enc
    file_path = None
    for f in os.listdir(UPLOAD_DIR):
        if f.lower().startswith(safe_name.lower()) and f.endswith(".enc"):
            file_path = os.path.join(UPLOAD_DIR, f)
            break
            
    if not file_path or not os.path.exists(file_path):
        return JSONResponse(status_code=404, content={"error": "Document not found."})

    with open(file_path, "rb") as f:
        ciphertext = f.read()
        
    try:
        raw_data = FERNET_CIPHER.decrypt(ciphertext)
    except Exception:
        return JSONResponse(status_code=500, content={"error": "Decryption failed."})

    _, ext = os.path.splitext(file_path.replace(".enc", "").lower())
    
    if ext in (".png", ".jpg", ".jpeg", ".webp"):
        mime = f"image/{ext[1:]}"
        if ext == ".jpg": mime = "image/jpeg"
        return JSONResponse(content={"image": base64.b64encode(raw_data).decode('utf-8'), "mime": mime})

    if ext == ".pdf":
        try:
            # Simple PDF to image conversion (first page)
            import pdfplumber
            with tempfile.NamedTemporaryFile(delete=False, suffix=".pdf") as tmp:
                tmp.write(raw_data)
                tmp_path = tmp.name
            
            try:
                with pdfplumber.open(tmp_path) as pdf:
                    if not pdf.pages:
                        return JSONResponse(status_code=400, content={"error": "PDF has no pages."})
                    first_page = pdf.pages[0]
                    # Generate a preview image
                    img = first_page.to_image(resolution=150)
                    img_bytes = io.BytesIO()
                    # Use the underlying PIL Image object via .original
                    img.original.save(img_bytes, format="PNG")
                    return JSONResponse(content={
                        "image": base64.b64encode(img_bytes.getvalue()).decode('utf-8'), 
                        "mime": "image/png"
                    })
            except Exception as inner_e:
                print(f"[PREVIEW ERROR] {str(inner_e)}")
                return JSONResponse(status_code=500, content={"error": f"Image generation failed: {str(inner_e)}"})
            finally:
                if os.path.exists(tmp_path): os.remove(tmp_path)
        except Exception as e:
            print(f"[SYSTEM PREVIEW ERROR] {str(e)}")
            return JSONResponse(status_code=500, content={"error": f"PDF conversion failed: {str(e)}"})

    return JSONResponse(status_code=400, content={"error": f"Unsupported preview format: {ext}"})


from pydantic import BaseModel
from typing import List as TypingList

@app.get("/api/document-raw/{filename}")
async def get_document_raw(filename: str, user: dict = Depends(require_auth)):
    """Serves the raw decrypted document bytes for the PDF.js viewer."""
    safe_name = sanitize_filename(filename)
    file_path = None
    for f in os.listdir(UPLOAD_DIR):
        if f.lower().startswith(safe_name.lower()) and f.endswith(".enc"):
            file_path = os.path.join(UPLOAD_DIR, f)
            break
    if not file_path or not os.path.exists(file_path):
        return JSONResponse(status_code=404, content={"error": "Document not found."})
    with open(file_path, "rb") as f:
        ciphertext = f.read()
    try:
        raw_data = FERNET_CIPHER.decrypt(ciphertext)
    except Exception:
        return JSONResponse(status_code=500, content={"error": "Decryption failed."})
    _, ext = os.path.splitext(file_path.replace(".enc", "").lower())
    mime_map = {".pdf": "application/pdf", ".png": "image/png", ".jpg": "image/jpeg", ".jpeg": "image/jpeg", ".webp": "image/webp"}
    mime = mime_map.get(ext, "application/octet-stream")
    from starlette.responses import Response
    return Response(content=raw_data, media_type=mime)


class HighlightRequest(BaseModel):
    filename: str
    search_terms: TypingList[str] = []

@app.post("/api/document-highlight")
async def get_document_highlight(req: HighlightRequest, user: dict = Depends(require_auth)):
    """Returns a document image + precise bounding boxes for given search terms.
    Uses pdfplumber word extraction for PDFs, pytesseract for images."""
    safe_name = sanitize_filename(req.filename)
    file_path = None
    for f in os.listdir(UPLOAD_DIR):
        if f.lower().startswith(safe_name.lower()) and f.endswith(".enc"):
            file_path = os.path.join(UPLOAD_DIR, f)
            break

    if not file_path or not os.path.exists(file_path):
        return JSONResponse(status_code=404, content={"error": "Document not found."})

    with open(file_path, "rb") as f:
        ciphertext = f.read()

    try:
        raw_data = FERNET_CIPHER.decrypt(ciphertext)
    except Exception:
        return JSONResponse(status_code=500, content={"error": "Decryption failed."})

    _, ext = os.path.splitext(file_path.replace(".enc", "").lower())
    highlights = []
    image_b64 = ""
    mime = "image/png"

    try:
        if ext == ".pdf":
            with tempfile.NamedTemporaryFile(delete=False, suffix=".pdf") as tmp:
                tmp.write(raw_data)
                tmp_path = tmp.name

            try:
                with pdfplumber.open(tmp_path) as pdf:
                    if not pdf.pages:
                        return JSONResponse(status_code=400, content={"error": "PDF has no pages."})

                    pages_data = []
                    for page_idx, page in enumerate(pdf.pages):
                        pw, ph = float(page.width), float(page.height)
                        page_highlights = []

                        # Generate page image
                        img = page.to_image(resolution=150)
                        img_bytes = io.BytesIO()
                        img.original.save(img_bytes, format="PNG")
                        page_b64 = base64.b64encode(img_bytes.getvalue()).decode('utf-8')

                        # Find search terms on this page
                        all_words = page.extract_words(keep_blank_chars=False, x_tolerance=3, y_tolerance=3)
                        words = sorted(all_words, key=lambda w: (int(w['top'] // 5), w['x0']))

                        for term in req.search_terms:
                            term_clean = str(term).strip().lower()
                            if not term_clean:
                                continue

                            matched = False
                            # Strategy 1: exact match in a single word
                            for w in words:
                                if term_clean in w['text'].lower():
                                    page_highlights.append({
                                        "term": term,
                                        "box": [
                                            round(w['top'] / ph * 100, 2),
                                            round(w['x0'] / pw * 100, 2),
                                            round(w['bottom'] / ph * 100, 2),
                                            round(w['x1'] / pw * 100, 2)
                                        ]
                                    })
                                    matched = True
                                    break

                            if not matched:
                                # Strategy 2: find across adjacent words on same line
                                for i, w in enumerate(words):
                                    running = w['text']
                                    group = [w]
                                    initial_top = w['top']
                                    for j in range(i + 1, min(i + 8, len(words))):
                                        if abs(words[j]['top'] - initial_top) > 5:
                                            break
                                        running += " " + words[j]['text']
                                        group.append(words[j])
                                        if term_clean in running.lower():
                                            x0 = min(g['x0'] for g in group)
                                            top = min(g['top'] for g in group)
                                            x1 = max(g['x1'] for g in group)
                                            bottom = max(g['bottom'] for g in group)
                                            is_duplicate = False
                                            for existing in page_highlights:
                                                if existing['term'] == term:
                                                    eb = existing['box']
                                                    if abs(eb[0] - top/ph*100) < 1 and abs(eb[1] - x0/pw*100) < 1:
                                                        is_duplicate = True
                                                        break
                                            if not is_duplicate and (bottom - top) < (ph * 0.1):
                                                page_highlights.append({
                                                    "term": term,
                                                    "box": [
                                                        round(top / ph * 100, 2),
                                                        round(x0 / pw * 100, 2),
                                                        round(bottom / ph * 100, 2),
                                                        round(x1 / pw * 100, 2)
                                                    ]
                                                })
                                                matched = True
                                                break
                                    if matched:
                                        break

                        pages_data.append({
                            "image": page_b64,
                            "highlights": page_highlights,
                            "page_num": page_idx + 1
                        })

                    return JSONResponse(content={"pages": pages_data, "mime": "image/png"})
            finally:
                if os.path.exists(tmp_path):
                    os.remove(tmp_path)

        elif ext in (".png", ".jpg", ".jpeg", ".webp"):
            mime_map = {".png": "image/png", ".jpg": "image/jpeg", ".jpeg": "image/jpeg", ".webp": "image/webp"}
            mime = mime_map.get(ext, "image/png")
            image_b64 = base64.b64encode(raw_data).decode('utf-8')
            page_highlights = []
            # Use pytesseract for images
            try:
                from PIL import Image
                import pytesseract
                pil_img = Image.open(io.BytesIO(raw_data))
                iw, ih = pil_img.size
                ocr_data = pytesseract.image_to_data(pil_img, output_type=pytesseract.Output.DICT)
                for term in req.search_terms:
                    term_clean = "".join(c for c in str(term).lower() if c.isalnum())
                    if not term_clean: continue

                    matched = False
                    for idx in range(len(ocr_data['text'])):
                        running_text = ""
                        word_list = []
                        for j in range(idx, min(idx + 6, len(ocr_data['text']))):
                            w_raw = ocr_data['text'][j]
                            if not str(w_raw).strip(): continue
                            running_text += str(w_raw).lower()
                            word_list.append(j)
                            running_clean = "".join(c for c in running_text if c.isalnum())
                            if term_clean in running_clean:
                                t = min(ocr_data['top'][k] for k in word_list)
                                l = min(ocr_data['left'][k] for k in word_list)
                                r = max(ocr_data['left'][k] + ocr_data['width'][k] for k in word_list)
                                b = max(ocr_data['top'][k] + ocr_data['height'][k] for k in word_list)
                                page_highlights.append({
                                    "term": str(term),
                                    "box": [
                                        round(t / ih * 100, 2),
                                        round(l / iw * 100, 2),
                                        round(b / ih * 100, 2),
                                        round(r / iw * 100, 2)
                                    ]
                                })
                                matched = True
                                break
            except Exception:
                pass
            return JSONResponse(content={"pages": [{"image": image_b64, "highlights": page_highlights, "page_num": 1}], "mime": mime})

        else:
            return JSONResponse(status_code=400, content={"error": f"Unsupported format: {ext}"})

    except Exception as e:
        print(f"[HIGHLIGHT ERROR] {str(e)}")
        return JSONResponse(status_code=500, content={"error": str(e)})


def get_total_for_type(docs, doc_type):
    for d in docs:
        if d["type"] == doc_type:
            return d.get("fields", {}).get("total")
    return None
# ═══════════════════════════════════════════
#  EMAIL TRIAGE API
# ═══════════════════════════════════════════

@app.get("/api/email-triage")
async def get_email_triage(user: dict = Depends(require_auth)):
    try:
        from email_triage import run_triage
        results = await asyncio.to_thread(run_triage, GLOBAL_TRANSACTION_STORE, user["email"])
        return {"status": "ok", "count": len(results), "emails": results}
    except Exception as e:
        import logging
        logging.getLogger("uvicorn").error(f"Email triage error: {e}")
        return JSONResponse(status_code=500, content={"status": "error", "message": str(e)})

@app.post("/api/email-triage/status")
async def post_email_status(request: Request, user: dict = Depends(require_auth)):
    try:
        data = await request.json()
        email_id = data.get("email_id")
        new_status = data.get("status")
        if not email_id or not new_status:
            return JSONResponse(status_code=400, content={"error": "Missing email_id or status"})
            
        from email_triage import update_email_status
        success = update_email_status(email_id, new_status)
        return {"success": success}
    except Exception as e:
        return JSONResponse(status_code=500, content={"error": str(e)})

@app.post("/api/email-triage/chat")
async def post_email_chat(request: Request, user: dict = Depends(require_auth)):
    try:
        data = await request.json()
        email_id = data.get("email_id")
        message = data.get("message")
        confirm_send = data.get("confirm_send", False)
        if not email_id or not message:
            return JSONResponse(status_code=400, content={"error": "Missing email_id or message"})
            
        from email_triage import triage_chat
        result = await asyncio.to_thread(triage_chat, email_id, message, user["email"], confirm_send)
        return result
    except Exception as e:
        return JSONResponse(status_code=500, content={"error": str(e)})

@app.post("/api/auth/update-credentials")
async def update_credentials(request: Request, user: dict = Depends(require_auth)):
    try:
        data = await request.json()
        new_password = data.get("password")
        if not new_password:
            return JSONResponse(status_code=400, content={"error": "Missing password"})
            
        from auth import GLOBAL_IMAP_CREDS
        GLOBAL_IMAP_CREDS[user["email"]] = new_password
        
        # Also clear the error card from TRIAGE_STORE if it exists
        from email_triage import TRIAGE_STORE
        TRIAGE_STORE[:] = [item for item in TRIAGE_STORE if not item.get("email_id", "").startswith("error_")]
        
        return {"success": True, "message": "Credentials updated. Refreshing inbox..."}
    except Exception as e:
        return JSONResponse(status_code=500, content={"error": str(e)})
