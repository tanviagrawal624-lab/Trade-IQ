from rapidfuzz import fuzz


def normalize_text(text: str) -> str:
    if not text:
        return ""
    return " ".join(text.lower().split())


def semantic_compare_documents(text1: str, text2: str) -> float:
    """
    Returns document-level semantic similarity score (0 to 1)
    """
    if not text1 or not text2:
        return 0.0

    text1 = normalize_text(text1)
    text2 = normalize_text(text2)

    # Limit length to prevent heavy processing
    text1 = text1[:5000]
    text2 = text2[:5000]

    score = fuzz.token_set_ratio(text1, text2)
    return round(score / 100, 3)


def line_level_semantic_match(text1: str, text2: str, threshold: int = 80):
    """
    Returns list of similar line pairs above threshold
    """
    if not text1 or not text2:
        return []

    lines1 = [normalize_text(l) for l in text1.split("\n") if len(l.strip()) > 5]
    lines2 = [normalize_text(l) for l in text2.split("\n") if len(l.strip()) > 5]

    matches = []

    for l1 in lines1[:100]:  # limit for performance
        best_score = 0
        best_match = None

        for l2 in lines2[:100]:
            score = fuzz.token_set_ratio(l1, l2)
            if score > best_score:
                best_score = score
                best_match = l2

        if best_score >= threshold:
            matches.append({
                "line_1": l1,
                "line_2": best_match,
                "similarity": best_score
            })

    return matches