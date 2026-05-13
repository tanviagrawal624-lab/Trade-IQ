"""
Comprehensive Trade Document Discrepancy Detection Engine
Detects: amounts, currencies, dates, parties, quantities, compliance violations
Author: Claude AI
"""

import re
from datetime import datetime
from typing import List, Dict, Optional
from rapidfuzz import fuzz


# ================================
# CURRENCY MISMATCH DETECTION
# ================================

CURRENCY_PATTERNS = {
    "USD": ["usd", "\\$", "dollar", "us\\$"],
    "EUR": ["eur", "€", "euro"],
    "GBP": ["gbp", "£", "pound sterling"],
    "JPY": ["jpy", "¥", "yen"],
    "CNY": ["cny", "rmb", "yuan"],
    "INR": ["inr", "₹", "rupee"],
    "AED": ["aed", "dirham"],
}


def extract_currency(text: str) -> Optional[str]:
    """Extract currency from text"""
    if not text:
        return None
    normalized = text.lower()
    for currency, patterns in CURRENCY_PATTERNS.items():
        for pattern in patterns:
            if re.search(pattern, normalized):
                return currency
    return None


def detect_currency_mismatches(docs: List[Dict]) -> List[Dict]:
    """Detect currency inconsistencies across documents using extracted fields."""
    discrepancies = []

    currencies_by_doc = {}
    for doc in docs:
        # Prefer extracted fields over text scanning
        currency = doc.get("fields", {}).get("currency")
        if not currency:
            currency = extract_currency(doc.get("text", ""))
        if currency and doc["type"] in ("LC", "INVOICE", "PO"):  # Only monetary docs
            currencies_by_doc[doc["filename"]] = currency

    if len(currencies_by_doc) < 2:
        return discrepancies

    unique_currencies = set(currencies_by_doc.values())
    if len(unique_currencies) > 1:
        currency_list = ", ".join(
            f"{doc}: {curr}"
            for doc, curr in sorted(currencies_by_doc.items())
        )
        # Capture locations for all documents that have the currency field
        locations = {}
        for d in docs:
            loc = d.get("locations", {}).get("currency")
            if loc: locations[d["filename"]] = loc

        discrepancies.append({
            "type": "CURRENCY_MISMATCH",
            "severity": "CRITICAL",
            "message": f"Multiple currencies detected across monetary documents: {currency_list}",
            "source_documents": list(currencies_by_doc.keys()),
            "locations": locations,
            "resolution": {
                "actions": ["REQUEST_CLARIFICATION", "REQUEST_AMENDMENT"],
                "explanation": "Documents specify different currencies. Confirm which currency applies to all amounts."
            }
        })

    return discrepancies


# ================================
# DATE MISMATCH DETECTION
# ================================

DATE_PATTERNS = {
    "lc_expiry": [r"LC\s+EXPIRY", r"LETTER\s+OF\s+CREDIT.*EXPIR", r"CREDIT\s+EXPIR"],
    "ship_date": [r"SHIP\s+DATE", r"SHIPMENT\s+DATE", r"DATE\s+OF\s+SHIPMENT"],
    "payment_due": [r"PAYMENT.*DUE", r"DUE\s+DATE", r"PAYMENT\s+DATE"],
    "delivery_date": [r"DELIVERY\s+DATE", r"DATE\s+OF\s+DELIVERY"],
}


def extract_date_fields(text: str) -> Dict[str, Optional[str]]:
    """Extract date fields from text (supports dd/mm/yyyy and yyyy-mm-dd formats)."""
    dates = {}
    lines = text.split("\n")

    for date_type, patterns in DATE_PATTERNS.items():
        for line in lines:
            for pattern in patterns:
                if re.search(pattern, line, re.IGNORECASE):
                    # Extract dates: dd/mm/yyyy, dd-mm-yyyy, yyyy-mm-dd, yyyy/mm/dd
                    date_match = re.search(
                        r"\d{4}[-/]\d{1,2}[-/]\d{1,2}|\d{1,2}[/-]\d{1,2}[/-]\d{2,4}", line
                    )
                    if date_match:
                        dates[date_type] = date_match.group()
                        break
            if date_type in dates:
                break

    return dates


def detect_date_mismatches(docs: List[Dict]) -> List[Dict]:
    """Detect date inconsistencies across documents"""
    discrepancies = []

    dates_by_doc = {}
    for doc in docs:
        dates = extract_date_fields(doc.get("text", ""))
        if dates:
            dates_by_doc[doc["filename"]] = dates

    # Check for conflicting LC expiry dates
    lc_expiries = [d.get("lc_expiry") for d in dates_by_doc.values() if d.get("lc_expiry")]
    if len(set(lc_expiries)) > 1:
        locations = {}
        for d in docs:
            loc = d.get("locations", {}).get("lc_expiry")
            if loc: locations[d["filename"]] = loc

        discrepancies.append({
            "type": "DATE_MISMATCH",
            "severity": "CRITICAL",
            "message": f"Conflicting LC expiry dates found: {', '.join(set(lc_expiries))}",
            "source_documents": [k for k, v in dates_by_doc.items() if v.get("lc_expiry")],
            "highlight_terms": list(set(lc_expiries)),
            "locations": locations,
            "resolution": {
                "actions": ["REQUEST_AMENDMENT", "REQUEST_CLARIFICATION"],
                "explanation": "LC expiry dates differ across documents. Confirm the correct expiry date."
            }
        })

    # Check for ship date consistency
    ship_dates = [d.get("ship_date") for d in dates_by_doc.values() if d.get("ship_date")]
    if len(set(ship_dates)) > 1:
        locations = {}
        for d in docs:
            loc = d.get("locations", {}).get("ship_date")
            if loc: locations[d["filename"]] = loc

        discrepancies.append({
            "type": "SHIP_DATE_MISMATCH",
            "severity": "HIGH",
            "message": f"Inconsistent ship dates: {', '.join(set(ship_dates))}",
            "source_documents": [k for k, v in dates_by_doc.items() if v.get("ship_date")],
            "highlight_terms": list(set(ship_dates)),
            "locations": locations,
            "resolution": {
                "actions": ["REQUEST_CLARIFICATION"],
                "explanation": "Ship dates don't match across documents."
            }
        })

    # Check for payment due date conflicts
    payment_dates = [d.get("payment_due") for d in dates_by_doc.values() if d.get("payment_due")]
    if len(set(payment_dates)) > 1:
        discrepancies.append({
            "type": "PAYMENT_DATE_MISMATCH",
            "severity": "HIGH",
            "message": f"Different payment due dates: {', '.join(set(payment_dates))}",
            "source_documents": [k for k, v in dates_by_doc.items() if v.get("payment_due")],
            "highlight_terms": list(set(payment_dates)),
            "resolution": {
                "actions": ["WAIVER", "REQUEST_AMENDMENT"],
                "explanation": "Payment due dates differ. Clarify agreed payment terms."
            }
        })

    return discrepancies


# ================================
# PARTY MISMATCH DETECTION
# ================================

PARTY_KEYWORDS = {
    "beneficiary": ["beneficiary", "payee"],
    "shipper": ["shipper", "sender", "exporter"],
    "consignee": ["consignee", "receiver", "importer"],
    "buyer": ["buyer", "purchaser"],
    "supplier": ["supplier", "vendor", "seller"],
}


def extract_parties(text: str) -> Dict[str, Optional[str]]:
    """Extract party information from text"""
    parties = {}
    lines = text.split("\n")

    for party_type, keywords in PARTY_KEYWORDS.items():
        for line in lines:
            for keyword in keywords:
                if keyword.lower() in line.lower():
                    # Extract the rest of the line as the party name
                    name = re.sub(rf".*{keyword}[:\s]*(.*)", r"\1", line, flags=re.IGNORECASE).strip()
                    if name and len(name) > 3:
                        parties[party_type] = name[:100]  # Limit to 100 chars
                        break
            if party_type in parties:
                break

    return parties


def detect_party_mismatches(docs: List[Dict]) -> List[Dict]:
    """Detect beneficiary/party inconsistencies"""
    discrepancies = []

    parties_by_doc = {}
    for doc in docs:
        # Use highly accurate AI-extracted fields first
        fields = doc.get("fields", {})
        parties = {}
        
        # Normalize beneficiary/supplier/shipper into standard keys
        ben = fields.get("beneficiary") or fields.get("supplier")
        if ben:
            parties["beneficiary"] = ben
            
        ship = fields.get("shipper") or fields.get("supplier") or fields.get("beneficiary")
        if ship:
            parties["shipper"] = ship
            
        buy = fields.get("buyer") or fields.get("consignee")
        if buy:
            parties["buyer"] = buy

        # Fallback to legacy regex extraction if AI missed it
        regex_parties = extract_parties(doc.get("text", ""))
        for k, v in regex_parties.items():
            if k not in parties or not parties[k]:
                parties[k] = v
                
        if parties:
            parties_by_doc[doc["filename"]] = parties

    # Check for beneficiary consistency
    beneficiaries = [p.get("beneficiary") for p in parties_by_doc.values() if p.get("beneficiary")]
    if beneficiaries:
        # Use fuzzy matching to detect similar but different names
        unique_beneficiaries = list(set(beneficiaries))
        if len(unique_beneficiaries) > 1:
            # Check if they're similar (might be formatting differences)
            max_similarity = 0
            for i in range(len(unique_beneficiaries)):
                for j in range(i + 1, len(unique_beneficiaries)):
                    sim = fuzz.token_sort_ratio(unique_beneficiaries[i], unique_beneficiaries[j])
                    max_similarity = max(max_similarity, sim)

            if max_similarity < 80:  # If dissimilar
                locations = {}
                for d in docs:
                    loc = d.get("locations", {}).get("beneficiary") or d.get("locations", {}).get("supplier")
                    if loc: locations[d["filename"]] = loc

                discrepancies.append({
                    "type": "BENEFICIARY_MISMATCH",
                    "severity": "CRITICAL",
                    "message": f"Different beneficiaries: {', '.join(unique_beneficiaries)}",
                    "source_documents": [k for k, v in parties_by_doc.items() if v.get("beneficiary")],
                    "locations": locations,
                    "resolution": {
                        "actions": ["REQUEST_AMENDMENT", "REQUEST_CLARIFICATION"],
                        "explanation": "Beneficiary differs across documents. Confirm correct payee."
                    }
                })

    # Check consignee/shipper consistency (with fuzzy matching)
    shippers = [p.get("shipper") for p in parties_by_doc.values() if p.get("shipper")]
    if len(shippers) > 1 and len(set(shippers)) > 1:
        # Use fuzzy matching to avoid false positives from formatting differences
        unique_shippers = list(set(shippers))
        min_similarity = 100
        for i in range(len(unique_shippers)):
            for j in range(i + 1, len(unique_shippers)):
                sim = fuzz.token_set_ratio(unique_shippers[i], unique_shippers[j])
                min_similarity = min(min_similarity, sim)
        if min_similarity < 75:  # Flag if any pair is genuinely different
            discrepancies.append({
                "type": "SHIPPER_MISMATCH",
                "severity": "HIGH",
                "message": f"Different shippers identified",
                "source_documents": [k for k, v in parties_by_doc.items() if v.get("shipper")],
                "resolution": {
                    "actions": ["REQUEST_CLARIFICATION"],
                    "explanation": "Shipper information is inconsistent."
                }
            })

    return discrepancies


# ================================
# QUANTITY/DESCRIPTION MISMATCH
# ================================

def extract_quantities(text: str) -> List[Dict]:
    """Extract quantity information"""
    quantities = []
    lines = text.split("\n")

    for line in lines:
        # Look for patterns like "100 units", "50 pieces", "1,000 kg" etc.
        match = re.search(r"(\d+(?:,\d{3})*(?:\.\d+)?)\s*(kg|lbs|units|pieces|boxes|cartons|pallets|mt|tonnes)\b", line, re.IGNORECASE)
        if match:
            quantities.append({
                "amount": match.group(1),
                "unit": match.group(2),
                "line": line.strip()
            })

    return quantities


def detect_quantity_mismatches(docs: List[Dict]) -> List[Dict]:
    """Detect quantity/description inconsistencies"""
    discrepancies = []

    all_quantities = {}
    for doc in docs:
        all_quantities[doc["filename"]] = extract_quantities(doc.get("text", ""))

    # Check if quantities differ significantly
    quantities_found = sum(len(q) for q in all_quantities.values())
    if quantities_found > 1:
        # Compare quantities if docs have them
        items_by_unit = {}
        for filename, qty_list in all_quantities.items():
            for qty in qty_list:
                key = qty["unit"].lower()
                if key not in items_by_unit:
                    items_by_unit[key] = []
                items_by_unit[key].append({
                    "amount": qty["amount"],
                    "filename": filename
                })

        # Flag if quantities differ for same unit — but ONLY across different documents
        for unit, items in items_by_unit.items():
            # Group by filename to avoid flagging intra-document differences (e.g., multiple containers)
            amounts_by_doc = {}
            for item in items:
                fn = item["filename"]
                if fn not in amounts_by_doc:
                    amounts_by_doc[fn] = []
                amounts_by_doc[fn].append(item["amount"].replace(",", ""))

            # Only compare across documents, not within a single document
            if len(amounts_by_doc) < 2:
                continue

            # Use the max (total) for each document when comparing to avoid double counting breakdowns
            doc_totals = {}
            for fn, amts in amounts_by_doc.items():
                doc_totals[fn] = max(float(a) for a in amts)

            unique_totals = set(doc_totals.values())
            if len(unique_totals) > 1:
                # Apply 1.5% tolerance
                total_list = list(unique_totals)
                is_mismatch = False
                for i in range(len(total_list)):
                    for j in range(i + 1, len(total_list)):
                        if total_list[j] > 0 and abs(total_list[i] - total_list[j]) / max(total_list[i], total_list[j]) > 0.015:
                            is_mismatch = True
                if is_mismatch:
                    # Capture locations
                    locations = {}
                    for d in docs:
                        if d["filename"] in amounts_by_doc:
                            # Try to find a line with the quantity; for now use AI field if available
                            loc = d.get("locations", {}).get("quantity")
                            if loc: locations[d["filename"]] = loc

                    discrepancies.append({
                        "type": "QUANTITY_MISMATCH",
                        "severity": "HIGH",
                        "message": f"Different quantities for {unit}: {', '.join(str(int(v)) for v in unique_totals)}",
                        "source_documents": list(amounts_by_doc.keys()),
                        "highlight_terms": [str(int(v)) for v in unique_totals],
                        "locations": locations,
                        "resolution": {
                            "actions": ["REQUEST_CLARIFICATION", "REQUEST_AMENDMENT"],
                            "explanation": f"Quantity of {unit} differs across documents."
                        }
                    })

    return discrepancies


# ================================
# COMPLIANCE VIOLATION DETECTION
# ================================

COMPLIANCE_RULES = {
    "DOC_PRESENCE": {
        "PO": "Purchase Order must be present",
        "INVOICE": "Invoice must be present",
        "LC": "Letter of Credit must be present",
        "BOL": "Bill of Lading should be present",
    },
    "FIELD_REQUIREMENT": {
        "LC": ["total", "currency"],
        "INVOICE": ["total", "currency"],
        "BOL": ["port_loading", "port_discharge"],
    }
}


def detect_compliance_violations(docs: List[Dict]) -> List[Dict]:
    """Detect missing required fields per document type (not missing documents)."""
    discrepancies = []

    # Check required fields per document type
    for doc in docs:
        doc_type = doc["type"]
        required_fields = COMPLIANCE_RULES["FIELD_REQUIREMENT"].get(doc_type, [])
        fields = doc.get("fields", {})

        missing_fields = [f for f in required_fields if not fields.get(f)]
        if missing_fields:
            discrepancies.append({
                "type": "MISSING_FIELD",
                "severity": "MEDIUM",
                "message": f"{doc['filename']}: Missing {', '.join(missing_fields)}",
                "source_documents": [doc["filename"]],
                "resolution": {
                    "actions": ["REQUEST_RESUBMISSION", "REQUEST_AMENDMENT"],
                    "explanation": f"Required field(s) {', '.join(missing_fields)} not found in {doc['type']}."
                }
            })

    return discrepancies


def detect_amount_mismatches(docs: List[Dict]) -> List[Dict]:
    """Detect monetary amount mismatches between Invoice, PO, and LC using extracted fields.
    Applies a 1.5% tolerance band — variances within this band are flagged as LOW."""
    discrepancies = []
    TOLERANCE_PCT = 1.5  # 1.5% tolerance band

    def get_total(doc_type):
        for d in docs:
            if d["type"] == doc_type:
                total = d.get("fields", {}).get("total")
                if total is not None:
                    try:
                        return float(total), d["filename"]
                    except (ValueError, TypeError):
                        pass
        return None, None

    inv_total, inv_file = get_total("INVOICE")
    po_total, po_file = get_total("PO")
    lc_total, lc_file = get_total("LC")

    # Invoice vs PO amount mismatch
    if inv_total and po_total and abs(inv_total - po_total) > 0.01:
        variance = abs(inv_total - po_total)
        variance_pct = (variance / po_total) * 100 if po_total > 0 else 0
        if variance_pct <= TOLERANCE_PCT:
            direction = "exceeds" if inv_total > po_total else "is less than"
            discrepancies.append({
                "type": "AMOUNT_MISMATCH",
                "severity": "LOW",
                "message": f"Invoice total (${inv_total:,.2f}) {direction} PO total (${po_total:,.2f}) by ${variance:,.2f}, but is within the {TOLERANCE_PCT}% tolerance band.",
                "source_documents": [inv_file, po_file],
                "highlight_terms": [f"{inv_total:,.2f}", f"{po_total:,.2f}"],
                "resolution": {
                    "actions": ["REQUEST_CLARIFICATION"],
                    "explanation": f"Invoice and Purchase Order totals differ by {variance_pct:.1f}%, which is within the acceptable tolerance. May be due to rounding, freight, or minor adjustments."
                }
            })
        else:
            # Capture locations
            locations = {}
            for d in docs:
                if d["filename"] in (inv_file, po_file):
                    loc = d.get("locations", {}).get("total")
                    if loc: locations[d["filename"]] = loc

            discrepancies.append({
                "type": "AMOUNT_MISMATCH",
                "severity": "CRITICAL" if variance_pct > 5 else "HIGH",
                "message": f"Invoice total ({inv_total:,.2f}) does not match PO total ({po_total:,.2f}). Variance: {variance:,.2f} ({variance_pct:.1f}%)",
                "source_documents": [inv_file, po_file],
                "highlight_terms": [f"{inv_total:,.2f}", f"{po_total:,.2f}"],
                "locations": locations,
                "resolution": {
                    "actions": ["REQUEST_AMENDMENT", "REQUEST_CLARIFICATION"],
                    "explanation": f"Invoice and Purchase Order totals differ by {variance:,.2f}. Verify if additional charges (freight, insurance) account for the difference, or amend documents accordingly."
                }
            })

    # Invoice vs LC amount mismatch
    if inv_total and lc_total and abs(inv_total - lc_total) > 0.01:
        if inv_total > lc_total:
            discrepancies.append({
                "type": "AMOUNT_MISMATCH",
                "severity": "CRITICAL",
                "message": f"Invoice total ({inv_total:,.2f}) exceeds LC amount ({lc_total:,.2f}) — violates UCP600 Art.18(a)(iv)(b)",
                "source_documents": [inv_file, lc_file],
                "highlight_terms": [f"{inv_total:,.2f}", f"{lc_total:,.2f}"],
                "resolution": {
                    "actions": ["REQUEST_AMENDMENT"],
                    "explanation": "Invoice must not exceed the credit amount. Request amended invoice or LC amendment."
                }
            })

    return discrepancies


# ================================
# LINE-ITEM COMPARISON (PO ↔ Invoice)
# ================================

def extract_line_items(text: str) -> List[Dict]:
    """Extract structured line items from tabular document text.
    Handles patterns like: PROD-001  Electronic Components  500  $45.00  $22,500.00"""
    items = []
    for line in text.splitlines():
        # Match item-code, description, numeric qty, unit price, line total
        m = re.search(
            r'([A-Z]{2,10}[-/]\d{2,10})\s+'         # Item code (e.g. PROD-001)
            r'(.+?)\s+'                               # Description
            r'(\d{1,7}(?:,\d{3})*)\s+'                # Quantity (integer)
            r'[\$€£₹]?([\d,]+(?:\.\d{2}))\s+'         # Unit price
            r'[\$€£₹]?([\d,]+(?:\.\d{2}))',            # Line total
            line
        )
        if m:
            items.append({
                "code": m.group(1).strip(),
                "description": m.group(2).strip(),
                "qty": int(m.group(3).replace(",", "")),
                "unit_price": float(m.group(4).replace(",", "")),
                "line_total": float(m.group(5).replace(",", "")),
            })
    return items


def detect_line_item_mismatches(docs: List[Dict]) -> List[Dict]:
    """Compare line items between PO and Invoice to find per-product mismatches."""
    discrepancies = []
    pos = [d for d in docs if d["type"] == "PO"]
    invoices = [d for d in docs if d["type"] == "INVOICE"]
    if not pos or not invoices:
        return discrepancies

    po_items = {}
    for po in pos:
        for item in extract_line_items(po.get("text", "")):
            po_items[item["code"]] = item

    for inv in invoices:
        inv_items = extract_line_items(inv.get("text", ""))
        for item in inv_items:
            code = item["code"]
            if code in po_items:
                po_item = po_items[code]
                # Quantity mismatch
                if item["qty"] != po_item["qty"]:
                    diff = item["qty"] - po_item["qty"]
                    sign = "+" if diff > 0 else ""
                    price_impact = diff * po_item["unit_price"]
                    discrepancies.append({
                        "type": "LINE_ITEM_QUANTITY_MISMATCH",
                        "severity": "CRITICAL" if abs(diff) / po_item["qty"] > 0.05 else "HIGH",
                        "message": f"{code}: Invoice quantity ({item['qty']}) differs from PO ({po_item['qty']}). "
                                   f"Variance: {sign}{diff} units ({sign}${abs(price_impact):,.2f})",
                        "source_documents": [po["filename"], inv["filename"]],
                        "resolution": {
                            "actions": ["REQUEST_AMENDMENT", "REQUEST_CLARIFICATION"],
                            "explanation": f"Item {code} has a quantity discrepancy of {sign}{diff} units "
                                           f"between PO and Invoice. Confirm if overage/shortage is authorized."
                        }
                    })
                # Unit price mismatch with tolerance band
                if abs(item["unit_price"] - po_item["unit_price"]) > 0.01:
                    price_diff = abs(item["unit_price"] - po_item["unit_price"])
                    price_pct = (price_diff / po_item["unit_price"]) * 100 if po_item["unit_price"] > 0 else 0
                    if price_pct <= 1.5:
                        discrepancies.append({
                            "type": "LINE_ITEM_PRICE_MISMATCH",
                            "severity": "LOW",
                            "message": f"{code} unit price (${item['unit_price']:,.2f}) differs from PO (${po_item['unit_price']:,.2f}) by ${price_diff:,.2f}, but is within the 1.5% tolerance band.",
                            "source_documents": [po["filename"], inv["filename"]],
                            "resolution": {
                                "actions": ["REQUEST_CLARIFICATION"],
                                "explanation": f"Unit price for {code} differs by {price_pct:.1f}% which is within acceptable tolerance."
                            }
                        })
                    else:
                        discrepancies.append({
                            "type": "LINE_ITEM_PRICE_MISMATCH",
                            "severity": "HIGH",
                            "message": f"{code}: Invoice unit price (${item['unit_price']:,.2f}) differs from PO (${po_item['unit_price']:,.2f})",
                            "source_documents": [po["filename"], inv["filename"]],
                            "resolution": {
                                "actions": ["REQUEST_AMENDMENT", "REQUEST_CLARIFICATION"],
                                "explanation": f"Unit price for {code} changed between PO and Invoice."
                            }
                        })
            else:
                # Item on invoice not in PO
                discrepancies.append({
                    "type": "UNMATCHED_LINE_ITEM",
                    "severity": "HIGH",
                    "message": f"Invoice contains item {code} ({item['description']}) not found in PO",
                    "source_documents": [inv["filename"]],
                    "resolution": {
                        "actions": ["REQUEST_CLARIFICATION"],
                        "explanation": f"Item {code} appears on the Invoice but has no matching entry in the PO."
                    }
                })

    return discrepancies


# ================================
# UNAUTHORIZED CHARGE DETECTION
# ================================

KNOWN_CHARGE_KEYWORDS = [
    "freight", "insurance", "handling", "customs", "duties", "packaging fee",
    "inspection fee", "certificate fee", "documentation fee", "bank charges",
    "port charges", "demurrage", "storage", "surcharge", "levy", "tax",
]


def detect_unauthorized_charges(docs: List[Dict]) -> List[Dict]:
    """Detect charges on Invoice that are not present or authorized in the PO."""
    discrepancies = []
    pos = [d for d in docs if d["type"] == "PO"]
    invoices = [d for d in docs if d["type"] == "INVOICE"]
    if not pos or not invoices:
        return discrepancies

    po_text = " ".join(d.get("text", "") for d in pos).lower()

    for inv in invoices:
        inv_text = inv.get("text", "")
        seen_keywords = set()  # Track already-flagged keywords per invoice
        for line in inv_text.splitlines():
            low = line.lower().strip()
            for keyword in KNOWN_CHARGE_KEYWORDS:
                if keyword in low and keyword not in seen_keywords:
                    seen_keywords.add(keyword)
                    amount_match = re.search(r'[\$€£₹]([\d,]+(?:\.\d{2})?)', line)
                    amount_str = f" (${amount_match.group(1)})" if amount_match else ""

                    if keyword not in po_text:
                        discrepancies.append({
                            "type": "UNAUTHORIZED_CHARGE",
                            "severity": "HIGH",
                            "message": f"Invoice includes '{keyword}'{amount_str} — not authorized in the Purchase Order",
                            "source_documents": [inv["filename"]],
                            "resolution": {
                                "actions": ["REQUEST_CLARIFICATION", "REQUEST_AMENDMENT"],
                                "explanation": f"The charge '{keyword}' appears on the Invoice but is not mentioned in the PO. "
                                               "Confirm if this charge was agreed upon separately."
                            }
                        })
                    elif "tbc" in po_text or "to be confirmed" in po_text:
                        if amount_match:
                            discrepancies.append({
                                "type": "UNCONFIRMED_CHARGE",
                                "severity": "MEDIUM",
                                "message": f"Invoice charges '{keyword}'{amount_str} — PO listed this as 'TBC' (unconfirmed)",
                                "source_documents": [inv["filename"], pos[0]["filename"]],
                                "resolution": {
                                    "actions": ["REQUEST_CLARIFICATION"],
                                    "explanation": f"PO marked '{keyword}' as TBC but Invoice has a concrete amount. Confirm if this was agreed."
                                }
                            })

    return discrepancies


# ================================
# DOCUMENT DATE / TIMELINE ANALYSIS
# ================================

def _extract_doc_date(text: str) -> Optional[str]:
    """Extract the primary document date (issue date) from text."""
    patterns = [
        r"(?:date\s+of\s+issue|issue\s+date|document\s+date|invoice\s+date|po\s+date)\s*[:\-–]?\s*(\d{4}[-/]\d{1,2}[-/]\d{1,2})",
        r"(?:^|\n)\s*date\s*[:\-–]?\s*(\d{4}[-/]\d{1,2}[-/]\d{1,2})",
        r"(?:date\s+of\s+issue|issue\s+date|document\s+date|invoice\s+date|po\s+date)\s*[:\-–]?\s*(\d{1,2}[-/]\d{1,2}[-/]\d{4})",
        r"(?:^|\n)\s*date\s*[:\-–]?\s*(\d{1,2}[-/]\d{1,2}[-/]\d{4})",
    ]
    for pattern in patterns:
        m = re.search(pattern, text, re.IGNORECASE | re.MULTILINE)
        if m:
            return m.group(1)
    return None


def _parse_date_flexible(date_str: str) -> Optional[datetime]:
    """Parse dates in various formats."""
    if not date_str:
        return None
    for fmt in ("%Y-%m-%d", "%Y/%m/%d", "%d-%m-%Y", "%d/%m/%Y", "%m-%d-%Y", "%m/%d/%Y"):
        try:
            return datetime.strptime(date_str.strip(), fmt)
        except ValueError:
            continue
    return None


def detect_timeline_inconsistencies(docs: List[Dict]) -> List[Dict]:
    """Compare document issue dates and flag timeline gaps or illogical ordering."""
    discrepancies = []

    doc_dates = {}
    for doc in docs:
        # Try fields first, then text extraction
        d = doc.get("fields", {}).get("doc_date") or _extract_doc_date(doc.get("text", ""))
        if d:
            parsed = _parse_date_flexible(d)
            if parsed:
                doc_dates[doc["type"]] = {"date": parsed, "date_str": d, "filename": doc["filename"]}

    # Expected chronological order: PO → Invoice → BOL (LC can be before or around PO)
    order_checks = [
        ("PO", "INVOICE", "Invoice date should follow PO date"),
        ("INVOICE", "BOL", "BOL date should follow Invoice date"),
    ]

    for earlier_type, later_type, rule in order_checks:
        if earlier_type in doc_dates and later_type in doc_dates:
            earlier = doc_dates[earlier_type]
            later = doc_dates[later_type]
            gap_days = (later["date"] - earlier["date"]).days

            if gap_days < 0:
                discrepancies.append({
                    "type": "TIMELINE_ORDER_VIOLATION",
                    "severity": "CRITICAL",
                    "message": f"{later_type} ({later['date_str']}) is dated BEFORE {earlier_type} ({earlier['date_str']}) — illogical document ordering",
                    "source_documents": [earlier["filename"], later["filename"]],
                    "resolution": {
                        "actions": ["REQUEST_CLARIFICATION", "REQUEST_AMENDMENT"],
                        "explanation": f"{rule}. The dates suggest incorrect document dating."
                    }
                })
            elif gap_days > 3:
                discrepancies.append({
                    "type": "TIMELINE_GAP",
                    "severity": "MEDIUM",
                    "message": f"{gap_days}-day gap between {earlier_type} ({earlier['date_str']}) and {later_type} ({later['date_str']})",
                    "source_documents": [earlier["filename"], later["filename"]],
                    "resolution": {
                        "actions": ["REQUEST_CLARIFICATION"],
                        "explanation": f"Significant delay of {gap_days} days between {earlier_type} and {later_type}. Verify if acceptable."
                    }
                })

    return discrepancies


# ================================
# PORT CONSISTENCY (LC ↔ BOL)
# ================================

def _extract_port_from_text(text: str, pattern_keywords: List[str]) -> Optional[str]:
    """Extract a port value from text using multiple keyword patterns."""
    for line in text.splitlines():
        low = line.lower()
        for kw in pattern_keywords:
            if kw in low:
                # Get the value after the keyword and colon/separator
                m = re.search(rf'{re.escape(kw)}\s*[:\-–]?\s*(.+)', line, re.IGNORECASE)
                if m:
                    val = m.group(1).strip()
                    if val and len(val) >= 2:
                        return val
    return None


def _normalize_port(port_str: str) -> str:
    """Normalize port name for comparison: strip codes like (CNSHA), country names, lowercase, simplify."""
    if not port_str:
        return ""
    # Remove port codes in parentheses like (CNSHA), (GBLON)
    cleaned = re.sub(r'\([^)]*\)', '', port_str).strip()
    # Remove trailing commas and country suffixes for fuzzy matching
    cleaned = re.sub(
        r',\s*(china|uk|united\s+kingdom|usa|united\s+states|india|japan|germany|france|singapore|uae|'
        r'spain|italy|netherlands|south\s+korea|australia|brazil|canada|mexico|turkey|saudi\s+arabia|'
        r'hong\s+kong|taiwan|thailand|vietnam|indonesia|malaysia|philippines|bangladesh|pakistan|'
        r'sri\s+lanka|egypt|nigeria|kenya|south\s+africa).*$',
        '', cleaned, flags=re.IGNORECASE
    )
    return cleaned.strip().lower()


def detect_port_consistency(docs: List[Dict]) -> List[Dict]:
    """Compare port of loading and discharge between primary document pairs (LC vs BOL, PO vs INVOICE)."""
    discrepancies = []
    
    loading_keywords = ["port of loading", "loading port", "place of loading"]
    discharge_keywords = ["port of discharge", "discharge port", "port of destination", "place of delivery"]

    # Define document pairs to cross-check for port consistency
    pairs_to_check = [("LC", "BOL"), ("PO", "INVOICE")]
    
    for doc1_type, doc2_type in pairs_to_check:
        docs1 = [d for d in docs if d["type"] == doc1_type]
        docs2 = [d for d in docs if d["type"] == doc2_type]
        
        for d1 in docs1:
            d1_text = d1.get("text", "")
            d1_loading = _extract_port_from_text(d1_text, loading_keywords)
            d1_discharge = _extract_port_from_text(d1_text, discharge_keywords)

            for d2 in docs2:
                d2_text = d2.get("text", "")
                d2_loading = _extract_port_from_text(d2_text, loading_keywords)
                d2_discharge = _extract_port_from_text(d2_text, discharge_keywords)

                # Compare loading ports
                if d1_loading and d2_loading:
                    norm_1 = _normalize_port(d1_loading)
                    norm_2 = _normalize_port(d2_loading)
                    sim = fuzz.token_set_ratio(norm_1, norm_2)
                    if sim < 70:
                        discrepancies.append({
                            "type": "PORT_LOADING_MISMATCH",
                            "severity": "CRITICAL",
                            "message": f"Port of Loading mismatch — {doc1_type} ({d1['filename']}): '{d1_loading}' vs {doc2_type} ({d2['filename']}): '{d2_loading}'",
                            "source_documents": [d1["filename"], d2["filename"]],
                            "resolution": {
                                "actions": ["REQUEST_AMENDMENT", "REQUEST_CLARIFICATION"],
                                "explanation": f"Port of loading differs between {doc1_type} ({d1['filename']}) and {doc2_type} ({d2['filename']}). Please align the port of loading."
                            }
                        })

                # Compare discharge ports
                if d1_discharge and d2_discharge:
                    norm_1 = _normalize_port(d1_discharge)
                    norm_2 = _normalize_port(d2_discharge)
                    sim = fuzz.token_set_ratio(norm_1, norm_2)
                    if sim < 70:
                        # Capture locations
                        locations = {}
                        loc1 = d1.get("locations", {}).get("port_discharge")
                        if loc1: locations[d1["filename"]] = loc1
                        loc2 = d2.get("locations", {}).get("port_discharge")
                        if loc2: locations[d2["filename"]] = loc2

                        discrepancies.append({
                            "type": "PORT_DISCHARGE_MISMATCH",
                            "severity": "CRITICAL",
                            "message": f"Port of Discharge mismatch — {doc1_type} ({d1['filename']}): '{d1_discharge}' vs {doc2_type} ({d2['filename']}): '{d2_discharge}'",
                            "source_documents": [d1["filename"], d2["filename"]],
                            "locations": locations,
                            "resolution": {
                                "actions": ["REQUEST_AMENDMENT", "REQUEST_CLARIFICATION"],
                                "explanation": f"Port of discharge differs between {doc1_type} ({d1['filename']}) and {doc2_type} ({d2['filename']}). The documents must match the destination port."
                            }
                        })

    return discrepancies


# ================================
# DOCUMENT CROSS-REFERENCE VALIDATION
# ================================

def _extract_references(text: str) -> Dict[str, List[str]]:
    """Extract reference numbers from document text (flexible patterns)."""
    refs = {"po": [], "invoice": [], "lc": [], "bol": []}
    patterns = {
        "po": [
            r'(?:PO|Purchase\s+Order)\s*(?:#|No\.?|Ref\.?|Number)?\s*[:\s]\s*([A-Z]{2,}[/\-]?\d{3,}[/\-]?[\w\-]*)',
            r'(?:PO|Purchase\s+Order)\s*(?:#|No\.?|Ref\.?|Number)?\s*[:\s]\s*(\d{4,}[/\-]?\w*)',
        ],
        "invoice": [
            r'(?:INV|Invoice)\s*(?:#|No\.?|Ref\.?|Number)?\s*[:\s]\s*([A-Z]{2,}[/\-]?\d{3,}[/\-]?[\w\-]*)',
            r'(?:INV|Invoice)\s*(?:#|No\.?|Ref\.?|Number)?\s*[:\s]\s*(\d{4,}[/\-]?\w*)',
        ],
        "lc": [
            r'(?:L/?C|Letter\s+of\s+Credit)\s*(?:#|No\.?|Ref\.?|Number)?\s*[:\s]\s*([A-Z]{2,}[/\-]?\d{3,}[/\-]?[\w/]*)',
            r'(?:L/?C|Letter\s+of\s+Credit)\s*(?:#|No\.?|Ref\.?|Number)?\s*[:\s]\s*(\d{4,}[/\-]?[\w/]*)',
        ],
        "bol": [
            r'(?:BOL|B/?L|Bill\s+of\s+Lading)\s*(?:#|No\.?|Ref\.?|Number)?\s*[:\s]\s*([A-Z]{2,}[/\-]?\d{3,}[/\-]?[\w\-]*)',
            r'(?:BOL|B/?L|Bill\s+of\s+Lading)\s*(?:#|No\.?|Ref\.?|Number)?\s*[:\s]\s*(\d{4,}[/\-]?\w*)',
        ],
    }
    for ref_type, pats in patterns.items():
        for pat in pats:
            matches = re.findall(pat, text, re.IGNORECASE)
            refs[ref_type].extend(matches)
    # Deduplicate
    for k in refs:
        refs[k] = list(set(refs[k]))
    return refs


def detect_cross_reference_issues(docs: List[Dict]) -> List[Dict]:
    """Verify reference numbers across documents match each other."""
    discrepancies = []

    all_refs = {}
    for doc in docs:
        all_refs[doc["type"]] = {
            "refs": _extract_references(doc.get("text", "")),
            "filename": doc["filename"]
        }

    # Build a master set of reference numbers from the source docs
    master_refs = {}
    for doc_type, info in all_refs.items():
        type_key = doc_type.lower()
        if type_key == "invoice":
            type_key = "invoice"
        elif type_key == "bol":
            type_key = "bol"
        own_refs = info["refs"].get(type_key, [])
        if own_refs:
            master_refs[doc_type] = own_refs[0]  # The document's own primary reference

    # Check that other documents referencing a doc use the correct number
    for doc_type, info in all_refs.items():
        for ref_type, ref_values in info["refs"].items():
            ref_doc_type = {"po": "PO", "invoice": "INVOICE", "lc": "LC", "bol": "BOL"}.get(ref_type)
            if ref_doc_type and ref_doc_type != doc_type and ref_doc_type in master_refs:
                master = master_refs[ref_doc_type]
                for ref_val in ref_values:
                    if ref_val.upper() != master.upper():
                        discrepancies.append({
                            "type": "CROSS_REFERENCE_MISMATCH",
                            "severity": "HIGH",
                            "message": f"{doc_type} references {ref_doc_type} as '{ref_val}' but {ref_doc_type} identifies as '{master}'",
                            "source_documents": [info["filename"], all_refs[ref_doc_type]["filename"]],
                            "resolution": {
                                "actions": ["REQUEST_CLARIFICATION", "REQUEST_AMENDMENT"],
                                "explanation": f"Reference number mismatch. Verify correct {ref_doc_type} reference."
                            }
                        })

    return discrepancies


# ================================
# LC CONDITION COMPLIANCE
# ================================

def detect_lc_condition_violations(docs: List[Dict]) -> List[Dict]:
    """Check if BOL violates LC conditions like partial shipment or transhipment."""
    discrepancies = []
    lcs = [d for d in docs if d["type"] == "LC"]
    bols = [d for d in docs if d["type"] == "BOL"]
    if not lcs or not bols:
        return discrepancies

    for lc in lcs:
        lc_text = lc.get("text", "").lower()

        # Check partial shipment
        partial_not_allowed = bool(re.search(r'partial\s+shipment\S*\s*(?::\s*)?(?:not\s+allowed|prohibited)', lc_text))
        # Check transhipment
        tranship_not_allowed = bool(re.search(r'trans-?s?hipment\S*\s*(?::\s*)?(?:not\s+allowed|prohibited)', lc_text))

        for bol in bols:
            bol_text = bol.get("text", "").lower()

            if partial_not_allowed:
                # Evidence of partial shipment: multiple BOLs for same LC, or "partial" mentioned
                if "partial" in bol_text or "part shipment" in bol_text:
                    discrepancies.append({
                        "type": "LC_CONDITION_VIOLATION",
                        "severity": "CRITICAL",
                        "message": "BOL indicates partial shipment — LC explicitly states 'Partial Shipments: NOT ALLOWED'",
                        "source_documents": [lc["filename"], bol["filename"]],
                        "resolution": {
                            "actions": ["REQUEST_AMENDMENT", "REQUEST_WAIVER"],
                            "explanation": "LC prohibits partial shipments. Either amend LC terms or arrange full shipment."
                        }
                    })

            if tranship_not_allowed:
                # Only flag if BOL ALLOWS or INDICATES transhipment — not if BOL also says "not allowed"
                bol_tranship_not_allowed = bool(re.search(r'trans-?s?hipment\S*\s*(?::\s*)?(?:not\s+allowed|prohibited)', bol_text))
                bol_mentions_tranship = "tranship" in bol_text or "transship" in bol_text or "trans-ship" in bol_text
                if bol_mentions_tranship and not bol_tranship_not_allowed:
                    discrepancies.append({
                        "type": "LC_CONDITION_VIOLATION",
                        "severity": "CRITICAL",
                        "message": "BOL indicates transhipment — LC explicitly states 'Transhipment: NOT ALLOWED'",
                        "source_documents": [lc["filename"], bol["filename"]],
                        "resolution": {
                            "actions": ["REQUEST_AMENDMENT", "REQUEST_WAIVER"],
                            "explanation": "LC prohibits transhipment. Arrange direct shipment or amend LC."
                        }
                    })

    return discrepancies


# ================================
# LATE SHIPMENT CHECK
# ================================

def detect_late_shipment(docs: List[Dict]) -> List[Dict]:
    """Check if BOL shipment date exceeds LC latest shipment deadline."""
    discrepancies = []
    lcs = [d for d in docs if d["type"] == "LC"]
    bols = [d for d in docs if d["type"] == "BOL"]
    if not lcs or not bols:
        return discrepancies

    for lc in lcs:
        lc_text = lc.get("text", "")
        # Extract latest shipment date from LC
        m = re.search(r'(?:latest\s+shipment|last\s+shipment|shipment\s+deadline)\s*[:\-–]?\s*(\d{4}[-/]\d{1,2}[-/]\d{1,2})', lc_text, re.IGNORECASE)
        if not m:
            continue
        latest_shipment = _parse_date_flexible(m.group(1))
        if not latest_shipment:
            continue

        for bol in bols:
            bol_text = bol.get("text", "")
            # Extract actual shipping date from BOL
            sm = re.search(r'(?:shipping\s+date|shipped?\s+on|ship\s+date|date\s+of\s+shipment)\s*[:\-–]?\s*(\d{4}[-/]\d{1,2}[-/]\d{1,2})', bol_text, re.IGNORECASE)
            if not sm:
                continue
            actual_ship = _parse_date_flexible(sm.group(1))
            if not actual_ship:
                continue

            if actual_ship > latest_shipment:
                discrepancies.append({
                    "type": "LATE_SHIPMENT",
                    "severity": "CRITICAL",
                    "message": f"Shipment date ({actual_ship.strftime('%Y-%m-%d')}) exceeds LC latest shipment deadline ({latest_shipment.strftime('%Y-%m-%d')})",
                    "source_documents": [lc["filename"], bol["filename"]],
                    "resolution": {
                        "actions": ["REQUEST_AMENDMENT"],
                        "explanation": "Goods were shipped after the LC's latest allowed shipment date. LC amendment required."
                    }
                })
            else:
                days_remaining = (latest_shipment - actual_ship).days
                if days_remaining <= 7:
                    discrepancies.append({
                        "type": "SHIPMENT_DEADLINE_CLOSE",
                        "severity": "MEDIUM",
                        "message": f"Shipment date ({actual_ship.strftime('%Y-%m-%d')}) is only {days_remaining} day(s) before LC deadline ({latest_shipment.strftime('%Y-%m-%d')})",
                        "source_documents": [lc["filename"], bol["filename"]],
                        "resolution": {
                            "actions": ["REQUEST_CLARIFICATION"],
                            "explanation": "Shipment was made close to the LC deadline. Ensure document presentation is timely."
                        }
                    })

    return discrepancies


# ================================
# INCOTERMS CONSISTENCY
# ================================

INCOTERMS = ["EXW", "FCA", "CPT", "CIP", "DAP", "DPU", "DDP", "FAS", "FOB", "CFR", "CIF"]


def _extract_incoterms(text: str) -> List[str]:
    """Extract incoterms from document text (case-insensitive, word-boundary safe)."""
    found = []
    for term in INCOTERMS:
        # Case-insensitive search with word boundaries (no letters/numbers adjacent)
        if re.search(rf'(?<![A-Za-z0-9/]){term}(?![A-Za-z0-9/])', text, re.IGNORECASE):
            found.append(term.upper())
    return list(set(found))


def detect_incoterms_consistency(docs: List[Dict]) -> List[Dict]:
    """Check if incoterms are consistent across LC, Invoice, and PO."""
    discrepancies = []
    incoterms_by_doc = {}
    for doc in docs:
        terms = _extract_incoterms(doc.get("text", ""))
        if terms:
            incoterms_by_doc[doc["type"]] = {"terms": terms, "filename": doc["filename"]}

    if len(incoterms_by_doc) < 2:
        return discrepancies

    all_terms = set()
    for info in incoterms_by_doc.values():
        all_terms.update(info["terms"])

    if len(all_terms) > 1:
        detail = ", ".join(f"{dt}: {', '.join(info['terms'])}" for dt, info in sorted(incoterms_by_doc.items()))
        discrepancies.append({
            "type": "INCOTERMS_MISMATCH",
            "severity": "HIGH",
            "message": f"Inconsistent Incoterms across documents — {detail}",
            "source_documents": [info["filename"] for info in incoterms_by_doc.values()],
            "resolution": {
                "actions": ["REQUEST_CLARIFICATION", "REQUEST_AMENDMENT"],
                "explanation": "Incoterms determine responsibility for shipping, insurance, and risk. They must be consistent across all documents."
            }
        })

    return discrepancies


# ================================
# REQUIRED DOCUMENTS CHECK
# ================================

def detect_required_documents(docs: List[Dict]) -> List[Dict]:
    """Check if LC-required documents have been provided in the upload."""
    discrepancies = []
    lcs = [d for d in docs if d["type"] == "LC"]
    if not lcs:
        return discrepancies

    uploaded_types = {d["type"] for d in docs}
    uploaded_text_all = " ".join(d.get("text", "").lower() for d in docs)

    # Map of LC keywords to what we can verify
    required_doc_checks = [
        ("commercial invoice", "INVOICE", "Commercial Invoice"),
        ("bill of lading", "BOL", "Bill of Lading"),
        ("packing list", None, "Packing List"),
        ("certificate of origin", None, "Certificate of Origin"),
        ("inspection certificate", None, "Inspection Certificate"),
        ("insurance certificate", None, "Insurance Certificate"),
    ]

    for lc in lcs:
        lc_text = lc.get("text", "").lower()

        for keyword, doc_type, display_name in required_doc_checks:
            if keyword in lc_text:
                # Check if document type is uploaded
                if doc_type and doc_type in uploaded_types:
                    continue  # Present
                elif doc_type is None:
                    # For docs we can't classify by type, check if any uploaded text mentions it
                    if keyword in uploaded_text_all:
                        continue
                # Not found
                if doc_type and doc_type not in uploaded_types:
                    discrepancies.append({
                        "type": "MISSING_REQUIRED_DOCUMENT",
                        "severity": "HIGH",
                        "message": f"LC requires '{display_name}' but it was not found in uploaded documents",
                        "source_documents": [lc["filename"]],
                        "resolution": {
                            "actions": ["REQUEST_DOCUMENT"],
                            "explanation": f"The LC specifies that a {display_name} must be presented. Please upload this document."
                        }
                    })
                elif doc_type is None:
                    discrepancies.append({
                        "type": "MISSING_REQUIRED_DOCUMENT",
                        "severity": "MEDIUM",
                        "message": f"LC requires '{display_name}' — not detected among uploaded documents",
                        "source_documents": [lc["filename"]],
                        "resolution": {
                            "actions": ["REQUEST_DOCUMENT"],
                            "explanation": f"A {display_name} is required by the LC. Ensure it is included in the document set."
                        }
                    })

    return discrepancies


# ================================
# WEIGHT MISMATCH DETECTION
# ================================

def detect_weight_mismatches(docs: List[Dict]) -> List[Dict]:
    """Detect weight inconsistencies across documents with tolerance band."""
    discrepancies = []
    weight_re = re.compile(r'(?:total\s+)?(?:gross\s+)?weight\s*[:\-–]?\s*([\d,]+(?:\.\d+)?)\s*(kg|kgs|mt|tonnes|lbs)', re.IGNORECASE)

    weights_by_doc = {}
    for doc in docs:
        text = doc.get("text", "")
        matches = weight_re.findall(text)
        if matches:
            for val_str, unit in matches:
                try:
                    w = float(val_str.replace(",", ""))
                    unit_norm = unit.lower().rstrip("s")
                    weights_by_doc.setdefault(unit_norm, []).append({
                        "value": w, "filename": doc["filename"], "doc_type": doc["type"]
                    })
                except ValueError:
                    pass

    for unit, entries in weights_by_doc.items():
        if len(entries) < 2:
            continue
        values = [e["value"] for e in entries]
        min_v, max_v = min(values), max(values)
        if min_v > 0 and abs(max_v - min_v) > 0.01:
            pct = ((max_v - min_v) / min_v) * 100
            diff = abs(max_v - min_v)
            if pct <= 1.5:
                discrepancies.append({
                    "type": "WEIGHT_MISMATCH",
                    "severity": "LOW",
                    "message": f"Total weight ({max_v:,.0f}{unit}) differs from expected weight ({min_v:,.0f}{unit}) by {diff:,.0f}{unit}, which is a minor rounding difference.",
                    "source_documents": [e["filename"] for e in entries],
                    "resolution": {
                        "actions": ["REQUEST_CLARIFICATION"],
                        "explanation": f"Weight varies by {pct:.1f}% across documents, within acceptable tolerance."
                    }
                })
            else:
                discrepancies.append({
                    "type": "WEIGHT_MISMATCH",
                    "severity": "HIGH",
                    "message": f"Weight mismatch: {max_v:,.0f}{unit} vs {min_v:,.0f}{unit} ({pct:.1f}% variance)",
                    "source_documents": [e["filename"] for e in entries],
                    "resolution": {
                        "actions": ["REQUEST_CLARIFICATION", "REQUEST_AMENDMENT"],
                        "explanation": f"Significant weight discrepancy of {pct:.1f}% detected across documents."
                    }
                })

    return discrepancies


# ================================
# FREIGHT MISMATCH DETECTION
# ================================

def detect_freight_mismatches(docs: List[Dict]) -> List[Dict]:
    """Detect freight/shipping charge inconsistencies across Invoice and PO."""
    discrepancies = []
    freight_re = re.compile(r'(?:freight|shipping)\s*(?:charge|cost|fee)?s?\s*[:\-–]?\s*[\$€£₹]?([\d,]+(?:\.\d{2})?)', re.IGNORECASE)

    freight_by_doc = {}
    for doc in docs:
        if doc["type"] not in ("INVOICE", "PO"):
            continue
        text = doc.get("text", "")
        matches = freight_re.findall(text)
        if matches:
            try:
                val = float(matches[0].replace(",", ""))
                freight_by_doc[doc["type"]] = {"value": val, "filename": doc["filename"]}
            except ValueError:
                pass

    if "INVOICE" in freight_by_doc and "PO" in freight_by_doc:
        inv_f = freight_by_doc["INVOICE"]["value"]
        po_f = freight_by_doc["PO"]["value"]
        if abs(inv_f - po_f) > 0.01:
            diff = abs(inv_f - po_f)
            pct = (diff / po_f) * 100 if po_f > 0 else 0
            if pct <= 1.5:
                discrepancies.append({
                    "type": "FREIGHT_MISMATCH",
                    "severity": "LOW",
                    "message": f"Freight charge (${inv_f:,.2f}) differs from PO estimate (~${po_f:,.2f}) by ${diff:,.2f}, but is within the 1.5% tolerance band.",
                    "source_documents": [freight_by_doc["INVOICE"]["filename"], freight_by_doc["PO"]["filename"]],
                    "resolution": {
                        "actions": ["REQUEST_CLARIFICATION"],
                        "explanation": "Freight charges differ slightly between Invoice and PO, within acceptable tolerance."
                    }
                })
            else:
                discrepancies.append({
                    "type": "FREIGHT_MISMATCH",
                    "severity": "HIGH",
                    "message": f"Freight charge (${inv_f:,.2f}) differs significantly from PO estimate (${po_f:,.2f}). Variance: ${diff:,.2f} ({pct:.1f}%)",
                    "source_documents": [freight_by_doc["INVOICE"]["filename"], freight_by_doc["PO"]["filename"]],
                    "resolution": {
                        "actions": ["REQUEST_CLARIFICATION", "REQUEST_AMENDMENT"],
                        "explanation": "Freight charges differ significantly between Invoice and PO."
                    }
                })

    return discrepancies


def detect_goods_mismatch(docs: List[Dict]) -> List[Dict]:
    """Compare product descriptions and HS codes between PO and Invoice."""
    discrepancies = []
    pos = [d for d in docs if d["type"] == "PO"]
    invoices = [d for d in docs if d["type"] == "INVOICE"]

    if not pos or not invoices:
        return discrepancies

    for po in pos:
        po_desc = po.get("fields", {}).get("description")
        po_hs = po.get("fields", {}).get("hs_code")
        
        for inv in invoices:
            inv_desc = inv.get("fields", {}).get("description")
            inv_hs = inv.get("fields", {}).get("hs_code")

            # 1. Compare Descriptions (Fuzzy)
            if po_desc and inv_desc:
                # High similarity threshold (85) to avoid false positives on minor wording diffs
                sim = fuzz.token_sort_ratio(po_desc.lower(), inv_desc.lower())
                if sim < 75:
                    # Capture locations
                    locations = {}
                    loc_po = po.get("locations", {}).get("description")
                    if loc_po: locations[po["filename"]] = loc_po
                    loc_inv = inv.get("locations", {}).get("description")
                    if loc_inv: locations[inv["filename"]] = loc_inv

                    discrepancies.append({
                        "type": "GOODS_DESCRIPTION_MISMATCH",
                        "severity": "CRITICAL",
                        "message": f"Goods description mismatch — PO: '{po_desc}' vs Invoice: '{inv_desc}'",
                        "source_documents": [po["filename"], inv["filename"]],
                        "locations": locations,
                        "resolution": {
                            "actions": ["REQUEST_CLARIFICATION", "REQUEST_AMENDMENT"],
                            "explanation": "Product descriptions differ significantly between the Purchase Order and Invoice."
                        }
                    })

            # 2. Compare HS Codes (Normalized)
            if po_hs and inv_hs:
                # Normalize by removing non-numeric characters (except decimals)
                norm_po_hs = "".join(c for c in str(po_hs) if c.isdigit() or c == ".")
                norm_inv_hs = "".join(c for c in str(inv_hs) if c.isdigit() or c == ".")
                
                # Compare first 4-6 digits as they usually represent the same category
                if norm_po_hs != norm_inv_hs:
                    discrepancies.append({
                        "type": "HS_CODE_MISMATCH",
                        "severity": "HIGH",
                        "message": f"HS Code mismatch — PO: '{po_hs}' vs Invoice: '{inv_hs}'",
                        "source_documents": [po["filename"], inv["filename"]],
                        "resolution": {
                            "actions": ["REQUEST_CLARIFICATION", "REQUEST_AMENDMENT"],
                            "explanation": "Harmonized System (HS) codes do not match. This could lead to customs delays or incorrect duties."
                        }
                    })

    return discrepancies


# ================================
# MAIN ENGINE
# ================================

def run_comprehensive_discrepancy_detection(docs: List[Dict], enabled_checks: List[str] = None) -> List[Dict]:
    """
    Run all discrepancy detection checks, or only those specified in enabled_checks.
    Returns: List of discrepancy dictionaries
    """
    all_discrepancies = []

    # Map readable IDs to their detector functions
    CHECK_MAP = {
        "CURRENCY_MISMATCH": detect_currency_mismatches,
        "DATE_MISMATCH": detect_date_mismatches,
        "PARTY_MISMATCH": detect_party_mismatches,
        "QUANTITY_MISMATCH": detect_quantity_mismatches,
        "COMPLIANCE_VIOLATION": detect_compliance_violations,
        "AMOUNT_MISMATCH": detect_amount_mismatches,
        "GOODS_MISMATCH": detect_goods_mismatch,
        "LINE_ITEM_MISMATCH": detect_line_item_mismatches,
        "UNAUTHORIZED_CHARGES": detect_unauthorized_charges,
        "TIMELINE_INCONSISTENCY": detect_timeline_inconsistencies,
        "PORT_CONSISTENCY": detect_port_consistency,
        "CROSS_REFERENCE": detect_cross_reference_issues,
        "LC_CONDITION": detect_lc_condition_violations,
        "LATE_SHIPMENT": detect_late_shipment,
        "INCOTERMS": detect_incoterms_consistency,
        "REQUIRED_DOCUMENTS": detect_required_documents,
        "WEIGHT_MISMATCH": detect_weight_mismatches,
        "FREIGHT_MISMATCH": detect_freight_mismatches,
    }

    for check_id, detector_fn in CHECK_MAP.items():
        # If no filter provided, run everything. Otherwise check if enabled.
        if enabled_checks is None or check_id in enabled_checks:
            try:
                results = detector_fn(docs)
                if results:
                    all_discrepancies.extend(results)
            except Exception as e:
                print(f"[ENGINE ERROR] Failed running {check_id}: {str(e)}")

    # Sort by severity (CRITICAL > HIGH > MEDIUM > LOW)
    severity_order = {"CRITICAL": 0, "HIGH": 1, "MEDIUM": 2, "LOW": 3}
    all_discrepancies.sort(
        key=lambda x: severity_order.get(x.get("severity", "LOW"), 3)
    )

    return all_discrepancies

