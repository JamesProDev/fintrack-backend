from __future__ import annotations
import os
import random
import string
from datetime import datetime, timedelta, timezone
from typing import Optional
from fastapi import APIRouter, Header, HTTPException
from pydantic import BaseModel
from supabase import create_client
from passlib.context import CryptContext
from jose import jwt, JWTError
from dotenv import load_dotenv
import resend

load_dotenv('/Users/daghmar/Downloads/fintrack-backend/.env')

router = APIRouter()
pwd_context = CryptContext(schemes=["bcrypt"], deprecated="auto")

SECRET_KEY = os.getenv("JWT_SECRET_KEY")
RESEND_API_KEY = os.getenv("RESEND_API_KEY")
FROM_EMAIL = os.getenv("FROM_EMAIL")
FRONTEND_URL = os.getenv("FRONTEND_URL", "http://localhost:8080")

resend.api_key = RESEND_API_KEY

def get_supabase():
    return create_client(os.getenv("SUPABASE_URL"), os.getenv("SUPABASE_SERVICE_KEY"))

def create_token(payload: dict, expires_hours: int = 24) -> str:
    data = payload.copy()
    data["exp"] = datetime.now(timezone.utc) + timedelta(hours=expires_hours)
    return jwt.encode(data, SECRET_KEY, algorithm="HS256")

def decode_token(token: str) -> dict:
    try:
        return jwt.decode(token.replace("Bearer ", ""), SECRET_KEY, algorithms=["HS256"])
    except JWTError:
        raise HTTPException(status_code=401, detail="Invalid or expired token")

def generate_code() -> str:
    return "".join(random.choices(string.digits, k=6))

# ─── Request Models ───────────────────────────────────────────────
class SignupRequest(BaseModel):
    email: str
    password: str
    full_name: str
    invite_code: Optional[str] = None

class LoginRequest(BaseModel):
    email: str
    password: str

class VerifyTwoFARequest(BaseModel):
    email: str
    code: str

class ForgotPasswordRequest(BaseModel):
    email: str

class ResetPasswordRequest(BaseModel):
    token: str
    new_password: str

class CreateWorkspaceRequest(BaseModel):
    name: str
    user_id: str

# ─── Sign Up ──────────────────────────────────────────────────────
@router.post("/signup")
async def signup(req: SignupRequest):
    sb = get_supabase()

    existing = sb.table("users").select("id").eq("email", req.email.lower().strip()).execute()
    if existing.data:
        raise HTTPException(status_code=400, detail="Email already registered")

    password_hash = pwd_context.hash(req.password)
    workspace_id = None
    role = "owner"

    if req.invite_code:
        workspace = sb.table("workspaces").select("*").eq("invite_code", req.invite_code.strip()).execute()
        if not workspace.data:
            raise HTTPException(status_code=400, detail="Invalid invite code")
        workspace_id = workspace.data[0]["id"]
        role = "member"

    user_res = sb.table("users").insert({
        "email": req.email.lower().strip(),
        "password_hash": password_hash,
        "full_name": req.full_name.strip(),
        "role": role,
        "workspace_id": workspace_id,
    }).execute()

    if not user_res.data:
        raise HTTPException(status_code=500, detail="Failed to create user")

    user = user_res.data[0]

    if not req.invite_code:
        workspace_res = sb.table("workspaces").insert({
            "name": f"{req.full_name}'s Workspace",
            "created_by": user["id"],
        }).execute()

        if workspace_res.data:
            workspace_id = workspace_res.data[0]["id"]
            sb.table("users").update({"workspace_id": workspace_id}).eq("id", user["id"]).execute()

    try:
        resend.Emails.send({
            "from": FROM_EMAIL,
            "to": req.email,
            "subject": "Welcome to FinTrack",
            "html": f"""
            <div style="font-family:-apple-system,BlinkMacSystemFont,'Segoe UI',sans-serif;max-width:480px;margin:0 auto;padding:40px 20px;background:#fff;">
              <div style="display:flex;align-items:center;gap:10px;margin-bottom:32px;">
                <div style="width:36px;height:36px;background:#10b981;border-radius:8px;display:flex;align-items:center;justify-content:center;color:#fff;font-weight:700;font-size:16px;">F</div>
                <span style="font-size:20px;font-weight:700;color:#1a1a2e;">FinTrack</span>
              </div>
              <h1 style="font-size:22px;font-weight:700;color:#1a1a2e;margin-bottom:8px;">Welcome, {req.full_name}!</h1>
              <p style="color:#64748b;font-size:14px;line-height:1.6;">Your account has been created successfully.</p>
              <a href="{FRONTEND_URL}/login" style="display:inline-block;margin-top:24px;background:#10b981;color:#fff;padding:12px 24px;border-radius:8px;text-decoration:none;font-weight:600;font-size:14px;">Go to Dashboard</a>
              <p style="margin-top:32px;color:#94a3b8;font-size:12px;">FinTrack — Personal Finance Dashboard</p>
            </div>
            """,
        })
    except Exception as e:
        print(f"Welcome email error: {e}")

    return {
        "message": "Account created successfully",
        "user_id": user["id"],
        "workspace_id": workspace_id,
        "role": role,
    }

# ─── Login (step 1 — sends 2FA code) ─────────────────────────────
@router.post("/login")
async def login(req: LoginRequest):
    sb = get_supabase()

    user_res = sb.table("users").select("*").eq("email", req.email.lower().strip()).execute()
    if not user_res.data:
        raise HTTPException(status_code=401, detail="Invalid email or password")

    user = user_res.data[0]

    if not pwd_context.verify(req.password, user["password_hash"]):
        raise HTTPException(status_code=401, detail="Invalid email or password")

    code = generate_code()
    expires_at = datetime.now(timezone.utc) + timedelta(minutes=10)

    sb.table("two_factor_codes").update({"used": True}).eq("user_id", user["id"]).eq("used", False).execute()

    sb.table("two_factor_codes").insert({
        "user_id": user["id"],
        "code": code,
        "expires_at": expires_at.isoformat(),
        "used": False,
    }).execute()

    try:
        resend.Emails.send({
            "from": FROM_EMAIL,
            "to": user["email"],
            "subject": "Your FinTrack login code",
            "html": f"""
            <div style="font-family:-apple-system,BlinkMacSystemFont,'Segoe UI',sans-serif;max-width:480px;margin:0 auto;padding:40px 20px;background:#fff;">
              <div style="display:flex;align-items:center;gap:10px;margin-bottom:32px;">
                <div style="width:36px;height:36px;background:#10b981;border-radius:8px;display:flex;align-items:center;justify-content:center;color:#fff;font-weight:700;font-size:16px;">F</div>
                <span style="font-size:20px;font-weight:700;color:#1a1a2e;">FinTrack</span>
              </div>
              <h1 style="font-size:22px;font-weight:700;color:#1a1a2e;margin-bottom:8px;">Your login code</h1>
              <p style="color:#64748b;font-size:14px;margin-bottom:24px;">Enter this code to complete your login. It expires in 10 minutes.</p>
              <div style="background:#f1f5f9;border-radius:12px;padding:24px;text-align:center;margin-bottom:24px;">
                <span style="font-size:40px;font-weight:800;letter-spacing:12px;color:#1a1a2e;">{code}</span>
              </div>
              <p style="color:#94a3b8;font-size:12px;">If you didn't request this, you can safely ignore this email.</p>
            </div>
            """,
        })
    except Exception as e:
        print(f"2FA email error: {e}")
        raise HTTPException(status_code=500, detail="Failed to send 2FA code")

    return {
        "message": "2FA code sent to your email",
        "email": user["email"],
        "requires_2fa": True,
    }

# ─── Verify 2FA ───────────────────────────────────────────────────
@router.post("/verify-2fa")
async def verify_2fa(req: VerifyTwoFARequest):
    sb = get_supabase()

    user_res = sb.table("users").select("*").eq("email", req.email.lower().strip()).execute()
    if not user_res.data:
        raise HTTPException(status_code=401, detail="User not found")

    user = user_res.data[0]

    code_res = sb.table("two_factor_codes").select("*")\
        .eq("user_id", user["id"])\
        .eq("code", req.code.strip())\
        .eq("used", False)\
        .execute()

    if not code_res.data:
        raise HTTPException(status_code=401, detail="Invalid or already used code")

    code_record = code_res.data[0]

    expires_at = datetime.fromisoformat(code_record["expires_at"].replace("Z", "+00:00"))
    if datetime.now(timezone.utc) > expires_at:
        raise HTTPException(status_code=401, detail="Code has expired. Please log in again.")

    sb.table("two_factor_codes").update({"used": True}).eq("id", code_record["id"]).execute()

    token = create_token({
        "id": user["id"],
        "email": user["email"],
        "full_name": user["full_name"],
        "workspace_id": user["workspace_id"],
        "role": user["role"],
    })

    sb.table("activity_log").insert({
        "workspace_id": user["workspace_id"],
        "user_id": user["id"],
        "user_name": user["full_name"],
        "action": "logged in",
        "entity_type": "auth",
        "entity_name": "Login",
        "details": f"{user['full_name']} logged in successfully",
    }).execute()

    return {
        "access_token": token,
        "user_id": user["id"],
        "email": user["email"],
        "full_name": user["full_name"],
        "workspace_id": user["workspace_id"],
        "role": user["role"],
    }

# ─── Verify Token ─────────────────────────────────────────────────
@router.get("/verify")
async def verify_token(authorization: str = Header(None)):
    if not authorization:
        raise HTTPException(status_code=401, detail="No token")
    payload = decode_token(authorization)
    return {"valid": True, "user": payload}

# ─── Forgot Password ──────────────────────────────────────────────
@router.post("/forgot-password")
async def forgot_password(req: ForgotPasswordRequest):
    sb = get_supabase()

    user_res = sb.table("users").select("*").eq("email", req.email.lower().strip()).execute()
    if not user_res.data:
        return {"message": "If that email exists, a reset link has been sent"}

    user = user_res.data[0]
    token = create_token({"user_id": user["id"], "type": "password_reset"}, expires_hours=1)

    sb.table("password_reset_tokens").insert({
        "user_id": user["id"],
        "token": token,
        "expires_at": (datetime.now(timezone.utc) + timedelta(hours=1)).isoformat(),
        "used": False,
    }).execute()

    reset_url = f"{FRONTEND_URL}/reset-password?token={token}"

    try:
        resend.Emails.send({
            "from": FROM_EMAIL,
            "to": user["email"],
            "subject": "Reset your FinTrack password",
            "html": f"""
            <div style="font-family:-apple-system,BlinkMacSystemFont,'Segoe UI',sans-serif;max-width:480px;margin:0 auto;padding:40px 20px;background:#fff;">
              <div style="display:flex;align-items:center;gap:10px;margin-bottom:32px;">
                <div style="width:36px;height:36px;background:#10b981;border-radius:8px;display:flex;align-items:center;justify-content:center;color:#fff;font-weight:700;font-size:16px;">F</div>
                <span style="font-size:20px;font-weight:700;color:#1a1a2e;">FinTrack</span>
              </div>
              <h1 style="font-size:22px;font-weight:700;color:#1a1a2e;margin-bottom:8px;">Reset your password</h1>
              <p style="color:#64748b;font-size:14px;margin-bottom:24px;">Click below to reset your password. This link expires in 1 hour.</p>
              <a href="{reset_url}" style="display:inline-block;background:#10b981;color:#fff;padding:12px 24px;border-radius:8px;text-decoration:none;font-weight:600;font-size:14px;">Reset Password</a>
              <p style="margin-top:32px;color:#94a3b8;font-size:12px;">If you didn't request this, ignore this email.</p>
            </div>
            """,
        })
    except Exception as e:
        print(f"Reset email error: {e}")
        raise HTTPException(status_code=500, detail="Failed to send reset email")

    return {"message": "If that email exists, a reset link has been sent"}

# ─── Reset Password ───────────────────────────────────────────────
@router.post("/reset-password")
async def reset_password(req: ResetPasswordRequest):
    sb = get_supabase()

    try:
        payload = decode_token(req.token)
    except:
        raise HTTPException(status_code=400, detail="Invalid or expired token")

    if payload.get("type") != "password_reset":
        raise HTTPException(status_code=400, detail="Invalid token type")

    token_res = sb.table("password_reset_tokens").select("*")\
        .eq("token", req.token).eq("used", False).execute()

    if not token_res.data:
        raise HTTPException(status_code=400, detail="Token already used or invalid")

    token_record = token_res.data[0]
    expires_at = datetime.fromisoformat(token_record["expires_at"].replace("Z", "+00:00"))
    if datetime.now(timezone.utc) > expires_at:
        raise HTTPException(status_code=400, detail="Token has expired")

    new_hash = pwd_context.hash(req.new_password)
    sb.table("users").update({"password_hash": new_hash}).eq("id", payload["user_id"]).execute()
    sb.table("password_reset_tokens").update({"used": True}).eq("id", token_record["id"]).execute()

    return {"message": "Password reset successfully"}

# ─── Create Workspace ─────────────────────────────────────────────
@router.post("/workspace")
async def create_workspace(req: CreateWorkspaceRequest):
    sb = get_supabase()
    workspace_res = sb.table("workspaces").insert({
        "name": req.name,
        "created_by": req.user_id,
    }).execute()
    if not workspace_res.data:
        raise HTTPException(status_code=500, detail="Failed to create workspace")
    workspace = workspace_res.data[0]
    sb.table("users").update({"workspace_id": workspace["id"]}).eq("id", req.user_id).execute()
    return {"workspace_id": workspace["id"], "invite_code": workspace["invite_code"]}

# ─── Get Workspace Info ───────────────────────────────────────────
@router.get("/workspace-info")
async def get_workspace_info(authorization: str = Header(None)):
    if not authorization:
        raise HTTPException(status_code=401, detail="No token")
    payload = decode_token(authorization)
    sb = get_supabase()

    workspace = sb.table("workspaces").select("*").eq("id", payload["workspace_id"]).execute()
    members = sb.table("users").select("id, email, full_name, role, created_at")\
        .eq("workspace_id", payload["workspace_id"]).execute()

    return {
        "workspace": workspace.data[0] if workspace.data else None,
        "members": members.data or [],
    }