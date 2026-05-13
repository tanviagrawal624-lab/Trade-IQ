"""
Test file for document_router.py
Tests the universal document ingestion layer.
"""

import os
import sys
import tempfile

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

from document_router import route_document


def test_plaintext_route():
    """Test Route 4 — Plain text extraction (no API keys needed)."""
    sample_text = """
COMMERCIAL INVOICE

Invoice No: INV-2024-001
Date: 2024-03-15

Seller: ABC Trading Ltd
Buyer: XYZ Corporation

Description                  | Qty  | Unit Price | Total
Electronic Components        | 500  | $45.00     | $22,500.00
Copper Wire (100m rolls)     | 200  | $120.00    | $24,000.00
Semiconductor Chips          | 1000 | $8.50      | $8,500.00

Grand Total: $55,000.00
Currency: USD
Payment Terms: Net 30
Incoterms: CIF Shanghai

Port of Loading: Rotterdam, Netherlands
Port of Discharge: Shanghai, China
"""

    with tempfile.NamedTemporaryFile(mode="w", suffix=".txt", delete=False) as tmp:
        tmp.write(sample_text)
        tmp_path = tmp.name

    try:
        result = route_document(tmp_path)

        print("=" * 60)
        print("TEST: Plaintext Route (.txt file)")
        print("=" * 60)
        print(f"  success:           {result['success']}")
        print(f"  extraction_method: {result['extraction_method']}")
        print(f"  confidence:        {result['confidence']}")
        print(f"  file_type:         {result['file_type']}")
        print(f"  warnings:          {result['warnings']}")
        print(f"  extracted_text length: {len(result['extracted_text'])} chars")
        print(f"  extracted_text preview:")
        print("  " + "-" * 40)
        for line in result["extracted_text"].split("\n")[:5]:
            print(f"  {line}")
        print("  " + "-" * 40)

        assert result["success"] is True, "Plaintext extraction should succeed"
        assert result["extraction_method"] == "plaintext", "Should use plaintext method"
        assert result["confidence"] == "high", "Plaintext should have high confidence"
        assert "Invoice" in result["extracted_text"], "Should contain invoice text"
        print("\nPASSED\n")

    finally:
        os.unlink(tmp_path)


def test_nonexistent_file():
    """Test error handling for missing files."""
    result = route_document("/nonexistent/file.pdf")

    print("=" * 60)
    print("TEST: Nonexistent File")
    print("=" * 60)
    print(f"  success: {result['success']}")
    print(f"  error:   {result.get('error', 'N/A')}")

    assert result["success"] is False, "Should fail for nonexistent file"
    assert "not found" in result.get("error", "").lower(), "Should report file not found"
    print("\nPASSED\n")


def test_unsupported_extension():
    """Test handling of unsupported file types."""
    with tempfile.NamedTemporaryFile(mode="w", suffix=".xyz", delete=False) as tmp:
        tmp.write("some data")
        tmp_path = tmp.name

    try:
        result = route_document(tmp_path)

        print("=" * 60)
        print("TEST: Unsupported Extension (.xyz)")
        print("=" * 60)
        print(f"  success:  {result['success']}")
        print(f"  warnings: {result['warnings']}")

        assert result["success"] is False, "Should fail for unsupported extension"
        print("\nPASSED\n")

    finally:
        os.unlink(tmp_path)


if __name__ == "__main__":
    print("\n" + "=" * 60)
    print("  DOCUMENT ROUTER TESTS")
    print("=" * 60 + "\n")

    test_plaintext_route()
    test_nonexistent_file()
    test_unsupported_extension()

    print("=" * 60)
    print("  ALL TESTS PASSED")
    print("=" * 60)
