def run_ucp600_checks(docs):
    violations = []

    types = [d["type"] for d in docs]
    if "PO" not in types:
        violations.append({"rule":"DOC01","severity":"critical","msg":"Missing PO"})
    if "INVOICE" not in types:
        violations.append({"rule":"DOC02","severity":"critical","msg":"Missing Invoice"})

    return violations