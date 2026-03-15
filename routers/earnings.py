from fastapi import APIRouter, Header, HTTPException
from supabase import create_client
import os
from datetime import date, timedelta
from dotenv import load_dotenv

load_dotenv('/Users/daghmar/Downloads/fintrack-backend/.env')

router = APIRouter()

def get_supabase():
    return create_client(os.getenv("SUPABASE_URL"), os.getenv("SUPABASE_SERVICE_KEY"))

def get_user_id(token: str):
    try:
        from jose import jwt
        SECRET_KEY = os.getenv("JWT_SECRET_KEY")
        payload = jwt.decode(token.replace("Bearer ", ""), SECRET_KEY, algorithms=["HS256"])
        return payload.get("id")
    except:
        raise HTTPException(status_code=401, detail="Invalid token")

@router.get("/summary")
async def get_summary(authorization: str = Header(None)):
    if not authorization:
        raise HTTPException(status_code=401, detail="No token provided")
    uid = get_user_id(authorization)
    sb = get_supabase()

    snapshots = sb.table("earnings_snapshots")\
        .select("*")\
        .eq("user_id", uid)\
        .order("snapshot_date", desc=True)\
        .limit(60)\
        .execute()

    data = snapshots.data
    today_earnings = data[0] if data else None
    yesterday = data[1] if len(data) > 1 else None

    today_value = today_earnings["total_value"] if today_earnings else 0
    yesterday_value = yesterday["total_value"] if yesterday else 0
    daily_change = round(today_value - yesterday_value, 2)
    daily_change_pct = round(((today_value - yesterday_value) / yesterday_value) * 100, 2) if yesterday_value else 0

    month_start = data[-1]["total_value"] if data else 0
    monthly_change = round(today_value - month_start, 2)
    monthly_change_pct = round(((today_value - month_start) / month_start) * 100, 2) if month_start else 0

    return {
        "total_value": today_value,
        "daily_change": daily_change,
        "daily_change_pct": daily_change_pct,
        "monthly_change": monthly_change,
        "monthly_change_pct": monthly_change_pct,
        "snapshots": list(reversed(data))
    }

async def process_matured_savings(sb, uid: str):
    """Check for matured savings accounts and transfer funds back to checking"""
    today = date.today().isoformat()

    # Find matured savings that haven't been processed yet
    matured = sb.table("savings_accounts")\
        .select("*")\
        .eq("user_id", uid)\
        .eq("matured", False)\
        .not_.is_("lock_end_date", "null")\
        .not_.is_("linked_account_id", "null")\
        .lte("lock_end_date", today)\
        .neq("lock_period", "flexible")\
        .execute()

    for savings in matured.data:
        try:
            # Calculate earned interest
            lock_period = savings.get("lock_period", "flexible")
            months_map = {
                "1month": 1, "3months": 3, "6months": 6, "1year": 12
            }
            months = months_map.get(lock_period, 0)
            interest_rate = float(savings.get("interest_rate", 0)) / 100
            balance = float(savings.get("balance", 0))
            interest_earned = round(balance * interest_rate * (months / 12), 2)
            total_return = round(balance + interest_earned, 2)

            # Get linked checking account
            checking = sb.table("checking_accounts")\
                .select("*")\
                .eq("id", savings["linked_account_id"])\
                .execute()

            if not checking.data:
                continue

            checking_acc = checking.data[0]
            new_checking_balance = round(float(checking_acc["balance"]) + total_return, 2)

            # Add funds back to checking account
            sb.table("checking_accounts")\
                .update({"balance": new_checking_balance})\
                .eq("id", checking_acc["id"])\
                .execute()

            # Mark savings as matured
            sb.table("savings_accounts")\
                .update({"matured": True, "is_active": True})\
                .eq("id", savings["id"])\
                .execute()

            # Send notification
            sb.table("notifications").insert({
                "user_id": uid,
                "title": "Savings Account Matured",
                "message": (
                    f"Your savings account '{savings['account_name']}' at {savings['bank_name']} "
                    f"has matured. {balance:,.2f} {savings.get('currency', 'USD')} + "
                    f"{interest_earned:,.2f} interest = {total_return:,.2f} "
                    f"has been added back to your {checking_acc['account_name']} account."
                ),
                "type": "success",
                "is_read": False,
            }).execute()

        except Exception as e:
            print(f"Error processing matured savings {savings['id']}: {e}")

@router.post("/check-maturity")
async def check_maturity(authorization: str = Header(None)):
    if not authorization:
        raise HTTPException(status_code=401, detail="No token provided")
    uid = get_user_id(authorization)
    sb = get_supabase()
    await process_matured_savings(sb, uid)
    return {"status": "checked"}