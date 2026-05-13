import os
import json
import ssl
import time
import random
import urllib.request
import urllib.error

try:
    from dotenv import load_dotenv
    load_dotenv(os.path.join(os.path.dirname(os.path.abspath(__file__)), ".env"))
except ImportError:
    pass

# ── SSL context (fixes macOS Python cert issues) ──
try:
    import certifi
    _SSL_CTX = ssl.create_default_context(cafile=certifi.where())
except ImportError:
    _SSL_CTX = ssl.create_default_context()

GROQ_API_KEY = os.getenv("GROQ_API_KEY", "")
GROQ_MODEL = os.getenv("GROQ_MODEL", "llama-3.3-70b-versatile").strip()
GROQ_TIMEOUT = int(os.getenv("GROQ_TIMEOUT", "15"))
GROQ_URL = "https://api.groq.com/openai/v1/chat/completions"


def llm_available():
    return bool(GROQ_API_KEY)


def run_groq(prompt, max_tokens=2048, force_json=False, retries=2):
    if not llm_available():
        return ""
    
    payload = {
        "model": GROQ_MODEL,
        "messages": [{"role": "user", "content": prompt}],
        "max_tokens": max_tokens,
        "temperature": 0,
        "seed": 42,
    }
    
    if force_json:
        payload["response_format"] = {"type": "json_object"}
        
    body = json.dumps(payload).encode()
    req = urllib.request.Request(
        GROQ_URL,
        data=body,
        headers={
            "Authorization": f"Bearer {GROQ_API_KEY}",
            "Content-Type": "application/json",
            "User-Agent": "TradeDocIntelligence/1.0",
            "Accept": "application/json",
        },
        method="POST",
    )
    
    for attempt in range(retries):
        try:
            with urllib.request.urlopen(req, timeout=GROQ_TIMEOUT, context=_SSL_CTX) as resp:
                data = json.loads(resp.read().decode())
                return data["choices"][0]["message"]["content"]
        except urllib.error.HTTPError as he:
            if he.code in [429, 502, 503, 504]:
                # Short fixed wait instead of exponential backoff to avoid blocking
                wait = 1.0 + random.random()
                print(f"[Groq ratelimit/error {he.code}] Waiting {wait:.1f}s...")
                time.sleep(wait)
                continue
            print(f"[Groq HTTP error] {he}")
            break
        except Exception as e:
            if attempt < retries - 1:
                wait = 1.0 + random.random()
                print(f"[Groq error] {e}. Retrying in {wait:.1f}s...")
                time.sleep(wait)
            else:
                print(f"[Groq error] {e}. All {retries} attempts failed.")
            continue
            
    return ""


def llm_dynamic_discrepancy_filter(rule_discrepancies, extracted_docs, single_file_mode=False):
    """Dynamic LLM discrepancy analyzer that acts as a filter over rule-based findings."""
    if not llm_available():
        return rule_discrepancies

    def _extract_discrepancy_list(output: str):
        """Best-effort JSON extraction from model output text."""
        if not output:
            return None

        # Prefer explicit array outputs: [...]
        start = output.find("[")
        end = output.rfind("]")
        if start != -1 and end != -1 and end > start:
            try:
                data = json.loads(output[start : end + 1])
                if isinstance(data, list):
                    return data
            except Exception:
                pass

        # Fallback: maybe the model returned an object containing a list.
        start = output.find("{")
        end = output.rfind("}")
        if start != -1 and end != -1 and end > start:
            try:
                obj = json.loads(output[start : end + 1])
                if isinstance(obj, dict):
                    for key in ("discrepancies", "results", "data", "items"):
                        v = obj.get(key)
                        if isinstance(v, list):
                            return v
            except Exception:
                pass

        return None

    # Build document context for AI
    doc_ctx = []
    for doc in extracted_docs:
        snippet = doc.get("text", "")[:4000] # Use a large chunk for context
        doc_ctx.append(
            f"--- Document: {doc.get('type', 'UNKNOWN')} (File: {doc.get('filename', '')}) ---\n"
            f"Fields Extracted by rules: {json.dumps(doc.get('fields', {}))}\n"
            f"Text snippet:\n{snippet}"
        )
    doc_text = "\n\n".join(doc_ctx)

    # Pre-format rule-based discrepancies (Include locations so AI can preserve them)
    findings_prompt = json.dumps([{
        "type": d.get("type", ""),
        "severity": d.get("severity", ""),
        "message": d.get("message", ""),
        "locations": d.get("locations", {})
    } for d in rule_discrepancies], indent=2)

    if single_file_mode:
        instructions = (
            "1. Examine the RULE-BASED DISCREPANCIES. If a discrepancy is a FALSE POSITIVE (e.g., matching text incorrectly flagged), completely DISCARD IT.\n"
            "2. DO NOT invent or add any new discrepancies. Only analyze the single document provided.\n"
            "3. Your output must be SURGICAL: only provide the most accurate, high-confidence findings.\n"
            "4. For each valid discrepancy, provide a concise 'message' and preserve 'locations' if present."
        )
    else:
        instructions = (
            "1. Examine the RULE-BASED DISCREPANCIES. Many are rigid or strict false positives. If a discrepancy is a FALSE POSITIVE, completely DISCARD IT.\n"
            "2. Cross-reference the uploaded DOCUMENTS natively. Detect ANY OTHER true trade discrepancies (amounts, dates, structural UCP600 compliance). ADD perfectly accurate true discrepancies.\n"
            "3. CORRECT LABELS: If the Rule-Based draft misidentified a document type (e.g., called a Purchase Order an LC), you MUST correct the label in your final 'message' to reflect the actual document content.\n"
            "4. Your output must be clean and surgical. Do not include 'Initial Draft' artifacts or notes. Only the final, verified list of discrepancies."
        )

    prompt = f"""You are an elite Trade Finance AI. Your objective is to output the PERFECT list of discrepancies for this transaction.

DOCUMENTS:
{doc_text}

RULE-BASED DISCREPANCIES (Initial Draft):
{findings_prompt}

INSTRUCTIONS:
{instructions}

OUTPUT FORMAT:
Return ONLY a JSON object containing a 'discrepancies' array. No markdown, no extra text. It must strictly match this schema:
{{
  "discrepancies": [
    {{
      "type": "STRING (e.g., AMOUNT_MISMATCH)",
      "severity": "CRITICAL / HIGH / MEDIUM / LOW",
      "message": "Clear explanation of the discrepancy",
      "source_documents": ["filename1.pdf"],
      "locations": {{ "filename1.pdf": [ymin, xmin, ymax, xmax] }},
      "resolution": {{
        "actions": ["REQUEST_AMENDMENT", "REQUEST_CLARIFICATION", "etc"],
        "explanation": "Detailed step to resolve"
      }},
      "llm_analysis": {{
        "root_cause": "Why this mismatch occurred",
        "business_impact": "Impact on transaction",
        "recommended_action": "Targeted advice",
        "urgency": "HIGH / MEDIUM / LOW"
      }}
    }}
  ]
}}

JSON:"""

    output = run_groq(prompt, max_tokens=4000, force_json=True)
    if not output:
        return rule_discrepancies

    try:
        final_discs = _extract_discrepancy_list(output)
        if isinstance(final_discs, list):
            # Keep only structured dict discrepancies
            return [d for d in final_discs if isinstance(d, dict)]
    except Exception:
        # On any parse failure, fall back to deterministic rule-based findings.
        pass

    return rule_discrepancies