from apscheduler.schedulers.asyncio import AsyncIOScheduler
from supabase import create_client
import os
from datetime import date
from dotenv import load_dotenv
import yfinance as yf

load_dotenv('/Users/daghmar/Downloads/fintrack-backend/.env')

def get_supabase():
    return create_client(os.getenv("SUPABASE_URL"), os.getenv("SUPABASE_SERVICE_KEY"))

def start_scheduler():
    scheduler = AsyncIOScheduler()
    scheduler.add_job(daily_jobs, "cron", hour=0, minute=5)
    scheduler.start()

async def daily_jobs():
    sb = get_supabase()

    users_res = sb.table("savings_accounts").select("user_id").execute()
    unique_users = list(set([u["user_id"] for u in users_res.data]))

    for uid in unique_users:
        await take_daily_snapshot(sb, uid)
        await check_matured_savings(sb, uid)
        await apply_flexible_daily_interest(sb, uid)

async def take_daily_snapshot(sb, uid: str):
    try:
        savings = sb.table("savings_accounts")\
            .select("*")\
            .eq("user_id", uid)\
            .execute()

        savings_total = sum(
            float(s["balance"]) * (float(s["interest_rate"]) / 365)
            for s in savings.data
        )

        holdings = sb.table("stock_holdings")\
            .select("*")\
            .eq("user_id", uid)\
            .eq("is_active", True)\
            .execute()

        stock_total = 0
        for h in holdings.data:
            try:
                price = yf.Ticker(h["ticker"]).fast_info.last_price
                stock_total += price * float(h["shares"])
            except:
                pass

        sb.table("earnings_snapshots").upsert({
            "user_id": uid,
            "snapshot_date": str(date.today()),
            "savings_earnings": round(savings_total, 2),
            "stock_earnings": round(stock_total, 2),
            "total_value": round(savings_total + stock_total, 2),
        }).execute()

    except Exception as e:
        print(f"Error taking snapshot for {uid}: {e}")

async def check_matured_savings(sb, uid: str):
    today = date.today().isoformat()
    try:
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
            lock_period = savings.get("lock_period", "flexible")
            months_map = {"1month": 1, "3months": 3, "6months": 6, "1year": 12}
            months = months_map.get(lock_period, 0)
            interest_rate = float(savings.get("interest_rate", 0)) / 100
            balance = float(savings.get("balance", 0))
            interest_earned = round(balance * interest_rate * (months / 12), 2)
            total_return = round(balance + interest_earned, 2)

            checking = sb.table("checking_accounts")\
                .select("*")\
                .eq("id", savings["linked_account_id"])\
                .execute()

            if not checking.data:
                continue

            checking_acc = checking.data[0]
            new_balance = round(float(checking_acc["balance"]) + total_return, 2)

            sb.table("checking_accounts")\
                .update({"balance": new_balance})\
                .eq("id", checking_acc["id"])\
                .execute()

            sb.table("savings_accounts")\
                .update({"matured": True})\
                .eq("id", savings["id"])\
                .execute()

            sb.table("notifications").insert({
                "user_id": uid,
                "title": "Savings Account Matured",
                "message": (
                    f"Your savings '{savings['account_name']}' at {savings['bank_name']} matured. "
                    f"{balance:,.2f} {savings.get('currency', 'USD')} principal + "
                    f"{interest_earned:,.2f} interest = {total_return:,.2f} "
                    f"has been added to {checking_acc['account_name']}."
                ),
                "type": "success",
                "is_read": False,
            }).execute()

    except Exception as e:
        print(f"Error checking maturity for {uid}: {e}")

async def apply_flexible_daily_interest(sb, uid: str):
    """Apply daily compounding interest to flexible savings accounts"""
    try:
        flexible = sb.table("savings_accounts")\
            .select("*")\
            .eq("user_id", uid)\
            .eq("lock_period", "flexible")\
            .eq("matured", False)\
            .execute()

        for savings in flexible.data:
            interest_rate = float(savings.get("interest_rate", 0))
            if interest_rate <= 0:
                continue

            balance = float(savings.get("balance", 0))
            daily_rate = interest_rate / 100 / 365
            daily_interest = round(balance * daily_rate, 6)

            if daily_interest <= 0:
                continue

            new_balance = round(balance + daily_interest, 6)

            sb.table("savings_accounts")\
                .update({"balance": new_balance})\
                .eq("id", savings["id"])\
                .execute()

    except Exception as e:
        print(f"Error applying flexible interest for {uid}: {e}")