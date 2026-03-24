from apscheduler.schedulers.asyncio import AsyncIOScheduler
from supabase import create_client
import os
from datetime import date, datetime
from dotenv import load_dotenv

load_dotenv()

def get_supabase():
    return create_client(os.getenv("SUPABASE_URL"), os.getenv("SUPABASE_SERVICE_KEY"))

def start_scheduler():
    scheduler = AsyncIOScheduler()
    scheduler.add_job(daily_jobs, "cron", hour=0, minute=5)
    scheduler.start()

async def daily_jobs():
    sb = get_supabase()
    print(f"[Scheduler] Running daily jobs at {datetime.now().isoformat()}")

    try:
        await process_recurring_expenses(sb)
    except Exception as e:
        print(f"[Scheduler] Error in recurring expenses: {e}")

    users_res = sb.table("savings_accounts").select("user_id, workspace_id").execute()
    seen = set()
    unique_users = []
    for u in users_res.data:
        key = (u["user_id"], u.get("workspace_id"))
        if key not in seen:
            seen.add(key)
            unique_users.append({"user_id": u["user_id"], "workspace_id": u.get("workspace_id")})

    for u in unique_users:
        uid = u["user_id"]
        wid = u["workspace_id"]
        await take_daily_snapshot(sb, uid, wid)
        await check_matured_savings(sb, uid, wid)
        await apply_flexible_daily_interest(sb, uid)

async def process_recurring_expenses(sb):
    today = date.today()
    today_day = today.day
    today_str = today.isoformat()
    print(f"[Scheduler] Processing recurring expenses for day {today_day}")

    try:
        recurring = sb.table("expenses")\
            .select("*, checking_accounts(id, balance, currency, account_name, bank_name)")\
            .eq("is_recurring", True)\
            .eq("recurrence_interval", "monthly")\
            .execute()

        for expense in recurring.data:
            try:
                # Check if expense_date day matches today
                expense_day = int(expense["expense_date"].split("-")[2])
                if expense_day != today_day:
                    continue

                # Check if we already processed this expense today (avoid duplicates)
                existing = sb.table("expenses")\
                    .select("id")\
                    .eq("workspace_id", expense["workspace_id"])\
                    .eq("expense_date", today_str)\
                    .eq("category", expense["category"])\
                    .eq("amount", expense["amount"])\
                    .eq("is_recurring", False)\
                    .execute()

                if existing.data:
                    print(f"[Scheduler] Recurring expense already processed today for workspace {expense['workspace_id']}: {expense['category']}")
                    continue

                amount = float(expense["amount"])
                account = expense.get("checking_accounts")
                new_account_balance = None

                # Deduct from balance if needed
                if expense.get("deduct_from_balance") and account:
                    current_balance = float(account["balance"])
                    if current_balance >= amount:
                        new_account_balance = round(current_balance - amount, 2)
                        sb.table("checking_accounts")\
                            .update({"balance": new_account_balance})\
                            .eq("id", expense["account_id"])\
                            .execute()

                        # Insert checking history
                        sb.table("checking_history").insert({
                            "account_id": expense["account_id"],
                            "user_id": expense["user_id"],
                            "old_balance": current_balance,
                            "new_balance": new_account_balance,
                            "change_reason": f"Recurring Expense — {expense.get('description') or expense['category']}",
                            "updated_by_name": "Scheduler",
                            "recorded_at": datetime.now().isoformat(),
                        }).execute()
                    else:
                        # Insufficient balance — notify but don't deduct
                        sb.table("notifications").insert({
                            "user_id": expense["user_id"],
                            "workspace_id": expense["workspace_id"],
                            "title": "Recurring Expense Failed",
                            "message": f"Could not process recurring expense '{expense.get('description') or expense['category']}' of {amount:.2f} {expense['currency']} — insufficient balance in {account['bank_name']} {account['account_name']}.",
                            "type": "alert",
                            "is_read": False,
                        }).execute()
                        continue

                # Insert new expense row for this month
                sb.table("expenses").insert({
                    "workspace_id": expense["workspace_id"],
                    "user_id": expense["user_id"],
                    "account_id": expense.get("account_id"),
                    "amount": amount,
                    "currency": expense["currency"],
                    "category": expense["category"],
                    "description": expense.get("description"),
                    "expense_date": today_str,
                    "deduct_from_balance": expense.get("deduct_from_balance", False),
                    "is_recurring": False,
                    "recurrence_interval": None,
                    "added_by_name": "Scheduler (Auto)",
                }).execute()

                # Send notification
                account_info = f" from {account['bank_name']} {account['account_name']}" if account else ""
                deducted_info = f" — balance deducted" if expense.get("deduct_from_balance") and new_account_balance is not None else ""
                sb.table("notifications").insert({
                    "user_id": expense["user_id"],
                    "workspace_id": expense["workspace_id"],
                    "title": "Recurring Expense Processed",
                    "message": f"Monthly expense '{expense.get('description') or expense['category']}' of {amount:.2f} {expense['currency']} was automatically recorded{account_info}{deducted_info}.",
                    "type": "info",
                    "is_read": False,
                }).execute()

                print(f"[Scheduler] Processed recurring expense: {expense['category']} {amount} for workspace {expense['workspace_id']}")

            except Exception as e:
                print(f"[Scheduler] Error processing recurring expense {expense.get('id')}: {e}")

    except Exception as e:
        print(f"[Scheduler] Error fetching recurring expenses: {e}")

async def take_daily_snapshot(sb, uid: str, wid: str):
    try:
        savings = sb.table("savings_accounts")\
            .select("*")\
            .eq("user_id", uid)\
            .execute()

        savings_total = sum(float(s["balance"]) for s in savings.data)

        checking = sb.table("checking_accounts")\
            .select("balance, currency")\
            .eq("workspace_id", wid)\
            .eq("is_active", True)\
            .execute()

        checking_total = sum(float(a["balance"]) for a in (checking.data or []))

        sb.table("earnings_snapshots").upsert({
            "user_id": uid,
            "workspace_id": wid,
            "snapshot_date": str(date.today()),
            "savings_total": round(savings_total, 2),
            "checking_total": round(checking_total, 2),
            "net_worth": round(savings_total + checking_total, 2),
        }).execute()

    except Exception as e:
        print(f"[Scheduler] Error taking snapshot for {uid}: {e}")

async def check_matured_savings(sb, uid: str, wid: str):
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
                "workspace_id": wid,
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
        print(f"[Scheduler] Error checking maturity for {uid}: {e}")

async def apply_flexible_daily_interest(sb, uid: str):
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
        print(f"[Scheduler] Error applying flexible interest for {uid}: {e}")