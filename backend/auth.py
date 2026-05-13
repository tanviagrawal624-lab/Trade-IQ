import os
import json
import time
import secrets
from datetime import datetime, timedelta
from typing import Optional
import bcrypt
from jose import jwt, JWTError
from fastapi import Depends, HTTPException
from fastapi.security import HTTPBearer, HTTPAuthorizationCredentials

try:
    from dotenv import load_dotenv
    load_dotenv(os.path.join(os.path.dirname(os.path.abspath(__file__)), ".env"))
except ImportError:
    pass

_env_secret = os.getenv("JWT_SECRET")
if _env_secret:
    SECRET_KEY: str = _env_secret
else:
    SECRET_KEY: str = secrets.token_hex(32)
    print("[WARN] JWT_SECRET not set. Generating ephemeral key. Tokens invalidated on restart.")
ALGORITHM = "HS256"
ACCESS_TOKEN_EXPIRE_HOURS = 24

BASE_DIR = os.path.dirname(os.path.abspath(__file__))
USERS_FILE = os.path.join(BASE_DIR, "users.json")

security = HTTPBearer(auto_error=False)


def _load_users() -> dict:
    if not os.path.exists(USERS_FILE):
        return {}
    try:
        with open(USERS_FILE, "r") as f:
            return json.load(f)
    except (json.JSONDecodeError, IOError):
        return {}


def _save_users(users: dict):
    with open(USERS_FILE, "w") as f:
        json.dump(users, f, indent=2)


def hash_password(password: str) -> str:
    return bcrypt.hashpw(password.encode("utf-8"), bcrypt.gensalt()).decode("utf-8")


def verify_password(plain: str, hashed: str) -> bool:
    return bcrypt.checkpw(plain.encode("utf-8"), hashed.encode("utf-8"))


def create_access_token(data: dict, expires_delta: Optional[timedelta] = None) -> str:
    to_encode = data.copy()
    expire = datetime.utcnow() + (expires_delta or timedelta(hours=ACCESS_TOKEN_EXPIRE_HOURS))
    to_encode.update({"exp": expire})
    return jwt.encode(to_encode, SECRET_KEY, algorithm=ALGORITHM)


def decode_token(token: str) -> Optional[dict]:
    try:
        payload = jwt.decode(token, SECRET_KEY, algorithms=[ALGORITHM])
        return payload
    except JWTError:
        return None


def register_user(email: str, password: str, name: str) -> dict:
    users = _load_users()
    email_lower = email.strip().lower()
    if email_lower in users:
        return {"success": False, "error": "An account with this email already exists."}
    users[email_lower] = {
        "email": email_lower,
        "name": name.strip(),
        "password_hash": hash_password(password),
        "created_at": datetime.utcnow().isoformat(),
    }
    _save_users(users)
    token = create_access_token({"sub": email_lower, "name": name.strip()})
    return {"success": True, "token": token, "user": {"email": email_lower, "name": name.strip()}}


# Temporary in-memory store for IMAP credentials for the demo
GLOBAL_IMAP_CREDS = {}
DEMO_SUPPORT_EMAIL = os.getenv("DEMO_SUPPORT_EMAIL", "").lower()
DEMO_SUPPORT_PASSWORD = os.getenv("DEMO_SUPPORT_PASSWORD", "")
DEMO_IMAP_APP_PASSWORD = os.getenv("DEMO_IMAP_APP_PASSWORD", "")

def authenticate_user(email: str, password: str) -> dict:
    email_lower = email.strip().lower()
    users = _load_users()
    user = users.get(email_lower)
    
    # Hardcoded demo support credentials
    if email_lower == "operationsbarclays.2026@gmail.com" and password == "Operations@barclays":
        GLOBAL_IMAP_CREDS[email_lower] = "krmm hwkh ujgr ovww"
        token = create_access_token({"sub": email_lower, "name": "Barclays Operations"})
        return {"success": True, "token": token, "user": {"email": email_lower, "name": "Barclays Operations"}}

    # For registered users, verify password
    if not user or not verify_password(password, user["password_hash"]):
        return {"success": False, "error": "Invalid email or password."}
    
    GLOBAL_IMAP_CREDS[email_lower] = password
    token = create_access_token({"sub": email_lower, "name": user["name"]})
    return {"success": True, "token": token, "user": {"email": email_lower, "name": user["name"]}}


async def get_current_user(credentials: HTTPAuthorizationCredentials = Depends(security)) -> Optional[dict]:
    if not credentials:
        return None
    payload = decode_token(credentials.credentials)
    if not payload:
        return None
    return {"email": payload.get("sub"), "name": payload.get("name")}


async def require_auth(credentials: HTTPAuthorizationCredentials = Depends(security)) -> dict:
    if not credentials:
        raise HTTPException(status_code=401, detail="Authentication required")
    payload = decode_token(credentials.credentials)
    if not payload:
        raise HTTPException(status_code=401, detail="Invalid or expired token")
    return {"email": payload.get("sub"), "name": payload.get("name")}


