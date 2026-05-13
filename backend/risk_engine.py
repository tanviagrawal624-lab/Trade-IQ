def compute_risk(violations, comparisons, semantic_matches):

    score = 0

    for v in violations:
        if v["severity"] == "critical":
            score += 0.5

    for c in comparisons:
        if c["severity"] == "critical":
            score += 0.4
        elif c["severity"] == "high":
            score += 0.25

    for m in semantic_matches:
        if m["similarity"] < 0.70:
            score += 0.15

    if score > 1:
        score = 1

    if score >= 0.7:
        lane = "RED"
    elif score >= 0.35:
        lane = "YELLOW"
    else:
        lane = "GREEN"

    confidence = round(1 - score, 2)

    return {
        "risk_score": round(score,2),
        "lane": lane,
        "confidence_score": confidence
    }