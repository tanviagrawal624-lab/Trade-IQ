import sys
import os
import json

sys.path.append("/Users/aryannanda/Desktop/Trade-AI--main/backend")

from backend.extraction import extract_text_from_image
from backend.main import classify_document

def test_file(path):
    print(f"Testing {path}...")
    try:
        text = extract_text_from_image(path)
        doctype = classify_document(text)
        print(f"File: {path}")
        print(f"Extracted type: {doctype}")
        print(f"Text Snippet:\n{text[:200]}")
    except Exception as e:
        print(e)
    print("-" * 50)

test_file("/Users/aryannanda/Desktop/Trade-AI--main/mockup_documents/PURCHASE_ORDER_HANDWRITTEN.png")
test_file("/Users/aryannanda/Desktop/Trade-AI--main/mockup_documents/INVOICE_HANDWRITTEN.png")
