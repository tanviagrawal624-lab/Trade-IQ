import sys
import os
import json

sys.path.append("/Users/aryannanda/Desktop/Trade-AI--main/backend")

from document_router import route_document
from main import classify_document

def test_file(path):
    print(f"Testing {path}...")
    doc = route_document(path)
    text = doc.get("extracted_text", "")
    doctype = classify_document(text)
    print(f"File: {path}")
    print(f"Extracted type: {doctype}")
    print(f"Extracted Text Snippet:\n{text[:500]}")
    print("-" * 50)

try:
    test_file("/Users/aryannanda/Desktop/Trade-AI--main/mockup_documents/PURCHASE_ORDER_HANDWRITTEN.png")
    test_file("/Users/aryannanda/Desktop/Trade-AI--main/mockup_documents/INVOICE_HANDWRITTEN.png")
except Exception as e:
    print(e)
