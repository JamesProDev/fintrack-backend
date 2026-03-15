from fastapi import APIRouter, Header, HTTPException
from supabase import create_client
import os

router = APIRouter()

def get_supabase():
    return create_client(os.getenv("SUPABASE_URL"), os.getenv("SUPABASE_SERVICE_KEY"))

def get_user_id(token: str):
    sb = get_supabase()
    try:
        user = sb.auth.get_user(token.replace("Bearer ", ""))
        return user.user.id
    except:
        raise HTTPException(status_code=401, detail="Invalid token")

@router.get("/")
async def get_notifications(authorization: str = Header(None)):
    uid = get_user_id(authorization)
    sb = get_supabase()

    result = sb.table("notifications")\
        .select("*")\
        .eq("user_id", uid)\
        .order("created_at", desc=True)\
        .limit(50)\
        .execute()

    return result.data

@router.patch("/{notification_id}/read")
async def mark_as_read(notification_id: str, authorization: str = Header(None)):
    uid = get_user_id(authorization)
    sb = get_supabase()

    sb.table("notifications")\
        .update({"is_read": True})\
        .eq("id", notification_id)\
        .eq("user_id", uid)\
        .execute()

    return {"success": True}

@router.patch("/mark-all-read")
async def mark_all_read(authorization: str = Header(None)):
    uid = get_user_id(authorization)
    sb = get_supabase()

    sb.table("notifications")\
        .update({"is_read": True})\
        .eq("user_id", uid)\
        .execute()

    return {"success": True}