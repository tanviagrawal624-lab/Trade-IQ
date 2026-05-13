def generate_mt707(po_total, inv_total, violations):
    text = []
    text.append(":27:1/1")
    text.append(":23:AMENDMENT")
    text.append(":79:")
    text.append("Amendment required due to discrepancies.")

    text.append(f"PO Total: {po_total}")
    text.append(f"Invoice Total: {inv_total}")

    for v in violations:
        text.append(f"- {v.get('message', v.get('msg', 'Unknown discrepancy'))}")

    return "\n".join(text)