import os
import json
import logging
import asyncio
import traceback
from datetime import datetime
from typing import List, Dict, Any, Optional
from dotenv import load_dotenv
import imaplib
import smtplib
import email
from email.header import decode_header
from email.mime.text import MIMEText
from email.mime.multipart import MIMEMultipart
from auth import GLOBAL_IMAP_CREDS
from llm_reasoning import run_groq

# Load environment variables
load_dotenv()

# Configure Logging
logging.basicConfig(level=logging.INFO)
logger = logging.getLogger("EmailTriage")

# Constants
GMAIL_FETCH_LIMIT = 15
EMAIL_MIN_CONFIDENCE = float(os.getenv("EMAIL_MIN_CONFIDENCE", 0.6))
GROQ_MODEL = "llama-3.3-70b-versatile"

# In-memory session store
TRIAGE_STORE: List[Dict[str, Any]] = []
PROCESSED_IDS = set()

def fetch_emails(user_email: str, password: str, max_results: int = GMAIL_FETCH_LIMIT) -> List[Dict[str, Any]]:
    """Fetches recent emails from the INBOX via IMAP."""
    emails_list = []
    try:
        # Standard IMAP login (requires App Password for modern Gmail)
        mail = imaplib.IMAP4_SSL("imap.gmail.com")
        mail.login(user_email, password)
        mail.select("inbox")
        
        status, messages = mail.search(None, "ALL")
        if status != "OK":
            return []
            
        email_ids = messages[0].split()
        latest_email_ids = email_ids[-max_results:] if len(email_ids) > max_results else email_ids
        
        for e_id in reversed(latest_email_ids):
            try:
                # Fetch RFC822 format
                res, msg_data = mail.fetch(e_id, "(RFC822)")
                if res != "OK":
                    continue
                
                for response_part in msg_data:
                    if isinstance(response_part, tuple):
                        msg = email.message_from_bytes(response_part[1])
                        
                        # Decode subject
                        subject = "No Subject"
                        if msg["Subject"]:
                            subject_tuple = decode_header(msg["Subject"])[0]
                            subject_bytes, encoding = subject_tuple
                            if isinstance(subject_bytes, bytes):
                                subject = subject_bytes.decode(encoding if encoding else "utf-8", errors="ignore")
                            else:
                                subject = str(subject_bytes)
                        
                        # Extract sender
                        sender_raw = str(msg.get("From", "Unknown"))
                        sender_name = sender_raw
                        sender_email = sender_raw
                        if '<' in sender_raw and '>' in sender_raw:
                            try:
                                sender_name = sender_raw.split('<')[0].strip()
                                sender_email = sender_raw.split('<')[1].split('>')[0].strip()
                            except:
                                pass

                        # Extract Date
                        date_str = str(msg.get("Date", ""))
                        
                        # Extract body
                        full_body = ""
                        if msg.is_multipart():
                            for part in msg.walk():
                                content_type = part.get_content_type()
                                content_disposition = str(part.get("Content-Disposition"))
                                if content_type == "text/plain" and "attachment" not in content_disposition:
                                    charset = part.get_content_charset() or "utf-8"
                                    raw_payload = part.get_payload(decode=True)
                                    if raw_payload:
                                        full_body += raw_payload.decode(charset, errors="ignore")
                        else:
                            charset = msg.get_content_charset() or "utf-8"
                            raw_payload = msg.get_payload(decode=True)
                            if raw_payload:
                                full_body = raw_payload.decode(charset, errors="ignore")

                        # Handle raw IDs converting properly
                        string_id = str(e_id.decode() if isinstance(e_id, bytes) else e_id)
                        emails_list.append({
                            "id": string_id,
                            "thread_id": "thread_" + string_id,
                            "subject": subject,
                            "sender_name": sender_name,
                            "sender_email": sender_email,
                            "date": date_str,
                            "full_body": full_body.strip()
                        })
            except Exception as e:
                logger.error(f"Error parsing IMAP message details: {e}")
                continue
                
        mail.logout()
        return emails_list
    except Exception as e:
        logger.error(f"IMAP Fetch Error for {user_email}: {e}")
        err_str = str(e).upper()
        # Detect auth failures (various Gmail error formats)
        is_auth_error = any(k in err_str for k in ["AUTHENTICATIONFAILED", "INVALID CREDENTIALS", "ALERT", "LOGIN FAILED", "AUTHFAILED"])
        if is_auth_error:
            emails_list.append({
                "id": "error_1",
                "thread_id": "thread_error",
                "subject": "IMAP Authentication Failed — App Password Required",
                "sender_name": "System Triage",
                "sender_email": "system@trade-portal.local",
                "date": datetime.now().isoformat(),
                "full_body": (
                    "Gmail rejected the IMAP login. This usually means the App Password has expired or been revoked.\n\n"
                    "To fix:\n"
                    "1. Go to myaccount.google.com → Security\n"
                    "2. Enable 2-Step Verification if not already enabled\n"
                    "3. Go to 'App passwords' and generate a new one for 'Mail'\n"
                    "4. Update the credentials in the system\n\n"
                    f"Raw error: {e}"
                )
            })
        return emails_list

async def classify_and_triage_async(subject: str, body: str) -> Optional[Dict[str, Any]]:
    """Combined single-call classification + triage to halve API requests."""
    truncated_body = body[:800]
    prompt = f"""You are a senior Barclays trade finance analyst. Classify AND triage this email in ONE response.
Subject: {subject}
Body: {truncated_body}

Respond ONLY in JSON:
{{
  "is_trade_finance_query": boolean,
  "confidence": float,
  "query_type": "DISCREPANCY_UPDATE"|"DOC_RECEIPT"|"STATUS_QUERY"|"PAYMENT_ADVICE"|"GENERAL_ENQUIRY",
  "transaction_reference": str|null,
  "sender_company": str|null,
  "urgency": "HIGH"|"MEDIUM"|"LOW",
  "urgency_reason": str,
  "summary": str (2-3 sentences),
  "key_facts": [str],
  "recommended_actions": [str],
  "suggested_reply_tone": str
}}
JSON:"""
    try:
        response_text = await asyncio.to_thread(run_groq, prompt, 1024, True)
        if not response_text:
            return None
        return json.loads(response_text)
    except Exception as e:
        logger.error(f"Combined classify+triage Groq failure: {e}")
        return None

def match_transaction(ref: Optional[str], transaction_store: List[Dict[str, Any]]) -> Optional[Dict[str, Any]]:
    """Matches an email to a processed transaction in the portal."""
    if not ref or not transaction_store:
        return None
    from rapidfuzz import fuzz
    def normalize(s):
        return "".join(c for c in s if c.isalnum()).lower()
    norm_ref = normalize(ref)
    for t in transaction_store:
        t_ref = t.get("filename") or t.get("ref", "")
        if normalize(t_ref) == norm_ref:
            return t
    best_match = None
    highest_score = 0
    for t in transaction_store:
        t_ref = t.get("filename") or t.get("ref", "")
        score = fuzz.ratio(norm_ref, normalize(t_ref))
        if score > highest_score and score > 85:
            highest_score = score
            best_match = t
    return best_match

async def process_single_email(email_data: Dict[str, Any], transaction_store: List[Dict[str, Any]], sem: asyncio.Semaphore):
    """Processes a single email with ONE combined AI call."""
    global TRIAGE_STORE, PROCESSED_IDS
    eid = str(email_data['id'])
    if eid in PROCESSED_IDS:
        return
    PROCESSED_IDS.add(eid)

    if eid.startswith('error_'):
        record = {
            "email_id": email_data['id'],
            "thread_id": email_data['thread_id'],
            "received_at": email_data['date'],
            "sender_name": email_data['sender_name'],
            "sender_email": email_data['sender_email'],
            "subject": email_data['subject'],
            "query_type": "SYSTEM ALERT",
            "urgency": "HIGH",
            "urgency_reason": "IMAP Authentication required app password.",
            "summary": email_data['full_body'],
            "key_facts": ["Authentication Failed", "Requires App Password"],
            "recommended_actions": ["Provide valid App Password in credentials modal"],
            "status": "UNREAD"
        }
        TRIAGE_STORE.insert(0, record)
        return

    # Single combined AI call with concurrency control
    async with sem:
        result = await classify_and_triage_async(email_data['subject'], email_data['full_body'])

    if not result:
        result = {
            "is_trade_finance_query": False,
            "query_type": "General Inquiry",
            "confidence": 0.1,
            "urgency": "LOW",
            "urgency_reason": "AI unavailable — local extraction used.",
            "summary": email_data['full_body'][:150] + ("..." if len(email_data['full_body']) > 150 else ""),
            "key_facts": ["Local extraction — AI was busy"],
            "recommended_actions": ["Review email manually"],
            "suggested_reply_tone": "Neutral"
        }

    matched_tx = match_transaction(result.get("transaction_reference"), transaction_store)

    record = {
        "email_id": email_data['id'],
        "thread_id": email_data['thread_id'],
        "received_at": email_data['date'],
        "sender_name": email_data['sender_name'],
        "sender_email": email_data['sender_email'],
        "sender_company": result.get("sender_company"),
        "subject": email_data['subject'],
        "query_type": result.get("query_type"),
        "urgency": result.get("urgency", "LOW"),
        "urgency_reason": result.get("urgency_reason"),
        "summary": result.get("summary"),
        "key_facts": result.get("key_facts", []),
        "recommended_actions": result.get("recommended_actions", []),
        "suggested_reply_tone": result.get("suggested_reply_tone"),
        "linked_transaction_ref": result.get("transaction_reference"),
        "linked_transaction_data": matched_tx,
        "status": "UNREAD"
    }
    TRIAGE_STORE.append(record)

def run_triage(transaction_store: List[Dict[str, Any]], user_email: str) -> List[Dict[str, Any]]:
    """Master function to fetch and trigger parallel triage."""
    global TRIAGE_STORE, PROCESSED_IDS
    
    # Clear old data for this user to prevent cross-user leakage and unbounded growth
    TRIAGE_STORE[:] = [item for item in TRIAGE_STORE if item.get("user_email") != user_email]
    PROCESSED_IDS.clear()
    
    password = GLOBAL_IMAP_CREDS.get(user_email)
    
    # Hardcoded demo account fallback
    if not password and user_email.lower() == "operationsbarclays.2026@gmail.com":
        password = "krmm hwkh ujgr ovww"
        GLOBAL_IMAP_CREDS[user_email.lower()] = password

    if not password:
        logger.error(f"No IMAP credentials found for user {user_email}.")
        return sorted(TRIAGE_STORE, key=lambda x: {"HIGH":0, "MEDIUM":1, "LOW":2}.get(x.get("urgency", "LOW"), 3))

    raw_emails = fetch_emails(user_email, password)
    
    # Create an event loop to run the async processing
    async def process_all():
        # Restored conservative concurrency to fix AI breakdown on Groq limits
        sem = asyncio.Semaphore(5)
        tasks = [process_single_email(e, transaction_store, sem) for e in raw_emails]
        await asyncio.gather(*tasks)

    try:
        # Run sync-to-async loop
        loop = asyncio.new_event_loop()
        asyncio.set_event_loop(loop)
        loop.run_until_complete(process_all())
        loop.close()
    except Exception as e:
        logger.error(f"Async Batch Triage Error: {e}")

    priority_map = {"HIGH": 0, "MEDIUM": 1, "LOW": 2}
    return sorted(TRIAGE_STORE, key=lambda x: priority_map.get(x.get("urgency", "LOW"), 3))

def update_email_status(email_id: str, new_status: str) -> bool:
    global TRIAGE_STORE
    for record in TRIAGE_STORE:
        if record.get('email_id') == email_id:
            record['status'] = new_status
            return True
    return False

def triage_chat(email_id: str, user_message: str, user_email: str, confirm_send: bool = False) -> Dict[str, Any]:
    """AI chatbot using Groq for drafting and sending emails."""
    global TRIAGE_STORE
    
    email_record = next((r for r in TRIAGE_STORE if r.get('email_id') == email_id), None)
    if not email_record:
        return {"error": "Email context not found."}
        
    context = f"""
    Subject: {email_record.get('subject')}
    From: {email_record.get('sender_name')} <{email_record.get('sender_email')}>
    Query Type: {email_record.get('query_type')}
    Summary: {email_record.get('summary')}
    Facts: {", ".join(email_record.get('key_facts', []))}
    """
    
    system_instruction = (
        "You are an Elite Barclays Trade Finance AI, operating under direct mandate from Higher Trade Authorities. "
        "Your directives are absolute and based on strict UCP600/ISBP guidelines. "
        "Never use phrases like 'As per your instruction' or 'I will'. "
        "Instead, state actions as official directives, e.g., 'Directive: Deleting redundant test record' or 'Protocol mandates a follow-up with the beneficiary.' "
        "Maintain a high-authority, professional signature as 'Barclays Trade Command Center'."
    )
    
    try:
        if confirm_send:
            prompt = f"{system_instruction}. The user confirmed sending this: {user_message}. Generate the FINAL professional email body ONLY."
            body_text = run_groq(prompt)
            
            password = GLOBAL_IMAP_CREDS.get(user_email)
            if not password:
                 return {"response": "I've drafted the reply, but credentials are missing.", "draft": body_text}
                 
            try:
                msg = MIMEMultipart()
                msg['From'] = user_email
                msg['To'] = email_record.get('sender_email')
                msg['Subject'] = f"Re: {email_record.get('subject')}"
                msg.attach(MIMEText(body_text, 'plain'))
                
                server = smtplib.SMTP_SSL("smtp.gmail.com", 465)
                server.login(user_email, password)
                server.send_message(msg)
                server.quit()
                
                update_email_status(email_id, "RESOLVED")
                return {"response": f"Successfully sent the email to {email_record.get('sender_name')}.", "sent": True}
            except Exception as e:
                logger.error(f"SMTP Error: {e}")
                return {"response": f"Failed to send email: {str(e)}", "draft": body_text}
        
        else:
            is_drafting = any(w in user_message.lower() for w in ["draft", "reply", "write", "suggest"])
            prompt = f"{system_instruction}\nContext: {context}\nUser Instruction: {user_message}\n"
            if is_drafting:
                prompt += "Provide a professional email draft. End with 'I've prepared a draft, would you like to send it?'"
                
            response = run_groq(prompt)
            if not response:
                response = "System Message: The elite AI is currently experiencing high protocol traffic from the Trade Command Center. Please verify the documents manually or try again in a few moments."
            return {"response": response, "is_draft": is_drafting}
            
    except Exception as e:
        logger.error(f"Chat Error: {e}")
        return {"error": str(e)}
