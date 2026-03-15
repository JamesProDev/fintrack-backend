from fastapi import APIRouter, HTTPException
from pydantic import BaseModel
from supabase import create_client
import bcrypt
import os
import secrets
from datetime import datetime, timedelta
from jose import jwt
import resend
from dotenv import load_dotenv

load_dotenv('/Users/daghmar/Downloads/fintrack-backend/.env')

SECRET_KEY = os.getenv("JWT_SECRET_KEY")
ALGORITHM = "HS256"
ACCESS_TOKEN_EXPIRE_HOURS = 24

router = APIRouter()

def get_supabase():
    return create_client(os.getenv("SUPABASE_URL"), os.getenv("SUPABASE_SERVICE_KEY"))

class LoginRequest(BaseModel):
    email: str
    password: str

class ForgotPasswordRequest(BaseModel):
    email: str

class ResetPasswordRequest(BaseModel):
    token: str
    new_password: str

def create_access_token(data: dict):
    to_encode = data.copy()
    expire = datetime.utcnow() + timedelta(hours=ACCESS_TOKEN_EXPIRE_HOURS)
    to_encode.update({"exp": expire})
    return jwt.encode(to_encode, SECRET_KEY, algorithm=ALGORITHM)

def verify_token(token: str):
    try:
        payload = jwt.decode(token, SECRET_KEY, algorithms=[ALGORITHM])
        return payload
    except:
        raise HTTPException(status_code=401, detail="Invalid or expired token")

@router.post("/login")
async def login(request: LoginRequest):
    sb = get_supabase()

    # Check if email exists
    result = sb.table("admin_user")\
        .select("*")\
        .eq("email", request.email.lower().strip())\
        .execute()

    if not result.data:
        raise HTTPException(status_code=401, detail="Invalid email or password")

    admin = result.data[0]

    # Verify password
    password_matches = bcrypt.checkpw(
        request.password.encode("utf-8"),
        admin["password_hash"].encode("utf-8")
    )

    if not password_matches:
        raise HTTPException(status_code=401, detail="Invalid email or password")

    # Generate JWT token
    token = create_access_token({
        "sub": admin["email"],
        "id": str(admin["id"])
    })

    return {
        "access_token": token,
        "token_type": "bearer",
        "email": admin["email"],
        "user_id": str(admin["id"])
    }

@router.post("/forgot-password")
async def forgot_password(request: ForgotPasswordRequest):
    sb = get_supabase()

    # Check if email exists in database
    result = sb.table("admin_user")\
        .select("email")\
        .eq("email", request.email.lower().strip())\
        .execute()

    # Always return success even if email not found (security best practice)
    if not result.data:
        return {"message": "If this email exists, a reset link has been sent"}

    # Generate secure reset token
    reset_token = secrets.token_urlsafe(32)
    expires_at = datetime.utcnow() + timedelta(hours=1)

    # Save token to database
    sb.table("password_reset_tokens").insert({
        "email": request.email.lower().strip(),
        "token": reset_token,
        "expires_at": expires_at.isoformat(),
        "used": False
    }).execute()

    # Send reset email via Resend
    resend.api_key = os.getenv("RESEND_API_KEY")
    frontend_url = os.getenv("FRONTEND_URL", "http://localhost:8080")
    reset_link = f"{frontend_url}/reset-password?token={reset_token}"

    resend.Emails.send({
        "from": os.getenv("FROM_EMAIL"),
        "to": request.email,
        "subject": "FinTrack — Reset your password",
        "html": f"""
            <div style="font-family: sans-serif; max-width: 480px; margin: 0 auto; padding: 40px 20px;">
                <h2 style="color: #10b981;">FinTrack</h2>
                <p>You requested a password reset. Click the button below to set a new password.</p>
                <p>This link expires in <strong>1 hour</strong>.</p>
                <a href="{reset_link}"
                   style="display: inline-block; background: #10b981; color: white;
                          padding: 12px 24px; border-radius: 8px; text-decoration: none;
                          font-weight: bold; margin: 16px 0;">
                    Reset Password
                </a>
                <p style="color: #64748b; font-size: 13px;">
                    If you did not request this, ignore this email.
                    Your password will not change.
                </p>
            </div>
        """
    })

    return {"message": "If this email exists, a reset link has been sent"}

@router.post("/reset-password")
async def reset_password(request: ResetPasswordRequest):
    sb = get_supabase()

    # Find the token
    result = sb.table("password_reset_tokens")\
        .select("*")\
        .eq("token", request.token)\
        .eq("used", False)\
        .execute()

    if not result.data:
        raise HTTPException(status_code=400, detail="Invalid or expired reset token")

    token_data = result.data[0]

    # Check expiry
    expires_at = datetime.fromisoformat(token_data["expires_at"].replace("Z", "+00:00"))
    if datetime.utcnow().replace(tzinfo=expires_at.tzinfo) > expires_at:
        raise HTTPException(status_code=400, detail="Reset token has expired")

    # Hash new password
    new_hash = bcrypt.hashpw(
        request.new_password.encode("utf-8"),
        bcrypt.gensalt()
    ).decode("utf-8")

    # Update password
    sb.table("admin_user")\
        .update({"password_hash": new_hash})\
        .eq("email", token_data["email"])\
        .execute()

    # Mark token as used
    sb.table("password_reset_tokens")\
        .update({"used": True})\
        .eq("id", token_data["id"])\
        .execute()

    return {"message": "Password updated successfully"}

@router.get("/verify")
async def verify_session(authorization: str = None):
    if not authorization:
        raise HTTPException(status_code=401, detail="No token provided")
    token = authorization.replace("Bearer ", "")
    payload = verify_token(token)
    return {"valid": True, "email": payload.get("sub")}